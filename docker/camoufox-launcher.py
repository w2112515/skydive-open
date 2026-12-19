#!/usr/bin/env python3
"""Zero-CDP Camoufox / Camoucat container launcher.

Bridges both `CAMOU_CONFIG_1..N` (Camoucat) and `CAMOUFOX_CONFIG_1..N` (legacy Camoufox),
locates `browsers/official/<ver>/camoucat-bin` or `camoufox-bin`, and initializes writable
Gecko profile metadata (`profiles.ini`, `times.json`, `prefs.js`) so bare volume mounts
never trigger Firefox/Camoucat `Profile Missing` modals.
"""
from __future__ import annotations

import glob
import json
import os
import pathlib
import sys
import time


def _find_engine_binary() -> str:
    direct = (
        "/opt/camoufox/camou-real-bin",
        "/opt/camoufox/camoucat-bin",
        "/opt/camoufox/camoufox-bin",
        "/opt/camoufox/camoucat",
        "/opt/camoufox/camoufox",
    )
    for cand in direct:
        if os.path.exists(cand) and os.access(cand, os.X_OK):
            return os.path.realpath(cand)
    for pat in ("/opt/camoufox/**/camoucat-bin", "/opt/camoufox/**/camoufox-bin",
                "/opt/camoufox/**/camoucat", "/opt/camoufox/**/camoufox"):
        for hit in sorted(glob.glob(pat, recursive=True)):
            if os.path.isfile(hit) and os.access(hit, os.X_OK):
                return os.path.realpath(hit)
    raise SystemExit("camoufox/camoucat binary missing under /opt/camoufox")


def _seed_gecko_profile(profile_dir: pathlib.Path, home_dir: pathlib.Path) -> None:
    profile_dir.mkdir(parents=True, exist_ok=True)
    for lock_name in (".parentlock", "parent.lock", "lock"):
        lp = profile_dir / lock_name
        if lp.exists() or lp.is_symlink():
            try:
                lp.unlink()
            except OSError:
                pass

    times_p = profile_dir / "times.json"
    if not times_p.exists():
        times_p.write_text(
            json.dumps({"created": int(time.time() * 1000), "firstUse": None}) + "\n",
            encoding="utf-8",
        )
    prefs_p = profile_dir / "prefs.js"
    if not prefs_p.exists():
        dl_dir = os.environ.get("XDG_DOWNLOAD_DIR") or "/workspace/media"
        prefs_p.write_text(
            'user_pref("browser.shell.checkDefaultBrowser", false);\n'
            'user_pref("toolkit.startup.max_resumed_crashes", -1);\n'
            'user_pref("browser.sessionstore.resume_from_crash", false);\n'
            'user_pref("signon.rememberSignons", false);\n'
            'user_pref("datareporting.policy.dataSubmissionEnabled", false);\n'
            'user_pref("browser.download.folderList", 2);\n'
            f'user_pref("browser.download.dir", "{dl_dir}");\n'
            'user_pref("browser.download.useDownloadDir", true);\n'
            'user_pref("browser.download.manager.showWhenStarting", false);\n'
            'user_pref("browser.download.alwaysOpenPanel", false);\n'
            'user_pref("permissions.default.desktop-notification", 0);\n'
            'user_pref("dom.webnotifications.requireuserinteraction", true);\n'
            'user_pref("network.manage-offline-status", false);\n'
            'user_pref("network.offline-mirrors-connectivity", false);\n'
            'user_pref("permissions.default.geo", 2);\n'
            'user_pref("permissions.default.camera", 2);\n'
            'user_pref("permissions.default.microphone", 2);\n',
            encoding="utf-8",
        )

    ini_text = (
        "[General]\n"
        "StartWithLastProfile=1\n"
        "Version=2\n\n"
        "[Profile0]\n"
        "Name=default\n"
        "IsRelative=0\n"
        f"Path={profile_dir.resolve()}\n"
        "Default=1\n"
    )
    for rel in (".mozilla/firefox", ".camoucat", ".camoufox"):
        reg_dir = home_dir / rel
        reg_dir.mkdir(parents=True, exist_ok=True)
        (reg_dir / "profiles.ini").write_text(ini_text, encoding="utf-8")


def _inject_dual_config_env(profile_dir: pathlib.Path | None) -> None:
    cfg = os.environ.get("CAMOU_CONFIG") or os.environ.get("CAMOUFOX_CONFIG") or ""
    if not cfg and profile_dir is not None:
        fp_file = profile_dir / "camoufox_fingerprint.json"
        if fp_file.exists():
            cfg = fp_file.read_text(encoding="utf-8").strip()
    if not cfg:
        return
    os.environ["CAMOU_CONFIG"] = cfg
    os.environ["CAMOUFOX_CONFIG"] = cfg
    step = 2047
    for idx, off in enumerate(range(0, len(cfg), step), 1):
        chunk = cfg[off:off + step]
        os.environ.setdefault(f"CAMOU_CONFIG_{idx}", chunk)
        os.environ.setdefault(f"CAMOUFOX_CONFIG_{idx}", chunk)


def main() -> None:
    home = pathlib.Path(os.environ.get("HOME") or "/tmp/skyhome")
    if str(home) == "/tmp":
        home = pathlib.Path("/tmp/skyhome")
        os.environ["HOME"] = str(home)
    cache_dir = home / ".cache"
    config_dir = home / ".config"
    cache_dir.mkdir(parents=True, exist_ok=True)
    config_dir.mkdir(parents=True, exist_ok=True)
    os.environ["XDG_CACHE_HOME"] = str(cache_dir)
    os.environ["XDG_CONFIG_HOME"] = str(config_dir)
    os.environ.setdefault("MOZ_LEGACY_PROFILES", "1")
    os.environ.setdefault("MOZ_DISABLE_AUTO_SAFE_MODE", "1")

    raw_args = list(sys.argv[1:])
    norm_args: list[str] = []
    profile_dir: pathlib.Path | None = None
    i = 0
    while i < len(raw_args):
        a = raw_args[i]
        if a in ("--profile", "-profile") and i + 1 < len(raw_args):
            profile_dir = pathlib.Path(raw_args[i + 1])
            norm_args.extend(["-profile", str(profile_dir.resolve())])
            i += 2
            continue
        norm_args.append(a)
        i += 1

    if profile_dir is not None:
        _seed_gecko_profile(profile_dir, home)
    if "-no-remote" not in norm_args and "--no-remote" not in norm_args:
        norm_args.insert(0, "-no-remote")

    _inject_dual_config_env(profile_dir)
    exe = _find_engine_binary()
    exe_dir = os.path.dirname(exe)
    ld_prev = os.environ.get("LD_LIBRARY_PATH", "")
    os.environ["LD_LIBRARY_PATH"] = f"{exe_dir}:{ld_prev}" if ld_prev else exe_dir
    os.execv(exe, [exe, *norm_args])


if __name__ == "__main__":
    main()
