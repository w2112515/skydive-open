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
from .profiles import BLOCKED_DOWNLOAD_EXTENSIONS, quarantine_dangerous_downloads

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

_NON_PROSE_TOKEN_RE = re.compile(r"[/\\{}\[\]<>=$#|~`@^&_]|--|\.[A-Za-z0-9]{2,5}\b")


def is_natural_prose_for_typo(text: str) -> bool:
    """Return True strictly for natural English prose sentences (never paths, CLI, JSON, URLs, or passphrases)."""
    if not text or len(text) < 24 or not all(ord(c) < 128 for c in text):
        return False
    if "@" in text or "://" in text or _NON_PROSE_TOKEN_RE.search(text):
        return False
    alpha_words = re.findall(r"\b[A-Za-z]{2,}\b", text)
    if len(alpha_words) < 4 or text.count(" ") < 3:
        return False
    # Lowercase passphrases (`correct horse battery staple`) lack uppercase & prose punctuation; prose has them.
    if not re.search(r"[A-Z.,!?;:]", text):
        return False
    return True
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


def _is_python_cli_wrapper(path_str: str) -> bool:
    """Return True if `path_str` is the PyPI `camoufox.cli` Click installer wrapper rather than the browser."""
    try:
        p = Path(path_str)
        if not p.is_file() or p.stat().st_size > 16384:
            return False
        head = p.read_bytes()[:512]
        return b"camoufox.cli" in head or b"camoucat.cli" in head
    except OSError:
        return False


def find_browser(engine: str = "chromium") -> str:
    eng = (engine or "chromium").lower()
    if eng == "camoufox":
        import glob as _glob

        # 1. Prefer container launcher & compiled engine binaries first
        for name in (
            "camoufox-browser",
            "/opt/camoufox/camou-real-bin",
            "camoucat-bin",
            "camoufox-bin",
        ):
            p = name if (name.startswith("/") and os.path.exists(name)) else shutil.which(name)
            if p and os.access(p, os.X_OK) and not _is_python_cli_wrapper(p):
                return p

        # 2. Check standard `/opt/camoufox` and user cache directories (`~/.cache/camoucat`, `~/.cache/camoufox`)
        home = os.path.expanduser("~")
        for pat in (
            "/opt/camoufox/**/camoucat-bin",
            "/opt/camoufox/**/camoufox-bin",
            f"{home}/.cache/camoucat/**/camoucat-bin",
            f"{home}/.cache/camoufox/**/camoucat-bin",
            f"{home}/.cache/camoufox/**/camoufox-bin",
        ):
            for hit in sorted(_glob.glob(pat, recursive=True)):
                if os.path.isfile(hit) and os.access(hit, os.X_OK):
                    return hit

        # 3. Fallback PATH names while skipping PyPI `camoufox.cli` Click wrapper
        for name in ("camoucat", "camoufox", "firefox-camoufox", "firefox"):
            p = shutil.which(name)
            if p and not _is_python_cli_wrapper(p):
                return p
        raise RuntimeError("Camoufox/Camoucat binary not found on PATH or cache")
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        p = shutil.which(name)
        if p:
            return p
    raise RuntimeError("no Chrome/Chromium binary found")


def ensure_chromium_clean_prefs(
    user_data_dir: Path | str,
    *,
    download_dir: str | None = "/workspace/media",
) -> None:
    """Suppress Chromium `Save password?`, Notification/Geo/Media permission bubbles, and set silent download dir."""
    default_dir = Path(user_data_dir) / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    prefs_path = default_dir / "Preferences"
    prefs: dict[str, Any] = {}
    if prefs_path.exists():
        try:
            loaded = json.loads(prefs_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(loaded, dict):
                prefs = loaded
        except ValueError:
            prefs = {}
    prefs["credentials_enable_service"] = False
    prefs["credentials_enable_autosignin"] = False
    prof_sec = prefs.get("profile")
    if not isinstance(prof_sec, dict):
        prof_sec = {}
    prof_sec["password_manager_enabled"] = False
    prof_sec["password_manager_leak_detection"] = False
    prof_sec["exit_type"] = "Normal"
    prof_sec["exited_cleanly"] = True
    dcsv = prof_sec.get("default_content_setting_values")
    if not isinstance(dcsv, dict):
        dcsv = {}
    dcsv["notifications"] = 2
    dcsv["geolocation"] = 2
    dcsv["media_stream_mic"] = 2
    dcsv["media_stream_camera"] = 2
    dcsv["automatic_downloads"] = 1
    prof_sec["default_content_setting_values"] = dcsv
    prefs["profile"] = prof_sec

    if download_dir:
        dl_str = str(download_dir)
        dl_sec = prefs.get("download")
        if not isinstance(dl_sec, dict):
            dl_sec = {}
        dl_sec["default_directory"] = dl_str
        dl_sec["prompt_for_download"] = False
        dl_sec["directory_upgrade"] = True
        prefs["download"] = dl_sec
        sf_sec = prefs.get("savefile")
        if not isinstance(sf_sec, dict):
            sf_sec = {}
        sf_sec["default_directory"] = dl_str
        prefs["savefile"] = sf_sec

    af_sec = prefs.get("autofill")
    if not isinstance(af_sec, dict):
        af_sec = {}
    af_sec["profile_enabled"] = False
    af_sec["credit_card_enabled"] = False
    prefs["autofill"] = af_sec
    tr_sec = prefs.get("translate")
    if not isinstance(tr_sec, dict):
        tr_sec = {}
    tr_sec["enabled"] = False
    prefs["translate"] = tr_sec
    prefs_path.write_text(json.dumps(prefs, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def derive_biometric_persona(seed_key: str) -> dict[str, float]:
    """Derive a lifelong per-account human motor persona (consistent within account, diverse across fleet)."""
    import hashlib as _hashlib
    digest = _hashlib.sha256(f"sky-motor-v1::{seed_key}".encode("utf-8")).digest()
    u = [b / 255.0 for b in digest[:8]]
    return {
        "ikd_mean_s": round(0.050 + 0.052 * u[0], 4),      # 50..102ms mean inter-key interval
        "ikd_tau_s": round(0.015 + 0.028 * u[1], 4),       # Ex-Gaussian thinking tail
        "arc_bias": round(-0.32 + 0.64 * u[2], 4),         # Handedness lateral curvature bias
        "typo_prob": round(0.008 + 0.016 * u[3], 4),       # 0.8%..2.4% natural neighbor-key typo + BackSpace
        "read_wpm": round(195.0 + 115.0 * u[4], 1),        # Reading dwell speed
        "scroll_bursts": float(2 + int(u[5] * 2.99)),      # 2..4 damped sub-scroll bursts
        "ascii_type_limit": 280.0,
    }


_MACOS_GPU_POOL = (
    ("Apple Inc.", "Apple M1", 8, 2),
    ("Apple Inc.", "Apple M2", 8, 2),
    ("Apple Inc.", "Apple M2 Pro", 10, 2),
    ("Apple Inc.", "Apple M3", 8, 2),
    ("Apple Inc.", "Apple M3 Pro", 12, 2),
)
_WINDOWS_GPU_POOL = (
    ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)", 8, 1.25),
    ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)", 12, 1),
    ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Direct3D11 vs_5_0 ps_5_0, D3D11)", 16, 1.25),
    ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon(TM) Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)", 8, 1.25),
    ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 770 Direct3D11 vs_5_0 ps_5_0, D3D11)", 12, 1),
)
_LINUX_GPU_POOL = (
    ("Intel", "Mesa Intel(R) UHD Graphics (TGL GT2)", 8, 1),
    ("AMD", "AMD Radeon Graphics (radeonsi, renoir, LLVM 15.0.7, DRM 3.49)", 12, 1),
)


