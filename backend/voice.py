import asyncio
import base64
import io
import json
import logging
import os
import time
import wave
from collections import deque
from contextlib import suppress
from functools import lru_cache
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

router = APIRouter(prefix="/api/voice", tags=["Voice"])
logger = logging.getLogger(__name__)
MAX_AUDIO_BYTES = 20 * 16_000 * 2
MAX_PLAYBACK_BYTES = 4_000_000
TTS_URL = (
    "wss://global.api.murf.ai/v1/speech/stream-input"
    "?model=falcon-2.1&format=PCM&sample_rate=24000&channel_type=MONO"
)
voice_requests = deque()

# Documented Finch-Indic values. Falcon voices are loaded independently.
STT_LANGUAGES = {
    "en_IN": "English (India)",
    "as": "Assamese",
    "bn": "Bengali",
    "gu": "Gujarati",
    "hi": "Hindi",
    "kn": "Kannada",
    "ml": "Malayalam",
    "mr": "Marathi",
    "or": "Odia",
    "pa": "Punjabi",
    "ta": "Tamil",
    "te": "Telugu",
}


class SpeechRequest(BaseModel):
    text: str = Field(min_length=1, max_length=900)
    voice: str = Field(min_length=1, max_length=100)
    locale: str = Field(min_length=2, max_length=20)


def murf_key() -> str:
    key = os.getenv("MURF_API_KEY", "").strip()
    if not key:
        raise HTTPException(503, "Voice is unconfigured.")
    return key


def reserve_voice_request() -> None:
    now = time.monotonic()
    while voice_requests and voice_requests[0] <= now - 60:
        voice_requests.popleft()
    if len(voice_requests) >= 90:
        raise HTTPException(429, "Voice is busy. Try again in a minute.")
    voice_requests.append(now)


def stt_url(language: str) -> str:
    params = urlencode({
        "model": "finch_indic_1.0", "language": language, "commit_mode": "manual",
    })
    return f"wss://in.api.murf.ai/v1/transcription/stream-input?{params}"


async def accept_call(socket: WebSocket) -> bool:
    origin = socket.headers.get("origin")
    if origin and urlsplit(origin).netloc != socket.headers.get("host"):
        await socket.close(code=1008)
        return False
    await socket.accept()
    return True


async def socket_error(socket: WebSocket, detail: str) -> None:
    with suppress(RuntimeError, OSError, WebSocketDisconnect):
        await socket.send_json({"type": "error", "detail": detail})
        await socket.close(code=1011)


async def forward_microphone(socket: WebSocket, remote) -> None:
    total = 0
    while True:
        try:
            incoming = await asyncio.wait_for(socket.receive(), timeout=3)
        except TimeoutError:
            await remote.send('{"type":"KeepAlive"}')
            continue
        if incoming["type"] == "websocket.disconnect":
            return
        chunk = incoming.get("bytes")
        if chunk is not None:
            total += len(chunk)
            if total > MAX_AUDIO_BYTES or len(chunk) % 2:
                raise ValueError("Invalid microphone audio length")
            await remote.send(chunk)
        elif incoming.get("text") == "finalize":
            total = 0
            await remote.send('{"type":"Finalize"}')


async def forward_transcripts(socket: WebSocket, remote) -> None:
    async for packet in remote:
        event = json.loads(packet)
        if event.get("type") == "Error":
            code = event.get("message")
            if code in ("initial_timeout", "idle_timeout", "insufficient_credits", "api_key_revoked"):
                logger.warning("Murf recognition event: %s", code)
            raise ValueError("Transcription provider error")
        if event.get("type") in {"partial", "final"}:
            metadata = event.get("rawEvent") or {}
            await socket.send_json({
                "type": event["type"],
                "transcript": event.get("transcript", ""),
                "language": metadata.get("language"),
            })


