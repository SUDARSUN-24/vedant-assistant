"""Talking to free-tier AI models across Gemini, Groq, OpenRouter (`openrouter/free`), and
Cerebras: a chain of models, each with its own free quota. When one model's quota runs out
(or it's overloaded) it rests and the next one takes over automatically."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from .providers import (
    configured_providers,
    generate_openai_compat,
    has_image,
    split_model,
    supports_vision,
)

log = logging.getLogger("vedant.gemini")

# Gemini 3 models refuse tool calls without a "thought signature". Calls made by another
# model (after a switch) don't have one; Google documents this value to skip the check.
SKIP_SIGNATURE = b"skip_thought_signature_validator"


def next_quota_reset(now: datetime | None = None) -> float:
    """Daily free quotas reset at midnight Pacific time (08:00 UTC in winter)."""
    now = now or datetime.now(timezone.utc)
    reset = now.replace(hour=8, minute=0, second=0, microsecond=0)
    if reset <= now:
        reset += timedelta(days=1)
    return reset.timestamp()


def _is_network_error(err: Exception) -> bool:
    """True when the laptop can't reach Gemini at all (DNS / offline / connect refused)."""
    if getattr(err, "code", None) is not None:
        return False
    name = type(err).__name__.lower()
    msg = str(err).lower()
    return ("connecterror" in name or "networkerror" in name or "connecttimeout" in name
            or "getaddrinfo" in msg or "name or service not known" in msg
            or "network is unreachable" in msg)


def _is_timeout_error(err: Exception) -> bool:
    if getattr(err, "code", None) is not None:
        return False
    name = type(err).__name__.lower()
    msg = str(err).lower()
    return isinstance(err, TimeoutError) or "timeout" in name or "timed out" in msg


def rest_seconds(err: Exception) -> float | None:
    """How long a model should rest after this error, or None if it's not a capacity error."""
    code = getattr(err, "code", None)
    msg = str(err)
    low = msg.lower()
    if code == 429:
        if "perday" in low or "per day" in low or "rpd" in low or "tpd" in low or "daily" in low:
            return max(60.0, next_quota_reset() - time.time())
        retry_after = getattr(err, "retry_after", None)
        if retry_after is not None:
            return float(retry_after) + 1
        m = re.search(r"retry (?:in|after) ([\d.]+)\s*s", low)
        return float(m.group(1)) + 1 if m else 60
    if code in (500, 502, 503, 504):
        return 30  # overloaded or too slow right now
    return None


