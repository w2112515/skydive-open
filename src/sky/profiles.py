"""Multi-tenant browser identity & media asset vault.

Directory tree per tenant:
  `<root>/<tenant_id>/profiles/<profile_name>/`
     ├── `profile.json`    (identity metadata, realistic resolution, browser engine, proxy)
     ├── `browser_data/`   (persistent Cookies / LocalStorage / IndexedDB; volatile caches go to tmpfs)
     └── `media/`          (isolated upload staging & download retrieval folder)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
from dataclasses import dataclass, field
from pathlib import Path

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_SAFE_FILE_RE = re.compile(r"^[A-Za-z0-9_.\-\u4e00-\u9fff ]{1,128}$")

# OS-consistent realistic desktop logical resolutions (prevents impossible `1366x768` Apple M2 chimeras!)
MACOS_REALISTIC_RESOLUTIONS: tuple[tuple[int, int], ...] = (
    (1440, 900),
    (1512, 982),
    (1680, 1050),
    (1728, 1117),
    (1920, 1080),
)

WINDOWS_REALISTIC_RESOLUTIONS: tuple[tuple[int, int], ...] = (
    (1920, 1080),
    (1536, 864),
    (1440, 900),
    (1366, 768),
    (1280, 720),
)

REALISTIC_RESOLUTIONS: tuple[tuple[int, int], ...] = WINDOWS_REALISTIC_RESOLUTIONS

CHROMIUM_VOLATILE_CACHE_DIRS = (
    "Default/Cache",
    "Default/Code Cache",
    "Default/GPUCache",
    "ShaderCache",
    "GrShaderCache",
    "GraphiteDawnCache",
    "Crashpad",
)

CAMOUFOX_VOLATILE_CACHE_DIRS = (
    "cache2",
    "startupCache",
    "safebrowsing",
    "shader-cache",
    "minidumps",
    "datareporting",
    "thumbnails",
)

VOLATILE_CACHE_DIRS = CHROMIUM_VOLATILE_CACHE_DIRS + CAMOUFOX_VOLATILE_CACHE_DIRS

BLOCKED_DOWNLOAD_EXTENSIONS = frozenset({
    ".exe", ".msi", ".bat", ".cmd", ".ps1", ".scr", ".com", ".vbs",
    ".jar", ".apk", ".dmg", ".pkg", ".AppImage", ".elf", ".dll",
    ".so", ".dylib", ".wasm",
    ".sh", ".bash", ".zsh", ".csh", ".ksh", ".run", ".bin", ".desktop",
})
_BLOCKED_DOWNLOAD_EXT_LOWER = frozenset(ext.lower() for ext in BLOCKED_DOWNLOAD_EXTENSIONS)


def _is_within_root(target: Path, root_resolved: Path) -> bool:
    return target == root_resolved or root_resolved in target.parents


def quarantine_dangerous_downloads(media_dir: Path | str | None) -> list[str]:
    """Scan `media_dir` for blocked executable extensions (case-insensitive) or escaping symlinks and unlink them."""
    if not media_dir:
        return []
    root = Path(media_dir)
    if not root.exists():
        return []
    root_resolved = root.resolve()
    quarantined: list[str] = []

    for cur_dir, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        cur_path = Path(cur_dir)
        kept_dirs: list[str] = []
        for dname in dirnames:
            dp = cur_path / dname
            if dp.is_symlink():
                try:
                    raw_link = os.readlink(dp)
                    lex_target = Path(os.path.abspath(os.path.join(str(cur_path.resolve()), raw_link)))
                    real_target = dp.resolve()
                    escapes = (
                        not _is_within_root(lex_target, root_resolved)
                        or not _is_within_root(real_target, root_resolved)
                    )
                except OSError:
                    escapes = True
                if escapes:
                    try:
                        dp.unlink(missing_ok=True)
                    except OSError:
                        pass
                    quarantined.append(dp.relative_to(root).as_posix())
                    continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in filenames:
            fp = cur_path / fname
            should_remove = False
            if fp.is_symlink():
                try:
                    raw_link = os.readlink(fp)
                    lex_target = Path(os.path.abspath(os.path.join(str(cur_path.resolve()), raw_link)))
                    real_target = fp.resolve()
                    if (
                        not _is_within_root(lex_target, root_resolved)
                        or not _is_within_root(real_target, root_resolved)
                    ):
                        should_remove = True
                except OSError:
                    should_remove = True

            if not should_remove:
                clean_name = fname.rstrip(" .")
                ext = Path(clean_name).suffix.lower()
                if ext in _BLOCKED_DOWNLOAD_EXT_LOWER:
                    should_remove = True

            if should_remove:
                try:
                    fp.unlink(missing_ok=True)
                    quarantined.append(fp.relative_to(root).as_posix())
                except OSError:
                    pass

    return sorted(quarantined)


def default_root() -> Path:
    env = os.environ.get("SKY_TENANTS_DIR") or os.environ.get("SKY_PROFILES_DIR")
    return Path(env) if env else Path.home() / ".sky" / "tenants"


def pick_realistic_resolution(seed_key: str, *, os_fingerprint: str | None = None) -> tuple[int, int]:
    h = int(hashlib.sha1(seed_key.encode("utf-8")).hexdigest()[:8], 16)
    pool = MACOS_REALISTIC_RESOLUTIONS if (os_fingerprint or "").lower() == "macos" else WINDOWS_REALISTIC_RESOLUTIONS
    return pool[h % len(pool)]


def pick_realistic_os_fingerprint(seed_key: str) -> str:
    """Deterministically assign `macos` or `windows` desktop browser fingerprint inside Linux containers."""
    h = int(hashlib.sha1((seed_key + ":os").encode("utf-8")).hexdigest()[:8], 16)
    return "macos" if (h % 2 == 0) else "windows"


@dataclass
class Profile:
    name: str
    tenant_id: str = "default"
    locale: str = "en-US"
    timezone_id: str | None = "America/New_York"
    viewport: tuple[int, int] | None = None
    window: tuple[int, int] | None = None
    proxy: str | None = None  # e.g. "http://user:pass@host:port" or "socks5://user:pass@host:port"
    browser_engine: str = "chromium"  # "chromium" | "camoufox"
    os_fingerprint: str | None = None  # "macos" | "windows" | "linux"
    mailbox_ref: str | None = None     # Optional reference key in host-side tenant mailbox vault (0 secrets here!)
    credential_ref: str | None = None  # Optional reference key in host-side CredentialVault (0 secrets here!)
    strict_egress: bool = True
    user_agent: str | None = None
    headless: bool = False
    args: list[str] = field(default_factory=list)
    start_url: str | None = None
    speed: float = 1.35
    privacy_mode: str = "hash"  # full | hash | none
    allowed_apps: list[str] | None = None
    mode: str = "assist"  # assist | guide | review

    def __post_init__(self) -> None:
        seed = f"{self.tenant_id}:{self.name}"
        self.browser_engine = (self.browser_engine or "chromium").lower()
        if self.browser_engine not in ("chromium", "camoufox"):
            raise ValueError(f"unsupported browser_engine: {self.browser_engine!r}")
        if not self.os_fingerprint:
            self.os_fingerprint = pick_realistic_os_fingerprint(seed)
        else:
            self.os_fingerprint = self.os_fingerprint.lower()
        if self.os_fingerprint not in ("macos", "windows", "linux"):
            raise ValueError(f"unsupported os_fingerprint: {self.os_fingerprint!r}")
        res = pick_realistic_resolution(seed, os_fingerprint=self.os_fingerprint)
        if not self.window:
            self.window = res
        if not self.viewport:
            self.viewport = self.window

    def validate(self) -> None:
        if not _NAME_RE.match(self.name):
            raise ValueError(f"invalid profile name: {self.name!r} (use [A-Za-z0-9_.-])")
        if not _NAME_RE.match(self.tenant_id):
            raise ValueError(f"invalid tenant_id: {self.tenant_id!r}")

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        d["viewport"] = list(self.viewport) if self.viewport else list(pick_realistic_resolution(self.name))
        d["window"] = list(self.window) if self.window else list(d["viewport"])
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "Profile":
        clean = {}
        valid_fields = set(cls.__dataclass_fields__.keys())
        for k, v in dict(data).items():
            if k in valid_fields:
                if k in ("viewport", "window") and isinstance(v, list):
                    v = tuple(v)
                clean[k] = v
        return cls(**clean)


class ProfileStore:
    """Tenant-isolated profile & media store (backward-compatible with single-tenant callers)."""

    def __init__(self, root: Path | str | None = None, *, default_tenant: str = "default"):
        self.root = Path(root) if root else default_root()
        self.default_tenant = default_tenant
        self.root.mkdir(parents=True, exist_ok=True)

    def _validate_ids(self, name: str, tenant_id: str | None) -> tuple[str, str]:
        tid = tenant_id or self.default_tenant
        if not _NAME_RE.match(tid):
            raise ValueError(f"invalid tenant_id: {tid!r}")
        if not _NAME_RE.match(name):
            raise ValueError(f"invalid profile name: {name!r}")
        return tid, name

    def dir_for(self, name: str, *, tenant_id: str | None = None) -> Path:
        """Root folder for profile `name` under `tenant_id`."""
        tid, pname = self._validate_ids(name, tenant_id)
        if tid == "default" and (self.root / pname / "profile.json").exists():
            # Seamless backward compatibility with flat `.profiles/<name>/` directories
            base = self.root / pname
        else:
            base = self.root / tid / "profiles" / pname
        resolved = base.resolve()
        if self.root.resolve() not in resolved.parents and resolved != self.root.resolve():
            raise PermissionError("profile path traversal blocked")
        return base

    def browser_data_dir(self, name: str, *, tenant_id: str | None = None) -> Path:
        """Isolated `--user-data-dir` separated from `profile.json` and `media/`."""
        d = self.dir_for(name, tenant_id=tenant_id) / "browser_data"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def media_dir(self, name: str, *, tenant_id: str | None = None) -> Path:
        """Per-profile staging directory for video/image uploads and downloaded artifacts."""
        d = self.dir_for(name, tenant_id=tenant_id) / "media"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def prune_volatile_caches(self, name: str, *, tenant_id: str | None = None) -> int:
        """Reclaim disk space on slot checkout when running in non-tmpfs process mode."""
        bdir = self.dir_for(name, tenant_id=tenant_id) / "browser_data"
        if not bdir.exists():
            return 0
        removed = 0
        for rel in VOLATILE_CACHE_DIRS:
            target = bdir / rel
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
                removed += 1
        return removed

    def stage_media_bytes(
        self,
        name: str,
        filename: str,
        content: bytes,
        *,
        tenant_id: str | None = None,
    ) -> Path:
        clean_name = Path(filename).name.strip()
        if not clean_name or clean_name.startswith(".") or ".." in clean_name or not _SAFE_FILE_RE.match(clean_name):
            raise ValueError(f"unsafe media filename: {filename!r}")
        if Path(clean_name.rstrip(" .")).suffix.lower() in _BLOCKED_DOWNLOAD_EXT_LOWER:
            raise PermissionError(f"blocked executable media extension: {clean_name!r}")
        mdir = self.media_dir(name, tenant_id=tenant_id)
        dest = (mdir / clean_name).resolve()
        if dest.parent != mdir.resolve():
            raise PermissionError("media filename traversal blocked")
        dest.write_bytes(content)
        return dest

    def stage_media_stream(
        self,
        name: str,
        filename: str,
        chunks: Any,
        *,
        max_bytes: int = 150 * 1024 * 1024,
        tenant_id: str | None = None,
    ) -> tuple[Path, int]:
        """Stream arbitrarily large media (up to `max_bytes`, default 150MB) atomically to disk in O(1) RAM."""
        clean_name = Path(filename).name.strip()
        if not clean_name or clean_name.startswith(".") or ".." in clean_name or not _SAFE_FILE_RE.match(clean_name):
            raise ValueError(f"unsafe media filename: {filename!r}")
        if Path(clean_name.rstrip(" .")).suffix.lower() in _BLOCKED_DOWNLOAD_EXT_LOWER:
            raise PermissionError(f"blocked executable media extension: {clean_name!r}")
        mdir = self.media_dir(name, tenant_id=tenant_id)
        dest = (mdir / clean_name).resolve()
        if dest.parent != mdir.resolve():
            raise PermissionError("media filename traversal blocked")
        tmp_dest = mdir / f".stage_{os.getpid()}_{secrets.token_hex(4)}_{clean_name}.part"
        total = 0
        try:
            with tmp_dest.open("wb") as fh:
                for chunk in chunks:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(f"staged media exceeds {max_bytes} byte limit")
                    fh.write(chunk)
            os.replace(tmp_dest, dest)
        except BaseException:
            tmp_dest.unlink(missing_ok=True)
            raise
        return dest, total

    def verify_artifact_file_path(
        self,
        profile_name: str,
        raw_host_path: str | Path,
        *,
        tenant_id: str | None = None,
    ) -> Path:
        """Strictly enforce that an artifact resides directly inside `<tenant>/profiles/<profile>/media/` (no symlinks)."""
        raw_p = Path(str(raw_host_path))
        if raw_p.is_symlink():
            raise PermissionError("Artifact symlink access blocked")
        hp = raw_p.resolve()
        expected_mdir = self.media_dir(profile_name, tenant_id=tenant_id).resolve()
        if hp.parent != expected_mdir:
            raise PermissionError("Artifact path outside profile media directory blocked")
        if hp.name.startswith(".") or Path(hp.name.rstrip(" .")).suffix.lower() in _BLOCKED_DOWNLOAD_EXT_LOWER:
            raise PermissionError("Artifact filename blocked by security policy")
        return hp

    def list_media(self, name: str, *, tenant_id: str | None = None) -> list[dict]:
        mdir = self.media_dir(name, tenant_id=tenant_id)
        out = []
        for f in sorted(mdir.iterdir()):
            if f.is_file() and not f.name.startswith(".") and not f.name.endswith((".crdownload", ".part")):
                st = f.stat()
                out.append({"filename": f.name, "size_bytes": st.st_size, "mtime": round(st.st_mtime, 1)})
        return out

    def meta_path(self, name: str, *, tenant_id: str | None = None) -> Path:
        return self.dir_for(name, tenant_id=tenant_id) / "profile.json"

    def save(self, profile: Profile, *, tenant_id: str | None = None) -> Path:
        if tenant_id:
            profile.tenant_id = tenant_id
        profile.validate()
        d = self.dir_for(profile.name, tenant_id=profile.tenant_id)
        d.mkdir(parents=True, exist_ok=True)
        (d / "browser_data").mkdir(exist_ok=True)
        (d / "media").mkdir(exist_ok=True)
        p = d / "profile.json"
        p.write_text(json.dumps(profile.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    def load(self, name: str, *, tenant_id: str | None = None) -> Profile:
        tid, pname = self._validate_ids(name, tenant_id)
        p = self.meta_path(pname, tenant_id=tid)
        if not p.exists():
            return Profile(name=pname, tenant_id=tid)
        prof = Profile.from_dict(json.loads(p.read_text(encoding="utf-8")))
        prof.tenant_id = tid
        return prof

    def exists(self, name: str, *, tenant_id: str | None = None) -> bool:
        return self.meta_path(name, tenant_id=tenant_id).exists()

    def list_names(self, *, tenant_id: str | None = None) -> list[str]:
        tid = tenant_id or self.default_tenant
        if not _NAME_RE.match(tid):
            raise ValueError(f"invalid tenant_id: {tid!r}")
        names: set[str] = set()
        t_dir = self.root / tid / "profiles"
        if t_dir.exists():
            for d in t_dir.iterdir():
                if d.is_dir() and _NAME_RE.match(d.name) and (d / "profile.json").exists():
                    names.add(d.name)
        if tid == "default":
            for d in self.root.iterdir():
                if d.is_dir() and _NAME_RE.match(d.name) and (d / "profile.json").exists():
                    names.add(d.name)
        return sorted(names)
