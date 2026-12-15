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
import threading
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
                 *, seed: int | None = None, speed: float = 1.0,
                 allowed_apps: list[str] | None = None):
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
        # continuous capture (change-gated frames)
        self._cap_thread: threading.Thread | None = None
        self._cap_stop: threading.Event | None = None
        self._frame = None
        self._frame_seq = 0
        self._change_seq = 0
        self._frame_lock = threading.Lock()
        self._change_cond = threading.Condition(self._frame_lock)
        self._cap_stats = {"frames": 0, "changes": 0, "interval": 0.0}
        self._esc2_event = None
        self.allowed_apps = [a.lower() for a in allowed_apps] if allowed_apps else None

    # -- lifecycle ----------------------------------------------------------
    @property
    def display(self) -> str:
        assert self._display_name is not None
        return self._display_name

    def start(self, *, capture: bool = True) -> "Desktop":
        self.xvfb = Xvfb(self.width, self.height, self._display_name).start()
        self._display_name = self.xvfb.display
        os.environ["DISPLAY"] = self._display_name
        self.xd = xdisplay.Display(self._display_name)
        if capture:
            try:
                self.start_capture()
            except Exception:  # noqa: BLE001
                pass
        return self

    # -- continuous capture thread (change-gated) ---------------------------
    def start_capture(self, *, interval: float = 0.12, min_ratio: float = 0.001) -> None:
        if self._cap_thread is not None:
            return
        self._cap_stop = threading.Event()
        self._cap_stats = {"frames": 0, "changes": 0, "interval": interval}
        self._cap_thread = threading.Thread(target=self._capture_loop,
                                            kwargs={"interval": interval, "min_ratio": min_ratio},
                                            daemon=True)
        self._cap_thread.start()

    def stop_capture(self) -> None:
        if self._cap_stop is not None:
            self._cap_stop.set()
        if self._cap_thread is not None:
            self._cap_thread.join(timeout=2)
            self._cap_thread = None
        self._cap_stop = None

    def _capture_loop(self, *, interval: float, min_ratio: float) -> None:
        import mss
        from PIL import Image as _Image

        def thumb(img):
            return img.resize((64, 64)).convert("L").tobytes()

        def ratio(a, b):
            changed = sum(1 for x, y in zip(a, b) if abs(x - y) > 12)
            return changed / max(1, len(a))

        prev = None
        with mss.MSS() as sct:
            while not self._cap_stop.is_set():
                t0 = time.time()
                try:
                    shot = sct.grab({"left": 0, "top": 0, "width": self.width, "height": self.height})
                    img = _Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                except Exception:  # noqa: BLE001
                    self._cap_stop.wait(interval)
                    continue
                th = thumb(img)
                # 与"上次已报告的基线"比较,而不是与上一帧比较:
                # 逐字输入这类渐进变化,单帧差异很小,累积到阈值时必须能触发一次 change。
                changed = prev is None or ratio(prev, th) >= min_ratio
                if changed:
                    prev = th
                    buf = io.BytesIO()
                    img.save(buf, "PNG")
                    with self._change_cond:
                        self._frame = buf.getvalue()
                        self._frame_seq += 1
                        self._change_seq += 1
                        self._cap_stats["changes"] += 1
                        self._change_cond.notify_all()
                with self._frame_lock:
                    self._cap_stats["frames"] += 1
                dt = time.time() - t0
                self._cap_stop.wait(max(0.0, interval - dt))

    def get_frame(self) -> bytes:
        """Latest captured screen (falls back to a synchronous grab)."""
        with self._frame_lock:
            f = self._frame
        return f if f is not None else self.grab(fmt="png")

    def capture_change_seq(self) -> int:
        return self._change_seq

    def wait_for_change(self, *, timeout: float = 6.0, since: int | None = None,
                        min_ratio: float = 0.001, settle: float = 0.25) -> tuple[bytes, bool, float]:
        """Block until a capture change newer than `since` happens, then wait for the screen
        to go quiet for `settle` seconds (so a hover flicker or a starting navigation settles)."""
        if self._cap_thread is None:
            from .pixels import wait_for_change as poll
            before = self.get_frame()
            return poll(self, before, timeout=timeout, min_ratio=min_ratio)
        t0 = time.time()
        base = self._change_seq if since is None else since
        with self._change_cond:
            while self._change_seq <= base:
                remaining = timeout - (time.time() - t0)
                if remaining <= 0:
                    return (self._frame or self.get_frame()), False, time.time() - t0
                self._change_cond.wait(min(remaining, 1.0))
            # change seen -> wait until quiet for `settle` seconds (bounded by timeout)
            last = self._change_seq
            quiet_started = time.time()
            while True:
                now = time.time()
                if now - t0 >= timeout or now - quiet_started >= settle:
                    break
                self._change_cond.wait(min(0.05, timeout - (now - t0), settle - (now - quiet_started)))
                if self._change_seq != last:
                    last = self._change_seq
                    quiet_started = time.time()
            return self._frame, True, time.time() - t0

    def human_moved(self, *, tolerance: float = 8.0) -> bool:
        """True when the pointer is where the agent left it (no human interference)."""
        try:
            q = self.xd.screen().root.query_pointer()
            return abs(q.root_x - self._x) > tolerance or abs(q.root_y - self._y) > tolerance
        except Exception:  # noqa: BLE001
            return False

    def list_windows(self) -> list[dict]:
        """Top-level windows with an application class (for app-scoped permission checks)."""
        out: list[dict] = []
        try:
            root = self.xd.screen().root
            for w in root.query_tree().children:
                try:
                    if w.get_attributes().map_state != X.IsViewable:
                        continue
                    cls = w.get_wm_class()
                    if not cls:
                        continue
                    g = w.get_geometry()
                    title = w.get_wm_name()
                    if isinstance(title, bytes):
                        title = title.decode("utf-8", "ignore")
                    out.append({"id": w.id, "class": str(cls[1]), "instance": str(cls[0]),
                                "title": str(title or ""), "x": g.x, "y": g.y,
                                "width": g.width, "height": g.height})
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            pass
        return out

    def app_at(self, x: float, y: float) -> str | None:
        """Which application class owns the window under (x, y)."""
        for w in self.list_windows():
            if w["x"] <= x < w["x"] + w["width"] and w["y"] <= y < w["y"] + w["height"]:
                return w["class"]
        return None

    def start_esc2_stop(self, *, interval: float = 1.0) -> threading.Event:
        """Global listener: pressing Escape twice within `interval` seconds sets the event."""
        if self._esc2_event is not None:
            return self._esc2_event
        ev = threading.Event()
        ready = threading.Event()
        self._esc2_event = ev

        def run():
            import select
            d = xdisplay.Display(self._display_name)
            try:
                root = d.screen().root
                kc = d.keysym_to_keycode(XK.XK_Escape)
                root.grab_key(kc, X.AnyModifier, True, X.GrabModeAsync, X.GrabModeAsync)
                d.sync()
                ready.set()
                last = 0.0
                while not ev.is_set():
                    r, _, _ = select.select([d.fileno()], [], [], 0.5)
                    if not r:
                        continue
                    while d.pending_events():
                        e = d.next_event()
                        if e.type == X.KeyPress:
                            now = time.time()
                            if now - last <= interval:
                                ev.set()
                                break
                            last = now
            except Exception:  # noqa: BLE001
                pass
            finally:
                try:
                    d.close()
                except Exception:  # noqa: BLE001
                    pass

        threading.Thread(target=run, daemon=True).start()
        ready.wait(timeout=1.0)  # let the grab take effect before callers start sending keys
        return ev

    def capture_stats(self) -> dict:
        with self._frame_lock:
            return dict(self._cap_stats)

    def stop(self) -> None:
        self.stop_capture()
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
            "--disable-dev-shm-usage",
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
        if self.allowed_apps is not None:
            app = self.app_at(x, y)
            if app is None or app.lower() not in self.allowed_apps:
                raise PermissionError(f"app not allowed at ({x},{y}): {app!r}")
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
