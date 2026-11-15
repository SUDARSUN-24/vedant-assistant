"""Ollama provider: a free, local model server (https://ollama.com)."""
from __future__ import annotations

from typing import Any, Sequence

from ai.base import AIProvider, Message, ProviderError
from ai.http import ConnectionFailed, HttpStatusError, request_json


def parse_ollama_response(data: Any) -> str:
    """Pull the reply text out of an /api/chat response body."""
    if not isinstance(data, dict):
        raise ProviderError("Ollama sent an unexpected reply (not a JSON object).")
    if data.get("error"):
        raise ProviderError(f"Ollama error: {data['error']}")
    message = data.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise ProviderError("Ollama returned an empty reply.")
    return content.strip()


class OllamaProvider(AIProvider):
    name = "ollama"

    def __init__(self, host: str = "http://localhost:11434", model: str = "llama3.2", timeout: float = 120.0) -> None:
        self.host = host.rstrip("/")
        self.model = model
        self.timeout = timeout

    def describe(self) -> str:
        return f"ollama · {self.model}"

    def _unreachable(self, reason: str) -> ProviderError:
        return ProviderError(
            f"Cannot reach Ollama at {self.host} ({reason}). "
            "Install it from https://ollama.com, make sure it is running, then try again."
        )

    def _missing_model(self) -> ProviderError:
        return ProviderError(
            f'Ollama does not have the model "{self.model}". Run:  ollama pull {self.model}'
        )

    def chat(self, messages: Sequence[Message]) -> str:
        payload = {
            "model": self.model,
            "stream": False,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
        }
        try:
            data = request_json(f"{self.host}/api/chat", payload, timeout=self.timeout)
        except ConnectionFailed as exc:
            raise self._unreachable(str(exc)) from exc
        except HttpStatusError as exc:
            if exc.status == 404:
                raise self._missing_model() from exc
            detail = exc.json()
            text = detail.get("error") if isinstance(detail, dict) else exc.body[:200]
            raise ProviderError(f"Ollama error (HTTP {exc.status}): {text}") from exc
        return parse_ollama_response(data)

    def health(self) -> str | None:
        try:
            data = request_json(f"{self.host}/api/tags", timeout=4.0)
        except (ConnectionFailed, HttpStatusError) as exc:
            return str(self._unreachable(str(exc)))
        models = data.get("models", []) if isinstance(data, dict) else []
        names = {str(m.get("name", "")) for m in models if isinstance(m, dict)}
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        if self.model not in names and wanted not in names:
            return str(self._missing_model())
        return None
