"""Lightweight OpenAI-compatible client (pure stdlib, zero extra dependencies) for free-tier
providers like Groq, OpenRouter (`openrouter/free`), Cerebras, or custom endpoints.

Translates Gemini `types.Content` + Python tool functions to OpenAI Chat Completions JSON
and converts responses back to the same shape `Brain`, `browser`, `desktop`, and `screen`
expect, so Vedant can mix and fail over across providers seamlessly.
"""
from __future__ import annotations

import base64
import inspect
import json
import logging
import os
import re
import urllib.error
import urllib.request
from collections import deque
from types import SimpleNamespace
from typing import Any, get_args, get_origin, get_type_hints

log = logging.getLogger("vedant.providers")

PROVIDERS: dict[str, dict[str, Any]] = {
    "groq": {
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "env": "GROQ_API_KEY",
        "headers": {},
        "small": True,  # tight free size limit: gets the short request (light.py) and short tool notes
    },
    "openrouter": {
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "env": "OPENROUTER_API_KEY",
        "headers": {
            "HTTP-Referer": "https://github.com/SUDARSUN-24/vedant-assistant",
            "X-Title": "Vedant",
        },
    },
    "cerebras": {
        "url": "https://api.cerebras.ai/v1/chat/completions",
        "env": "CEREBRAS_API_KEY",
        "headers": {},
    },
}

_VISION_HINTS = ("vision", "vl", "qwen3.8", "scout", "maverick", "gemma-3", "gemma3",
                 "gpt-4o", "claude", "gemini", "openrouter/free", "llava", "pixtral")


class ProviderError(RuntimeError):
    """HTTP error from an OpenAI-compatible provider, matching google-genai's `.code` attribute."""

    def __init__(self, message: str, code: int | None = None, retry_after: float | None = None,
                 provider: str = ""):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after
        self.provider = provider


def split_model(spec: str) -> tuple[str, str]:
    """'groq:openai/gpt-oss-120b' -> ('groq', 'openai/gpt-oss-120b'); 'gemini-3-flash' -> ('gemini', 'gemini-3-flash')."""
    if ":" in spec:
        prov, model = spec.split(":", 1)
        return prov.strip().lower(), model.strip()
    return "gemini", spec.strip()


def supports_vision(spec: str) -> bool:
    prov, model = split_model(spec)
    if prov == "gemini":
        return True
    low = model.lower()
    return any(h in low for h in _VISION_HINTS)


def provider_config(provider: str, settings=None) -> dict[str, Any] | None:
    custom = (settings.get("custom_providers") if settings else None) or {}
    if provider in custom and isinstance(custom[provider], dict):
        return custom[provider]
    return PROVIDERS.get(provider)


def provider_api_key(provider: str, settings=None) -> str:
    cfg = provider_config(provider, settings)
    if not cfg:
        return ""
    if cfg.get("api_key"):
        return str(cfg["api_key"]).strip()
    env_name = cfg.get("env")
    return os.environ.get(env_name, "").strip() if env_name else ""


def configured_providers(settings=None) -> set[str]:
    out: set[str] = set()
    if settings and getattr(settings, "api_key", ""):
        out.add("gemini")
    elif os.environ.get("GEMINI_API_KEY", "").strip():
        out.add("gemini")
    names = set(PROVIDERS) | set(((settings.get("custom_providers") if settings else None) or {}))
    for name in names:
        cfg = provider_config(name, settings)
        if not cfg:
            continue
        # Local endpoints (like localhost Ollama) may set api_key="ollama" or env=""
        if cfg.get("no_key") or provider_api_key(name, settings):
            out.add(name)
    return out


# ------------------------------------------------------------------ Python tools -> OpenAI schema
_ARG_LINE = re.compile(r"^\s{4,}(\w+):\s*(.+)$")


def _parse_arg_docs(doc: str) -> tuple[str, dict[str, str]]:
    if not doc:
        return "", {}
    lines = doc.strip().splitlines()
    desc_lines, args, in_args, cur = [], {}, False, None
    for line in lines:
        if line.strip() == "Args:":
            in_args = True
            continue
        if not in_args:
            desc_lines.append(line.strip())
            continue
        m = _ARG_LINE.match(line)
        if m:
            cur = m.group(1)
            args[cur] = m.group(2).strip()
        elif cur and line.strip():
            args[cur] += " " + line.strip()
    return " ".join(x for x in desc_lines if x)[:500], args


