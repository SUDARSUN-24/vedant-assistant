"""Google Gemini provider (free tier). The key comes from the GEMINI_API_KEY environment variable."""
from __future__ import annotations

import os
from typing import Any, Sequence

from ai.base import ASSISTANT, SYSTEM, AIProvider, Message, ProviderError
from ai.http import ConnectionFailed, HttpStatusError, request_json

API_KEY_ENV = "GEMINI_API_KEY"
BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


def build_gemini_payload(messages: Sequence[Message]) -> dict[str, Any]:
    """Translate our messages to Gemini's shape: system text apart, 'assistant' becomes 'model'."""
    system = "\n\n".join(m.content for m in messages if m.role == SYSTEM)
    contents = [
        {"role": "model" if m.role == ASSISTANT else "user", "parts": [{"text": m.content}]}
        for m in messages
        if m.role != SYSTEM
    ]
    payload: dict[str, Any] = {"contents": contents}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    return payload


def parse_gemini_response(data: Any) -> str:
    """Pull the reply text out of a generateContent response body."""
    if not isinstance(data, dict):
        raise ProviderError("Gemini sent an unexpected reply (not a JSON object).")
    if isinstance(data.get("error"), dict):
        raise ProviderError(f"Gemini error: {data['error'].get('message', 'unknown error')}")
    candidates = data.get("candidates") or []
    if not candidates:
        feedback = data.get("promptFeedback")
        reason = feedback.get("blockReason") if isinstance(feedback, dict) else None
        if reason:
            raise ProviderError(f"Gemini declined to answer (blocked: {reason}).")
        raise ProviderError("Gemini returned no reply.")
    first = candidates[0] if isinstance(candidates[0], dict) else {}
    content = first.get("content")
    parts = content.get("parts", []) if isinstance(content, dict) else []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))
    if not text.strip():
        reason = first.get("finishReason", "unknown")
        raise ProviderError(f"Gemini returned an empty reply (finish reason: {reason}).")
    return text.strip()


class GeminiProvider(AIProvider):
    name = "gemini"

    def __init__(self, model: str = "gemini-3.5-flash-lite", timeout: float = 60.0, base_url: str = BASE_URL) -> None:
        self.model = model
        self.timeout = timeout
        self.base_url = base_url.rstrip("/")

    def describe(self) -> str:
        return f"gemini · {self.model}"

    def _api_key(self) -> str:
        key = os.environ.get(API_KEY_ENV, "").strip()
        if not key:
            raise ProviderError(
                f"{API_KEY_ENV} is not set. Get a free key at https://aistudio.google.com/apikey, "
                "put it in a .env file next to main.py (see .env.example), then restart."
            )
        return key

    def chat(self, messages: Sequence[Message]) -> str:
        key = self._api_key()
        url = f"{self.base_url}/models/{self.model}:generateContent"
        try:
            data = request_json(
                url, build_gemini_payload(messages), headers={"x-goog-api-key": key}, timeout=self.timeout
            )
        except ConnectionFailed as exc:
            raise ProviderError(f"Cannot reach Gemini ({exc}). Check your internet connection.") from exc
        except HttpStatusError as exc:
            detail = exc.json()
            error = detail.get("error") if isinstance(detail, dict) else None
            text = error.get("message") if isinstance(error, dict) else exc.body[:200]
            if exc.status == 429:
                text = f"free-tier rate limit reached, wait a moment and retry. {text}"
            elif exc.status == 404:
                text = f'model "{self.model}" was not found; set "gemini.model" in config/settings.json. {text}'
            raise ProviderError(f"Gemini error (HTTP {exc.status}): {text}") from exc
        return parse_gemini_response(data)

    def health(self) -> str | None:
        try:
            self._api_key()
        except ProviderError as exc:
            return str(exc)
        return None
