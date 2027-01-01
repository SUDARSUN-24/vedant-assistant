"""Vedant's own full screen, seen from Vedant's side: starts the window (stage_host.py), opens sites in it,
and reads and uses the pages that are open there.

If it can't run on a laptop (no WebView2), `ready` stays off and everything opens in the user's browser,
the way it did before.
"""
from __future__ import annotations

import base64
import json
import logging
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from .settings import DATA, ROOT

log = logging.getLogger("vedant.stage")

PORT = 9224  # Vedant's own browser tasks work in these tabs through it (tools/browser.py)

# Everything on the page with a name, the way a person would call it. Also what's far below what shows.
READ_JS = r"""(() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim(), out = [], els = [];
  const PRESS = 'a[href],button,summary,select,input:not([type=hidden]),textarea,[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[role=switch],[role=radio],[role=option],[contenteditable=true]';
  const roots = [document];
  for (let r = 0; r < roots.length; r++) for (const e of roots[r].querySelectorAll('*')) {
    if (e.shadowRoot) roots.push(e.shadowRoot);
    const press = e.matches(PRESS), tag = e.tagName;
    if (!press && !/^H[1-6]$/.test(tag) && !e.hasAttribute('aria-label') && tag !== 'IMG') {
      let own = '';
      for (const n of e.childNodes) if (n.nodeType === 3) own += n.data;
      if (clean(own).length < 2 || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(tag)) continue;
      if (e.closest('a[href],button,[role=button]')) continue;
    }
    const b = e.getBoundingClientRect();
    if (b.width < 2 || b.height < 2) continue;
    if (e.checkVisibility && !e.checkVisibility({ checkOpacity: false, checkVisibilityCSS: true })) continue;
    const label = e.labels && e.labels[0] ? e.labels[0].innerText : '';
    let name = clean(e.getAttribute('aria-label') || label || e.innerText || e.alt || e.title || e.placeholder || '').slice(0, 160);
    const type = (e.type || '').toLowerCase(), role = e.getAttribute('role') || '';
    const kind = tag === 'A' || role === 'link' ? 'link' : /^(checkbox|radio)$/.test(type) || /^(checkbox|switch|radio)$/.test(role) ? 'checkbox'
      : tag === 'SELECT' ? 'dropdown' : (tag === 'INPUT' && !/^(button|submit|reset|image)$/.test(type)) || tag === 'TEXTAREA' || e.isContentEditable ? 'text box'
      : press ? 'button' : 'text';
    if (!name && kind === 'text box') name = '(no name)';
    if (!name) continue;
    const on = e.getAttribute('aria-pressed') === 'true' || e.getAttribute('aria-checked') === 'true' || e.checked === true;
    els.push(e);
    out.push([els.length - 1, kind, name, Math.round(b.left), Math.round(b.top), Math.round(b.right), Math.round(b.bottom),
      type === 'password' ? 'password' : on ? (kind === 'checkbox' ? 'ticked' : 'on') : kind === 'text box' ? clean(e.value).slice(0, 80) : '', tag === 'A' ? e.href : '']);
    if (out.length >= 3000) break;
  }
  window.__vedant = els;
  return { url: location.href, w: innerWidth, h: innerHeight, d: devicePixelRatio, items: out };
})()"""
_WHERE = r"""(i => { const e = (window.__vedant || [])[i]; if (!e || !e.isConnected) return null;
  const b = e.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom, innerWidth, innerHeight, devicePixelRatio]; })(%d)"""
_BRING = "(window.__vedant || [])[%d]?.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' })"
_CLICK = r"""(i => { const e = (window.__vedant || [])[i]; if (!e) return false; e.click(); return true; })(%d)"""
_HIT = r"""(([i, x, y]) => { const e = (window.__vedant || [])[i], at = document.elementFromPoint(x, y); return !!(e && at && (e === at || e.contains(at) || at.contains(e))); })([%d, %f, %f])"""

_FILL = r"""(([i, text]) => { const e = (window.__vedant || [])[i]; if (!e) return false; e.focus();
  if (e.isContentEditable) { document.getSelection().selectAllChildren(e); return document.execCommand('insertText', false, text); }
  const set = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(e), 'value')?.set; set ? set.call(e, text) : e.value = text;
  e.dispatchEvent(new InputEvent('input', { bubbles: true, data: text })); e.dispatchEvent(new Event('change', { bubbles: true })); return e.value === text; })(%s)"""
