"""Desktop-level Linux/X11 computer use: pixel screen capture + XTEST mouse/keyboard.

This is the "Skydive-style" layer: the agent only sees the screen and only uses the
pointer/keyboard. No DOM, no CDP, no page-level automation APIs.
"""
from __future__ import annotations

import io
import os
import random
import shutil
import subprocess
import time
from pathlib import Path

from PIL import Image
from Xlib import X, XK
from Xlib import display as xdisplay
from Xlib.ext import xtest

from .display import Xvfb
from .proxy import LocalProxyBridge

_MODS = {
    "ctrl": "Control_L", "control": "Control_L",
    "shift": "Shift_L", "alt": "Alt_L", "meta": "Super_L", "super": "Super_L",
}
_KEYS = {
    "enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape",
    "tab": "Tab", "space": "space", "backspace": "BackSpace", "delete": "Delete",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "home": "Home", "end": "End", "pageup": "Prior", "pagedown": "Next",
}


def find_browser() -> str:
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        p = shutil.which(name)
        if p:
            return p
    cache = Path.home() / ".cache" / "ms-playwright"
    for d in sorted(cache.glob("chromium-*/chrome-linux64/chrome"), reverse=True):
        if d.exists():
            return str(d)
    raise RuntimeError("no Chrome/Chromium binary found")


