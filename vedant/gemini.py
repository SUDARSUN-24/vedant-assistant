"""Talking to free-tier AI models across Gemini, Groq, OpenRouter (`openrouter/free`), and
Cerebras: a chain of models, each with its own free quota. When one model's quota runs out
(or it's overloaded) it rests and the next one takes over automatically."""
from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from .providers import (
    configured_providers,
    generate_openai_compat,
    has_image,
    is_small,
    split_model,
    supports_vision,
)

log = logging.getLogger("vedant.gemini")

# Gemini 3 models refuse tool calls without a "thought signature". Calls made by another
# model (after a switch) don't have one; Google documents this value to skip the check.
SKIP_SIGNATURE = b"skip_thought_signature_validator"

# Someone is waiting for a spoken answer, so give up on a stuck model early and try the next.
TEXT_TIMEOUT = 15  # seconds
VISION_TIMEOUT = 25  # a screenshot takes longer to read
# No answer after this long: ask the next model as well, and take whichever answers first. On a busy evening
# the same free model took 1 second for one request and 12 for the next.
SECOND_ASK, SECOND_LOOK = 2.2, 3.5  # seconds, for words and for pictures
MOST_AT_ONCE = 3
SLOW_SECONDS = 9  # an answer slower than this puts the model at the back of the line...
SLOW_FOR = 600  # ...for this long
MAX_REST = 3600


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
        # Groq's daily limit comes back bit by bit, and it says when: "try again in 14m24s".
        m = re.search(r"try again in (?:(\d+)h)?(?:(\d+)m(?!s))?(?:([\d.]+)s)?", low)
        if m and any(m.groups()):
            return int(m[1] or 0) * 3600 + int(m[2] or 0) * 60 + float(m[3] or 0) + 1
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
        self._strikes: dict[str, int] = {}  # failures in a row, so a broken model rests longer
        self._slow: dict[str, float] = {}  # model -> when it may go back to its normal place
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
        ready.sort(key=lambda m: self._slow.get(m, 0) > now)  # stable: only slow ones move back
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

    def _strike(self, model: str) -> None:
        """Overloaded or stuck: rest 1 minute, then 5, then 25, then an hour. Trying it again every
        30 seconds made the user wait for the same failure over and over."""
        n = self._strikes.get(model, 0)
        self._strikes[model] = n + 1
        self._slow[model] = time.time() + SLOW_FOR  # and after its rest it isn't the first choice for a while
        self.rest(model, min(MAX_REST, 60 * 5 ** min(n, 5)))

    def _answered(self, model: str, seconds: float) -> None:
        self._strikes.pop(model, None)
        if seconds > SLOW_SECONDS:
            log.info("%s took %.0f s: using faster models first for a while", model, seconds)
            self._slow[model] = time.time() + SLOW_FOR
        else:
            self._slow.pop(model, None)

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

    @staticmethod
    def _with_timeout(config, contents):
        from google.genai import types

        ms = 1000 * (VISION_TIMEOUT if has_image(contents) else TEXT_TIMEOUT)
        opts = types.HttpOptions(timeout=ms)
        if config is None:
            return types.GenerateContentConfig(http_options=opts)
        if not isinstance(config, types.GenerateContentConfig) or config.http_options:
            return config
        return config.model_copy(update={"http_options": opts})

    def _call_one(self, spec: str, contents, config):
        prov, model = split_model(spec)
        if prov == "gemini":
            if self.client is None:
                raise RuntimeError("Gemini client is not configured")
            self.sign_calls(contents)
            return self.client.models.generate_content(model=model, contents=contents,
                                                       config=self._with_timeout(config, contents))
        return generate_openai_compat(prov, model, contents, config=config, settings=self.s)

    def generate(self, contents, config=None, models: list[str] | None = None, light=None):
        """Try each model in turn across configured providers. `models` is consumed: a failing
        model is removed from it, so a caller passing the same list again sticks with the one
        that worked. light() gives a smaller (contents, config) for providers with a size limit."""
        need_vision = has_image(contents)
        models = models if models is not None else self.available(vision=need_vision)
        if need_vision:
            models = [m for m in models if supports_vision(m)] or self.available(vision=True)
        last = None
        timeouts = 0
        answers: queue.Queue = queue.Queue()
        waiting: set[str] = set()  # asked, no answer yet
        tries: dict[str, int] = {}
        patience = SECOND_LOOK if need_vision else SECOND_ASK
        others = self.s.get("ask_second_model", True)

        def ask(spec: str, after: float = 0.0) -> None:
            waiting.add(spec)
            tries[spec] = tries.get(spec, 0) + 1
            small = light is not None and is_small(split_model(spec)[0], self.s)
            what = light() if small else (contents, config)

            def run():
                if after:
                    time.sleep(after)
                began = time.monotonic()
                try:
                    got, err = self._call_one(spec, *what), None
                except Exception as e:
                    got, err = None, e
                took = time.monotonic() - began
                if err is None:
                    self._answered(spec, took)
                answers.put((spec, got, err))

            threading.Thread(target=run, daemon=True, name=f"ask {spec}").start()

        while models:
            if not waiting:
                ask(models[0])
            try:
                more = [m for m in models if m not in waiting] if others and len(waiting) < MOST_AT_ONCE else []
                spec, resp, e = answers.get(timeout=patience if more else None)
            except queue.Empty:
                log.info("no answer from %s yet: asking %s too", ", ".join(sorted(waiting)), more[0])
                ask(more[0])
                continue
            waiting.discard(spec)
            if e is None:
                if spec in models:  # the next step of this request starts with the one that answered
                    models.remove(spec)
                models.insert(0, spec)
                return resp
            last = e
            prov, _ = split_model(spec)
            code = getattr(e, "code", None)
            log.warning("%s failed: %s", spec, str(e)[:160])
            if code in (401, 403):
                # Bad/expired key for this provider: skip its other models and fall over
                # to any remaining provider instead of failing everything.
                same_prov = [m for m in models if split_model(m)[0] == prov]
                for m in dict.fromkeys([spec] + same_prov):
                    self.rest(m, 3600)
                models[:] = [m for m in models if split_model(m)[0] != prov]
                continue
            if _is_network_error(e):
                if tries[spec] == 1:
                    ask(spec, after=0.5)
                    continue
                if waiting:
                    models[:] = [m for m in models if m != spec]
                    continue
                raise e  # offline / DNS down: trying more models won't help
            if _is_timeout_error(e):
                self._strike(spec)
                timeouts += 1
                if timeouts >= 2 and not waiting:
                    raise e  # stalled connection: don't burn minutes across all models
            else:
                wait = rest_seconds(e)
                if wait is not None:
                    if code == 429:
                        self.rest(spec, wait)  # out of quota: it says when it's back
                    else:
                        self._strike(spec)
                elif code == 404:
                    self.rest(spec, 24 * 3600)  # this model is gone: don't ask for it every time
                elif code not in (400, 413, 422) and tries[spec] == 1:  # 413 = too big: it won't work twice
                    ask(spec, after=1.0)  # transient blip: one quick retry
                    continue
            models[:] = [m for m in models if m != spec]
        if last is None:
            raise RuntimeError("no AI models configured")
        raise last
