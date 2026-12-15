"""Desktop-level Linux/X11 computer use: pixel screen capture + XTEST mouse/keyboard.

This is the "Skydive-style" layer: the agent only sees the screen and only uses the
pointer/keyboard. No DOM, no CDP, no page-level automation APIs.
"""
from __future__ import annotations

import io
import os
import random
import re
import select
import shutil
import subprocess
import threading
import time
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw
from Xlib import X, XK
from Xlib import display as xdisplay
from Xlib.ext import xtest

from .display import Xvfb
from .proxy import LocalProxyBridge

_MODS = {
    "ctrl": "Control_L", "control": "Control_L",
    "shift": "Shift_L", "alt": "Alt_L", "meta": "Super_L", "super": "Super_L",
}
# Local, full-resolution change detection around the point the agent acts on. The 64x64
# thumbnail behind the capture thread misses focus rings, password dots and checkboxes
# (measured 450-1600 changed pixels: below its threshold, so the agent waited the whole
# change timeout and re-planned), and it counts hover styling as the effect of a click that
# did nothing. The window is compared against a baseline taken after the hover settled.
LOCAL_THR = 24      # grayscale delta of a changed pixel
LOCAL_PX = 60       # changed pixels in the window that make a visible effect (a text caret is ~20)
WATCH_W, WATCH_H = 480, 160
_LUT = [255 if v > LOCAL_THR else 0 for v in range(256)]


def _changed_px(a: Image.Image, b: Image.Image, keep: Image.Image | None = None) -> int:
    d = ImageChops.difference(a, b).point(_LUT)
    if keep is not None:
        d = ImageChops.multiply(d, keep)
    return d.histogram()[255]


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


def _log_tail(proc) -> str:
    """The browser's last error line from its stderr log, for startup failure messages."""
    path = getattr(proc, "sky_log", None)
    if not path:
        return ""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 8192))
            lines = [ln.strip() for ln in f.read().decode("utf-8", "replace").splitlines() if ln.strip()]
    except OSError:
        return ""
    errors = [ln for ln in lines if "ERROR" in ln or "FATAL" in ln]
    last = (errors or lines or [""])[-1]
    return f": {last[:300]} (log: {path})" if last else ""


