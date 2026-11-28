"""Local debug records for voice calls."""
import json
import logging
import os
import re
from contextvars import ContextVar
from datetime import datetime, timezone
from threading import Lock
from uuid import UUID

from .caller_profile import contains_sensitive
from .config import ROOT

LOG_PATH = ROOT / ".local" / "log.txt"
MAX_LOG_BYTES = 2 * 1024 * 1024
active_turn: ContextVar[tuple[UUID, UUID] | None] = ContextVar("call_debug_turn", default=None)
write_lock = Lock()
logger = logging.getLogger(__name__)
SECRET_TEXT = re.compile(
    r"\b(?:password|passcode|api[ -]?key|otp|card pin|upi pin)\s*(?::|=|is\b)\s*\S+",
    re.I,
)


def enabled() -> bool:
    return os.getenv("CALL_DEBUG_LOG", "").strip() == "1"


def safe_text(text: str | None) -> str | None:
    if text and (contains_sensitive(text) or SECRET_TEXT.search(text)):
        return "[redacted]"
    return text


def record(call_id: UUID | None, event: str, *, turn_id: UUID | None = None, text: str | None = None, **details) -> None:
    if call_id is None or not enabled():
        return
    row = {
        "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "call": str(call_id),
        "event": event,
    }
    if turn_id:
        row["turn"] = str(turn_id)
    if text is not None:
        row["text"] = safe_text(text)
    row.update((key, safe_text(value) if isinstance(value, str) else value)
               for key, value in details.items() if value is not None)
    line = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8", errors="backslashreplace")
    try:
        with write_lock:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            if LOG_PATH.exists() and LOG_PATH.stat().st_size + len(line) > MAX_LOG_BYTES:
                LOG_PATH.replace(LOG_PATH.with_suffix(".txt.1"))
            with LOG_PATH.open("ab") as log:
                log.write(line)
    except OSError as exc:
        logger.warning("Unable to write the call debug log: %s", type(exc).__name__)


def record_model(provider: str, elapsed_ms: int, outcome: str) -> None:
    if ids := active_turn.get():
        record(ids[0], "model", turn_id=ids[1], provider=provider, elapsed_ms=elapsed_ms, outcome=outcome)