_CHOOSE = r"""(([i, want]) => { const e = (window.__vedant || [])[i]; if (!e || !e.options) return ''; const low = s => s.toLowerCase().trim();
  const o = [...e.options].find(x => low(x.text) === low(want)) || [...e.options].find(x => low(x.text).includes(low(want))); if (!o) return '';
  e.value = o.value; e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })); return o.text.trim(); })(%s)"""

# When the browser refuses full screen: the video fills the page, and the window gives the page all its space.
_PIN = r"""(() => { const v = [...document.querySelectorAll('video')].sort((a, b) => b.clientWidth - a.clientWidth)[0]; if (!v) return 'cannot';
  const box = v.closest('.html5-video-player') || v, root = document.documentElement; box.setAttribute('data-vedant-big', '');
  if (!document.getElementById('vedant-big')) { const s = document.createElement('style'); s.id = 'vedant-big';
    s.textContent = 'html.vedant-big{overflow:hidden}html.vedant-big [data-vedant-big]{position:fixed!important;inset:0!important;width:100vw!important;height:100vh!important;max-width:none!important;max-height:none!important;z-index:2147483647!important;background:#000!important;border-radius:0!important;margin:0!important}'
      + 'html.vedant-big :has([data-vedant-big]){transform:none!important;contain:none!important;overflow:visible!important;z-index:2147483647!important;clip-path:none!important;border-radius:0!important}'
      + 'html.vedant-big video{position:absolute!important;inset:0!important;width:100%!important;height:100%!important;object-fit:contain!important}'; document.head.append(s); }
  root.classList.add('vedant-big'); addEventListener('keydown', e => { if (e.key === 'Escape') root.classList.remove('vedant-big'); }); dispatchEvent(new Event('resize')); return 'ok'; })()"""
_PINNED = "document.documentElement.classList.contains('vedant-big')"
_UNPIN = "document.documentElement.classList.remove('vedant-big'); dispatchEvent(new Event('resize')); 'ok'"

_PLAYER = r"""(act => {
  const all = [...document.querySelectorAll('video')], v = all.find(x => !x.paused && x.readyState > 1) || all.sort((a, b) => b.clientWidth - a.clientWidth)[0];
  if (!v) return 'none';
  const click = s => { const b = document.querySelector(s); if (b) b.click(); return !!b; }, tube = v.closest('.html5-video-player');
  const big = !!document.fullscreenElement;
  switch (act) {
    case 'look': return v.paused ? 'paused' : 'playing';
    case 'play': if (!v.paused) return 'already'; v.play(); return 'ok';
    case 'pause': if (v.paused) return 'already'; v.pause(); return 'ok';
    case 'mute': if (v.muted) return 'already'; v.muted = true; return 'ok';
    case 'unmute': if (!v.muted && v.volume > 0) return 'already'; v.muted = false; if (!v.volume) v.volume = 1; return 'ok';
    case 'forward': v.currentTime += 10; return 'ok';
    case 'back': v.currentTime -= 10; return 'ok';
    case 'next': return click('.ytp-next-button') ? 'ok' : 'cannot';
    case 'captions': return click('.ytp-subtitles-button') ? 'ok' : 'cannot';
    case 'fullscreen': if (big) return 'already'; return (tube || v).requestFullscreen().then(() => 'ok', () => 'cannot');
    case 'exit_fullscreen': if (!big) return 'already'; document.exitFullscreen(); return 'ok';
  }
  return 'cannot';
})('%s')"""


