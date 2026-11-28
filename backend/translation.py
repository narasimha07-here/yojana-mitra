"""Local translation for Murf replies and caller transcripts."""
import asyncio
import json
import logging
import os
import re
from functools import lru_cache
from pathlib import Path
from threading import Lock

from .config import ROOT

logger = logging.getLogger(__name__)
TARGETS = {
    "as": "asm_Beng", "bn": "ben_Beng", "gu": "guj_Gujr", "hi": "hin_Deva",
    "kn": "kan_Knda", "ml": "mal_Mlym", "mr": "mar_Deva", "or": "ory_Orya",
    "pa": "pan_Guru", "ta": "tam_Taml", "te": "tel_Telu",
}
MODEL_REPO = "zaidwhys/indictrans2-en-indic-dist-200M-ct2-int8"
MODEL_REVISION = "abf8512c45febe9cc9fbb30ee781bb3be4f18956"
MODEL_FILES = ("model.bin", "config.json", "model.SRC", "model.TGT",
               "source_vocabulary.json", "target_vocabulary.json", "LICENSE")
load_lock = Lock()
INBOUND_REPO = "hari31416/indictrans2-indic-en-dist-200M-ONNX-int8"
INBOUND_REVISION = "a7ecdc0ba73148c6e1d051ca372332471d8aff4f"
INBOUND_FILES = (
    "encoder_model.onnx", "encoder_model.onnx.data", "decoder_model.onnx", "decoder_shared.onnx.data",
    "dict.SRC.json", "dict.TGT.json", "model.SRC", "model.TGT",
)
inbound_translator = None


class InboundTranslator:
    def __init__(self, model_dir: Path):
        import onnxruntime as ort
        from sentencepiece import SentencePieceProcessor

        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        self.encoder = ort.InferenceSession(str(model_dir / "encoder_model.onnx"), options, providers=["CPUExecutionProvider"])
        self.decoder = ort.InferenceSession(str(model_dir / "decoder_model.onnx"), options, providers=["CPUExecutionProvider"])
        self.source = SentencePieceProcessor(model_file=str(model_dir / "model.SRC"))
        self.target = SentencePieceProcessor(model_file=str(model_dir / "model.TGT"))
        self.source_ids = json.loads((model_dir / "dict.SRC.json").read_text(encoding="utf-8"))
        self.target_tokens = {
            index: token for token, index in json.loads((model_dir / "dict.TGT.json").read_text(encoding="utf-8")).items()
        }

    def translate(self, text: str, language: str) -> str:
        import numpy as np
        from bhashantar.indic_script import transliterate

        native = transliterate(text, language, "hi")
        pieces = [TARGETS[language], "eng_Latn", *self.source.encode(native, out_type=str), "</s>"]
        source = np.array([[self.source_ids.get(piece, 3) for piece in pieces]], dtype=np.int64)
        mask = np.ones_like(source)
        hidden = self.encoder.run(["last_hidden_state"], {"input_ids": source, "attention_mask": mask})[0]
        tokens = [2]  # IndicTrans2 uses the end-of-sentence token to start decoding.
        for _ in range(40):
            logits = self.decoder.run(["logits"], {
                "input_ids": np.array([tokens], dtype=np.int64),
                "encoder_hidden_states": hidden, "encoder_attention_mask": mask,
            })[0]
            token = int(logits[0, -1].argmax())
            if token == 2:
                return self.target.decode([self.target_tokens[index] for index in tokens[1:]]).strip()
            tokens.append(token)
        return ""


def warm_inbound_translation(*, installed_only: bool = False) -> None:
    from huggingface_hub import snapshot_download

    global inbound_translator
    if inbound_translator is not None:
        return
    try:
        model_dir = ROOT / ".local" / "inbound-translation"
        if not all((model_dir / name).is_file() for name in INBOUND_FILES):
            if installed_only:
                return
            model_dir = Path(snapshot_download(
                INBOUND_REPO, revision=INBOUND_REVISION, allow_patterns=list(INBOUND_FILES),
                etag_timeout=5, token=False,
            ))
        translator = InboundTranslator(model_dir)
        translator.translate("नमस्ते।", "hi")
        inbound_translator = translator
    except Exception as exc:
        logger.warning("Caller translation unavailable: %s", type(exc).__name__)


async def translate_caller(text: str, language: str) -> str:
    translator = inbound_translator
    if translator is None or language not in TARGETS or text.isascii():
        return ""
    try:
        return await asyncio.wait_for(asyncio.to_thread(translator.translate, text, language), timeout=2.0)
    except Exception as exc:
        logger.warning("Caller translation failed: %s", type(exc).__name__)
        return ""


@lru_cache(maxsize=1)
def load_translator():
    from bhashantar import Translator
    from huggingface_hub import snapshot_download

    model_dir = os.getenv("BHASHANTAR_MODEL")
    local = ROOT / ".local" / "translation"
    if not model_dir:
        model_dir = local if all((local / name).is_file() for name in MODEL_FILES) else snapshot_download(
            MODEL_REPO, revision=MODEL_REVISION, allow_patterns=list(MODEL_FILES),
            etag_timeout=5, token=False,
        )
    translator = Translator(model_dir=model_dir, threads=3, beam_size=2)
    translator.translate(["How can I help?"], tgt=TARGETS["hi"])
    return translator


def warm_translation():
    with load_lock:
        return load_translator()


def translate_texts(texts: list[str], language: str) -> list[str]:
    translator = warm_translation()
    sentences = [re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", text) for text in texts]
    translations = iter(translator.translate(
        [sentence for group in sentences for sentence in group], tgt=TARGETS[language],
    ))
    return [" ".join(next(translations) for _ in group).strip() for group in sentences]


async def localize(texts: list[str], language: str) -> list[str] | None:
    if language == "en":
        return texts
    timeout = min(5.0, 2.0 + sum(len(text) for text in texts) / 220)
    try:
        return await asyncio.wait_for(asyncio.to_thread(translate_texts, texts, language), timeout=timeout)
    except (OSError, RuntimeError, ValueError, ImportError, TimeoutError) as exc:
        logger.warning("Reply translation unavailable for %s: %s", language, type(exc).__name__)
        return None
