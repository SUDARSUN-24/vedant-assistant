"""Vedant's own full screen, as a program of its own (started by stage.py).

One window without a border. Underneath is Vedant's page (screen_ui/); on top of it sit real browser
views, one per tab, made with the Edge engine that comes with Windows (WebView2). Sites open in here,
so the user's own browser, windows and tabs stay exactly as they were.

It talks to Vedant in lines of JSON: orders come in on stdin, news goes out on stdout. When Vedant
stops, stdin closes and this window closes too. Web pages get no way to talk to Vedant.
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import traceback
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
UI = HERE / "screen_ui"
HOST = "vedant.screen"  # a made-up address that only exists inside this window
MOST_TABS = 8

_out = threading.Lock()


def tell(**news) -> None:
    """One line of news for Vedant."""
    with _out:
        try:
            sys.stdout.write(json.dumps(news, ensure_ascii=True) + "\n")
            sys.stdout.flush()
        except (OSError, ValueError):
            pass


def careful(fn):
    """An error in an event handler must not take the window down."""
    def run(*args):
        try:
            return fn(*args)
        except Exception:
            tell(ev="error", text=traceback.format_exc()[-700:])
    return run


def load_parts():
    """The .NET side: Windows Forms and WebView2 (its files come with the pywebview package)."""
    import importlib.util

    import clr

    lib = Path(importlib.util.find_spec("webview").submodule_search_locations[0]) / "lib"
    arch = "win-arm64" if "ARM64" in os.environ.get("PROCESSOR_ARCHITECTURE", "") else "win-x64"
    os.environ["PATH"] = str(lib / "runtimes" / arch / "native") + os.pathsep + os.environ["PATH"]
    for name in ("System.Windows.Forms", "System.Drawing", "System.Threading"):
        clr.AddReference(name)
    clr.AddReference(str(lib / "Microsoft.Web.WebView2.Core.dll"))
    clr.AddReference(str(lib / "Microsoft.Web.WebView2.WinForms.dll"))


class Tab:
    def __init__(self, tid: int, view):
        self.id, self.view = tid, view
        self.title, self.url, self.error, self.loading = "", "", 0, True


class Window:
    def __init__(self, profile: str, port: int, muted: bool, size: tuple[int, int] | None):
        from Microsoft.Web.WebView2.WinForms import CoreWebView2CreationProperties, WebView2
        from System.Drawing import Color, Icon, Rectangle
        from System.Windows.Forms import Form, FormBorderStyle, FormStartPosition, FormWindowState, Screen

        self.WebView2, self.Rectangle, self.States = WebView2, Rectangle, FormWindowState
        self.props = CoreWebView2CreationProperties()
        self.props.UserDataFolder = profile
        self.props.AdditionalBrowserArguments = (
            f"--remote-debugging-port={port} --autoplay-policy=no-user-gesture-required" + (" --mute-audio" if muted else ""))
        self.tabs: dict[int, Tab] = {}
        self.active = 0  # the tab in front; 0 = Vedant's own page
        self.next_id = 1
        self.hole = (0, 0, 0, 0)  # where the page goes, as Vedant's own page measured it
        self.big = False  # a video is full screen
        self.ready = False
        self.waiting: list[dict] = []

        f = self.form = Form()
        f.Text = "Vedant"
        f.FormBorderStyle = getattr(FormBorderStyle, "None")
        f.StartPosition = FormStartPosition.Manual
        f.Bounds = Rectangle(0, 0, *size) if size else Screen.PrimaryScreen.Bounds
        f.BackColor = Color.FromArgb(16, 20, 52)
        icon = UI / "vedant.ico"
        if icon.exists():
            f.Icon = Icon(str(icon))
        f.FormClosing += careful(self._closing)
        f.Resize += careful(lambda s, e: self._lay_out())
        f.Activated += careful(lambda s, e: tell(ev="front", on=True))
        f.Deactivate += careful(lambda s, e: tell(ev="front", on=False))
        self.handle = int(f.Handle.ToInt64())  # also makes it, so orders can come in while it's hidden

        self.shell = WebView2()
        self.shell.CreationProperties = self.props
        self.shell.DefaultBackgroundColor = Color.FromArgb(16, 20, 52)
        self.shell.Bounds = Rectangle(0, 0, f.ClientSize.Width, f.ClientSize.Height)
        self.shell.CoreWebView2InitializationCompleted += careful(self._shell_ready)
        f.Controls.Add(self.shell)
        self.shell.EnsureCoreWebView2Async(None)

    # ----- Vedant's own page -----
    def _shell_ready(self, _s, e):
        from Microsoft.Web.WebView2.Core import CoreWebView2HostResourceAccessKind as Access

        if not e.IsSuccess:
            tell(ev="failed", text=str(e.InitializationException)[:300])
            return
        core = self.shell.CoreWebView2
        core.SetVirtualHostNameToFolderMapping(HOST, str(UI), Access.DenyCors)
        for off in ("AreDevToolsEnabled", "AreDefaultContextMenusEnabled", "IsStatusBarEnabled", "IsZoomControlEnabled",
                    "AreBrowserAcceleratorKeysEnabled"):
            setattr(core.Settings, off, False)
        core.WebMessageReceived += careful(self._from_page)
        core.NewWindowRequested += careful(lambda s, a: setattr(a, "Handled", True))
        core.NavigationStarting += careful(lambda s, a: setattr(a, "Cancel", not str(a.Uri).startswith(f"https://{HOST}/")))
        core.Navigate(f"https://{HOST}/index.html")

    def _from_page(self, _s, e):
        if not str(e.Source).startswith(f"https://{HOST}/"):
            return
        m = json.loads(e.WebMessageAsJson)
        kind = m.get("ev")
        if kind == "ready":
            self.ready = True
            tell(ev="ready", hwnd=self.handle)
            for old in self.waiting:
                self.page(**old)
            self.waiting.clear()
            self._news()
        elif kind == "hole":
            self.hole = tuple(int(m[k]) for k in "xywh")
            self._lay_out()
        elif kind == "tab":
            self.order({"do": "tab", "id": m.get("id", 0)})
        elif kind == "close":
            self.order({"do": "close", "id": m.get("id", 0)})
        elif kind in ("back", "forward", "reload"):
            self.order({"do": kind})
        elif kind == "hide":
            self.hide(m.get("by", "button"))
        else:  # what they typed, stop, listen, mute, no, laptop
            tell(**m)

    def page(self, **news) -> None:
        """Tell Vedant's own page something."""
        if self.ready:
            self.shell.CoreWebView2.PostWebMessageAsJson(json.dumps(news))
        elif news.get("do") != "level":
            self.waiting.append(news)

    # ----- tabs -----
    def _new_tab(self, url: str = "", then=None, front: bool = True) -> Tab:
        v = self.WebView2()
        v.CreationProperties = self.props
        t = Tab(self.next_id, v)
        self.next_id += 1
        self.tabs[t.id] = t
        t.url = url

        def made(_s, e):
            if not e.IsSuccess:
                t.loading, t.error = False, -1
                self._news()
                return
            core = v.CoreWebView2
            s = core.Settings
            s.IsWebMessageEnabled = s.AreHostObjectsAllowed = False  # pages can't talk to Vedant
            s.IsPasswordAutosaveEnabled = False
            core.NewWindowRequested += careful(self._link_opens_tab)
            core.DocumentTitleChanged += careful(lambda *_: self._look(t))
            core.SourceChanged += careful(lambda *_: self._look(t))
            core.IsDocumentPlayingAudioChanged += careful(lambda *_: self._news())
            core.ContainsFullScreenElementChanged += careful(lambda *_: self._video_big(t))
            core.WindowCloseRequested += careful(lambda *_: self.close([t.id]))
            core.NavigationStarting += careful(lambda *_: self._loading(t, True, 0))
            core.NavigationCompleted += careful(lambda _s, a: self._loading(t, False, 0 if a.IsSuccess and a.HttpStatusCode < 400
                                                                           else int(a.HttpStatusCode) or -1))
            if then:
                then(core)
            elif url:
                core.Navigate(url)

        v.CoreWebView2InitializationCompleted += careful(made)
        self.form.Controls.Add(v)
        v.EnsureCoreWebView2Async(None)
        if front:
            self.active = t.id
        self._lay_out()
        old = [i for i, x in self.tabs.items() if i != self.active and not self._sounds(x)]
        if len(self.tabs) > MOST_TABS and old:
            self.close(old[:1])
        self._news()
        return t

    def _link_opens_tab(self, _s, e):
        """A link that wants a new window gets a new tab. It stays connected to the page it came from, or
        "Sign in with ..." windows wouldn't work."""
        later = e.GetDeferral()

        def hand_over(core):
            e.NewWindow = core
            e.Handled = True
            later.Complete()

        self._new_tab(str(e.Uri), then=hand_over)

    def _look(self, t: Tab):
        core = t.view.CoreWebView2
        t.title, t.url = str(core.DocumentTitle or ""), str(core.Source or "")
        self._news()

    def _loading(self, t: Tab, on: bool, error: int):
        t.loading, t.error = on, error
        self._look(t)

    @staticmethod
    def _sounds(t: Tab) -> bool:
        core = t.view.CoreWebView2
        return bool(core is not None and core.IsDocumentPlayingAudio)

    def _video_big(self, t: Tab):
        self.big = bool(t.view.CoreWebView2.ContainsFullScreenElement)
        self._lay_out()
        self._news()

    def close(self, ids: list[int]) -> None:
        for i in ids:
            t = self.tabs.pop(i, None)
            if t is None:
                continue
            self.form.Controls.Remove(t.view)
            t.view.Dispose()
        if self.active not in self.tabs:
            self.active, self.big = max(self.tabs, default=0), False
        self._lay_out()
        self._news()

    def _lay_out(self):
        if not hasattr(self, "shell"):
            return  # the window is still being made
        w, h = self.form.ClientSize.Width, self.form.ClientSize.Height
        self.shell.Bounds = self.Rectangle(0, 0, w, h)
        for t in self.tabs.values():
            on = t.id == self.active and self.hole[2] > 0
            if on:
                t.view.Bounds = self.Rectangle(0, 0, w, h) if self.big else self.Rectangle(*self.hole)
                t.view.BringToFront()
            t.view.Visible = on

    def _news(self):
        """Tell Vedant and its page which tabs there are."""
        tabs = [{"id": t.id, "title": t.title, "url": t.url, "loading": t.loading, "error": t.error, "sound": self._sounds(t)}
                for t in self.tabs.values()]
        self.page(do="tabs", tabs=tabs, active=self.active)
        tell(ev="tabs", tabs=tabs, active=self.active, big=self.big, shown=bool(self.form.Visible), hole=self.hole)

    # ----- the window -----
    def show(self):
        f = self.form
        if not f.Visible:
            f.Show()
            self._memory(True)
        if f.WindowState == self.States.Minimized:
            f.WindowState = self.States.Normal
        f.BringToFront()
        f.Activate()
        self._news()

    def hide(self, by: str = "order"):
        if self.form.Visible:
            tell(ev="away", by=by)
        self.form.Hide()
        self._memory(False)
        self._news()

    def _memory(self, showing: bool) -> None:
        """While nobody sees it, give back the memory it can do without. A tab with music keeps what it has."""
        from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel as Level

        for t in [None, *self.tabs.values()]:
            core = (t.view if t else self.shell).CoreWebView2
            if core is not None and (showing or t is None or not self._sounds(t)):
                core.MemoryUsageTargetLevel = Level.Normal if showing else Level.Low

    def _closing(self, _s, e):
        if str(e.CloseReason) == "UserClosing":  # Alt+F4 puts it away; only Vedant itself can end it
            e.Cancel = True
            self.hide("Alt+F4")

    # ----- orders -----
    def order(self, m: dict) -> None:
        do, n = m.get("do"), m.get("n")
        t = self.tabs.get(self.active if m.get("id") in (None, 0, "all") else int(m["id"]))
        core = t.view.CoreWebView2 if t else None
        if do == "show":
            self.show()
        elif do == "hide":
            self.hide()
        elif do == "open":
            if m.get("show", True):
                self.show()
            if m.get("same") and core is not None:
                self.active = t.id
                core.Navigate(m["url"])
                self._lay_out()
            else:
                t = self._new_tab(m["url"], front=m.get("front", True))
            self.answer(n, t.id)
        elif do == "tab":
            self.active = int(m.get("id") or 0) if int(m.get("id") or 0) in self.tabs else 0
            self._lay_out()
            self._news()
            self.answer(n, self.active)
        elif do == "close":
            self.close(list(self.tabs) if m.get("id") == "all" else [int(i) for i in m.get("ids") or [m.get("id") or 0]])
            self.answer(n, True)
        elif do == "back" and core is not None:
            core.GoBack()
        elif do == "forward" and core is not None:
            core.GoForward()
        elif do == "reload" and core is not None:
            core.Reload()
        elif do == "js":
            self._later(n, core and core.ExecuteScriptAsync(m["code"]))
        elif do == "cdp":
            self._later(n, core and core.CallDevToolsProtocolMethodAsync(m["name"], json.dumps(m.get("with") or {})))
        elif do == "big":  # give the page the whole window (a video)
            self.big = bool(m.get("on"))
            self._lay_out()
            self._news()
        elif do == "focus":  # the keyboard goes to the page that shows
            (t.view if t else self.shell).Focus()
        elif do == "unseen":  # leave this window out of the pictures Vedant takes of the laptop's screen
            ok = ctypes.windll.user32.SetWindowDisplayAffinity(wintypes.HWND(self.handle), 0x11 if m.get("on") else 0)
            self.answer(n, bool(ok))
        elif do == "end":
            self.form.FormClosing -= self._closing
            self.form.Dispose()
            os._exit(0)
        else:
            self.page(**m)

    def _try(self, m: dict) -> None:
        try:
            self.order(m)
        except Exception:
            self.answer(m.get("n"), None)  # nobody should wait for an order that went wrong
            raise

    def answer(self, n, value) -> None:
        if n:
            tell(ev="answer", n=n, value=value)

    def _later(self, n, task) -> None:
        """Send the result of something the browser is still doing."""
        if not task:
            return self.answer(n, None)

        def done():
            try:
                raw = task.Result
                self.answer(n, json.loads(raw) if raw else None)
            except Exception as e:
                tell(ev="answer", n=n, value=None, error=str(e)[:200])

        task.GetAwaiter().OnCompleted(self._action(done))

    @staticmethod
    def _action(fn):
        from System import Action

        return Action(careful(fn))

    def listen(self) -> None:
        """Orders from Vedant, handed to the window's own thread."""
        for line in sys.stdin:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            self.form.BeginInvoke(self._action(lambda m=m: self._try(m)))
        os._exit(0)  # Vedant is gone


def main() -> None:
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--profile", required=True)
    p.add_argument("--port", type=int, default=9224)
    p.add_argument("--mute", action="store_true")
    p.add_argument("--size", default="")
    a = p.parse_args()
    sys.stdin.reconfigure(encoding="utf-8")
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except OSError:
        pass
    load_parts()
    from System.Threading import ApartmentState, Thread, ThreadStart

    def run():
        from System.Windows.Forms import Application

        try:
            size = tuple(int(x) for x in a.size.split("x")) if a.size else None
            w = Window(a.profile, a.port, a.mute, size)
            threading.Thread(target=w.listen, daemon=True, name="orders").start()
            Application.Run()
        except Exception:
            tell(ev="failed", text=traceback.format_exc()[-700:])
            os._exit(1)

    t = Thread(ThreadStart(run))
    t.SetApartmentState(ApartmentState.STA)
    t.Start()
    t.Join()


if __name__ == "__main__":
    main()