class Stage:
    def __init__(self, on_event=None, profile: Path | None = None, muted: bool = False, size: str = "", port: int = PORT):
        self.on_event = on_event or (lambda m: None)
        self.profile, self.muted, self.size, self.port = profile or DATA / "screen-profile", muted, size, port
        self.hwnd = 0
        self.tabs: list[dict] = []
        self.active = 0
        self.shown = self.front = self.big = False
        self.hole = (0, 0)
        self.mirroring = False
        self.broken = ""  # why it can't run on this laptop
        self._ready = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._n = 0
        self._waiting: dict[int, tuple[threading.Event, list]] = {}
        self._starts = 0
        self._last: dict[str, dict] = {}  # what the page showed, for when the window has to be started again

    # ----- the window's program -----
    @property
    def ready(self) -> bool:
        return self._ready.is_set() and self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None or self.broken:
                return
            self._starts += 1
            if self._starts > 4:
                self.broken = "it keeps stopping"
                return
            exe = Path(sys.executable)
            exe = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
            self.profile.mkdir(parents=True, exist_ok=True)
            cmd = [str(exe), "-m", "vedant.stage_host", "--profile", str(self.profile), "--port", str(self.port)]
            cmd += (["--mute"] if self.muted else []) + (["--size", self.size] if self.size else [])
            self._proc = subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                          encoding="utf-8", creationflags=0x08000000)  # no console window
            threading.Thread(target=self._read, args=(self._proc,), daemon=True, name="stage").start()

    def wait_ready(self, seconds: float = 8.0) -> bool:
        if not self.ready and not self.broken:
            self.start()
            self._ready.wait(seconds)
        return self.ready

    def close(self) -> None:
        proc, self._proc = self._proc, None
        self._ready.clear()
        if proc is not None and proc.poll() is None:
            try:
                proc.stdin.write('{"do": "end"}\n')
                proc.stdin.close()
                proc.wait(4)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                proc.kill()

    def _read(self, proc) -> None:
        for line in proc.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            ev = m.get("ev")
            if ev == "answer":
                hit = self._waiting.pop(m.get("n"), None)
                if hit:
                    hit[1].append(m.get("value"))
                    hit[0].set()
                continue
            if ev == "ready":
                self.hwnd = m["hwnd"]
                self._ready.set()
                log.info("Vedant's screen is ready")
                for old in list(self._last.values()):
                    self.send(**old)
            elif ev == "tabs":
                self.tabs, self.active, self.big, self.shown = m["tabs"], m["active"], m["big"], m["shown"]
                self.hole = tuple(m.get("hole", (0, 0)))[:2]
                self.front = self.front and self.shown
            elif ev == "front":
                self.front = m["on"]
            elif ev == "away":
                log.info("Vedant's screen was put away (%s)", m.get("by"))
            elif ev == "failed":
                self.broken = m.get("text", "")[:300]
                log.warning("Vedant's screen can't run here: %s", self.broken)
            elif ev == "error":
                log.warning("Vedant's screen: %s", m.get("text", "")[-500:])
            try:
                self.on_event(m)
            except Exception:
                log.exception("couldn't handle %s", ev)
        if proc is self._proc:  # it stopped by itself
            log.warning("Vedant's screen stopped (%s)", proc.poll())
            self._ready.clear()
            self.tabs, self.active, self.shown, self.front, self.hwnd = [], 0, False, False, 0
            for done, _ in list(self._waiting.values()):
                done.set()
            self._waiting.clear()

    # ----- orders -----
    def send(self, do: str, **more) -> bool:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return False
        try:
            with self._lock:
                proc.stdin.write(json.dumps({"do": do, **more}) + "\n")
                proc.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def ask(self, do: str, wait: float = 5.0, **more):
        """Send an order and wait for what comes back. None if nothing did."""
        with self._lock:
            self._n += 1
            n = self._n
        done, got = threading.Event(), []
        self._waiting[n] = (done, got)
        if not self.send(do, n=n, **more):
            self._waiting.pop(n, None)
            return None
        done.wait(wait)
        self._waiting.pop(n, None)
        return got[0] if got else None

    def tell(self, do: str, **more) -> None:
        """Something to show on Vedant's own page: state, words, status."""
        if do in ("state", "reply", "status", "muted", "learn"):
            self._last[do] = {"do": do, **more}
        if self.ready:
            self.send(do, **more)

    def show(self) -> bool:
        if not self.wait_ready():
            return False
        self.send("show")
        from .tools import pilot

        end = time.monotonic() + 1.0
        while time.monotonic() < end and not self.front:
            time.sleep(0.05)
        if not self.front and self.hwnd:  # Windows doesn't let a program in the background just come forward
            pilot.come_forward(self.hwnd)
        log.info("Vedant's screen: showing%s", "" if self.front else ", but Windows kept another window in front")
        return True

    def hide(self) -> None:
        self.send("hide")

    # ----- tabs -----
    def tab(self, tid: int = 0) -> dict | None:
        return next((t for t in self.tabs if t["id"] == (tid or self.active)), None)

    def open(self, url: str, front: bool = True, show: bool = True) -> int:
        """Open an address in a tab, or go to the tab that already has it. 0 = it can't."""
        if self.broken:
            return 0
        if not self.wait_ready():
            return 0
        same = next((t for t in self.tabs if _same(t["url"], url)), None)
        if same and front:
            if show:
                self.show()
            return int(self.ask("tab", id=same["id"]) or 0)
        if front and show:
            self.mirroring = False
            self.show()
        return int(self.ask("open", url=url, front=front, show=front and show) or 0)

    def target(self, tid: int) -> str:
        """The browser's own name for a tab, the one tools/browser.py and the phone know it by."""
        end = time.monotonic() + 6
        while time.monotonic() < end:
            got = self.ask("cdp", 3.0, id=tid, name="Target.getTargetInfo")
            if got:
                return got["targetInfo"]["targetId"]
            time.sleep(0.1)  # still being made
        return ""

    def tab_of(self, target: str) -> int:
        return next((t["id"] for t in self.tabs if self.target(t["id"]) == target), 0)

    def wait_loaded(self, tid: int = 0, seconds: float = 10.0) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            t = self.tab(tid)
            if t is None or not t["loading"] and t["url"] not in ("", "about:blank"):
                return t is not None
            time.sleep(0.1)
        return False

    # ----- the page in a tab -----
    def js(self, code: str, tid: int = 0, wait: float = 6.0):
        """Run something in the page, as if the user had just clicked there (full screen needs that)."""
        got = self.ask("cdp", wait, id=tid or self.active, name="Runtime.evaluate",
                       **{"with": {"expression": code, "returnByValue": True, "userGesture": True, "awaitPromise": True}})
        return ((got or {}).get("result") or {}).get("value")

    def page(self, tid: int = 0) -> tuple[str, list]:
        from .tools.pilot import Control

        tid = tid or self.active
        got = self.js(READ_JS, tid) if tid else None
        if not got:
            return "", []
        items = []
        for i, kind, name, left, top, right, bottom, state, link in got["items"]:
            away = bottom <= 0 or top >= got["h"] or right <= 0 or left >= got["w"]
            items.append(Control(kind, name, self._on_screen((left, top, right, bottom), got["d"]), state, (self, tid, i), link, away))
        return got["url"], items

    def _on_screen(self, box, d: float) -> tuple[int, int, int, int]:
        x, y = (0, 0) if self.big else self.hole
        return tuple(round(v * d) + (x, y)[n % 2] for n, v in enumerate(box))

    def where(self, c) -> tuple[tuple[int, int, int, int], bool] | None:
        _, tid, i = c.ref
        got = self.js(_WHERE % i, tid)
        if not got:
            return None
        left, top, right, bottom, w, h, d = got
        return self._on_screen((left, top, right, bottom), d), bottom > 0 and top < h and right > 0 and left < w

    def bring(self, c, wait: float = 1.5) -> tuple[int, int, int, int] | None:
        """Scroll it into view and say where it is on the screen."""
        _, tid, i = c.ref
        self.js(_BRING % i, tid)
        end, was = time.monotonic() + wait, None
        while time.monotonic() < end + 1:
            time.sleep(0.12)
            now = self.where(c)
            if now is None:
                return None
            if now == was:
                if now[1] or time.monotonic() >= end:
                    return now[0] if now[1] else None
                self.js(_BRING % i, tid)
            was = now
        return was[0] if was and was[1] else None

    def click(self, c) -> bool:
        """A real click in the middle of it. If something lies on top, press the thing itself."""
        _, tid, i = c.ref
        if self.bring(c) is None:
            return bool(self.js(_CLICK % i, tid))
        got = self.js(_WHERE % i, tid)
        if not got:
            return False
        x, y = (max(got[0], 0) + min(got[2], got[4])) / 2, (max(got[1], 0) + min(got[3], got[5])) / 2
        if not self.js(_HIT % (i, x, y), tid):
            return bool(self.js(_CLICK % i, tid))
        return self.click_at(x, y, tid)

    def click_at(self, x: float, y: float, tid: int = 0) -> bool:
        ok = True
        for kind, more in (("mouseMoved", {}), ("mousePressed", {"button": "left", "clickCount": 1}), ("mouseReleased", {"button": "left", "clickCount": 1})):
            ok = self.ask("cdp", 5.0, id=tid or self.active, name="Input.dispatchMouseEvent", **{"with": {"type": kind, "x": x, "y": y, **more}}) is not None and ok
        return ok

    def scroll_end(self, bottom: bool = True) -> bool:
        before = self.js("scrollY")
        self.js("scrollTo({ top: %s, behavior: 'instant' })" % ("document.documentElement.scrollHeight" if bottom else "0"))
        return before is not None

    def scroll(self, down: bool = True, screens: float = 0.8) -> bool:
        """False = it didn't move, so that's the end."""
        code = """(async () => { const box = [...document.querySelectorAll('*')].filter(e => e.scrollHeight > e.clientHeight + 40 && e.clientHeight > innerHeight * .5
            && /auto|scroll/.test(getComputedStyle(e).overflowY)).sort((a, b) => b.clientHeight - a.clientHeight)[0], e = document.scrollingElement;
          const t = e.scrollHeight > innerHeight + 40 || !box ? e : box, was = t.scrollTop; t.scrollBy({ top: innerHeight * %f, behavior: 'instant' });
          await new Promise(r => setTimeout(r, 60)); return Math.abs(t.scrollTop - was) > 2; })()"""
        return bool(self.js(code % (screens if down else -screens)))

    def fill(self, c, text: str) -> bool:
        return bool(self.js(_FILL % json.dumps([c.ref[2], text]), c.ref[1]))

    def choose(self, c, option: str) -> str:
        return str(self.js(_CHOOSE % json.dumps([c.ref[2], option]), c.ref[1]) or "")

    def insert(self, text: str) -> bool:
        """Type into the box the keyboard is in. Any language and emoji."""
        return self.ask("cdp", 5.0, id=self.active, name="Input.insertText", **{"with": {"text": text}}) is not None

    def typing(self) -> bool:
        return bool(self.active and self.js("(e => !!e && (/^(INPUT|TEXTAREA)$/.test(e.tagName) || e.isContentEditable))(document.activeElement)", wait=2.0))

    def player(self, act: str, tid: int = 0) -> str:
        """ok, already, cannot, or none (no video there)."""
        if act == "fullscreen":  # the browser only allows it in a page that has the keyboard
            self.ask("cdp", 2.0, id=tid or self.active, name="Emulation.setFocusEmulationEnabled", **{"with": {"enabled": True}})
        tid = tid or self.active
        if act in ("fullscreen", "exit_fullscreen") and self.js(_PINNED, tid):
            return "already" if act == "fullscreen" else self.js(_UNPIN, tid) and self.send("big", on=False) and "ok"
        got = self.js(_PLAYER % act, tid) or "none"
        if act == "fullscreen" and got == "cannot" and self.js(_PIN, tid) == "ok":
            self.send("big", on=True)
            threading.Thread(target=self._watch_pin, args=(tid,), daemon=True, name="big-video").start()
            return "ok"
        return got

    def _watch_pin(self, tid: int) -> None:
        """Esc, another page or a closed tab: the window goes back to normal too."""
        while self.ready and self.active == tid and self.js(_PINNED, tid):
            time.sleep(0.4)
        self.send("big", on=False)

    def video_tab(self) -> int:
        """The tab with a video: the one that shows, else one that's playing, else one that's paused."""
        paused = 0
        for t in sorted(self.tabs, key=lambda t: (not (self.front and t["id"] == self.active), not t["sound"])):
            how = self.player("look", t["id"])
            if how == "playing" or how == "paused" and self.front and t["id"] == self.active:
                return t["id"]
            paused = paused or (t["id"] if how == "paused" else 0)
        return paused

    def picture(self, tid: int = 0) -> bytes:
        got = self.ask("cdp", 8.0, id=tid or self.active, name="Page.captureScreenshot", **{"with": {"format": "jpeg", "quality": 82}})
        return base64.b64decode((got or {}).get("data", ""))

    # ----- the laptop's own screen, live -----
    def mirror(self, on: bool) -> None:
        """Show what's on the laptop's screen behind this one, a few pictures a second."""
        was, self.mirroring = self.mirroring, on
        self.tell("laptop", on=on)
        if on and not was:
            self.send("tab", id=0)
            threading.Thread(target=self._mirror, daemon=True, name="mirror").start()

    def _mirror(self) -> None:
        import io

        import mss
        from PIL import Image

        self.ask("unseen", on=True)  # or it would be a picture of itself
        try:
            with getattr(mss, "MSS", mss.mss)() as sct:
                while self.mirroring and self.shown and self.ready and not self.active:
                    began = time.monotonic()
                    raw = sct.grab(sct.monitors[1])
                    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                    img.thumbnail((1600, 1600))
                    buf = io.BytesIO()
                    img.save(buf, format="JPEG", quality=72)
                    self.send("frame", jpeg=base64.b64encode(buf.getvalue()).decode())
                    time.sleep(max(0.05, 0.3 - (time.monotonic() - began)))
        except Exception as e:
            log.warning("the live picture of the laptop stopped: %s", e)
        finally:
            self.ask("unseen", on=False)
            if self.mirroring:
                self.mirroring = False
                self.tell("laptop", on=False)

    def unseen(self, on: bool) -> bool:
        """Leave this screen out of a picture of the laptop. True if that needed doing."""
        return bool(self.shown and self.ready and not self.mirroring and self.ask("unseen", 1.5, on=on))

    # ----- for the other tools -----
    def is_mine(self, hwnd) -> bool:
        return bool(self.hwnd) and hwnd == self.hwnd

    def title(self) -> str:
        t = self.tab()
        return f"{t['title'] or urlparse(t['url']).hostname or 'Page'} - Vedant's screen" if t else "Vedant"

    def tab_controls(self) -> list:
        from .tools.pilot import Control

        return [Control("tab", t["title"] or t["url"], (0, 0, 0, 0), "selected" if t["id"] == self.active else "", (self, t["id"], None)) for t in self.tabs]

    def press(self, c) -> bool:
        _, tid, i = c.ref
        return bool(self.ask("tab", id=tid)) if i is None else self.click(c)

    def drop(self, c) -> bool:
        return bool(self.ask("close", ids=[c.ref[1]]))