def _py_type_to_schema(ann: Any) -> dict[str, Any]:
    if ann is inspect.Parameter.empty or ann is Any or ann is str:
        return {"type": "string"}
    if ann is int:
        return {"type": "integer"}
    if ann is float:
        return {"type": "number"}
    if ann is bool:
        return {"type": "boolean"}
    origin = get_origin(ann)
    if origin is list:
        elem = get_args(ann)
        return {"type": "array", "items": _py_type_to_schema(elem[0] if elem else str)}
    if origin is dict:
        return {"type": "object"}
    if isinstance(ann, str):
        low = ann.lower().strip()
        if low.startswith("list"):
            return {"type": "array", "items": {"type": "string"}}
        return {"type": {"int": "integer", "float": "number", "bool": "boolean"}.get(low, "string")}
    return {"type": "string"}


def function_to_openai_tool(fn) -> dict[str, Any]:
    desc, arg_docs = _parse_arg_docs(inspect.getdoc(fn) or "")
    try:
        hints = get_type_hints(fn)
    except Exception:
        hints = {}
    sig = inspect.signature(fn)
    props: dict[str, Any] = {}
    required: list[str] = []
    for name, param in sig.parameters.items():
        schema = _py_type_to_schema(hints.get(name, param.annotation))
        if name in arg_docs:
            schema["description"] = arg_docs[name]
        props[name] = schema
        if param.default is inspect.Parameter.empty:
            required.append(name)
    return {
        "type": "function",
        "function": {
            "name": fn.__name__,
            "description": desc or fn.__name__,
            "parameters": {"type": "object", "properties": props, "required": required},
        },
    }


def _short_tool(tool: dict[str, Any]) -> dict[str, Any]:
    fn = tool["function"]
    fn["description"] = fn["description"][:170]
    for prop in fn["parameters"]["properties"].values():
        if "description" in prop:
            prop["description"] = prop["description"][:80]
    return tool


def is_small(provider: str, settings=None) -> bool:
    return bool((provider_config(provider, settings) or {}).get("small"))


# ------------------------------------------------------------------ Gemini Content -> OpenAI messages
def has_image(contents) -> bool:
    if isinstance(contents, str):
        return False
    items = contents if isinstance(contents, list) else [contents]
    for item in items:
        if getattr(item, "inline_data", None) is not None:
            return True
        for p in getattr(item, "parts", None) or []:
            if getattr(p, "inline_data", None) is not None:
                return True
    return False


def _part_to_content_block(part) -> dict[str, Any] | None:
    if isinstance(part, str):
        return {"type": "text", "text": part}
    text = getattr(part, "text", None)
    if text:
        return {"type": "text", "text": text}
    inline = getattr(part, "inline_data", None)
    if inline is not None and getattr(inline, "data", None):
        mime = getattr(inline, "mime_type", None) or "image/jpeg"
        raw = inline.data
        b64 = base64.b64encode(raw).decode("ascii") if isinstance(raw, (bytes, bytearray)) else str(raw)
        return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
    return None


def _pack_content(blocks: list[dict[str, Any]]) -> str | list[dict[str, Any]]:
    if not blocks:
        return ""
    if all(b.get("type") == "text" for b in blocks):
        return "\n".join(b["text"] for b in blocks)
    return blocks


def contents_to_messages(contents, system_instruction: str | None = None) -> list[dict[str, Any]]:
    msgs: list[dict[str, Any]] = []
    if system_instruction:
        msgs.append({"role": "system", "content": str(system_instruction)})
    if isinstance(contents, str):
        msgs.append({"role": "user", "content": contents})
        return msgs
    items = contents if isinstance(contents, list) else [contents]
    # Bare list of Parts / strings (e.g. screen.py passes [Part.from_bytes(...), prompt])
    if items and not any(hasattr(x, "parts") and hasattr(x, "role") for x in items):
        blocks = [b for x in items if (b := _part_to_content_block(x)) is not None]
        msgs.append({"role": "user", "content": _pack_content(blocks)})
        return msgs

    pending_ids: dict[str, deque[str]] = {}
    call_seq = 0
    for c in items:
        role = getattr(c, "role", "user") or "user"
        parts = getattr(c, "parts", None) or []
        if role == "model":
            blocks, tool_calls = [], []
            for p in parts:
                fc = getattr(p, "function_call", None)
                if fc is not None:
                    call_seq += 1
                    cid = f"call_{call_seq}"
                    pending_ids.setdefault(fc.name, deque()).append(cid)
                    tool_calls.append({
                        "id": cid,
                        "type": "function",
                        "function": {"name": fc.name, "arguments": json.dumps(dict(fc.args or {}), ensure_ascii=False)},
                    })
                else:
                    b = _part_to_content_block(p)
                    if b is not None:
                        blocks.append(b)
            msg: dict[str, Any] = {"role": "assistant", "content": _pack_content(blocks) or None}
            if tool_calls:
                msg["tool_calls"] = tool_calls
            elif msg["content"] is None:
                msg["content"] = ""
            msgs.append(msg)
        else:
            blocks = []
            for p in parts:
                fr = getattr(p, "function_response", None)
                if fr is not None:
                    q = pending_ids.get(fr.name)
                    cid = q.popleft() if q else f"call_resp_{call_seq}"
                    resp = getattr(fr, "response", None)
                    if isinstance(resp, dict) and "result" in resp and len(resp) == 1:
                        text = str(resp["result"])
                    else:
                        text = json.dumps(resp, ensure_ascii=False)
                    msgs.append({"role": "tool", "tool_call_id": cid, "name": fr.name, "content": text})
                else:
                    b = _part_to_content_block(p)
                    if b is not None:
                        blocks.append(b)
            if blocks:
                msgs.append({"role": "user", "content": _pack_content(blocks)})
    return msgs