@router.websocket("/listen")
async def listen(socket: WebSocket) -> None:
    if not await accept_call(socket):
        return
    try:
        reserve_voice_request()
        async with connect(stt_url("auto"), additional_headers={"api-key": murf_key()}, open_timeout=8) as remote:
            await remote.send('{"type":"KeepAlive"}')
            await socket.send_json({"type": "ready"})
            incoming = asyncio.create_task(forward_microphone(socket, remote))
            outgoing = asyncio.create_task(forward_transcripts(socket, remote))
            try:
                done, _ = await asyncio.wait((incoming, outgoing), return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in (incoming, outgoing):
                    task.cancel()
                await asyncio.gather(incoming, outgoing, return_exceptions=True)
                with suppress(WebSocketException):
                    await remote.send('{"type":"CloseStream"}')
            if outgoing in done and incoming not in done:
                await socket.close()
    except WebSocketDisconnect:
        return
    except HTTPException as error:
        await socket_error(socket, str(error.detail))
    except (TimeoutError, OSError, ValueError, WebSocketException) as error:
        logger.warning("Murf recognition connection ended: %s", type(error).__name__)
        await socket_error(socket, "Voice recognition disconnected.")


@router.websocket("/play")
async def play(socket: WebSocket) -> None:
    if not await accept_call(socket):
        return
    try:
        key = murf_key()
        async with connect(TTS_URL, additional_headers={"api_key": key}, open_timeout=8) as remote:
            await socket.send_json({"type": "ready"})
            voices = None
            while True:
                try:
                    body = SpeechRequest.model_validate(await socket.receive_json())
                except ValidationError:
                    await socket.send_json({"type": "error", "detail": "Invalid playback request."})
                    continue
                if voices is None:
                    voices = await asyncio.to_thread(current_voices, int(time.time() // 3600))
                if not any(voice["id"] == body.voice and body.locale in voice["locales"] for voice in voices):
                    await socket.send_json({"type": "error", "detail": "That voice is unavailable."})
                    continue
                reserve_voice_request()
                async with asyncio.timeout(25):
                    await remote.send(json.dumps({
                        "voice_config": {"voice_id": body.voice, "locale": body.locale},
                        "text": body.text, "end": True,
                    }))
                    total = 0
                    while True:
                        event = json.loads(await remote.recv())
                        if event.get("error"):
                            raise ValueError("Speech provider error")
                        if event.get("audio"):
                            chunk = base64.b64decode(event["audio"], validate=True)
                            total += len(chunk)
                            if total > MAX_PLAYBACK_BYTES:
                                raise ValueError("Playback limit reached")
                            await socket.send_bytes(chunk)
                        if event.get("final"):
                            await socket.send_json({"type": "final"})
                            break
    except WebSocketDisconnect:
        return
    except (HTTPException, TimeoutError, OSError, ValueError, WebSocketException):
        await socket_error(socket, "Voice playback disconnected. Tap the phone to try again.")


@lru_cache(maxsize=1)
def current_voices(hour: int) -> list[dict]:
    try:
        response = httpx.get(
            "https://api.murf.ai/v1/speech/voices",
            params={"model": "falcon-2.1"},
            headers={"api-key": murf_key()},
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, list):
            raise ValueError("Unexpected voice catalogue.")
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "The Murf playback catalogue is unavailable.") from None

    voices = []
    for item in payload:
        if not isinstance(item, dict) or not item.get("voiceId"):
            continue
        supported = item.get("supportedLocales")
        locales = list(supported) if isinstance(supported, dict) else [item.get("locale")]
        locales = sorted(locale for locale in locales if isinstance(locale, str))
        if locales:
            voices.append({
                "id": item["voiceId"],
                "name": item.get("displayName") or item["voiceId"],
                "locales": locales,
            })
    return voices


@router.get("/catalogue")
def catalogue():
    if not os.getenv("MURF_API_KEY", "").strip():
        return {"stt": {}, "tts": [], "status": "Voice is unconfigured."}
    try:
        voices = current_voices(int(time.time() // 3600))
    except HTTPException as error:
        return {"stt": STT_LANGUAGES, "tts": [], "status": error.detail}
    return {"stt": STT_LANGUAGES, "tts": voices, "status": None}


@router.post("/transcribe")
async def transcribe(request: Request, language: str):
    if language not in STT_LANGUAGES and language != "auto":
        raise HTTPException(422, "Choose a supported transcription language.")
    key = murf_key()
    reserve_voice_request()

    pcm = bytearray()
    async for chunk in request.stream():
        if len(pcm) + len(chunk) > MAX_AUDIO_BYTES:
            raise HTTPException(413, "Recordings can be up to 20 seconds.")
        pcm.extend(chunk)
    if not pcm or len(pcm) % 2:
        raise HTTPException(422, "Expected 16-bit mono PCM audio.")

    try:
        async with asyncio.timeout(25):
            async with connect(stt_url(language), additional_headers={"api-key": key}) as remote:
                for offset in range(0, len(pcm), 3200):
                    await remote.send(bytes(pcm[offset:offset + 3200]))
                await remote.send(json.dumps({"type": "Finalize"}))
                async for raw in remote:
                    event = json.loads(raw)
                    if event.get("type") == "final":
                        return JSONResponse(
                            {
                                "transcript": event.get("transcript", ""),
                                "language": (event.get("rawEvent") or {}).get("language"),
                            },
                            headers={"Cache-Control": "no-store"},
                        )
                    if event.get("type") == "Error":
                        break
    except (TimeoutError, OSError, ValueError, WebSocketException):
        pass
    raise HTTPException(502, "Murf could not finish the transcription.")


@router.post("/speak")
async def speak(body: SpeechRequest):
    key = murf_key()
    voices = await asyncio.to_thread(current_voices, int(time.time() // 3600))
    if not any(voice["id"] == body.voice and body.locale in voice["locales"] for voice in voices):
        raise HTTPException(422, "Choose a supported voice and language.")
    reserve_voice_request()

    pcm = bytearray()
    finished = False
    try:
        async with asyncio.timeout(25):
            async with connect(TTS_URL, additional_headers={"api_key": key}) as remote:
                await remote.send(json.dumps({
                    "voice_config": {"voice_id": body.voice, "locale": body.locale},
                    "text": body.text,
                    "end": True,
                }))
                async for raw in remote:
                    event = json.loads(raw)
                    if event.get("error"):
                        break
                    if event.get("audio"):
                        pcm.extend(base64.b64decode(event["audio"], validate=True))
                        if len(pcm) > MAX_PLAYBACK_BYTES:
                            break
                    if event.get("final"):
                        finished = True
                        break
    except (TimeoutError, OSError, ValueError, WebSocketException):
        pass
    if not finished or not pcm:
        raise HTTPException(502, "Murf could not finish producing the audio.")

    wav = io.BytesIO()
    with wave.open(wav, "wb") as output:
        output.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        output.writeframes(pcm)
    return Response(wav.getvalue(), media_type="audio/wav", headers={"Cache-Control": "no-store"})
