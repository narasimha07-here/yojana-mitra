"""Keep automated tests separate from live credentials and call logs."""
import pytest


@pytest.fixture(autouse=True)
def disable_live_gemini(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("CALL_DEBUG_LOG", "0")