def derive_device_fingerprint(seed_key: str | None, os_fingerprint: str | None = "macos") -> dict[str, Any]:
    """Derive a lifelong per-account hardware/Canvas/Font profile (consistent per account, diverse across fleet)."""
    import hashlib as _hashlib

    os_fp = (os_fingerprint or "macos").lower()
    if os_fp == "windows":
        pool = _WINDOWS_GPU_POOL
        default_idx = 0
    elif os_fp == "linux":
        pool = _LINUX_GPU_POOL
        default_idx = 0
    else:
        os_fp = "macos"
        pool = _MACOS_GPU_POOL
        default_idx = 1  # Apple M2 default when unseeded

    if not seed_key:
        vendor, renderer, cores, dpr = pool[default_idx]
        return {
            "os_fp": os_fp,
            "webgl_vendor": vendor,
            "webgl_renderer": renderer,
            "hardware_concurrency": cores,
            "device_pixel_ratio": dpr,
            "canvas_seed": None,
            "canvas_aa_offset": None,
            "fonts_spacing_seed": None,
            "audio_sample_rate": 48000,
        }

    digest = _hashlib.sha256(f"sky-device-v1::{os_fp}::{seed_key}".encode("utf-8")).digest()
    idx = int.from_bytes(digest[0:2], "big") % len(pool)
    vendor, renderer, cores, dpr = pool[idx]
    canvas_seed = (int.from_bytes(digest[2:6], "big") & 0x7FFFFFFF) or 1337
    canvas_aa_offset = (int.from_bytes(digest[6:8], "big") % 81) - 40  # -40..+40
    fonts_seed = (int.from_bytes(digest[8:12], "big") & 0x7FFFFFFF) or 4242
    audio_sr = 48000 if (digest[12] % 4 != 0) else 44100
    return {
        "os_fp": os_fp,
        "webgl_vendor": vendor,
        "webgl_renderer": renderer,
        "hardware_concurrency": cores,
        "device_pixel_ratio": dpr,
        "canvas_seed": canvas_seed,
        "canvas_aa_offset": canvas_aa_offset,
        "fonts_spacing_seed": fonts_seed,
        "audio_sample_rate": audio_sr,
    }


