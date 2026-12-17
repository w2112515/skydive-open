"""Desktop-level Linux/X11 computer use: zero-PNG capture spindle, physical kinematics, and clipboard bridge.

Zero DOM, zero CDP, zero WebDriver. Pure visual pixels + X11 window metadata + XTEST pointer/keyboard.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import io
import json
import math
import os
import random
import re
import shutil
import signal
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from PIL import Image

from .display import Xvfb
from .pixels import grid_diff_metrics, prepare_planner_jpeg, sample_bgra_grid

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

_FORBIDDEN_BROWSER_FLAGS = (
    "--remote-debugging-port",
    "--remote-debugging-pipe",
    "--enable-automation",
)

# Dedicated spare X11 keycode used for dynamic Unicode keysym remapping on short non-ASCII inputs
_DYNAMIC_KEYCODE = 247


class _XFixesCursorImage(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_short),
        ("y", ctypes.c_short),
        ("width", ctypes.c_ushort),
        ("height", ctypes.c_ushort),
        ("xhot", ctypes.c_ushort),
        ("yhot", ctypes.c_ushort),
        ("cursor_serial", ctypes.c_ulong),
        ("pixels", ctypes.POINTER(ctypes.c_ulong)),
        ("atom", ctypes.c_ulong),
        ("name", ctypes.c_char_p),
    ]


def normalize_cursor_shape(raw_name: str | bytes | None) -> str:
    """Map X11 cursor theme names to canonical shapes: `arrow | ibeam | hand | wait`."""
    if isinstance(raw_name, bytes):
        s = raw_name.decode("utf-8", "ignore").strip().lower()
    else:
        s = str(raw_name or "").strip().lower()
    if not s:
        return ""
    if any(k in s for k in ("xterm", "ibeam", "text", "caret")):
        return "ibeam"
    if any(k in s for k in ("hand", "pointer", "pointing", "grab", "link")):
        return "hand"
    if any(k in s for k in ("watch", "wait", "busy", "progress")):
        return "wait"
    return "arrow"


def classify_cursor_bitmap(width: int, height: int, pixels: Any) -> str:
    """Detect tall-thin I-beam silhouette from raw ARGB `XFixesCursorImage` pixels when cursor theme name is empty."""
    w, h = int(width), int(height)
    if not (2 <= w <= 64 and 8 <= h <= 64 and pixels):
        return "arrow"
    min_x, max_x, min_y, max_y, opaque = w, -1, h, -1, 0
    total = w * h
    for idx in range(total):
        alpha = (int(pixels[idx]) >> 24) & 0xFF
        if alpha > 48:
            opaque += 1
            px, py = idx % w, idx // w
            if px < min_x:
                min_x = px
            if px > max_x:
                max_x = px
            if py < min_y:
                min_y = py
            if py > max_y:
                max_y = py
    bw = max_x - min_x + 1
    bh = max_y - min_y + 1
    if opaque >= 8 and 1 <= bw <= 9 and bh >= 13 and bh >= bw * 2:
        return "ibeam"
    return "arrow"


def _load_xlib():
    from Xlib import X, XK
    from Xlib import display as xdisplay
    from Xlib.ext import xtest
    return X, XK, xdisplay, xtest


def find_browser(engine: str = "chromium") -> str:
    eng = (engine or "chromium").lower()
    if eng == "camoufox":
        for name in ("camoufox", "camoufox-browser", "camoufox-bin", "firefox-camoufox", "firefox"):
            p = shutil.which(name)
            if p:
                return p
        raise RuntimeError("Camoufox binary not found on PATH")
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        p = shutil.which(name)
        if p:
            return p
    raise RuntimeError("no Chrome/Chromium binary found")


def configure_camoufox_profile_dir(
    bdir: Path | str,
    *,
    width: int = 1440,
    height: int = 900,
    os_fingerprint: str | None = "macos",
    locale: str | None = "en-US",
    timezone_id: str | None = "America/New_York",
    proxy_url: str | None = None,
) -> tuple[str, dict[str, str]]:
    """Write Camoufox C++ engine fingerprint JSON + `user.js` proxy/platform prefs and return chunked env vars."""
    bpath = Path(bdir)
    bpath.mkdir(parents=True, exist_ok=True)
    os_fp = (os_fingerprint or "macos").lower()
    if os_fp == "windows":
        nav_platform = "Win32"
        nav_oscpu = "Windows NT 10.0; Win64; x64"
        webgl_vendor = "Google Inc. (Intel)"
        webgl_renderer = "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"
    elif os_fp == "linux":
        nav_platform = "Linux x86_64"
        nav_oscpu = "Linux x86_64"
        webgl_vendor = "Intel"
        webgl_renderer = "Mesa Intel(R) UHD Graphics (TGL GT2)"
    else:
        os_fp = "macos"
        nav_platform = "MacIntel"
        nav_oscpu = "Intel Mac OS X 10.15"
        webgl_vendor = "Apple Inc."
        webgl_renderer = "Apple M2"

    loc = locale or "en-US"
    cam_config = {
        "navigator.platform": nav_platform,
        "navigator.oscpu": nav_oscpu,
        "navigator.hardwareConcurrency": 8,
        "screen.width": int(width),
        "screen.height": int(height),
        "screen.availWidth": int(width),
        "screen.availHeight": max(400, int(height) - 28),
        "webGl:vendor": webgl_vendor,
        "webGl:renderer": webgl_renderer,
        "locale:language": loc.split("-")[0],
        "locale:region": (loc.split("-")[1] if "-" in loc else "US"),
        "timezone": timezone_id or "America/New_York",
    }
    cfg_json = json.dumps(cam_config, ensure_ascii=False, separators=(",", ":"))
    (bpath / "camoufox_fingerprint.json").write_text(cfg_json, encoding="utf-8")

    user_js = bpath / "user.js"
    marker = "// skydive-open-managed-proxy"
    existing_lines: list[str] = []
    if user_js.exists():
        existing_lines = [
            ln for ln in user_js.read_text(encoding="utf-8", errors="ignore").splitlines()
            if marker not in ln
        ]
    existing_lines.extend([
        f'user_pref("general.platform.override", "{nav_platform}"); {marker}',
        f'user_pref("general.oscpu.override", "{nav_oscpu}"); {marker}',
        f'user_pref("privacy.resistFingerprinting", false); {marker}',
    ])
    if proxy_url:
        from urllib.parse import urlparse
        u = urlparse(proxy_url)
        host = u.hostname or "127.0.0.1"
        port = int(u.port or 31280)
        existing_lines.extend([
            f'user_pref("network.proxy.type", 1); {marker}',
            f'user_pref("network.proxy.http", "{host}"); {marker}',
            f'user_pref("network.proxy.http_port", {port}); {marker}',
            f'user_pref("network.proxy.ssl", "{host}"); {marker}',
            f'user_pref("network.proxy.ssl_port", {port}); {marker}',
            f'user_pref("network.proxy.no_proxies_on", ""); {marker}',
            f'user_pref("media.peerconnection.ice.proxy_only", true); {marker}',
        ])
    user_js.write_text("\n".join(existing_lines) + "\n", encoding="utf-8")

    env_map: dict[str, str] = {
        "CAMOUFOX_CONFIG": cfg_json,
        "SKY_OS_FINGERPRINT": os_fp,
    }
    step = 2048
    for idx, off in enumerate(range(0, len(cfg_json), step), 1):
        env_map[f"CAMOUFOX_CONFIG_{idx}"] = cfg_json[off:off + step]
    return cfg_json, env_map


def clean_singleton_locks(user_data_dir: str | Path) -> list[str]:
    """Remove stale Chromium/Firefox singleton lock files left by dead or cross-container PIDs."""
    root = Path(user_data_dir)
    if not root.exists():
        return []
    removed: list[str] = []
    my_host = os.uname().nodename
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket", ".parentlock", "lock"):
        p = root / name
        if not (p.exists() or p.is_symlink()):
            continue
        stale = True
        if p.is_symlink():
            try:
                target = os.readlink(p)
                if "-" in target:
                    host, pid_s = target.rsplit("-", 1)
                    if host == my_host and pid_s.isdigit():
                        try:
                            os.kill(int(pid_s), 0)
                            stale = False
                        except ProcessLookupError:
                            stale = True
                        except PermissionError:
                            stale = False
            except OSError:
                stale = True
        if stale:
            try:
                p.unlink(missing_ok=True)
                removed.append(name)
            except OSError:
                pass
    return removed


def plan_mouse_trajectory(
    sx: float,
    sy: float,
    tx: float,
    ty: float,
    *,
    rng: random.Random | None = None,
    duration: float | None = None,
) -> list[tuple[float, float, float]]:
    """Minimum-Jerk (quintic) human pointer trajectory with lateral curvature, tremor, and overshoot.

    Guarantees non-collinear points (cross-product != 0 for moves >= 8px) and natural bell-shaped
    velocity profile instead of geometric straight lines.
    Returns list of `(x, y, dt_seconds)`.
    """
    r = rng or random.Random()
    dx = float(tx) - float(sx)
    dy = float(ty) - float(sy)
    dist = math.hypot(dx, dy)
    if dist < 1.5:
        return [(float(tx), float(ty), 0.015)]

    if duration is None:
        # Fitts's-law-inspired duration scaling
        duration = min(1.25, max(0.09, 0.065 + 0.095 * math.log2(1.0 + dist / 18.0)))
        duration *= r.uniform(0.86, 1.16)

    steps = max(7, min(72, int(dist / 18.0) + 5))
    ux, uy = dx / dist, dy / dist
    nx, ny = -uy, ux  # perpendicular unit normal

    # Lateral arc amplitude (4%..13% of distance, at least 2.5px so path is genuinely curved)
    sign = -1.0 if r.random() < 0.5 else 1.0
    arc_amp = sign * max(2.5, dist * r.uniform(0.045, 0.13))
    skew = r.uniform(0.75, 1.30)

    # 15% natural micro-overshoot on medium/long moves
    do_overshoot = dist > 110.0 and r.random() < 0.15
    over_px = r.uniform(3.0, 8.0) if do_overshoot else 0.0
    end_x = tx + ux * over_px + nx * r.uniform(-1.5, 1.5) if do_overshoot else tx
    end_y = ty + uy * over_px + ny * r.uniform(-1.5, 1.5) if do_overshoot else ty

    pts: list[tuple[float, float, float]] = []
    ou_x, ou_y = 0.0, 0.0
    base_dt = duration / steps

    for i in range(1, steps + 1):
        tau = i / steps
        # Minimum-jerk quintic polynomial: 10*t^3 - 15*t^4 + 6*t^5
        s = tau * tau * tau * (10.0 + tau * (-15.0 + 6.0 * tau))
        arc = math.sin(math.pi * (tau ** skew)) * arc_amp

        # Ornstein-Uhlenbeck physiological micro-tremor (decays to 0 at endpoints)
        envelope = math.sin(math.pi * tau)
        ou_x = 0.65 * ou_x + r.gauss(0.0, 0.85) * envelope
        ou_y = 0.65 * ou_y + r.gauss(0.0, 0.85) * envelope

        px = sx + (end_x - sx) * s + nx * arc + ou_x
        py = sy + (end_y - sy) * s + ny * arc + ou_y
        dt = max(0.004, base_dt * r.uniform(0.72, 1.28))
        pts.append((px, py, dt))

    if do_overshoot:
        # Corrective micro-submovement back onto target
        for k in (0.55, 1.0):
            cx = end_x + (tx - end_x) * k
            cy = end_y + (ty - end_y) * k
            pts.append((cx, cy, r.uniform(0.014, 0.028)))
    else:
        pts[-1] = (float(tx), float(ty), pts[-1][2])

    return pts


def sample_box_point(
    box: dict[str, float] | list[float] | tuple[float, ...],
    width: int,
    height: int,
    *,
    rng: random.Random | None = None,
) -> tuple[float, float]:
    """Sample click coordinates inside the inscribed ellipse of `box` via truncated 2D Gaussian.

    Accepts normalized [0..1] or [0..1000] dicts `{left,top,right,bottom}` or `[l,t,r,b]`.
    Never dead-centers identically across accounts.
    """
    r = rng or random.Random()
    if isinstance(box, dict):
        l, t = float(box["left"]), float(box["top"])
        ri, b = float(box["right"]), float(box["bottom"])
    else:
        l, t, ri, b = float(box[0]), float(box[1]), float(box[2]), float(box[3])

    scale = 1000.0 if max(abs(l), abs(t), abs(ri), abs(b)) > 1.5 else 1.0
    x0 = (l / scale) * width
    y0 = (t / scale) * height
    x1 = (ri / scale) * width
    y1 = (b / scale) * height
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0

    cx = (x0 + x1) * 0.5
    cy = (y0 + y1) * 0.5
    rx = max(1.0, (x1 - x0) * 0.36)
    ry = max(1.0, (y1 - y0) * 0.36)

    for _ in range(8):
        gx = r.gauss(0.0, 0.42)
        gy = r.gauss(0.0, 0.42)
        if gx * gx + gy * gy <= 1.0:
            px = max(1.0, min(width - 2.0, cx + gx * rx))
            py = max(1.0, min(height - 2.0, cy + gy * ry))
            return px, py
    return max(1.0, min(width - 2.0, cx)), max(1.0, min(height - 2.0, cy))


def _split_paste_chunks(text: str, max_chunk: int = 72) -> list[str]:
    """Split long or non-ASCII copy into natural sentence/line chunks for human-paced clipboard paste."""
    if len(text) <= max_chunk:
        return [text]
    parts = re.split(r"(\n|[。！？!?；;])", text)
    chunks: list[str] = []
    buf = ""
    for p in parts:
        if not p:
            continue
        if len(buf) + len(p) <= max_chunk:
            buf += p
        else:
            if buf:
                chunks.append(buf)
            while len(p) > max_chunk:
                chunks.append(p[:max_chunk])
                p = p[max_chunk:]
            buf = p
    if buf:
        chunks.append(buf)
    return chunks or [text]


class Desktop:
    """One isolated X11 desktop slot. Zero global DISPLAY mutation, zero-PNG hot capture loop."""

    GRID_COLS = 64
    GRID_ROWS = 40

    def __init__(self, width: int = 1366, height: int = 768, display: str | None = None,
                 *, seed: int | None = None, speed: float = 1.0,
                 allowed_apps: list[str] | None = None,
                 socket_dir: str | Path = "/tmp/.X11-unix",
                 manage_xvfb: bool = True):
        self.width = int(width)
        self.height = int(height)
        self._display_name = display
        self.socket_dir = Path(socket_dir)
        self.manage_xvfb = manage_xvfb
        self.xvfb: Xvfb | None = None
        self.xd: Any = None
        self._x_lock = threading.RLock()
        self._procs: list[subprocess.Popen] = []
        self._bridges: list[Any] = []
        self.rng = random.Random(seed)
        self.speed = max(0.05, float(speed))
        self._x = self.width * 0.5
        self._y = self.height * 0.5

        # Zero-PNG 120ms spindle state
        self._cap_thread: threading.Thread | None = None
        self._cap_stop: threading.Event | None = None
        self._raw_bgra: bytes | None = None
        self._raw_size: tuple[int, int] = (self.width, self.height)
        self._cached_jpeg: tuple[int, int, int, bytes] | None = None  # (seq, max_w, quality, bytes)
        self._cur_grid: bytes | None = None
        self._flip_history: deque[set[int]] = deque(maxlen=8)
        self._flicker_mask: list[bool] = [False] * (self.GRID_COLS * self.GRID_ROWS)
        self._abrupt_overlay = False
        self._expected_jump_until = 0.0
        self._frame_seq = 0
        self._change_seq = 0
        self._frame_lock = threading.Lock()
        self._change_cond = threading.Condition(self._frame_lock)
        self._cap_stats: dict[str, Any] = {
            "frames": 0, "changes": 0, "png_encodes_in_loop": 0, "masked_cells": 0, "interval": 0.0,
        }
        self._esc2_event: threading.Event | None = None
        self._mem_clipboard: str = ""
        self._xlib_c: Any = None
        self._xfixes_c: Any = None
        self._c_dpy: ctypes.c_void_p | None = None
        self._xfixes_init_tried: bool = False
        self.cursor_focus_verify: bool = False
        self.allowed_apps = [a.lower() for a in allowed_apps] if allowed_apps else None

    # -- lifecycle ----------------------------------------------------------
    @property
    def display(self) -> str:
        assert self._display_name is not None, "Desktop has not been started"
        return self._display_name

    def start(self, *, capture: bool = True) -> "Desktop":
        _, _, xdisplay, _ = _load_xlib()
        if self.manage_xvfb:
            self.xvfb = Xvfb(self.width, self.height, self._display_name,
                             socket_dir=self.socket_dir).start()
            self._display_name = self.xvfb.display
        elif not self._display_name:
            raise ValueError("display must be specified when manage_xvfb=False")
        # Instance-scoped X11 connection: NEVER overwrite process-wide os.environ["DISPLAY"]
        self.xd = xdisplay.Display(self._display_name)
        if capture:
            try:
                self.start_capture()
            except Exception:  # noqa: BLE001
                pass
        return self

    # -- zero-PNG 120ms spindle capture thread ------------------------------
    def start_capture(self, *, interval: float = 0.12, min_ratio: float = 0.001) -> None:
        if self._cap_thread is not None:
            return
        self._cap_stop = threading.Event()
        self._cap_stats = {
            "frames": 0, "changes": 0, "png_encodes_in_loop": 0, "masked_cells": 0, "interval": interval,
        }
        self._cap_thread = threading.Thread(
            target=self._capture_loop,
            kwargs={"interval": interval, "min_ratio": min_ratio},
            daemon=True,
        )
        self._cap_thread.start()

    def stop_capture(self) -> None:
        if self._cap_stop is not None:
            self._cap_stop.set()
        if self._cap_thread is not None:
            self._cap_thread.join(timeout=2.0)
            self._cap_thread = None
        self._cap_stop = None

    def expect_visual_jump(self, grace_seconds: float = 0.9) -> None:
        """Mark an upcoming navigation/modal click so expected screen transitions don't misfire abort."""
        with self._frame_lock:
            self._expected_jump_until = time.time() + max(0.0, grace_seconds)
            self._abrupt_overlay = False

    def abrupt_overlay_detected(self, *, clear: bool = False) -> bool:
        """True if an unexpected modal overlay / fullscreen darkening appeared mid-batch."""
        with self._frame_lock:
            val = self._abrupt_overlay
            if clear:
                self._abrupt_overlay = False
            return val

    def _update_flicker_mask(self, changed_cells: list[int]) -> None:
        self._flip_history.append(set(changed_cells))
        if len(self._flip_history) < 5:
            return
        counts = [0] * (self.GRID_COLS * self.GRID_ROWS)
        for s in self._flip_history:
            for idx in s:
                if idx < len(counts):
                    counts[idx] += 1
        # Any cell flipping in >=75% of recent ticks is a carousel/video/spinner noise region
        cutoff = max(4, int(len(self._flip_history) * 0.75))
        mask = [c >= cutoff for c in counts]
        # Never mask more than 35% of the screen so full-page scrolls still register
        if sum(mask) <= int(len(mask) * 0.35):
            self._flicker_mask = mask

    def _ingest_raw_frame(self, bgra: bytes, size: tuple[int, int], min_ratio: float) -> bool:
        """Process one raw BGRX buffer without any PNG/JPEG encoding. Used by thread & unit tests."""
        w, h = size
        grid = sample_bgra_grid(bgra, w, h, self.GRID_COLS, self.GRID_ROWS)
        with self._change_cond:
            self._raw_bgra = bgra
            self._raw_size = (w, h)
            self._frame_seq += 1
            self._cap_stats["frames"] += 1

            if self._cur_grid is None:
                self._cur_grid = grid
                self._change_seq += 1
                self._cap_stats["changes"] += 1
                self._change_cond.notify_all()
                return True

            m = grid_diff_metrics(
                self._cur_grid, grid,
                cols=self.GRID_COLS, rows=self.GRID_ROWS,
                ignore_mask=self._flicker_mask,
            )
            self._update_flicker_mask(m["changed_cells"])
            self._cap_stats["masked_cells"] = sum(self._flicker_mask)

            if time.time() > self._expected_jump_until:
                if m["darkened_border_ratio"] >= 0.42 or m["raw_ratio"] >= 0.55:
                    self._abrupt_overlay = True

            if m["ratio"] >= min_ratio:
                self._cur_grid = grid
                self._change_seq += 1
                self._cap_stats["changes"] += 1
                self._change_cond.notify_all()
                return True
            return False

    def _capture_loop(self, *, interval: float, min_ratio: float) -> None:
        import mss

        sct_kw: dict[str, Any] = {}
        if self._display_name:
            sct_kw["display"] = self._display_name
        try:
            sct_ctx = mss.mss(**sct_kw)
        except TypeError:
            sct_ctx = mss.mss()

        with sct_ctx as sct:
            region = {"left": 0, "top": 0, "width": self.width, "height": self.height}
            while self._cap_stop is not None and not self._cap_stop.is_set():
                t0 = time.time()
                try:
                    shot = sct.grab(region)
                    self._ingest_raw_frame(shot.bgra, shot.size, min_ratio)
                except Exception:  # noqa: BLE001
                    self._cap_stop.wait(interval)
                    continue
                dt = time.time() - t0
                self._cap_stop.wait(max(0.0, interval - dt))

    def get_frame(self, *, fmt: str = "png", quality: int = 78, max_width: int | None = None) -> bytes:
        """Encode the latest raw frame ON DEMAND only when requested by the planner or rescue stream."""
        with self._frame_lock:
            bgra = self._raw_bgra
            size = self._raw_size
            seq = self._frame_seq
            if fmt == "jpeg" and bgra is not None and self._cached_jpeg is not None:
                c_seq, c_mw, c_q, c_bytes = self._cached_jpeg
                if c_seq == seq and c_mw == (max_width or size[0]) and c_q == quality:
                    return c_bytes

        if bgra is None:
            return self.grab(fmt=fmt, quality=quality, max_width=max_width)

        img = Image.frombytes("RGB", size, bgra, "raw", "BGRX")
        if fmt == "jpeg":
            mw = max_width or size[0]
            out = prepare_planner_jpeg(img, max_width=mw, quality=quality)
            with self._frame_lock:
                self._cached_jpeg = (seq, mw, quality, out)
            return out
        if max_width and img.width > max_width:
            sc = max_width / float(img.width)
            img = img.resize((max_width, max(1, int(img.height * sc))), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="PNG", compress_level=1)
        return buf.getvalue()

    def get_pil_image(self) -> Image.Image:
        """Zero-compression PIL RGB view of the latest frame for local ROI OCR / template matching."""
        with self._frame_lock:
            bgra = self._raw_bgra
            size = self._raw_size
        if bgra is not None:
            return Image.frombytes("RGB", size, bgra, "raw", "BGRX")
        raw = self.grab(fmt="png")
        return Image.open(io.BytesIO(raw)).convert("RGB")

    def capture_change_seq(self) -> int:
        return self._change_seq

    def wait_for_change(
        self,
        *,
        timeout: float = 5.0,
        since: int | None = None,
        min_ratio: float = 0.001,
        settle: float = 0.24,
        fast_focus: bool = False,
        fmt: str = "jpeg",
    ) -> tuple[bytes, bool, float]:
        """Adaptive spindle settle waiter.

        - `fast_focus=True` (text-input click): caps wait at 0.32s and treats focus acquisition as changed
          so 1px cursor blinks never stall 8 seconds or wipe batched actions!
        - Dynamic ad/video carousels are masked out by `self._flicker_mask`, preventing infinite non-quiet stalls.
        """
        eff_timeout = min(timeout, 0.32) if fast_focus else timeout
        if self._cap_thread is None:
            from .pixels import wait_for_change as poll
            before = self.get_frame(fmt=fmt)
            fr, chg, w_s = poll(self, before, timeout=eff_timeout, min_ratio=min_ratio, fmt=fmt)
            return fr, (True if fast_focus else chg), w_s

        t0 = time.time()
        base = self._change_seq if since is None else since
        with self._change_cond:
            while self._change_seq <= base:
                remaining = eff_timeout - (time.time() - t0)
                if remaining <= 0:
                    chg = True if fast_focus else False
                    break
                self._change_cond.wait(min(remaining, 0.25))
            else:
                chg = True
                last = self._change_seq
                quiet_started = time.time()
                while True:
                    now = time.time()
                    if now - t0 >= eff_timeout or now - quiet_started >= settle:
                        break
                    self._change_cond.wait(min(0.05, eff_timeout - (now - t0), settle - (now - quiet_started)))
                    if self._change_seq != last:
                        last = self._change_seq
                        quiet_started = time.time()
        return self.get_frame(fmt=fmt), chg, time.time() - t0

    def human_moved(self, *, tolerance: float = 8.0) -> bool:
        if self.xd is None:
            return False
        with self._x_lock:
            try:
                q = self.xd.screen().root.query_pointer()
                return abs(q.root_x - self._x) > tolerance or abs(q.root_y - self._y) > tolerance
            except Exception:  # noqa: BLE001
                return False

    def list_windows(self) -> list[dict]:
        if self.xd is None:
            return []
        X, _, _, _ = _load_xlib()
        out: list[dict] = []
        with self._x_lock:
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
        for w in self.list_windows():
            if w["x"] <= x < w["x"] + w["width"] and w["y"] <= y < w["y"] + w["height"]:
                return w["class"]
        return None

    def start_esc2_stop(self, *, interval: float = 1.0) -> threading.Event:
        if self._esc2_event is not None:
            return self._esc2_event
        X, XK, xdisplay, _ = _load_xlib()
        ev = threading.Event()
        ready = threading.Event()
        self._esc2_event = ev

        def run():
            import selectors as _selectors
            d = xdisplay.Display(self._display_name)
            sel = _selectors.DefaultSelector()
            try:
                root = d.screen().root
                kc = d.keysym_to_keycode(XK.XK_Escape)
                root.grab_key(kc, X.AnyModifier, True, X.GrabModeAsync, X.GrabModeAsync)
                d.sync()
                sel.register(d.fileno(), _selectors.EVENT_READ)
                ready.set()
                last = 0.0
                while not ev.is_set():
                    if not sel.select(timeout=0.5):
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
                    sel.close()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    d.close()
                except Exception:  # noqa: BLE001
                    pass

        threading.Thread(target=run, daemon=True).start()
        ready.wait(timeout=1.0)
        return ev

    def capture_stats(self) -> dict:
        with self._frame_lock:
            return dict(self._cap_stats)

    def graceful_close_windows(self) -> None:
        """Send WM_DELETE_WINDOW so browsers flush SQLite Cookies cleanly before process teardown."""
        if self.xd is None:
            return
        X, _, _, _ = _load_xlib()
        with self._x_lock:
            try:
                from Xlib.protocol import event as xevent
                wm_protocols = self.xd.intern_atom("WM_PROTOCOLS")
                wm_delete = self.xd.intern_atom("WM_DELETE_WINDOW")
                for w in self.xd.screen().root.query_tree().children:
                    try:
                        if w.get_attributes().map_state != X.IsViewable:
                            continue
                        ev = xevent.ClientMessage(
                            window=w,
                            client_type=wm_protocols,
                            data=(32, [wm_delete, X.CurrentTime, 0, 0, 0]),
                        )
                        w.send_event(ev, event_mask=X.NoEventMask)
                    except Exception:  # noqa: BLE001
                        continue
                self.xd.flush()
                time.sleep(0.25)
            except Exception:  # noqa: BLE001
                pass

    def stop(self) -> None:
        self.stop_capture()
        if self._esc2_event is not None:
            self._esc2_event.set()
        self.graceful_close_windows()
        for p in self._procs:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except OSError:
                    p.terminate()
        for p in self._procs:
            try:
                p.wait(timeout=3.0)
            except Exception:  # noqa: BLE001
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    p.kill()
                try:
                    p.wait(timeout=1.0)
                except Exception:  # noqa: BLE001
                    pass
        self._procs.clear()
        for bridge in self._bridges:
            try:
                bridge.stop()
            except Exception:  # noqa: BLE001
                pass
        self._bridges.clear()
        self._close_xfixes()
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

    # -- launching apps (zero-CDP hardened) ---------------------------------
    def env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        e = dict(os.environ)
        if self._display_name:
            e["DISPLAY"] = self._display_name
        if extra:
            e.update(extra)
        return e

    def launch(self, argv: list[str], *, cwd: str | None = None,
               env_extra: dict[str, str] | None = None) -> subprocess.Popen:
        p = subprocess.Popen(
            argv,
            env=self.env(env_extra),
            cwd=cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self._procs.append(p)
        return p

    def launch_browser(
        self,
        user_data_dir: str,
        *,
        url: str | None = None,
        extra_args: list[str] | None = None,
        binary: str | None = None,
        engine: str = "chromium",
        os_fingerprint: str | None = None,
        proxy: str | None = None,
        locale: str | None = None,
        timezone_id: str | None = None,
        download_dir: str | None = None,
    ) -> subprocess.Popen:
        for flag in list(extra_args or []):
            for bad in _FORBIDDEN_BROWSER_FLAGS:
                if flag.startswith(bad):
                    raise PermissionError(f"Zero-CDP policy violation: {flag!r} is strictly forbidden")

        clean_singleton_locks(user_data_dir)
        Path(user_data_dir).mkdir(parents=True, exist_ok=True)

        proxy_url = proxy
        if proxy and ("@" in proxy or proxy.lower().startswith("socks5://")):
            from .proxy import LocalProxyBridge
            bridge = LocalProxyBridge(proxy).start()
            self._bridges.append(bridge)
            proxy_url = bridge.url

        eng = (engine or "chromium").lower()
        exe = binary or find_browser(eng)
        env_extra: dict[str, str] = {}
        if timezone_id:
            env_extra["TZ"] = timezone_id
        if locale:
            env_extra["LANG"] = locale.replace("-", "_") + ".UTF-8"
        if download_dir:
            Path(download_dir).mkdir(parents=True, exist_ok=True)
            env_extra["XDG_DOWNLOAD_DIR"] = str(download_dir)

        if eng == "camoufox":
            _, cam_env = configure_camoufox_profile_dir(
                user_data_dir,
                width=self.width,
                height=self.height,
                os_fingerprint=os_fingerprint,
                locale=locale,
                timezone_id=timezone_id,
                proxy_url=proxy_url,
            )
            env_extra.update(cam_env)
            args = [
                exe,
                "--profile", str(user_data_dir),
                "--width", str(self.width),
                "--height", str(self.height),
            ]
            args += list(extra_args or [])
            if url:
                args.append(url)
            if proxy_url:
                env_extra["HTTP_PROXY"] = proxy_url
                env_extra["HTTPS_PROXY"] = proxy_url
                env_extra["ALL_PROXY"] = proxy_url
            return self.launch(args, cwd=download_dir, env_extra=env_extra)

        # Memory-lean, keyring-consistent, zero-CDP native Chromium flags
        args = [
            exe,
            f"--user-data-dir={user_data_dir}",
            "--password-store=basic",
            "--no-first-run",
            "--no-default-browser-check",
            "--hide-crash-restore-bubble",
            f"--window-size={self.width},{self.height}",
            "--window-position=0,0",
            f"--lang={locale or 'en-US'}",
            "--renderer-process-limit=2",
            "--process-per-site",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-sync",
            "--mute-audio",
            "--disk-cache-size=33554432",
            "--media-cache-size=16777216",
            "--disable-features=SpareRendererForSitePerProcess,BackForwardCache,OptimizationHints,MediaRouter,Translate,CalculateNativeWinOcclusion",
        ]
        # Only fall back to /tmp IPC if /dev/shm is critically constrained (<64MB)
        try:
            if Path("/dev/shm").exists():
                st = os.statvfs("/dev/shm")
                if st.f_bavail * st.f_frsize < 64 * 1024 * 1024:
                    args.append("--disable-dev-shm-usage")
        except OSError:
            pass

        if proxy_url:
            args += [
                f"--proxy-server={proxy_url}",
                "--proxy-bypass-list=<-loopback>",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            ]
        args += list(extra_args or [])
        if url:
            args.append(url)
        return self.launch(args, cwd=download_dir, env_extra=env_extra)

    def wait_until_ready(self, timeout: float = 5.0) -> float:
        """Replace blind `time.sleep(4~7)`: return as soon as the first non-uniform browser frame settles."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            with self._frame_lock:
                g = self._cur_grid
            if g and (max(g) - min(g) > 18):
                time.sleep(0.18)
                return time.time() - t0
            time.sleep(0.10)
        return time.time() - t0

    # -- observation --------------------------------------------------------
    def _sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds) / self.speed)

    def grab(self, *, fmt: str = "jpeg", quality: int = 78, max_width: int | None = None) -> bytes:
        import mss
        sct_kw: dict[str, Any] = {}
        if self._display_name:
            sct_kw["display"] = self._display_name
        try:
            sct_ctx = mss.mss(**sct_kw)
        except TypeError:
            sct_ctx = mss.mss()
        with sct_ctx as sct:
            shot = sct.grab({"left": 0, "top": 0, "width": self.width, "height": self.height})
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        if fmt == "jpeg":
            return prepare_planner_jpeg(img, max_width=max_width or self.width, quality=quality)
        if max_width and img.width > max_width:
            sc = max_width / float(img.width)
            img = img.resize((max_width, max(1, int(img.height * sc))), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="PNG", compress_level=1)
        return buf.getvalue()

    def window_titles(self) -> list[str]:
        if self.xd is None:
            return []
        out: list[str] = []
        with self._x_lock:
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

    # -- X11 hardware cursor shape sensing (0-Token anti-blind-typing) ------
    def _ensure_xfixes(self) -> bool:
        if self._c_dpy:
            return True
        if self._xfixes_init_tried or not self._display_name:
            return False
        self._xfixes_init_tried = True
        try:
            x11_name = ctypes.util.find_library("X11") or "libX11.so.6"
            xf_name = ctypes.util.find_library("Xfixes") or "libXfixes.so.3"
            xlib = ctypes.CDLL(x11_name)
            xfixes = ctypes.CDLL(xf_name)
            xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
            xlib.XOpenDisplay.restype = ctypes.c_void_p
            xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
            xlib.XCloseDisplay.restype = ctypes.c_int
            xlib.XFree.argtypes = [ctypes.c_void_p]
            xlib.XFree.restype = ctypes.c_int
            xfixes.XFixesGetCursorImage.argtypes = [ctypes.c_void_p]
            xfixes.XFixesGetCursorImage.restype = ctypes.POINTER(_XFixesCursorImage)

            dpy = xlib.XOpenDisplay(self._display_name.encode("utf-8"))
            if not dpy:
                return False
            self._xlib_c = xlib
            self._xfixes_c = xfixes
            self._c_dpy = ctypes.c_void_p(dpy)
            self.cursor_focus_verify = True
            return True
        except Exception:  # noqa: BLE001
            self._c_dpy = None
            return False

    def _close_xfixes(self) -> None:
        if self._c_dpy and self._xlib_c is not None:
            try:
                self._xlib_c.XCloseDisplay(self._c_dpy)
            except Exception:  # noqa: BLE001
                pass
        self._c_dpy = None

    def cursor_shape(self) -> str:
        """Read hardware X11 cursor shape (`arrow | ibeam | hand | wait`) in <0.1ms and 0 Tokens."""
        with self._x_lock:
            if not self._ensure_xfixes() or not self._c_dpy:
                return "arrow"
            ptr = None
            try:
                ptr = self._xfixes_c.XFixesGetCursorImage(self._c_dpy)
                if not ptr:
                    return "arrow"
                ci = ptr.contents
                named = normalize_cursor_shape(ci.name)
                if named:
                    return named
                return classify_cursor_bitmap(int(ci.width), int(ci.height), ci.pixels)
            except Exception:  # noqa: BLE001
                return "arrow"
            finally:
                if ptr and self._xlib_c is not None:
                    try:
                        self._xlib_c.XFree(ctypes.cast(ptr, ctypes.c_void_p))
                    except Exception:  # noqa: BLE001
                        pass

    # -- X11 clipboard bidirectional bridge (zero-CDP Chinese input & URL extraction) --
    def write_clipboard(self, text: str) -> bool:
        self._mem_clipboard = str(text)
        if not self._display_name:
            return True
        for cmd in (["xclip", "-selection", "clipboard", "-i"], ["xsel", "--clipboard", "--input"]):
            if shutil.which(cmd[0]):
                try:
                    subprocess.run(
                        cmd,
                        input=text.encode("utf-8"),
                        env=self.env(),
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=2.0,
                        check=True,
                    )
                    return True
                except Exception:  # noqa: BLE001
                    continue
        return False

    def read_clipboard(self) -> str:
        if self._display_name:
            for cmd in (["xclip", "-selection", "clipboard", "-o"], ["xsel", "--clipboard", "--output"]):
                if shutil.which(cmd[0]):
                    try:
                        r = subprocess.run(
                            cmd,
                            env=self.env(),
                            stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,
                            timeout=2.0,
                            check=True,
                        )
                        val = r.stdout.decode("utf-8", "ignore")
                        self._mem_clipboard = val
                        return val
                    except Exception:  # noqa: BLE001
                        continue
        return self._mem_clipboard

    # -- physical kinematics XTEST pointer & keyboard -----------------------
    def _flush(self) -> None:
        if self.xd is not None:
            with self._x_lock:
                self.xd.flush()

    def _sync(self) -> None:
        if self.xd is not None:
            with self._x_lock:
                self.xd.sync()

    def _emit_motion(self, x: float, y: float, *, sync: bool = False) -> None:
        if self.xd is None:
            return
        X, _, _, xtest = _load_xlib()
        cx = max(0, min(self.width - 1, int(round(x))))
        cy = max(0, min(self.height - 1, int(round(y))))
        with self._x_lock:
            xtest.fake_input(self.xd, X.MotionNotify, x=cx, y=cy)
            if sync:
                self.xd.sync()
            else:
                self.xd.flush()

    def move_to(self, x: float, y: float, duration: float | None = None) -> list[tuple[float, float, float]]:
        pts = plan_mouse_trajectory(self._x, self._y, x, y, rng=self.rng, duration=duration)
        for idx, (px, py, dt) in enumerate(pts):
            self._emit_motion(px, py, sync=(idx == len(pts) - 1 or idx % 5 == 0))
            self._sleep(dt)
        self._x, self._y = float(x), float(y)
        return pts

    def replay_pointer_trace(self, trace: list[dict[str, float]], *, button: int = 1) -> None:
        """Smoothly replay human slider-drag `(x, y, dt_ms, state)` trace captured on the rescue page."""
        if not trace or self.xd is None:
            return
        X, _, _, xtest = _load_xlib()
        with self._x_lock:
            pressed = False
            try:
                for pt in trace[:600]:
                    px = max(0, min(self.width - 1, int(round(float(pt.get("x", self._x))))))
                    py = max(0, min(self.height - 1, int(round(float(pt.get("y", self._y))))))
                    dt_s = max(0.002, min(0.25, float(pt.get("dt_ms", 12.0)) / 1000.0))
                    ev = str(pt.get("ev", "move"))
                    xtest.fake_input(self.xd, X.MotionNotify, x=px, y=py)
                    self._x, self._y = float(px), float(py)
                    if ev == "down" and not pressed:
                        self.xd.flush()
                        time.sleep(0.015)
                        xtest.fake_input(self.xd, X.ButtonPress, button)
                        pressed = True
                    elif ev == "up" and pressed:
                        xtest.fake_input(self.xd, X.ButtonRelease, button)
                        pressed = False
                    self.xd.flush()
                    time.sleep(dt_s)
            finally:
                if pressed:
                    xtest.fake_input(self.xd, X.ButtonRelease, button)
                self.xd.sync()

    def _lognormal_dwell(self, median_s: float = 0.082, sigma: float = 0.28,
                         lo: float = 0.048, hi: float = 0.145) -> float:
        val = math.exp(math.log(median_s) + self.rng.gauss(0.0, sigma))
        return max(lo, min(hi, val))

    def click(self, x: float, y: float, *, button: int = 1, clicks: int = 1) -> None:
        if self.allowed_apps is not None and self.xd is not None:
            app = self.app_at(x, y)
            if app is None or app.lower() not in self.allowed_apps:
                raise PermissionError(f"app not allowed at ({x},{y}): {app!r}")
        with self._x_lock:
            self.move_to(x, y)
            if self.xd is None:
                return
            X, _, _, xtest = _load_xlib()
            for c_idx in range(clicks):
                self._sleep(self.rng.uniform(0.028, 0.11))
                xtest.fake_input(self.xd, X.ButtonPress, button)
                self._sync()
                dwell = self._lognormal_dwell(0.085, 0.25, 0.052, 0.140)
                if self.rng.random() < 0.20:
                    self._sleep(dwell * 0.5)
                    self._emit_motion(x + self.rng.choice((-1, 1)), y + self.rng.choice((-1, 0, 1)))
                    self._sleep(dwell * 0.5)
                else:
                    self._sleep(dwell)
                xtest.fake_input(self.xd, X.ButtonRelease, button)
                self._sync()
                if c_idx + 1 < clicks:
                    self._sleep(self.rng.uniform(0.065, 0.135))

    def click_box(self, box: dict[str, float] | list[float], *, button: int = 1,
                  clicks: int = 1) -> tuple[float, float]:
        """Click inside `box` using truncated 2D Gaussian sampling instead of dead geometric center."""
        px, py = sample_box_point(box, self.width, self.height, rng=self.rng)
        self.click(px, py, button=button, clicks=clicks)
        return px, py

    def double_click(self, x: float, y: float, *, button: int = 1) -> None:
        self.click(x, y, button=button, clicks=2)

    def scroll(self, dy: float, x: float | None = None, y: float | None = None) -> None:
        if x is None:
            x = self.width * self.rng.uniform(0.38, 0.64)
        if y is None:
            y = self.height * self.rng.uniform(0.36, 0.66)
        with self._x_lock:
            self.move_to(x, y)
            if self.xd is None:
                return
            X, _, _, xtest = _load_xlib()
            button = 5 if dy > 0 else 4
            remaining = abs(float(dy))
            while remaining > 1:
                step = min(remaining, self.rng.uniform(75, 165))
                n = max(1, int(round(step / 100)))
                for _ in range(n):
                    xtest.fake_input(self.xd, X.ButtonPress, button)
                    xtest.fake_input(self.xd, X.ButtonRelease, button)
                    self._flush()
                    self._sleep(self.rng.uniform(0.025, 0.085))
                self._sync()
                remaining -= step
                self._sleep(self.rng.uniform(0.045, 0.16))

    # -- keyboard (with Unicode dynamic mapping + clipboard dual-mode) ------
    @staticmethod
    def _unicode_keysym(ch: str) -> int:
        cp = ord(ch)
        if 0x20 <= cp <= 0x7E or 0xA0 <= cp <= 0xFF:
            return cp
        return 0x01000000 | cp

    def _keysym_for_name(self, name: str) -> int:
        _, XK, _, _ = _load_xlib()
        low = name.lower()
        if low in _KEYS:
            name = _KEYS[low]
        if len(name) == 1:
            return self._unicode_keysym(name)
        ks = XK.string_to_keysym(name)
        if not ks:
            raise ValueError(f"unknown key name: {name!r}")
        return ks

    def _keycode_for(self, ks: int) -> tuple[int, bool]:
        with self._x_lock:
            kc = self.xd.keysym_to_keycode(ks)
            if kc:
                if self.xd.keycode_to_keysym(kc, 0) == ks:
                    return kc, False
                if self.xd.keycode_to_keysym(kc, 1) == ks:
                    return kc, True
                return kc, False
            max_kc = int(getattr(getattr(self.xd, "display", None), "info", None) and self.xd.display.info.max_keycode or 255)
            spare_kc = min(_DYNAMIC_KEYCODE, max(8, max_kc - 1))
            self.xd.change_keyboard_mapping(spare_kc, [(ks, ks, ks, ks)])
            self.xd.sync()
            return spare_kc, False

    def _tap(self, kc: int, *, shift: bool = False) -> None:
        if self.xd is None:
            return
        X, XK, _, xtest = _load_xlib()
        with self._x_lock:
            shift_kc = self.xd.keysym_to_keycode(XK.XK_Shift_L) if shift else 0
            if shift:
                xtest.fake_input(self.xd, X.KeyPress, shift_kc)
                self._flush()
                self._sleep(self.rng.uniform(0.012, 0.028))
            xtest.fake_input(self.xd, X.KeyPress, kc)
            self._sync()
            self._sleep(self._lognormal_dwell(0.072, 0.26, 0.045, 0.130))
            xtest.fake_input(self.xd, X.KeyRelease, kc)
            if shift:
                self._sleep(self.rng.uniform(0.008, 0.022))
                xtest.fake_input(self.xd, X.KeyRelease, shift_kc)
            self._sync()

    def press(self, key: str) -> None:
        if self.xd is None:
            return
        X, XK, _, xtest = _load_xlib()
        with self._x_lock:
            parts = [p.strip() for p in key.split("+") if p.strip()]
            mods = [self._keysym_for_name(_MODS[p.lower()]) for p in parts[:-1] if p.lower() in _MODS]
            main = self._keysym_for_name(parts[-1])
            mod_kcs = [self.xd.keysym_to_keycode(m) for m in mods]
            kc, shift = self._keycode_for(main)
            for mkc in mod_kcs:
                xtest.fake_input(self.xd, X.KeyPress, mkc)
            if shift:
                xtest.fake_input(self.xd, X.KeyPress, self.xd.keysym_to_keycode(XK.XK_Shift_L))
            self._flush()
            self._sleep(self.rng.uniform(0.012, 0.030))
            xtest.fake_input(self.xd, X.KeyPress, kc)
            self._sync()
            self._sleep(self._lognormal_dwell(0.068, 0.24, 0.042, 0.120))
            xtest.fake_input(self.xd, X.KeyRelease, kc)
            if shift:
                xtest.fake_input(self.xd, X.KeyRelease, self.xd.keysym_to_keycode(XK.XK_Shift_L))
            for mkc in reversed(mod_kcs):
                xtest.fake_input(self.xd, X.KeyRelease, mkc)
            self._sync()
            self._sleep(self.rng.uniform(0.025, 0.075))

    def type_text(self, text: str) -> None:
        """Dual-mode human input: never crashes on Chinese, Japanese, Korean, Emoji, or full-width punctuation."""
        if not text:
            return
        is_pure_ascii = all(ord(c) < 128 for c in text)

        # Long copy or CJK/Emoji text -> chunked clipboard paste with natural human reading pauses
        if (not is_pure_ascii or len(text) > 24):
            chunks = _split_paste_chunks(text, max_chunk=72)
            pasted_all = True
            for idx, chunk in enumerate(chunks):
                if self.write_clipboard(chunk) and (self.xd is None or shutil.which("xclip") or shutil.which("xsel")):
                    self.press("ctrl+v")
                    if idx + 1 < len(chunks):
                        self._sleep(self.rng.uniform(0.22, 0.58))
                else:
                    pasted_all = False
                    break
            if pasted_all:
                return

        if self.xd is None:
            self._mem_clipboard = text
            return

        # Character-by-character physical typing (with dynamic spare keycode fallback for Unicode)
        for ch in text:
            if ch == "\n":
                self.press("enter")
                continue
            if ch == "\t":
                self.press("tab")
                continue
            ks = self._unicode_keysym(ch)
            kc, shift = self._keycode_for(ks)
            self._tap(kc, shift=shift)
            self._sleep(self.rng.uniform(0.038, 0.115))
            if ch in " .,!?，。！？":
                self._sleep(self.rng.uniform(0.06, 0.18))
            elif self.rng.random() < 0.02:
                self._sleep(self.rng.uniform(0.18, 0.45))