def _same(a: str, b: str) -> bool:
    key = lambda u: (urlparse(u).netloc.removeprefix("www."), urlparse(u).path.rstrip("/"), urlparse(u).query)
    return bool(a) and key(a) == key(b)


class Faces:
    """The small panel and the full screen as one: whatever Vedant shows, shows on both."""

    def __init__(self, hud, stage: Stage):
        self.hud, self.stage = hud, stage
        self._answer = None

    def __getattr__(self, name):  # everything else is only the panel's
        return getattr(self.hud, name)

    def set_state(self, state: str) -> None:
        self.hud.set_state(state)
        self.stage.tell("state", state=state)

    def show_user(self, text: str) -> None:
        self.hud.show_user(text)
        self.stage.tell("user", text=text)

    def show_reply(self, text: str) -> None:
        self.hud.show_reply(text)
        self.stage.tell("reply", text=text)

    def set_status(self, text: str) -> None:
        self.hud.set_status(text)
        self.stage.tell("status", text=text)

    def ask_confirm(self, question: str, detail: str, callback, voice: bool = False, say: str = "") -> None:
        self._answer = callback
        self.hud.ask_confirm(question, (detail + "\n" + say).strip(), callback, voice)
        self.stage.tell("ask", question=question, detail=detail, say=say, voice=voice)

    def answered(self, yes: bool) -> None:
        """A button on the full screen."""
        cb, self._answer = self._answer, None
        if cb:
            cb(yes)

    def hide_confirm(self) -> None:
        self._answer = None
        self.hud.hide_confirm()
        self.stage.tell("unask")