def configure_camoufox_profile_dir(
    bdir: Path | str,
    *,
    width: int = 1440,
    height: int = 900,
    os_fingerprint: str | None = "macos",
    locale: str | None = "en-US",
    timezone_id: str | None = "America/New_York",
    proxy_url: str | None = None,
    download_dir: str = "/workspace/media",
    persona_seed: str | None = None,
) -> tuple[str, dict[str, str]]:
    """Write Camoufox C++ engine fingerprint JSON + `user.js` proxy/platform prefs and return chunked env vars."""
    bpath = Path(bdir)
    bpath.mkdir(parents=True, exist_ok=True)
    dev = derive_device_fingerprint(persona_seed, os_fingerprint)
    os_fp = dev["os_fp"]
    gecko_ver = os.environ.get("SKY_CAMOUFOX_RV_VERSION", "159.0").strip() or "159.0"
    if os_fp == "windows":
        nav_ua = f"Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:{gecko_ver}) Gecko/20100101 Firefox/{gecko_ver}"
        nav_app_ver = "5.0 (Windows)"
        nav_platform = "Win32"
        nav_oscpu = "Windows NT 10.0; Win64; x64"
    elif os_fp == "linux":
        nav_ua = f"Mozilla/5.0 (X11; Linux x86_64; rv:{gecko_ver}) Gecko/20100101 Firefox/{gecko_ver}"
        nav_app_ver = "5.0 (X11)"
        nav_platform = "Linux x86_64"
        nav_oscpu = "Linux x86_64"
    else:
        nav_ua = f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:{gecko_ver}) Gecko/20100101 Firefox/{gecko_ver}"
        nav_app_ver = "5.0 (Macintosh)"
        nav_platform = "MacIntel"
        nav_oscpu = "Intel Mac OS X 10.15"

    webgl_vendor = dev["webgl_vendor"]
    webgl_renderer = dev["webgl_renderer"]

    loc = locale or "en-US"
    lang_primary = loc.split("-")[0]
    cam_config: dict[str, Any] = {
        "navigator.userAgent": nav_ua,
        "headers.User-Agent": nav_ua,
        "navigator.appVersion": nav_app_ver,
        "navigator.platform": nav_platform,
        "navigator.oscpu": nav_oscpu,
        "navigator.language": loc,
        "headers.Accept-Language": f"{loc},{lang_primary};q=0.9",
        "navigator.hardwareConcurrency": int(dev["hardware_concurrency"]),
        "screen.width": int(width),
        "screen.height": int(height),
        "screen.availWidth": int(width),
        "screen.availHeight": max(400, int(height) - 28),
        "window.outerWidth": int(width),
        "window.outerHeight": int(height),
        "window.devicePixelRatio": dev["device_pixel_ratio"],
        "webGl:vendor": webgl_vendor,
        "webGl:renderer": webgl_renderer,
        "webgl:vendor": webgl_vendor,
        "webgl:renderer": webgl_renderer,
        "AudioContext:sampleRate": int(dev["audio_sample_rate"]),
        "voices:speechd": False,
        "mediaDevices:enabled": True,
        "mediaDevices:webcams": 1,
        "mediaDevices:micros": 1,
        "mediaDevices:speakers": 1,
        "locale:language": lang_primary,
        "locale:region": (loc.split("-")[1] if "-" in loc else "US"),
        "timezone": timezone_id or "America/New_York",
    }
    if dev["canvas_seed"] is not None:
        cam_config["canvas:seed"] = int(dev["canvas_seed"])
        cam_config["canvas:aaOffset"] = int(dev["canvas_aa_offset"])
        cam_config["fonts:spacing_seed"] = int(dev["fonts_spacing_seed"])
    if proxy_url:
        cam_config["webrtc:proxied"] = True
        cam_config["network:ipv4Only"] = True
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
    dl_escaped = (download_dir or "/workspace/media").replace("\\", "\\\\").replace('"', '\\"')
    silent_mime_list = (
        "text/csv,text/plain,application/csv,application/pdf,application/json,"
        "application/zip,application/octet-stream,"
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,"
        "application/vnd.ms-excel,image/png,image/jpeg,image/webp,video/mp4"
    )
    existing_lines.extend([
        f'user_pref("general.useragent.override", "{nav_ua}"); {marker}',
        f'user_pref("general.platform.override", "{nav_platform}"); {marker}',
        f'user_pref("general.oscpu.override", "{nav_oscpu}"); {marker}',
        f'user_pref("privacy.resistFingerprinting", false); {marker}',
        f'user_pref("webgl.disabled", false); {marker}',
        f'user_pref("webgl.force-enabled", true); {marker}',
        f'user_pref("gfx.x11-egl.force-disabled", true); {marker}',
        f'user_pref("network.manage-offline-status", false); {marker}',
        f'user_pref("network.offline-mirrors-connectivity", false); {marker}',
        f'user_pref("media.webspeech.synth.dont_notify_on_error", true); {marker}',
        f'user_pref("signon.rememberSignons", false); {marker}',
        f'user_pref("signon.generation.enabled", false); {marker}',
        f'user_pref("signon.autofillForms", false); {marker}',
        f'user_pref("browser.formfill.enable", false); {marker}',
        f'user_pref("media.gmp-gmpopenh264.autoupdate", false); {marker}',
        f'user_pref("media.gmp-manager.updateEnabled", false); {marker}',
        f'user_pref("extensions.getAddons.cache.enabled", false); {marker}',
        f'user_pref("app.update.auto", false); {marker}',
        f'user_pref("browser.download.folderList", 2); {marker}',
        f'user_pref("browser.download.dir", "{dl_escaped}"); {marker}',
        f'user_pref("browser.download.useDownloadDir", true); {marker}',
        f'user_pref("browser.download.manager.showWhenStarting", false); {marker}',
        f'user_pref("browser.download.alwaysOpenPanel", false); {marker}',
        f'user_pref("browser.helperApps.neverAsk.saveToDisk", "{silent_mime_list}"); {marker}',
        f'user_pref("permissions.default.desktop-notification", 0); {marker}',
        f'user_pref("dom.webnotifications.requireuserinteraction", true); {marker}',
        f'user_pref("permissions.default.geo", 2); {marker}',
        f'user_pref("permissions.default.camera", 2); {marker}',
        f'user_pref("permissions.default.microphone", 2); {marker}',
        f'user_pref("browser.tabs.closeWindowWithLastTab", false); {marker}',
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

    # Seed valid Gecko profile files (`times.json` + `prefs.js`) so Camoucat/Firefox never pops `Profile Missing`
    times_p = bpath / "times.json"
    if not times_p.exists():
        times_p.write_text(json.dumps({"created": int(time.time() * 1000), "firstUse": None}) + "\n", encoding="utf-8")
    prefs_p = bpath / "prefs.js"
    if not prefs_p.exists():
        prefs_p.write_text(
            'user_pref("browser.shell.checkDefaultBrowser", false);\n'
            'user_pref("toolkit.startup.max_resumed_crashes", -1);\n'
            'user_pref("browser.sessionstore.resume_from_crash", false);\n'
            'user_pref("signon.rememberSignons", false);\n'
            'user_pref("datareporting.policy.dataSubmissionEnabled", false);\n',
            encoding="utf-8",
        )

    env_map: dict[str, str] = {
        "CAMOU_CONFIG": cfg_json,
        "CAMOUFOX_CONFIG": cfg_json,
        "SKY_OS_FINGERPRINT": os_fp,
        "MOZ_LEGACY_PROFILES": "1",
    }
    step = 2047
    for idx, off in enumerate(range(0, len(cfg_json), step), 1):
        chunk = cfg_json[off:off + step]
        env_map[f"CAMOU_CONFIG_{idx}"] = chunk
        env_map[f"CAMOUFOX_CONFIG_{idx}"] = chunk
    return cfg_json, env_map


def clean_singleton_locks(user_data_dir: str | Path) -> list[str]:
    """Remove stale Chromium/Firefox singleton lock files left by dead or cross-container PIDs."""
    root = Path(user_data_dir)
    if not root.exists():
        return []
    removed: list[str] = []
    if hasattr(os, "uname"):
        my_host = os.uname().nodename
    else:
        import platform as _platform
        my_host = _platform.node()
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket", ".parentlock", "parent.lock", "lock"):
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


_QWERTY_NEIGHBORS: dict[str, str] = {
    "a": "sqz", "b": "vghn", "c": "xdfv", "d": "serfcx", "e": "wsdr",
    "f": "drtgvc", "g": "ftyhbv", "h": "gyujnb", "i": "ujko", "j": "huikmn",
    "k": "jiolm", "l": "kop", "m": "njk", "n": "bhjm", "o": "iklp",
    "p": "ol", "q": "wa", "r": "edft", "s": "awedxz", "t": "rfgy",
    "u": "yhji", "v": "cfgb", "w": "qase", "x": "zsdc", "y": "tghu", "z": "asx",
}
_LEFT_HAND_CHARS = frozenset("qwertasdfgzxcvb12345")


def _split_paste_chunks(text: str, max_chunk: int = 36) -> list[str]:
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
                 manage_xvfb: bool = True,
                 persona_seed: str | None = None):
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
        self.persona_seed = persona_seed
        self.persona = derive_biometric_persona(persona_seed or str(seed or display or "default"))
        self.speed = max(0.05, float(speed))
        self._x = self.width * 0.5
        self._y = self.height * 0.5
        self._last_click_ts: float = 0.0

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
        self._last_wait_status: str = "no_change"
        self._frame_lock = threading.Lock()
        self._change_cond = threading.Condition(self._frame_lock)
        self._cap_stats: dict[str, Any] = {
            "frames": 0, "changes": 0, "png_encodes_in_loop": 0, "masked_cells": 0, "interval": 0.0,
        }
        self._esc2_event: threading.Event | None = None
        self._mem_clipboard: str = ""
        self._secret_type_count: int = 0
        self._xlib_c: Any = None
        self._xfixes_c: Any = None
        self._c_dpy: ctypes.c_void_p | None = None
        self._xfixes_init_tried: bool = False
        self.cursor_focus_verify: bool = False
        self.media_dir: Path | None = None
        self.container_media_dir: str = "/workspace/media"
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
        self._ensure_xfixes()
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

        disp_sock: str | None = None
        if self._display_name and self._display_name.startswith(":"):
            dnum = self._display_name[1:].split(".", 1)[0]
            if dnum.isdigit():
                disp_sock = f"/tmp/.X11-unix/X{dnum}"

        with sct_ctx as sct:
            region = {"left": 0, "top": 0, "width": self.width, "height": self.height}
            while self._cap_stop is not None and not self._cap_stop.is_set():
                if disp_sock and not os.path.exists(disp_sock):
                    break
                t0 = time.time()
                try:
                    shot = sct.grab(region)
                    self._ingest_raw_frame(shot.bgra, shot.size, min_ratio)
                except Exception:  # noqa: BLE001
                    if disp_sock and not os.path.exists(disp_sock):
                        break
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

    def last_wait_status(self) -> str:
        """Return tri-state outcome of the most recent `wait_for_change`: `confirmed | animating | no_change`."""
        return self._last_wait_status

    def wait_for_change(
        self,
        *,
        timeout: float = 5.0,
        since: int | None = None,
        min_ratio: float = 0.001,
        settle: float = 0.24,
        fast_focus: bool = False,
        nochange_timeout: float | None = None,
        fmt: str = "jpeg",
    ) -> tuple[bytes, bool, float]:
        """Adaptive spindle settle waiter with tri-state status (`confirmed | animating | no_change`).

        - `fast_focus=True` (text-input click): caps wait at 0.32s and treats focus acquisition as changed
          so 1px cursor blinks never stall 8 seconds or wipe batched actions!
        - `nochange_timeout`: optional early-exit cap when zero visual change has started yet, while still
          granting full `timeout` to settle once a transition begins.
        - Dynamic ad/video carousels are masked out by `self._flicker_mask`, preventing infinite non-quiet stalls.
        """
        eff_timeout = min(timeout, 0.32) if fast_focus else max(0.05, float(timeout))
        eff_nochange = (
            eff_timeout
            if nochange_timeout is None
            else max(0.05, min(eff_timeout, float(nochange_timeout)))
        )
        if self._cap_thread is None:
            from .pixels import wait_for_change as poll
            before = self.get_frame(fmt=fmt)
            fr, chg, w_s = poll(self, before, timeout=eff_nochange, min_ratio=min_ratio, fmt=fmt)
            eff_chg = True if fast_focus else chg
            self._last_wait_status = "confirmed" if eff_chg else "no_change"
            return fr, eff_chg, w_s

        t0 = time.time()
        base = self._change_seq if since is None else since
        wait_status = "no_change"
        with self._change_cond:
            while self._change_seq <= base:
                remaining = eff_nochange - (time.time() - t0)
                if remaining <= 0:
                    chg = True if fast_focus else False
                    wait_status = "confirmed" if fast_focus else "no_change"
                    break
                self._change_cond.wait(min(remaining, 0.25))
            else:
                chg = True
                wait_status = "confirmed"
                last = self._change_seq
                quiet_started = time.time()
                while True:
                    now = time.time()
                    if now - quiet_started >= settle:
                        wait_status = "confirmed"
                        break
                    if now - t0 >= eff_timeout:
                        wait_status = "confirmed" if fast_focus else "animating"
                        break
                    self._change_cond.wait(min(0.05, eff_timeout - (now - t0), settle - (now - quiet_started)))
                    if self._change_seq != last:
                        last = self._change_seq
                        quiet_started = time.time()
        self._last_wait_status = wait_status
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

    def graceful_close_windows(self, *, timeout_s: float = 2.2) -> None:
        """Send WM_DELETE_WINDOW and wait for viewable X11 browser windows to drain so SQLite WAL flushes cleanly."""
        if self.xd is None:
            return
        X, _, _, _ = _load_xlib()
        with self._x_lock:
            try:
                from Xlib.protocol import event as xevent
                wm_protocols = self.xd.intern_atom("WM_PROTOCOLS")
                wm_delete = self.xd.intern_atom("WM_DELETE_WINDOW")
                sent_any = False
                for w in self.xd.screen().root.query_tree().children:
                    try:
                        if w.get_attributes().map_state != X.IsViewable:
                            continue
                        g = w.get_geometry()
                        if g.width < 40 or g.height < 40:
                            continue
                        ev = xevent.ClientMessage(
                            window=w,
                            client_type=wm_protocols,
                            data=(32, [wm_delete, X.CurrentTime, 0, 0, 0]),
                        )
                        w.send_event(ev, event_mask=X.NoEventMask)
                        sent_any = True
                    except Exception:  # noqa: BLE001
                        continue
                self.xd.flush()
            except Exception:  # noqa: BLE001
                return

        if not sent_any:
            return
        deadline = time.time() + max(0.25, float(timeout_s))
        while time.time() < deadline:
            remaining_viewable = 0
            with self._x_lock:
                try:
                    for w in self.xd.screen().root.query_tree().children:
                        try:
                            if w.get_attributes().map_state == X.IsViewable:
                                g = w.get_geometry()
                                if g.width >= 40 and g.height >= 40:
                                    remaining_viewable += 1
                        except Exception:  # noqa: BLE001
                            continue
                except Exception:  # noqa: BLE001
                    break
            if remaining_viewable == 0:
                time.sleep(0.10)
                return
            time.sleep(0.08)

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
        if self.media_dir is not None:
            quarantine_dangerous_downloads(self.media_dir)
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
        self.expect_visual_jump(5.0)

        proxy_url = proxy
        if proxy and ("@" in proxy or proxy.lower().startswith(("socks5://", "socks5h://"))):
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
            self.media_dir = Path(download_dir)
            self.media_dir.mkdir(parents=True, exist_ok=True)
            self.container_media_dir = str(download_dir)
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
                download_dir=str(download_dir or "/workspace/media"),
                persona_seed=self.persona_seed,
            )
            env_extra.update(cam_env)
            args = [
                exe,
                "-no-remote",
                "-profile", str(user_data_dir),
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

        # Memory-lean, keyring-consistent, save-password-bubble-free, zero-CDP native Chromium flags
        ensure_chromium_clean_prefs(user_data_dir, download_dir=str(download_dir or "/workspace/media"))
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
        """Replace blind `time.sleep(4~7)`: return once initial browser frame settles and clear startup jump latch."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            with self._frame_lock:
                g = self._cur_grid
            if g and (max(g) - min(g) > 18):
                time.sleep(0.18)
                self.abrupt_overlay_detected(clear=True)
                return time.time() - t0
            time.sleep(0.10)
        self.abrupt_overlay_detected(clear=True)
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
        """Return viewable top-level window titles ordered with `_NET_ACTIVE_WINDOW` first, then top-to-bottom Z-order."""
        if self.xd is None:
            return []
        X, _, _, _ = _load_xlib()
        out: list[str] = []
        seen_ids: set[int] = set()
        with self._x_lock:
            try:
                root = self.xd.screen().root
                net_name_atom = self.xd.intern_atom("_NET_WM_NAME")
                net_active_atom = self.xd.intern_atom("_NET_ACTIVE_WINDOW")
                utf8 = self.xd.intern_atom("UTF8_STRING")

                def _title_for_win(win_obj: Any, *, check_viewable: bool = True) -> str | None:
                    try:
                        if check_viewable:
                            if win_obj.get_attributes().map_state != X.IsViewable:
                                return None
                            geom = win_obj.get_geometry()
                            if geom.width < 40 or geom.height < 40:
                                return None
                    except Exception:  # noqa: BLE001
                        if check_viewable:
                            return None
                    name = None
                    try:
                        prop = win_obj.get_full_property(net_name_atom, utf8)
                        if prop and prop.value:
                            name = bytes(prop.value).decode("utf-8", "ignore")
                    except Exception:  # noqa: BLE001
                        pass
                    if not name:
                        try:
                            name = win_obj.get_wm_name()
                        except Exception:  # noqa: BLE001
                            name = None
                    if isinstance(name, bytes):
                        name = name.decode("utf-8", "ignore")
                    s = str(name or "").strip()
                    return s or None

                # 1. Foreground `_NET_ACTIVE_WINDOW` first (e.g. Openbox focused file dialog / OAuth popup)
                try:
                    act_prop = root.get_full_property(net_active_atom, X.AnyPropertyType)
                    if act_prop and act_prop.value and int(act_prop.value[0]) > 0:
                        act_id = int(act_prop.value[0])
                        act_win = self.xd.create_resource_object("window", act_id)
                        act_title = _title_for_win(act_win, check_viewable=False)
                        if act_title:
                            out.append(act_title)
                            seen_ids.add(act_id)
                except Exception:  # noqa: BLE001
                    pass

                # 2. Remaining viewable >=40x40 windows in top-to-bottom stacking order (`reversed(children)`)
                for w in reversed(list(root.query_tree().children)):
                    if getattr(w, "id", None) in seen_ids:
                        continue
                    t_str = _title_for_win(w, check_viewable=True)
                    if t_str:
                        out.append(t_str)
                        if getattr(w, "id", None) is not None:
                            seen_ids.add(int(w.id))
            except Exception:  # noqa: BLE001
                pass
        return out

    def active_window_id(self) -> int | None:
        """Return the X11 `_NET_ACTIVE_WINDOW` ID in <0.2ms (detects popup/dialog focus theft)."""
        if self.xd is None:
            return None
        X, _, _, _ = _load_xlib()
        with self._x_lock:
            try:
                root = self.xd.screen().root
                net_active_atom = self.xd.intern_atom("_NET_ACTIVE_WINDOW")
                act_prop = root.get_full_property(net_active_atom, X.AnyPropertyType)
                if act_prop and act_prop.value and int(act_prop.value[0]) > 0:
                    return int(act_prop.value[0])
            except Exception:  # noqa: BLE001
                pass
        return None

    # -- X11 hardware cursor shape sensing (0-Token anti-blind-typing) ------
    def _ensure_xfixes(self) -> bool:
        """Initialize pure-Python python-xlib XFixes extension (never uses C libX11 that calls exit(1) on XIO)."""
        if self._xfixes_c is True:
            return self.xd is not None
        if self._xfixes_init_tried or self.xd is None:
            return False
        self._xfixes_init_tried = True
        try:
            from Xlib.ext import xfixes as _xf  # noqa: F401
            if not self.xd.has_extension("XFIXES"):
                return False
            self.xd.xfixes_query_version()
            self._xfixes_c = True
            self.cursor_focus_verify = True
            return True
        except Exception:  # noqa: BLE001
            self._xfixes_c = None
            return False

    def _close_xfixes(self) -> None:
        self._c_dpy = None
        self._xfixes_c = None

    def cursor_shape(self) -> str:
        """Read hardware X11 cursor shape (`arrow | ibeam | hand | wait`) in <0.5ms via pure-Python python-xlib."""
        with self._x_lock:
            if not self._ensure_xfixes() or self.xd is None:
                return "arrow"
            try:
                ci = self.xd.xfixes_get_cursor_image(self.xd.screen().root)
                if ci is None:
                    return "arrow"
                named = normalize_cursor_shape(getattr(ci, "name", None))
                if named:
                    return named
                pixels = getattr(ci, "cursor_image", None)
                return classify_cursor_bitmap(int(ci.width), int(ci.height), pixels)
            except Exception:  # noqa: BLE001
                return "arrow"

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
        bias = float(self.persona.get("arc_bias", 0.0))
        dx, dy = float(x) - self._x, float(y) - self._y
        dist = math.hypot(dx, dy)
        if dist > 24.0 and abs(bias) > 0.02 and len(pts) > 3:
            nx, ny = -dy / dist, dx / dist
            n_pts = len(pts)
            biased_pts: list[tuple[float, float, float]] = []
            for idx, (px, py, dt) in enumerate(pts):
                env = math.sin(math.pi * idx / max(1, n_pts - 1))
                off = bias * min(18.0, dist * 0.045) * env
                bx = max(0.0, min(self.width - 1.0, px + nx * off)) if idx < n_pts - 1 else px
                by = max(0.0, min(self.height - 1.0, py + ny * off)) if idx < n_pts - 1 else py
                biased_pts.append((bx, by, dt))
            pts = biased_pts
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

    def _check_allowed_app(self, x: float, y: float) -> None:
        if self.allowed_apps is not None and self.xd is not None:
            app = self.app_at(x, y)
            if app is None or app.lower() not in self.allowed_apps:
                raise PermissionError(f"app not allowed at ({x},{y}): {app!r}")

    def hover(self, x: float, y: float) -> None:
        """Minimum-Jerk arc move + human hover dwell (`0.18..0.34s`) without clicking (reveals hover menus/tooltips)."""
        self._check_allowed_app(x, y)
        with self._x_lock:
            self.move_to(x, y)
            dwell = self.rng.uniform(0.18, 0.34)
            if self.xd is not None and self.rng.random() < 0.35:
                self._sleep(dwell * 0.55)
                jx = max(0.0, min(self.width - 1.0, float(x) + self.rng.uniform(-0.8, 0.8)))
                jy = max(0.0, min(self.height - 1.0, float(y) + self.rng.uniform(-0.8, 0.8)))
                self._emit_motion(jx, jy, sync=True)
                self._sleep(dwell * 0.45)
            else:
                self._sleep(dwell)

    def hover_box(self, box_01: dict[str, float] | list[float]) -> tuple[float, float]:
        px, py = sample_box_point(box_01, self.width, self.height, rng=self.rng)
        self.hover(px, py)
        return px, py

    def click(self, x: float, y: float, *, button: int = 1, clicks: int = 1) -> None:
        self._check_allowed_app(x, y)
        with self._x_lock:
            self.move_to(x, y)
            if self.xd is None:
                return
            X, _, _, xtest = _load_xlib()
            n_clicks = max(1, int(clicks))
            cur_x, cur_y = float(x), float(y)
            for c_idx in range(n_clicks):
                if c_idx == 0:
                    self._sleep(self.rng.uniform(0.028, 0.10))
                else:
                    # Natural <=1.5px micro-jitter between multi-click strikes
                    ang = self.rng.uniform(0.0, 2.0 * math.pi)
                    rad = self.rng.uniform(0.0, 1.45)
                    cur_x = max(0.0, min(self.width - 1.0, float(x) + math.cos(ang) * rad))
                    cur_y = max(0.0, min(self.height - 1.0, float(y) + math.sin(ang) * rad))
                    self._emit_motion(cur_x, cur_y, sync=True)
                    self._x, self._y = cur_x, cur_y
                xtest.fake_input(self.xd, X.ButtonPress, button)
                self._sync()
                dwell = self._lognormal_dwell(0.082, 0.24, 0.050, 0.135)
                if self.rng.random() < 0.20:
                    self._sleep(dwell * 0.5)
                    self._emit_motion(cur_x + self.rng.choice((-1, 1)), cur_y + self.rng.choice((-1, 0, 1)))
                    self._sleep(dwell * 0.5)
                else:
                    self._sleep(dwell)
                xtest.fake_input(self.xd, X.ButtonRelease, button)
                self._sync()
                self._last_click_ts = time.time()
                if c_idx + 1 < n_clicks:
                    # Natural human double-click cadence: 0.075..0.125s release-to-press interval
                    self._sleep(self.rng.uniform(0.075, 0.125))

    def click_box(self, box: dict[str, float] | list[float], *, button: int = 1,
                  clicks: int = 1) -> tuple[float, float]:
        """Click inside `box` using truncated 2D Gaussian sampling instead of dead geometric center."""
        px, py = sample_box_point(box, self.width, self.height, rng=self.rng)
        self.click(px, py, button=button, clicks=clicks)
        return px, py

    def double_click(self, x: float, y: float, *, button: int = 1) -> None:
        self.click(x, y, button=button, clicks=2)

    def double_click_box(self, box_01: dict[str, float] | list[float], *, button: int = 1) -> tuple[float, float]:
        px, py = sample_box_point(box_01, self.width, self.height, rng=self.rng)
        self.double_click(px, py, button=button)
        return px, py

    def right_click(self, x: float, y: float) -> None:
        self.click(x, y, button=3, clicks=1)

    def right_click_box(self, box_01: dict[str, float] | list[float]) -> tuple[float, float]:
        px, py = sample_box_point(box_01, self.width, self.height, rng=self.rng)
        self.right_click(px, py)
        return px, py

    def drag(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        duration: float | None = None,
        button: int = 1,
    ) -> None:
        """Human drag: move to `(x1,y1)` -> press -> `0.08..0.15s` grab dwell -> Minimum-Jerk arc to `(x2,y2)` -> `0.06..0.12s` settle -> release."""
        self._check_allowed_app(x1, y1)
        self._check_allowed_app(x2, y2)
        dist = math.hypot(float(x2) - float(x1), float(y2) - float(y1))
        drag_dur = (
            duration
            if duration is not None
            else min(1.45, max(0.14, 0.10 + 0.115 * math.log2(1.0 + dist / 16.0)))
        )
        with self._x_lock:
            self.move_to(x1, y1)
            if self.xd is None:
                self._sleep(self.rng.uniform(0.08, 0.15))
                self.move_to(x2, y2, duration=drag_dur)
                self._sleep(self.rng.uniform(0.06, 0.12))
                return
            X, _, _, xtest = _load_xlib()
            pressed = False
            try:
                self._sleep(self.rng.uniform(0.025, 0.075))
                xtest.fake_input(self.xd, X.ButtonPress, button)
                self._sync()
                pressed = True
                # Human grab dwell before starting drag trajectory
                self._sleep(self.rng.uniform(0.08, 0.15))
                self.move_to(x2, y2, duration=drag_dur)
                # Release settle dwell at destination before lifting finger
                self._sleep(self.rng.uniform(0.06, 0.12))
                xtest.fake_input(self.xd, X.ButtonRelease, button)
                self._sync()
                pressed = False
            finally:
                if pressed:
                    xtest.fake_input(self.xd, X.ButtonRelease, button)
                    self._sync()

    def drag_box_to_box(
        self,
        from_box: dict[str, float] | list[float],
        to_box: dict[str, float] | list[float],
        *,
        duration: float | None = None,
    ) -> tuple[tuple[float, float], tuple[float, float]]:
        x1, y1 = sample_box_point(from_box, self.width, self.height, rng=self.rng)
        x2, y2 = sample_box_point(to_box, self.width, self.height, rng=self.rng)
        self.drag(x1, y1, x2, y2, duration=duration)
        return (x1, y1), (x2, y2)

    def _emit_scroll_bursts(self, delta_px: float, *, pos_button: int, neg_button: int) -> None:
        if self.xd is None or abs(float(delta_px)) < 1e-3:
            return
        X, _, _, xtest = _load_xlib()
        button = pos_button if delta_px > 0 else neg_button
        # Damped-inertia scroll decomposition (eliminates fixed uniform step signature)
        total_px = abs(float(delta_px)) * self.rng.uniform(0.92, 1.09)
        n_bursts = max(1, int(self.persona.get("scroll_bursts", 2.0))) if total_px >= 180.0 else 1
        weights = [self.rng.uniform(0.6, 1.4) for _ in range(n_bursts)]
        w_sum = sum(weights) or 1.0
        for b_idx, w_part in enumerate(weights):
            burst_px = total_px * (w_part / w_sum)
            n_clicks = max(1, int(round(burst_px / 95.0)))
            dt_base = self.rng.uniform(0.016, 0.036)
            for k in range(n_clicks):
                xtest.fake_input(self.xd, X.ButtonPress, button)
                xtest.fake_input(self.xd, X.ButtonRelease, button)
                self._flush()
                # Exponentially decaying wheel momentum within each flick
                self._sleep(min(0.14, dt_base * math.exp(0.24 * min(k, 6))))
            self._sync()
            if b_idx + 1 < n_bursts:
                self._sleep(self.rng.uniform(0.09, 0.28))

    def scroll(
        self,
        dy: float = 0.0,
        *,
        dx: float = 0.0,
        x: float | None = None,
        y: float | None = None,
    ) -> None:
        """Cursor-targeted bidirectional container scroll (vertical X11 buttons 4/5 + horizontal buttons 6/7)."""
        if x is not None and y is not None:
            tx, ty = float(x), float(y)
        else:
            tx = float(x) if x is not None else self.width * self.rng.uniform(0.38, 0.64)
            ty = float(y) if y is not None else self.height * self.rng.uniform(0.36, 0.66)
        with self._x_lock:
            # Smoothly move pointer into target scrollable container FIRST so dual-pane modals scroll intended pane
            self.move_to(tx, ty)
            if self.xd is None:
                return
            if abs(float(dy)) >= 1e-3:
                self._emit_scroll_bursts(float(dy), pos_button=5, neg_button=4)
            if abs(float(dx)) >= 1e-3:
                if abs(float(dy)) >= 1e-3:
                    self._sleep(self.rng.uniform(0.04, 0.11))
                # X11 horizontal wheel convention: button 6 = left (dx < 0), button 7 = right (dx > 0)
                self._emit_scroll_bursts(float(dx), pos_button=7, neg_button=6)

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

    def clear_focused_input(self) -> None:
        """Select-all & BackSpace focused input (`ctrl+a` -> `0.05s` pause -> `BackSpace`)."""
        self.press("ctrl+a")
        self._sleep(0.05)
        self.press("BackSpace")

    def type_text(self, text: str, *, allow_typo: bool = True, clear_first: bool = False) -> None:
        """Biometric human input: Ex-Gaussian digraph typing up to 280 ASCII chars + CJK phrase cadence."""
        if clear_first:
            self.clear_focused_input()
        if not text:
            return
        if self.xd is None:
            self.write_clipboard(text)
            return

        # Prevent browser focus-commit race right after an input click (e.g. 'skydive...' dropping leading 's')
        since_click = time.time() - float(getattr(self, "_last_click_ts", 0.0) or 0.0)
        if 0.0 <= since_click < 0.095:
            self._sleep(0.095 - since_click)

        # Normalize focus cleanly on real X11: short post-click settle already ran above.
        remaining = text
        is_pure_ascii = all(ord(c) < 128 for c in remaining)
        ascii_limit = int(self.persona.get("ascii_type_limit", 280.0))
        looks_like_url = remaining.startswith(("http://", "https://")) and " " not in remaining.strip()

        # CJK / Emoji / URLs / very long blocks -> natural phrase-sized IME/clipboard commits
        if (not is_pure_ascii) or len(remaining) > ascii_limit or looks_like_url:
            has_clip_tool = bool(shutil.which("xclip") or shutil.which("xsel"))
            if has_clip_tool:
                prev_clip = ""
                try:
                    prev_clip = self.read_clipboard()
                except Exception:  # noqa: BLE001
                    prev_clip = ""
                chunks = _split_paste_chunks(remaining, max_chunk=28 if not is_pure_ascii else 84)
                failed_idx: int | None = None
                pasted_any = False
                last_written_chunk = ""
                try:
                    for idx, chunk in enumerate(chunks):
                        if self.write_clipboard(chunk):
                            pasted_any = True
                            last_written_chunk = chunk
                            self.press("ctrl+v")
                            if idx + 1 < len(chunks):
                                base_pause = 0.16 + min(0.65, len(chunk) * 0.018)
                                self._sleep(base_pause * self.rng.uniform(0.75, 1.32))
                        else:
                            failed_idx = idx
                            break
                finally:
                    # Preserve any previously copied business link/text after clipboard-assisted paste completes
                    if pasted_any and prev_clip and prev_clip != last_written_chunk:
                        self._sleep(0.06)
                        try:
                            self.write_clipboard(prev_clip)
                        except Exception:  # noqa: BLE001
                            pass
                if failed_idx is None:
                    return
                # Only physically type the unpasted remainder — never duplicate already-pasted leading chunks!
                remaining = "".join(chunks[failed_idx:])
                if not remaining:
                    return
                is_pure_ascii = all(ord(c) < 128 for c in remaining)

        # Natural prose allows subtle neighbor-key typo + BackSpace repair; paths/CLI/JSON/credentials NEVER inject typos!
        allow_organic_typo = bool(allow_typo) and is_natural_prose_for_typo(remaining)
        typo_prob = float(self.persona.get("typo_prob", 0.014)) if allow_organic_typo else 0.0
        ikd_mean = float(self.persona.get("ikd_mean_s", 0.068))
        ikd_tau = float(self.persona.get("ikd_tau_s", 0.024))
        prev_ch = ""

        for idx, ch in enumerate(remaining):
            if ch == "\n":
                self.press("enter")
                prev_ch = ch
                continue
            if ch == "\t":
                self.press("tab")
                prev_ch = ch
                continue

            # Subtle QWERTY neighbor slip followed by human reaction pause & BackSpace correction
            low_ch = ch.lower()
            if (
                typo_prob > 0.0
                and low_ch in _QWERTY_NEIGHBORS
                and 2 <= idx <= len(remaining) - 3
                and self.rng.random() < typo_prob
            ):
                wrong_ch = self.rng.choice(_QWERTY_NEIGHBORS[low_ch])
                if ch.isupper():
                    wrong_ch = wrong_ch.upper()
                wks = self._unicode_keysym(wrong_ch)
                wkc, wshift = self._keycode_for(wks)
                self._tap(wkc, shift=wshift)
                self._sleep(self.rng.uniform(0.14, 0.29))
                self.press("backspace")
                self._sleep(self.rng.uniform(0.06, 0.14))

            ks = self._unicode_keysym(ch)
            kc, shift = self._keycode_for(ks)
            self._tap(kc, shift=shift)

            # Digraph-modulated Ex-Gaussian inter-key flight time (same-hand bigrams ~1.28x slower)
            same_hand = (
                prev_ch
                and prev_ch.isalpha()
                and ch.isalpha()
                and ((prev_ch.lower() in _LEFT_HAND_CHARS) == (low_ch in _LEFT_HAND_CHARS))
            )
            mult = 1.28 if same_hand else 0.94
            gauss_part = max(0.018, self.rng.gauss(ikd_mean * mult, ikd_mean * 0.22))
            exp_tail = self.rng.expovariate(1.0 / max(0.005, ikd_tau))
            self._sleep(min(0.36, gauss_part + min(0.18, exp_tail)))

            if ch == " ":
                self._sleep(self.rng.uniform(0.035, 0.11))
            elif ch in ".,!?;:，。！？；":
                self._sleep(self.rng.uniform(0.14, 0.38))
            prev_ch = ch

    def type_secret_physical(self, secret: str, *, clear_first: bool = False) -> int:
        """Zero-clipboard physical keystroke injection for host-resolved passwords & TOTP codes.

        Guarantees:
          - NEVER writes to X11 `CLIPBOARD` or `self._mem_clipboard` (defeating web JS clipboard snooping
            and preventing step-log `[clipboard=...]` leakage).
          - NEVER injects neighbor-key typos.
          - Scrubs any dynamically remapped X11 keycode back to `NoSymbol` before returning.
        """
        if clear_first:
            self.clear_focused_input()
        if not secret:
            return 0
        self._secret_type_count += 1
        if self.xd is None:
            return len(secret)

        ikd_mean = float(self.persona.get("ikd_mean_s", 0.068))
        ikd_tau = float(self.persona.get("ikd_tau_s", 0.024))
        remapped_spare_kc: int | None = None
        prev_ch = ""
        try:
            for ch in secret:
                if ch == "\n":
                    self.press("enter")
                    prev_ch = ch
                    continue
                if ch == "\t":
                    self.press("tab")
                    prev_ch = ch
                    continue
                ks = self._unicode_keysym(ch)
                with self._x_lock:
                    existing_kc = self.xd.keysym_to_keycode(ks)
                kc, shift = self._keycode_for(ks)
                if not existing_kc:
                    remapped_spare_kc = kc
                self._tap(kc, shift=shift)

                low_ch = ch.lower()
                same_hand = (
                    prev_ch
                    and prev_ch.isalpha()
                    and ch.isalpha()
                    and ((prev_ch.lower() in _LEFT_HAND_CHARS) == (low_ch in _LEFT_HAND_CHARS))
                )
                mult = 1.24 if same_hand else 0.92
                gauss_part = max(0.018, self.rng.gauss(ikd_mean * mult, ikd_mean * 0.20))
                exp_tail = self.rng.expovariate(1.0 / max(0.005, ikd_tau))
                self._sleep(min(0.28, gauss_part + min(0.14, exp_tail)))
                prev_ch = ch
        finally:
            if remapped_spare_kc is not None and self.xd is not None:
                try:
                    with self._x_lock:
                        self.xd.change_keyboard_mapping(remapped_spare_kc, [(0, 0, 0, 0)])
                        self.xd.sync()
                except Exception:  # noqa: BLE001
                    pass
        return len(secret)