# ------------------------------------------------------------------ HTTP call + response parsing
_THINK_BLOCK = re.compile(r"<think>.*?</think>\s*", re.S | re.I)


def _strip_think(text: str) -> str:
    """Drop a model's private reasoning. Some leave out the opening tag, or put the answer before it."""
    text = _THINK_BLOCK.sub("", text or "")
    before, tag, after = text.partition("</think>")
    text = (after if after.strip() else before) if tag else text
    return text.partition("<think>")[0].strip()


def _parse_retry_after(headers) -> float | None:
    if not headers:
        return None
    val = headers.get("Retry-After") or headers.get("retry-after")
    if not val:
        return None
    try:
        return max(1.0, float(val))
    except ValueError:
        return None


def generate_openai_compat(provider: str, model: str, contents, config=None, settings=None,
                           timeout: float = 30.0):
    """Send a chat/tool/vision request to an OpenAI-compatible provider and return a
    Gemini-shaped response object."""
    from google.genai import types

    cfg = provider_config(provider, settings)
    if not cfg:
        raise ProviderError(f"unknown provider {provider!r}", code=400, provider=provider)
    key = provider_api_key(provider, settings)
    if not key and not cfg.get("no_key"):
        raise ProviderError(f"no API key configured for {provider}", code=401, provider=provider)

    sys_inst = getattr(config, "system_instruction", None) if config else None
    messages = contents_to_messages(contents, sys_inst)
    payload: dict[str, Any] = {"model": model, "messages": messages}
    if config is not None:
        temp = getattr(config, "temperature", None)
        if temp is not None:
            payload["temperature"] = temp
        if getattr(config, "response_mime_type", None) == "application/json":
            payload["response_format"] = {"type": "json_object"}
        tools = getattr(config, "tools", None)
        if tools:
            callables = [t for t in tools if callable(t)]
            if callables:
                payload["tools"] = [function_to_openai_tool(fn) for fn in callables]
                if cfg.get("small"):
                    payload["tools"] = [_short_tool(t) for t in payload["tools"]]
                payload["tool_choice"] = "auto"
    if "qwen" in model and provider == "groq":
        # Free Groq lets this one write 1,000 words-pieces a minute and refuses a request that might go over.
        payload["max_completion_tokens"] = 500
    if "gpt-oss" in model:
        payload["reasoning_effort"] = "low"  # someone is waiting for a spoken answer

    headers = {"Content-Type": "application/json", "User-Agent": "vedant-assistant/2"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    headers.update(cfg.get("headers") or {})

    req = urllib.request.Request(cfg["url"], data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", errors="ignore")[:300]
        except Exception:
            pass
        raise ProviderError(f"{provider} HTTP {e.code}: {body or e.reason}", code=e.code,
                            retry_after=_parse_retry_after(e.headers), provider=provider) from e
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise TimeoutError(f"{provider} timed out") from e
        raise OSError(f"{provider} connect error: {e.reason}") from e

    choices = data.get("choices") or []
    if not choices:
        return SimpleNamespace(candidates=[], function_calls=[], text="")
    msg = choices[0].get("message") or {}
    text = _strip_think(msg.get("content") or "")
    parts = []
    if text:
        parts.append(types.Part.from_text(text=text))
    fn_calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        name = fn.get("name")
        if not name:
            continue
        raw_args = fn.get("arguments")
        if isinstance(raw_args, dict):
            args = raw_args
        else:
            try:
                args = json.loads(raw_args or "{}")
                if not isinstance(args, dict):
                    args = {}
            except ValueError:
                args = {}
        parts.append(types.Part.from_function_call(name=name, args=args))
        fn_calls.append(SimpleNamespace(name=name, args=args))
    if not parts:
        parts.append(types.Part.from_text(text=""))
    content = types.Content(role="model", parts=parts)
    return SimpleNamespace(candidates=[SimpleNamespace(content=content)], function_calls=fn_calls,
                           text=text or None)