class Desktop:
    """One private Xvfb desktop. Grab frames with `grab()`, act with mouse/keyboard methods."""

    def __init__(self, width: int = 1366, height: int = 800, display: str | None = None,
                 *, seed: int | None = None, speed: float = 1.0):
        self.width = width
        self.height = height
        self._display_name = display
        self.xvfb: Xvfb | None = None
        self.xd = None
        self._procs: list[subprocess.Popen] = []
        self._bridges: list[LocalProxyBridge] = []
        self.rng = random.Random(seed)
        self.speed = max(0.05, float(speed))
        self._x = width * 0.5
        self._y = height * 0.5

    # -- lifecycle ----------------------------------------------------------
    @property
    def display(self) -> str:
        assert self._display_name is not None
        return self._display_name

    def start(self) -> "Desktop":
        self.xvfb = Xvfb(self.width, self.height, self._display_name).start()
        self._display_name = self.xvfb.display
        os.environ["DISPLAY"] = self._display_name
        self.xd = xdisplay.Display(self._display_name)
        return self

    def stop(self) -> None:
        for p in self._procs:
            if p.poll() is None:
                p.terminate()
        for p in self._procs:
            try:
                p.wait(timeout=4)
            except Exception:  # noqa: BLE001
                p.kill()
        self._procs.clear()
        for bridge in self._bridges:
            bridge.stop()
        self._bridges.clear()
        if self.xd is not None:
            try:
                self.xd.close()
            except Exception:  # noqa: BLE001
                pass
            self.xd = None
        if self.xvfb is not None:
            self.xvfb.stop()
            self.xvfb = None

    def __enter__(self) -> "Desktop":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # -- launching apps like a user would -----------------------------------
    def env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        e = dict(os.environ)
        e["DISPLAY"] = self.display
        if extra:
            e.update(extra)
        return e

    def launch(self, argv: list[str], *, cwd: str | None = None,
               env_extra: dict[str, str] | None = None) -> subprocess.Popen:
        p = subprocess.Popen(argv, env=self.env(env_extra), cwd=cwd,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._procs.append(p)
        return p

    def launch_browser(self, user_data_dir: str, *, url: str | None = None,
                       extra_args: list[str] | None = None, binary: str | None = None,
                       proxy: str | None = None, locale: str | None = None,
                       timezone_id: str | None = None) -> subprocess.Popen:
        chrome = binary or find_browser()
        args = [
            chrome,
            f"--user-data-dir={user_data_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            f"--window-size={self.width},{self.height}",
            "--window-position=0,0",
            f"--lang={locale or 'en-US'}",
        ]
        if proxy:
            proxy_url = proxy
            if "@" in proxy:  # 带账号密码的上游代理:走本地转发器,Chrome 只连 127.0.0.1
                bridge = LocalProxyBridge(proxy).start()
                self._bridges.append(bridge)
                proxy_url = bridge.url
            args += [
                f"--proxy-server={proxy_url}",
                "--proxy-bypass-list=<-loopback>",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            ]
        args += list(extra_args or [])
        if url:
            args.append(url)
        env_extra = {"TZ": timezone_id} if timezone_id else None
        return self.launch(args, env_extra=env_extra)

    # -- observation (pixels only) ------------------------------------------
    def _sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds) / self.speed)

    @staticmethod
    def _encode(img: Image.Image, fmt: str, quality: int) -> bytes:
        buf = io.BytesIO()
        if fmt == "jpeg":
            img.convert("RGB").save(buf, format="JPEG", quality=quality)
        else:
            img.save(buf, format="PNG")
        return buf.getvalue()

    def grab(self, *, fmt: str = "jpeg", quality: int = 80) -> bytes:
        """Capture the whole virtual screen as an image (the model's only input)."""
        import mss  # 延迟导入:只用它做像素采集
        with mss.MSS() as sct:
            shot = sct.grab({"left": 0, "top": 0, "width": self.width, "height": self.height})
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return self._encode(img, fmt, quality)

    def window_titles(self) -> list[str]:
        """Top-level window titles (X WM_NAME). Used by the eval harness for ground truth."""
        out: list[str] = []
        try:
            root = self.xd.screen().root
            net_atom = self.xd.intern_atom("_NET_WM_NAME")
            utf8 = self.xd.intern_atom("UTF8_STRING")
            for w in root.query_tree().children:
                name = None
                try:
                    prop = w.get_full_property(net_atom, utf8)
                    if prop and prop.value:
                        name = bytes(prop.value).decode("utf-8", "ignore")
                except Exception:  # noqa: BLE001
                    pass
                if not name:
                    try:
                        name = w.get_wm_name()
                    except Exception:  # noqa: BLE001
                        name = None
                if isinstance(name, bytes):
                    name = name.decode("utf-8", "ignore")
                if name:
                    out.append(str(name))
        except Exception:  # noqa: BLE001
            pass
        return out

    # -- input (XTEST, real X events) ---------------------------------------
    def _sync(self) -> None:
        self.xd.sync()

    def move_to(self, x: float, y: float, duration: float | None = None) -> None:
        sx, sy = self._x, self._y
        dx, dy = x - sx, y - sy
        dist = (dx * dx + dy * dy) ** 0.5
        if duration is None:
            duration = min(1.4, max(0.08, dist / 1400.0))
        steps = max(4, int(dist / 28))
        per = duration / steps
        for i in range(1, steps + 1):
            t = i / steps
            # ease-out 曲线 + 轻微抖动,避免纯直线/匀速
            e = 1 - (1 - t) ** 2
            self._emit_motion(sx + dx * e, sy + dy * e)
            self._sleep(per * self.rng.uniform(0.7, 1.3))
        self._emit_motion(x, y)
        self._x, self._y = float(x), float(y)

    def _emit_motion(self, x: float, y: float) -> None:
        xtest.fake_input(self.xd, X.MotionNotify, x=int(x), y=int(y))
        self._sync()

    def click(self, x: float, y: float, *, button: int = 1, clicks: int = 1) -> None:
        self.move_to(x, y)
        for _ in range(clicks):
            self._sleep(self.rng.uniform(0.03, 0.14))
            xtest.fake_input(self.xd, X.ButtonPress, button)
            self._sync()
            self._sleep(self.rng.uniform(0.04, 0.11))
            xtest.fake_input(self.xd, X.ButtonRelease, button)
            self._sync()
            if clicks > 1:
                self._sleep(self.rng.uniform(0.07, 0.16))

    def double_click(self, x: float, y: float, *, button: int = 1) -> None:
        self.click(x, y, button=button, clicks=2)

    def scroll(self, dy: float, x: float | None = None, y: float | None = None) -> None:
        if x is None:
            x = self.width * 0.5
        if y is None:
            y = self.height * 0.5
        self.move_to(x, y)
        button = 5 if dy > 0 else 4
        remaining = abs(float(dy))
        while remaining > 1:
            step = min(remaining, self.rng.uniform(80, 160))
            n = max(1, int(round(step / 100)))
            for _ in range(n):
                xtest.fake_input(self.xd, X.ButtonPress, button)
                xtest.fake_input(self.xd, X.ButtonRelease, button)
                self._sync()
                self._sleep(self.rng.uniform(0.03, 0.10))
            remaining -= step
            self._sleep(self.rng.uniform(0.05, 0.18))

    # -- keyboard -----------------------------------------------------------
    def _keysym_for_name(self, name: str) -> int:
        low = name.lower()
        if low in _KEYS:
            name = _KEYS[low]
        if len(name) == 1:
            return ord(name)
        ks = XK.string_to_keysym(name)
        if not ks:
            raise ValueError(f"unknown key name: {name!r}")
        return ks

    def _keycode_for(self, ks: int) -> tuple[int, bool]:
        kc = self.xd.keysym_to_keycode(ks)
        if not kc:
            raise ValueError(f"no keycode for keysym {ks}")
        if self.xd.keycode_to_keysym(kc, 0) == ks:
            return kc, False
        if self.xd.keycode_to_keysym(kc, 1) == ks:
            return kc, True
        return kc, False

    def _tap(self, kc: int, *, shift: bool = False) -> None:
        shift_kc = self.xd.keysym_to_keycode(XK.XK_Shift_L) if shift else 0
        if shift:
            xtest.fake_input(self.xd, X.KeyPress, shift_kc)
            self._sync()
        xtest.fake_input(self.xd, X.KeyPress, kc)
        self._sync()
        self._sleep(self.rng.uniform(0.01, 0.03))
        xtest.fake_input(self.xd, X.KeyRelease, kc)
        self._sync()
        if shift:
            xtest.fake_input(self.xd, X.KeyRelease, shift_kc)
            self._sync()

    def press(self, key: str) -> None:
        """One key or a chord like 'ctrl+l', 'ctrl+shift+t'."""
        parts = [p.strip() for p in key.split("+") if p.strip()]
        mods = [self._keysym_for_name(_MODS[p.lower()]) for p in parts[:-1] if p.lower() in _MODS]
        main = self._keysym_for_name(parts[-1])
        mod_kcs = [self.xd.keysym_to_keycode(m) for m in mods]
        kc, shift = self._keycode_for(main)
        for mkc in mod_kcs:
            xtest.fake_input(self.xd, X.KeyPress, mkc)
        if shift:
            xtest.fake_input(self.xd, X.KeyPress, self.xd.keysym_to_keycode(XK.XK_Shift_L))
        self._sync()
        xtest.fake_input(self.xd, X.KeyPress, kc)
        self._sync()
        self._sleep(self.rng.uniform(0.01, 0.04))
        xtest.fake_input(self.xd, X.KeyRelease, kc)
        self._sync()
        if shift:
            xtest.fake_input(self.xd, X.KeyRelease, self.xd.keysym_to_keycode(XK.XK_Shift_L))
        for mkc in reversed(mod_kcs):
            xtest.fake_input(self.xd, X.KeyRelease, mkc)
        self._sync()
        self._sleep(self.rng.uniform(0.02, 0.08))

    def type_text(self, text: str) -> None:
        for ch in text:
            if ch == "\n":
                self.press("enter")
                continue
            ks = ord(ch)
            kc, shift = self._keycode_for(ks)
            self._tap(kc, shift=shift)
            self._sleep(self.rng.uniform(0.035, 0.12))
            if ch in " .,!?":
                self._sleep(self.rng.uniform(0.05, 0.16))
            elif self.rng.random() < 0.015:
                self._sleep(self.rng.uniform(0.2, 0.6))