_IME_ENV = ("GTK_IM_MODULE", "QT_IM_MODULE", "XMODIFIERS", "SDL_IM_MODULE",
            "CLUTTER_IM_MODULE", "GLFW_IM_MODULE")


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
        self._frame_img = None      # PIL image of the latest *changed* frame (PNG encoded on demand)
        self._frame_png = None
        self._frame_png_seq = -1
        self._change_seq = 0
        self._frame_lock = threading.Lock()
        self._change_cond = threading.Condition(self._frame_lock)
        self._cap_stats = {"frames": 0, "changes": 0, "interval": 0.0}
        # 64x64 cells that changed between any two consecutive captured frames since
        # reset_activity(): regions that move by themselves (spinners, carousels, video)
        self._activity = bytearray(64 * 64)
        self._last_img = None       # latest captured frame (changed or not)
        self._watch: dict | None = None  # local change window (watch_hover / watch_at)
        self._esc2_event = None
        self._esc2_quit = threading.Event()
        self._agent_esc_at = 0.0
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
        last_th = None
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
                local_hit = False
                with self._frame_lock:
                    self._last_img = img
                    w = self._watch
                    if w is not None:
                        crop = img.crop(w["box"]).convert("L")
                        if w["mode"] == "observe":
                            w["obs"] = (w["obs"] + [crop])[-2:]
                            self._change_cond.notify_all()
                        elif _changed_px(w["base"], crop, w["keep"]) >= LOCAL_PX:
                            w["base"] = crop  # later frames are compared with this one (settle)
                            w["hits"] += 1
                            local_hit = True
                if last_th is not None and th != last_th:
                    hot = [i for i, (x, y) in enumerate(zip(th, last_th)) if abs(x - y) > 12]
                    if hot:
                        with self._frame_lock:
                            for i in hot:
                                self._activity[i] = 1
                last_th = th
                # 与"上次已报告的基线"比较,而不是与上一帧比较:
                # 逐字输入这类渐进变化,单帧差异很小,累积到阈值时必须能触发一次 change。
                changed = prev is None or local_hit or ratio(prev, th) >= min_ratio
                if changed:
                    prev = th
                    # keep the raw frame; PNG encoding (~50 ms at 1366x800) happens only when
                    # someone asks for the frame, not for every change of an animated page
                    with self._change_cond:
                        self._frame_img = img
                        self._change_seq += 1
                        self._cap_stats["changes"] += 1
                        self._change_cond.notify_all()
                with self._frame_lock:
                    self._cap_stats["frames"] += 1
                dt = time.time() - t0
                self._cap_stop.wait(max(0.0, interval - dt))

    def _latest_png(self) -> tuple[bytes | None, int]:
        with self._frame_lock:
            img, seq = self._frame_img, self._change_seq
            cached = self._frame_png if self._frame_png_seq == seq else None
        if img is None or cached is not None:
            return cached, seq
        buf = io.BytesIO()
        img.save(buf, "PNG")
        data = buf.getvalue()
        with self._frame_lock:
            if self._change_seq == seq:
                self._frame_png, self._frame_png_seq = data, seq
        return data, seq

    def get_frame(self) -> bytes:
        """Latest captured screen as PNG (falls back to a synchronous grab)."""
        data, _ = self._latest_png()
        return data if data is not None else self.grab(fmt="png")

    def frame_and_seq(self) -> tuple[bytes, int]:
        """Latest frame plus its change sequence number (to tell later whether the screen
        changed by itself, e.g. animation, while the agent was still planning)."""
        data, seq = self._latest_png()
        if data is None:
            return self.grab(fmt="png"), self._change_seq
        return data, seq

    def capture_change_seq(self) -> int:
        return self._change_seq

    def reset_activity(self) -> None:
        """Start a new observation window for activity_mask()."""
        with self._frame_lock:
            self._activity = bytearray(64 * 64)

    def activity_mask(self) -> list[bool]:
        """64x64 cells (row-major, as pixels.diff_mask) that changed by themselves since
        reset_activity(). Sampling every captured frame catches periodic animations that
        two snapshots taken a whole period apart would miss."""
        with self._frame_lock:
            return [bool(v) for v in self._activity]

    # -- local change window ------------------------------------------------
    def _watch_window(self, x: float, y: float) -> dict:
        x0 = int(max(0, min(self.width - WATCH_W, x - WATCH_W / 2)))
        y0 = int(max(0, min(self.height - WATCH_H, y - WATCH_H / 2)))
        box = (x0, y0, min(self.width, x0 + WATCH_W), min(self.height, y0 + WATCH_H))
        return {"box": box, "mode": "observe", "obs": [], "hits": 0, "base": None, "keep": None}

    def _keep_mask(self, box: tuple, moving: Image.Image | None = None) -> Image.Image:
        """255 = pixel counts, 0 = ignored: cells that moved by themselves since reset_activity()
        and pixels still changing when the hover observation ended. Call with the lock held."""
        keep = Image.new("L", (box[2] - box[0], box[3] - box[1]), 255)
        draw = ImageDraw.Draw(keep)
        cw, ch = self.width / 64.0, self.height / 64.0
        for i, v in enumerate(self._activity):
            if v:
                r, c = divmod(i, 64)
                x0, y0 = c * cw - box[0], r * ch - box[1]
                if x0 + cw >= 0 and y0 + ch >= 0 and x0 <= keep.width and y0 <= keep.height:
                    draw.rectangle([int(x0), int(y0), int(x0 + cw) + 1, int(y0 + ch) + 1], fill=0)
        if moving is not None:
            keep = ImageChops.multiply(keep, ImageChops.invert(moving))
        return keep

    def watch_hover(self, x: float, y: float, *, max_wait: float = 0.6) -> int | None:
        """The pointer is already on (x, y): let hover styling settle (two captured frames with
        no visible change in the window, at most `max_wait` s), then watch the window from
        there. Returns the change seq to wait from; None without a capture thread."""
        if self._cap_thread is None:
            return None
        t0 = time.time()
        with self._change_cond:
            self._watch = w = self._watch_window(x, y)
            stable = False
            while True:
                if len(w["obs"]) >= 2:
                    stable = _changed_px(w["obs"][-2], w["obs"][-1]) < LOCAL_PX
                    if stable:
                        break
                left = max_wait - (time.time() - t0)
                if left <= 0:
                    break
                self._change_cond.wait(min(left, 0.2))
            moving = None
            if len(w["obs"]) >= 2 and not stable:  # still animating: ignore what keeps moving
                moving = ImageChops.difference(w["obs"][-2], w["obs"][-1]).point(_LUT)
            if w["obs"]:
                w["base"] = w["obs"][-1]
            elif self._last_img is not None:
                w["base"] = self._last_img.crop(w["box"]).convert("L")
            else:
                self._watch = None
                return None
            w["keep"] = self._keep_mask(w["box"], moving)
            w["mode"], w["obs"] = "detect", []
            return self._change_seq

    def watch_at(self, x: float, y: float) -> int | None:
        """Watch the window around (x, y) from now on (typing into a field clicked before)."""
        if self._cap_thread is None:
            return None
        with self._frame_lock:
            if self._last_img is None:
                return None
            w = self._watch_window(x, y)
            w["base"] = self._last_img.crop(w["box"]).convert("L")
            w["keep"] = self._keep_mask(w["box"])
            w["mode"] = "detect"
            self._watch = w
            return self._change_seq

    def unwatch(self) -> int:
        """Stop watching; returns how many local changes were seen."""
        with self._frame_lock:
            w, self._watch = self._watch, None
        return int(w["hits"]) if w else 0

    def wait_for_change(self, *, timeout: float = 6.0, since: int | None = None,
                        min_ratio: float = 0.001, settle: float = 0.25,
                        max_settle: float = 2.0) -> tuple[bytes, bool, float]:
        """Block until a capture change newer than `since` happens, then wait for the screen
        to go quiet for `settle` seconds - but at most `max_settle` seconds after the first
        change (pages with continuous animation never go quiet), bounded by `timeout`."""
        if self._cap_thread is None:
            from .pixels import wait_for_change as poll
            before = self.get_frame()
            return poll(self, before, timeout=timeout, min_ratio=min_ratio)
        t0 = time.time()
        base = self._change_seq if since is None else since
        changed = False
        with self._change_cond:
            while self._change_seq <= base:
                remaining = timeout - (time.time() - t0)
                if remaining <= 0:
                    break
                self._change_cond.wait(min(remaining, 1.0))
            else:
                changed = True
            if changed:
                last = self._change_seq
                first = quiet_started = time.time()
                while True:
                    now = time.time()
                    left = min(timeout - (now - t0), settle - (now - quiet_started), max_settle - (now - first))
                    if left <= 0:
                        break
                    self._change_cond.wait(min(0.05, left))
                    if self._change_seq != last:
                        last = self._change_seq
                        quiet_started = time.time()
        return self.get_frame(), changed, time.time() - t0

    def human_moved(self, *, tolerance: float = 8.0) -> bool:
        """True when the pointer is no longer where the agent left it: a human moved it."""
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
        """Global stop for a human watching this desktop (e.g. over VNC): Escape pressed twice
        within `interval` seconds sets the returned event.

        The Escape key is grabbed in *sync* mode and every press is replayed to the focused
        window (AllowEvents ReplayKeyboard), so applications still receive Escape. Presses the
        agent sends itself (press('Escape')) are recognised by time and do not count."""
        if self._esc2_event is not None:
            return self._esc2_event
        ev = threading.Event()
        ready = threading.Event()
        self._esc2_event = ev

        def run():
            d = xdisplay.Display(self._display_name)
            try:
                root = d.screen().root
                kc = d.keysym_to_keycode(XK.XK_Escape)
                root.grab_key(kc, X.AnyModifier, True, X.GrabModeAsync, X.GrabModeSync)
                d.sync()
                ready.set()
                last = 0.0
                while not ev.is_set() and not self._esc2_quit.is_set():
                    while d.pending_events():
                        e = d.next_event()
                        if e.type != X.KeyPress:
                            continue
                        # hand the key on to the focused window, as if there were no grab
                        d.allow_events(X.ReplayKeyboard, e.time)
                        d.flush()
                        now = time.time()
                        if now - self._agent_esc_at < 0.5:
                            continue  # the agent's own Escape
                        if now - last <= interval:
                            ev.set()
                        last = now
                    select.select([d.fileno()], [], [], 0.5)
            except Exception:  # noqa: BLE001
                pass
            finally:
                try:
                    d.close()  # also releases the grab
                except Exception:  # noqa: BLE001
                    pass

        threading.Thread(target=run, daemon=True).start()
        ready.wait(timeout=1.0)  # let the grab take effect before callers start sending keys
        return ev

    def capture_stats(self) -> dict:
        with self._frame_lock:
            return dict(self._cap_stats)

    def stop(self) -> None:
        self._esc2_quit.set()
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
        # Programs on the private display must not join the host desktop's input method
        # (fcitx/ibus are reached over the session D-Bus): an IME in e.g. pinyin mode turns
        # XTEST keystrokes into uncommitted pre-edit text and swallows Enter. Unsetting the
        # variables is not enough - GTK then picks the installed IME module on its own - so
        # pin GTK to its built-in one (non-ASCII text goes in by paste, not an IME).
        for k in _IME_ENV:
            e.pop(k, None)
        e["GTK_IM_MODULE"] = "gtk-im-context-simple"
        if extra:
            e.update(extra)
        return e

    def launch(self, argv: list[str], *, cwd: str | None = None,
               env_extra: dict[str, str] | None = None, log_path: str | None = None) -> subprocess.Popen:
        """Start a program on this desktop; its stderr goes to `log_path` (else discarded)."""
        err = open(log_path, "wb") if log_path else subprocess.DEVNULL
        try:
            p = subprocess.Popen(argv, env=self.env(env_extra), cwd=cwd,
                                 stdout=subprocess.DEVNULL, stderr=err)
        finally:
            if log_path:
                err.close()  # the child has its own copy
        p.sky_log = log_path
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
        if os.environ.get("SKY_CHROME_NO_SANDBOX") == "1":
            # explicit opt-in only (containers that cannot provide user namespaces): it removes
            # Chrome's renderer sandbox, so pages run with the worker user's full rights
            args.append("--no-sandbox")
        args += list(extra_args or [])
        if url:
            args.append(url)
        env_extra = {"TZ": timezone_id} if timezone_id else None
        os.makedirs(user_data_dir, exist_ok=True)
        return self.launch(args, env_extra=env_extra,
                           log_path=os.path.join(user_data_dir, "sky-chrome-stderr.log"))

    def wait_browser_ready(self, proc: subprocess.Popen, *, timeout: float = 30.0,
                           settle: float = 0.5, max_settle: float = 5.0) -> float:
        """Wait until the browser shows a window and the screen stops changing (replaces a
        fixed sleep). Raises if the browser exits first - Chrome exits at once (code 0) when
        its profile directory is already open in another browser, handing the URL over."""
        t0 = time.time()
        while True:
            rc = proc.poll()
            if rc is not None:
                hint = "; is the profile already open in another browser?" if rc == 0 else ""
                raise RuntimeError(f"browser exited during startup (code {rc}){hint}{_log_tail(proc)}")
            if self.list_windows():  # private display: any mapped client window is the browser
                break
            if time.time() - t0 > timeout:
                raise TimeoutError(f"no browser window after {timeout:.0f}s")
            time.sleep(0.1)
        t1 = time.time()
        while time.time() - t1 < max_settle:
            seq = self._change_seq
            time.sleep(settle)
            if self._cap_thread is None or self._change_seq == seq:
                break
        if proc.poll() is not None:
            raise RuntimeError(f"browser exited during startup (code {proc.returncode}){_log_tail(proc)}")
        return time.time() - t0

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

    def _clamp(self, x: float, y: float) -> tuple[float, float]:
        return (min(max(float(x), 0.0), self.width - 1.0), min(max(float(y), 0.0), self.height - 1.0))

    def move_to(self, x: float, y: float, duration: float | None = None) -> None:
        x, y = self._clamp(x, y)  # X clamps the real pointer the same way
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

    def click(self, x: float, y: float, *, button: int = 1, clicks: int = 1,
              watch: bool = False) -> int | None:
        """watch=True: after the pointer arrives, let hover styling settle and watch the window
        around (x, y) (see watch_hover); returns the change seq to wait from."""
        if not (-2 <= x <= self.width + 1 and -2 <= y <= self.height + 1):
            raise ValueError(f"click at ({x:.0f},{y:.0f}) is outside the {self.width}x{self.height} screen")
        if self.allowed_apps is not None:
            app = self.app_at(x, y)
            if app is None or app.lower() not in self.allowed_apps:
                raise PermissionError(f"app not allowed at ({x},{y}): {app!r}")
        self.move_to(x, y)
        since = self.watch_hover(x, y) if watch else None
        for _ in range(clicks):
            self._sleep(self.rng.uniform(0.03, 0.14))
            xtest.fake_input(self.xd, X.ButtonPress, button)
            self._sync()
            self._sleep(self.rng.uniform(0.04, 0.11))
            xtest.fake_input(self.xd, X.ButtonRelease, button)
            self._sync()
            if clicks > 1:
                self._sleep(self.rng.uniform(0.07, 0.16))
        return since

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
            raise ValueError(f"no key for keysym {ks:#x} in the keyboard map")
        if self.xd.keycode_to_keysym(kc, 0) == ks:
            return kc, False
        if self.xd.keycode_to_keysym(kc, 1) == ks:
            return kc, True
        raise ValueError(f"keysym {ks:#x} needs a modifier level the agent does not send")

    def _key_for_char(self, ch: str) -> tuple[int, bool] | None:
        """Keycode (+shift) producing `ch` with the current keyboard map, or None."""
        cp = ord(ch)
        if cp < 0x20 or cp == 0x7F:
            return None
        ks = cp if cp <= 0xFF else 0x01000000 + cp  # Latin-1 keysyms == code point
        try:
            return self._keycode_for(ks)
        except ValueError:
            return None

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
        if not parts:
            raise ValueError(f"empty key: {key!r}")
        mods = [self._keysym_for_name(_MODS[p.lower()]) for p in parts[:-1] if p.lower() in _MODS]
        main = self._keysym_for_name(parts[-1])
        mod_kcs = [self.xd.keysym_to_keycode(m) for m in mods]
        kc, shift = self._keycode_for(main)
        if main == XK.XK_Escape:
            self._agent_esc_at = time.time()  # so the Esc x2 stop listener ignores it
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
        """Type with real key events. A line containing characters the keyboard map cannot
        produce (CJK, accented letters, emoji) is pasted through the X CLIPBOARD instead.
        Newline and tab are always sent as Enter / Tab key presses."""
        for part in re.split(r"(\n|\t)", text.replace("\r\n", "\n")):
            if not part:
                continue
            if part in ("\n", "\t"):
                self.press("enter" if part == "\n" else "tab")
                continue
            keys = [self._key_for_char(ch) for ch in part]
            if any(k is None for k in keys):
                self.paste_text(part)
                continue
            for ch, (kc, shift) in zip(part, keys):
                self._tap(kc, shift=shift)
                self._sleep(self.rng.uniform(0.035, 0.12))
                if ch in " .,!?":
                    self._sleep(self.rng.uniform(0.05, 0.16))
                elif self.rng.random() < 0.015:
                    self._sleep(self.rng.uniform(0.2, 0.6))

    def paste_text(self, text: str, *, timeout: float = 3.0) -> None:
        """Put `text` on the X CLIPBOARD (UTF-8) and press ctrl+v. Raises unless the focused
        window actually fetched the text (e.g. nothing focused, or the page blocks pasting)."""
        from Xlib import Xatom
        from Xlib.protocol import event as xevent

        data = text.encode("utf-8")
        if not data:
            return
        if len(data) > 200_000:
            raise ValueError("text too long to paste in one go")
        d = xdisplay.Display(self.display)  # own connection: it must answer selection requests
        try:
            win = d.screen().root.create_window(0, 0, 1, 1, 0, X.CopyFromParent, X.InputOnly,
                                                X.CopyFromParent)
            clip = d.intern_atom("CLIPBOARD")
            targets = d.intern_atom("TARGETS")
            text_targets = {d.intern_atom("UTF8_STRING"), d.intern_atom("text/plain;charset=utf-8")}
            win.set_selection_owner(clip, X.CurrentTime)
            d.sync()
            owner = d.get_selection_owner(clip)
            if getattr(owner, "id", owner) != win.id:
                raise RuntimeError("could not take ownership of the X CLIPBOARD")
            self.press("ctrl+v")
            served_at = None
            deadline = time.time() + timeout
            while True:
                while d.pending_events():
                    e = d.next_event()
                    if e.type != X.SelectionRequest:
                        continue
                    prop = e.property or e.target  # obsolete requestors leave it empty
                    if e.target == targets:
                        e.requestor.change_property(prop, Xatom.ATOM, 32, [targets, *text_targets])
                    elif e.target in text_targets:
                        e.requestor.change_property(prop, e.target, 8, data)
                        served_at = served_at or time.time()
                    else:
                        prop = X.NONE  # refuse other formats
                    e.requestor.send_event(xevent.SelectionNotify(
                        time=e.time, requestor=e.requestor, selection=e.selection,
                        target=e.target, property=prop))
                    d.flush()
                now = time.time()
                if served_at is not None and now - served_at >= 0.3:
                    break  # served; short grace for a repeated request
                if now >= deadline:
                    break
                select.select([d.fileno()], [], [], 0.05)
            if served_at is None:
                raise RuntimeError("paste was not picked up (no text field focused, or the page blocks pasting)")
        finally:
            d.close()  # destroys the window; the CLIPBOARD owner reverts to None
        self._sleep(0.05)