class Gemini:
    def __init__(self, settings, client, rest_file=None):
        """rest_file: where resting models are remembered, so a restart doesn't spend a call
        on each used-up model again (None = in memory only, as in tests)."""
        self.s = settings
        self.client = client
        self._rest: dict[str, float] = {}
        self._lock = threading.Lock()
        self.rest_file = rest_file
        if rest_file:
            try:
                now = time.time()
                saved = json.loads(rest_file.read_text(encoding="utf-8"))
                self._rest = {m: float(t) for m, t in saved.items() if float(t) > now}
            except (OSError, ValueError, AttributeError, TypeError):
                pass

    @property
    def models(self) -> list[str]:
        active = configured_providers(self.s)
        chain: list[str] = []
        # Include Gemini models when a Gemini client is available (or in tests with fake client/dict settings).
        if self.client is not None or "gemini" in active or not active:
            chain += list(self.s.get("models") or [])
        if "groq" in active:
            chain += list(self.s.get("groq_models") or [])
        if "cerebras" in active:
            chain += list(self.s.get("cerebras_models") or [])
        if "openrouter" in active:
            chain += list(self.s.get("openrouter_models") or [])
        for spec in self.s.get("custom_models") or []:
            prov, _ = split_model(spec)
            if prov in active:
                chain.append(spec)
        return list(dict.fromkeys(chain))

    def available(self, prefer: list[str] | None = None, fast_text: bool = False,
                  vision: bool = False) -> list[str]:
        """Models not resting, smartly ordered by task capability.
        - fast_text=True puts ultra-fast free providers (Groq, Cerebras) first for text/tool turns
          so Gemini's tighter daily quota is preserved for vision, browser/desktop, and search.
        - vision=True keeps only vision-capable models (Gemini, Qwen3.8, OpenRouter free router)."""
        base = self.models
        if fast_text and not vision:
            fast = [m for m in base if split_model(m)[0] in ("groq", "cerebras")]
            rest = [m for m in base if m not in fast]
            base = fast + rest
        elif vision:
            base = [m for m in base if supports_vision(m)]
        order = list(dict.fromkeys((prefer or []) + base))
        now = time.time()
        ready = [m for m in order if self._rest.get(m, 0) <= now]
        return ready or sorted(order, key=lambda m: self._rest.get(m, 0))

    def rest(self, model: str, seconds: float) -> None:
        with self._lock:
            self._rest[model] = time.time() + seconds
            saved = {m: t for m, t in self._rest.items() if t > time.time()}
        log.info("resting %s for %.0f s", model, seconds)
        if self.rest_file:
            try:
                self.rest_file.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.rest_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(saved), encoding="utf-8")
                tmp.replace(self.rest_file)
            except OSError:
                pass

    def is_resting(self, model: str) -> bool:
        return self._rest.get(model, 0) > time.time()

    def status(self) -> dict[str, str]:
        now = time.time()
        return {m: ("ready" if self._rest.get(m, 0) <= now
                    else f"resting {int(self._rest[m] - now)} s") for m in self.models}

    @staticmethod
    def sign_calls(contents) -> None:
        for c in contents if isinstance(contents, list) else []:
            for p in getattr(c, "parts", None) or []:
                if getattr(p, "function_call", None) and not getattr(p, "thought_signature", None):
                    p.thought_signature = SKIP_SIGNATURE

    def _call_one(self, spec: str, contents, config):
        prov, model = split_model(spec)
        if prov == "gemini":
            if self.client is None:
                raise RuntimeError("Gemini client is not configured")
            self.sign_calls(contents)
            return self.client.models.generate_content(model=model, contents=contents, config=config)
        return generate_openai_compat(prov, model, contents, config=config, settings=self.s)

    def generate(self, contents, config=None, models: list[str] | None = None):
        """Try each model in turn across configured providers. `models` is consumed: a failing
        model is removed from it, so a caller passing the same list again sticks with the one
        that worked."""
        need_vision = has_image(contents)
        models = models if models is not None else self.available(vision=need_vision)
        if need_vision:
            models = [m for m in models if supports_vision(m)] or self.available(vision=True)
        last = None
        timeouts = 0
        while models:
            spec = models[0]
            prov, _ = split_model(spec)
            for attempt in range(2):
                try:
                    return self._call_one(spec, contents, config)
                except Exception as e:
                    last = e
                    code = getattr(e, "code", None)
                    log.warning("%s failed: %s", spec, str(e)[:160])
                    if code in (401, 403):
                        # Bad/expired key for this provider: skip its other models and fall over
                        # to any remaining provider instead of failing everything.
                        self.rest(spec, 3600)
                        same_prov = [m for m in models[1:] if split_model(m)[0] == prov]
                        for m in same_prov:
                            self.rest(m, 3600)
                        models[:] = [spec] + [m for m in models[1:] if split_model(m)[0] != prov]
                        if len(models) == 1:
                            raise
                        break
                    if _is_network_error(e):
                        if attempt == 0:
                            time.sleep(0.5)
                            continue
                        raise  # offline / DNS down: trying more models won't help
                    if _is_timeout_error(e):
                        timeouts += 1
                        if timeouts >= 2:
                            raise  # stalled connection: don't burn minutes across all models
                        break  # try one backup model once without retrying this stalled one
                    wait = rest_seconds(e)
                    if wait is not None:
                        self.rest(spec, wait)
                        break
                    if code == 400 or code == 404 or code == 422:
                        break  # this model can't do this request: try the next
                    if attempt == 0:
                        time.sleep(1)  # transient blip: one quick retry
            models.pop(0)
        if last is None:
            raise RuntimeError("no AI models configured")
        raise last
