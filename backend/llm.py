"""JSON inference through local llama.cpp with an optional Gemini fallback."""
import asyncio
import json
import logging
import math
import os
import time
from collections.abc import Callable
from typing import NamedTuple, TypeVar

import httpx
from pydantic_core import from_json

from .call_log import record_model

logger = logging.getLogger(__name__)
LOCAL_BASE_URL = "http://127.0.0.1:8091/v1"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
T = TypeVar("T")


class Provider(NamedTuple):
    name: str
    base_url: str
    api_key: str
    model: str
    timeout: float
    extra_body: dict
    extra_tokens: int


def env_float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, ""))
    except ValueError:
        return default
    return value if math.isfinite(value) and value > 0 else default


def configured_providers() -> list[Provider]:
    providers = [Provider(
        "local", LOCAL_BASE_URL, "", os.getenv("LLM_MODEL", "").strip() or "gemma-3-1b-it",
        env_float("LOCAL_LLM_TIMEOUT", 12.0), {"temperature": 0}, 0,
    )]
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if key and os.getenv("GEMINI_FALLBACK", "").strip() == "1":
        providers.append(Provider(
            "gemini", GEMINI_BASE_URL, key,
            os.getenv("GEMINI_MODEL", "").strip() or "gemini-flash-latest",
            env_float("GEMINI_TIMEOUT", 8.0),
            {"reasoning_effort": os.getenv("GEMINI_REASONING", "").strip() or "low"}, 2000,
        ))
    return providers


def extract_json(text: str, *, allow_partial: bool = False) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or (end <= start and not allow_partial):
        raise ValueError("The model did not return a JSON object.")
    value = from_json(text[start:], allow_partial=True) if allow_partial else json.loads(text[start:end + 1])
    if not isinstance(value, dict):
        raise ValueError("The model did not return a JSON object.")
    return value


async def post_chat(
    client: httpx.AsyncClient, provider: Provider, messages: list[dict], max_tokens: int,
    *, response_schema: dict | None = None,
) -> str:
    body = {
        "model": provider.model,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": max_tokens + provider.extra_tokens,
        "response_format": {"type": "json_object"},
        **provider.extra_body,
    }
    headers = {"Authorization": "Bearer " + provider.api_key} if provider.api_key else {}
    if response_schema and provider.name == "local":
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "voice_reply", "strict": True, "schema": response_schema},
        }
    url = provider.base_url + "/chat/completions"
    response = await client.post(url, headers=headers, json=body)
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    if not isinstance(content, str) or not content.strip():
        raise ValueError("The model returned no text.")
    return content


async def generate_json(
    messages: list[dict], parse: Callable[[dict], T], *, max_tokens: int = 900,
    time_budget: float | None = None, response_schema: dict | None = None, allow_partial: bool = False,
) -> tuple[T, str] | None:
    """Return (parsed_result, provider_name), or None when the model could not be used."""
    providers = configured_providers()
    deadline = time.monotonic() + time_budget if time_budget is not None else None
    for index, provider in enumerate(providers):
        started = time.perf_counter()
        limit = provider.timeout
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            # Give the local model the first attempt and keep time for the configured fallback.
            available = remaining * 0.65 if index + 1 < len(providers) else remaining
            limit = min(limit, available)
        try:
            async with asyncio.timeout(limit):
                timeout = httpx.Timeout(limit, connect=min(2.0, limit))
                async with httpx.AsyncClient(timeout=timeout, trust_env=provider.name != "local") as client:
                    options = {"response_schema": response_schema} if response_schema else {}
                    raw = await post_chat(client, provider, messages, max_tokens, **options)
            result = parse(extract_json(raw, allow_partial=allow_partial)), provider.name
            elapsed = round((time.perf_counter() - started) * 1000)
            record_model(provider.name, elapsed, "ok")
            logger.info("%s model answered in %d ms", provider.name, elapsed)
            return result
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, IndexError, TypeError) as error:
            elapsed = round((time.perf_counter() - started) * 1000)
            record_model(provider.name, elapsed, type(error).__name__)
            logger.warning(
                "%s model failed after %d ms: %s", provider.name,
                elapsed, type(error).__name__,
            )
    return None
