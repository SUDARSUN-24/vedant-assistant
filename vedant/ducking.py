"""Turns other apps' sound down while Vedant listens and answers, then puts it back.

With a video playing, its sound covered the user's voice: an 18-second recording came out as "Me."
Only each app's own volume moves, never the laptop's main volume.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from pathlib import Path

log = logging.getLogger("vedant.ducking")

QUIET = {"listening", "transcribing", "thinking", "speaking"}
SETTLE = 0.5  # listening -> thinking -> speaking shouldn't make the sound jump up and down
LONGEST = 90.0  # never leave it turned down longer than this


def _sessions() -> list[tuple[str, object]]:
    """(program name, volume) for every other program that is making sound right now."""
    from pycaw.pycaw import AudioUtilities

    out = []
    for s in AudioUtilities.GetAllSessions():
        if s.Process is None or s.ProcessId == os.getpid() or s.State != 1:  # 1 = playing
            continue
        try:
            out.append((s.Process.name(), s.SimpleAudioVolume))
        except Exception:
            continue
    return out


class Ducker:
    def __init__(self, percent: float, memo: Path | None = None, sessions=_sessions):
        """percent: how loud other apps stay (20 = a fifth of what they were; 0 or less = off).
        memo: remembers what was turned down, in case Vedant is closed in the middle."""
        self.level = max(0.0, min(float(percent), 100.0)) / 100
        self.memo, self._sessions = memo, sessions
        self._down: list[tuple[str, object, float, float]] = []  # name, volume, was, now
        self._left: dict[str, list[float]] = {}  # still turned down from last time: name -> was, now
        self._states: queue.Queue[str] = queue.Queue()
        if self.level > 0:
            threading.Thread(target=self._run, daemon=True, name="ducking").start()

    def state(self, state: str) -> None:
        if self.level > 0:
            self._states.put(state)

    def _run(self):
        try:
            import comtypes

            comtypes.CoInitialize()
        except Exception:
            pass
        self.recover()
        since = 0.0
        while True:
            wait = max(0.1, LONGEST - (time.monotonic() - since)) if self._down else None
            try:
                state = self._states.get(timeout=wait)
            except queue.Empty:
                self.restore()
                continue
            if state in QUIET:
                if not self._down:
                    self.duck()
                    since = time.monotonic()
                continue
            end = time.monotonic() + SETTLE
            while self._down:  # stays quiet if it's listening or speaking again right away
                try:
                    state = self._states.get(timeout=max(0.0, end - time.monotonic()))
                except queue.Empty:
                    self.restore()
                    break
                if state in QUIET:
                    break

    def duck(self) -> None:
        try:
            for name, vol in self._sessions():
                was = float(vol.GetMasterVolume())
                old = self._left.pop(name, None)
                if old and abs(was - old[1]) < 0.03:
                    was = old[0]
                if was <= 0.02:
                    continue
                now = was * self.level
                vol.SetMasterVolume(now, None)
                self._down.append((name, vol, was, now))
        except Exception as e:
            log.info("couldn't turn other sound down: %s", e)
        self._remember()

    def restore(self) -> None:
        for name, vol, was, now in self._down:
            try:
                if abs(float(vol.GetMasterVolume()) - now) < 0.03:  # else the user changed it: leave it
                    vol.SetMasterVolume(was, None)
            except Exception as e:
                log.info("couldn't put the sound of %s back: %s", name, e)
        self._down = []
        self._remember()

    def _remember(self) -> None:
        if self.memo is None:
            return
        low = {**self._left, **{n: [was, now] for n, _, was, now in self._down}}
        try:
            if low:
                self.memo.write_text(json.dumps(low), encoding="utf-8")
            else:
                self.memo.unlink(missing_ok=True)
        except OSError:
            pass

    def recover(self) -> None:
        """Closed while something was turned down? Windows keeps that volume, so put it back now."""
        if self.memo is None or not self.memo.exists():
            return
        try:
            self._left = dict(json.loads(self.memo.read_text(encoding="utf-8")))
            for name, vol in self._sessions():
                was, now = self._left.get(name, (None, None))
                if was is not None and abs(float(vol.GetMasterVolume()) - now) < 0.03:
                    vol.SetMasterVolume(float(was), None)
                    log.info("put the sound of %s back", name)
                    self._left.pop(name)
            self._remember()  # one that isn't playing now is kept for when it does
        except Exception as e:
            log.info("couldn't check the saved sound levels: %s", e)

    def close(self) -> None:
        """Vedant is closing: put everything back first (on the thread that owns the volumes)."""
        self.state("idle")
        end = time.monotonic() + SETTLE + 1
        while self._down and time.monotonic() < end:
            time.sleep(0.05)
