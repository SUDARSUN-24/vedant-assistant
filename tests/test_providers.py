"""Provider interface, response parsing, history and real HTTP round trips against a local stub."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Sequence

import pytest

from ai.base import ASSISTANT, SYSTEM, USER, AIProvider, Message, ProviderError
from ai.echo import EchoProvider
from ai.factory import create_provider
from ai.gemini import GeminiProvider, build_gemini_payload, parse_gemini_response
from ai.ollama import OllamaProvider, parse_ollama_response
from core.conversation import Conversation
from core.settings import Settings


class FakeProvider(AIProvider):
    """Records what it was sent and answers from a script."""

    name = "fake"

    def __init__(self, replies: Sequence[str]) -> None:
        self.replies = list(replies)
        self.calls: list[list[Message]] = []

    def chat(self, messages: Sequence[Message]) -> str:
        self.calls.append(list(messages))
        if not self.replies:
            raise ProviderError("out of replies")
        return self.replies.pop(0)


# --- interface and history ---------------------------------------------------------


def test_fake_provider_satisfies_the_interface():
    provider = FakeProvider(["hello"])
    assert provider.chat([Message(USER, "hi")]) == "hello"
    assert provider.describe() == "fake"
    assert provider.health() is None
    with pytest.raises(ProviderError):
        provider.chat([Message(USER, "again")])


def test_conversation_sends_history_to_the_provider():
    provider, conversation = FakeProvider(["one", "two"]), Conversation()
    for text in ("first", "second"):
        reply = provider.chat(conversation.build("be brief", text))
        conversation.record(text, reply)
    second_call = provider.calls[1]
    assert [m.role for m in second_call] == [SYSTEM, USER, ASSISTANT, USER]
    assert [m.content for m in second_call] == ["be brief", "first", "one", "second"]


def test_conversation_drops_whole_old_turns():
    conversation = Conversation(max_turns=2)
    for i in range(5):
        conversation.record(f"q{i}", f"a{i}")
    messages = conversation.build("", "now")
    assert [m.content for m in messages] == ["q3", "a3", "q4", "a4", "now"]
    assert messages[0].role == USER


def test_echo_provider_repeats_the_last_user_message():
    reply = EchoProvider(delay=0).chat([Message(SYSTEM, "s"), Message(USER, "ping")])
    assert "ping" in reply


# --- parsing -----------------------------------------------------------------------


def test_parse_ollama_response():
    assert parse_ollama_response({"message": {"role": "assistant", "content": " Hi. "}}) == "Hi."


@pytest.mark.parametrize("body", [None, [], {}, {"message": {}}, {"message": {"content": "  "}}, {"error": "boom"}])
def test_parse_ollama_response_rejects_bad_bodies(body):
    with pytest.raises(ProviderError):
        parse_ollama_response(body)


def test_parse_gemini_response_joins_parts_and_skips_thoughts():
    body = {
        "candidates": [
            {"content": {"role": "model", "parts": [{"text": "hmm", "thought": True}, {"text": "Good "}, {"text": "evening."}]}}
        ]
    }
    assert parse_gemini_response(body) == "Good evening."


def test_parse_gemini_response_reports_blocks_and_errors():
    with pytest.raises(ProviderError, match="SAFETY"):
        parse_gemini_response({"promptFeedback": {"blockReason": "SAFETY"}})
    with pytest.raises(ProviderError, match="quota"):
        parse_gemini_response({"error": {"message": "quota exceeded"}})
    with pytest.raises(ProviderError, match="MAX_TOKENS"):
        parse_gemini_response({"candidates": [{"content": {"parts": []}, "finishReason": "MAX_TOKENS"}]})
    with pytest.raises(ProviderError):
        parse_gemini_response("nope")


def test_build_gemini_payload_maps_roles():
    payload = build_gemini_payload([Message(SYSTEM, "sys"), Message(USER, "hi"), Message(ASSISTANT, "yo")])
    assert payload["systemInstruction"] == {"parts": [{"text": "sys"}]}
    assert [c["role"] for c in payload["contents"]] == ["user", "model"]


# --- factory -----------------------------------------------------------------------


def _settings(**overrides) -> Settings:
    settings = Settings()
    settings.data.update(overrides)
    return settings


def test_factory_builds_the_configured_provider():
    assert isinstance(create_provider(_settings(provider="ollama")), OllamaProvider)
    assert isinstance(create_provider(_settings(provider="gemini")), GeminiProvider)
    assert isinstance(create_provider(_settings(provider="echo")), EchoProvider)
    with pytest.raises(ProviderError, match="skynet"):
        create_provider(_settings(provider="skynet"))


# --- real HTTP against a local stub server -----------------------------------------


class _Stub(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def log_message(self, *_args):  # keep test output quiet
        pass

    def _send(self, status: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        self._send(200, {"models": [{"name": "llama3.2:latest"}]})

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Stub.seen.append({"path": self.path, "body": body, "key": self.headers.get("x-goog-api-key")})
        if self.path == "/api/chat":
            if body["model"] == "missing":
                self._send(404, {"error": "model 'missing' not found"})
            else:
                self._send(200, {"message": {"role": "assistant", "content": "At your service."}})
        elif self.path.endswith(":generateContent"):
            self._send(200, {"candidates": [{"content": {"parts": [{"text": "Indeed."}]}}]})
        else:
            self._send(500, {"error": {"message": "unexpected path"}})


@pytest.fixture()
def stub_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Stub.seen.clear()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_ollama_round_trip(stub_url):
    provider = OllamaProvider(stub_url, "llama3.2")
    assert provider.health() is None
    assert provider.chat([Message(SYSTEM, "s"), Message(USER, "hello")]) == "At your service."
    sent = _Stub.seen[0]["body"]
    assert sent["stream"] is False
    assert sent["messages"][-1] == {"role": "user", "content": "hello"}


def test_ollama_missing_model_explains_the_fix(stub_url):
    provider = OllamaProvider(stub_url, "missing")
    assert "ollama pull missing" in (provider.health() or "")
    with pytest.raises(ProviderError, match="ollama pull missing"):
        provider.chat([Message(USER, "hello")])


def test_ollama_unreachable_is_a_provider_error():
    provider = OllamaProvider("http://127.0.0.1:9", "llama3.2", timeout=2)
    with pytest.raises(ProviderError, match="Cannot reach Ollama"):
        provider.chat([Message(USER, "hello")])
    assert "Cannot reach Ollama" in (provider.health() or "")


def test_gemini_round_trip_sends_key_in_header(stub_url, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    provider = GeminiProvider("some-model", base_url=stub_url)
    assert provider.chat([Message(SYSTEM, "s"), Message(USER, "hello")]) == "Indeed."
    seen = _Stub.seen[0]
    assert seen["path"] == "/models/some-model:generateContent"
    assert seen["key"] == "test-key"


def test_gemini_without_key_explains_the_fix(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    provider = GeminiProvider()
    assert "GEMINI_API_KEY" in (provider.health() or "")
    with pytest.raises(ProviderError, match="GEMINI_API_KEY"):
        provider.chat([Message(USER, "hello")])
