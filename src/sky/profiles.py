"""Per-identity browser profile store (one browser profile == one identity)."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def default_root() -> Path:
    env = os.environ.get("SKY_PROFILES_DIR")
    return Path(env) if env else Path.home() / ".sky" / "profiles"


# fields of the removed Playwright path; still accepted (and dropped) when loading old profile.json
_LEGACY_KEYS = {"viewport", "window", "user_agent", "headless", "args"}


@dataclass
class Profile:
    name: str
    locale: str = "en-US"
    timezone_id: str | None = "Asia/Shanghai"
    proxy: str | None = None  # e.g. "http://user:pass@host:port" or "socks5://host:port"
    start_url: str | None = None  # checked against the policy allowlist before launch
    speed: float = 2.0
    privacy_mode: str = "full"  # full = save screenshots; hash = only hashes; none = nothing
    allowed_apps: list[str] | None = None  # X11 WM_CLASS allowlist for pointer clicks (None = any)
    mode: str = "assist"  # assist = act | guide = dry-run (plan only) | review = approve every click/press
    # values for {{secret:NAME}} placeholders in goals; typed at execution time only, never shown
    # to the planner or stored in steps/plans (SKY_SECRET_<NAME> env vars work as well)
    secrets: dict[str, str] | None = None

    def validate(self) -> None:
        if not _NAME_RE.match(self.name):
            raise ValueError(f"invalid profile name: {self.name!r} (use [A-Za-z0-9_.-])")
        if self.privacy_mode not in ("full", "hash", "none"):
            raise ValueError(f"invalid privacy_mode: {self.privacy_mode!r}")
        if self.mode not in ("assist", "guide", "review"):
            raise ValueError(f"invalid mode: {self.mode!r}")

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, data: dict) -> "Profile":
        data = {k: v for k, v in dict(data).items() if k not in _LEGACY_KEYS}
        return cls(**data)


class ProfileStore:
    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root else default_root()
        self.root.mkdir(parents=True, exist_ok=True)

    def dir_for(self, name: str) -> Path:
        if not _NAME_RE.match(name):
            raise ValueError(f"invalid profile name: {name!r}")
        return self.root / name

    def meta_path(self, name: str) -> Path:
        return self.dir_for(name) / "profile.json"

    def save(self, profile: Profile) -> Path:
        profile.validate()
        d = self.dir_for(profile.name)
        d.mkdir(parents=True, exist_ok=True)
        p = self.meta_path(profile.name)
        p.write_text(json.dumps(profile.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        if profile.secrets:
            os.chmod(p, 0o600)
        return p

    def load(self, name: str) -> Profile:
        p = self.meta_path(name)
        if not p.exists():
            return Profile(name=name)
        return Profile.from_dict(json.loads(p.read_text(encoding="utf-8")))

    def list_names(self) -> list[str]:
        return sorted(d.name for d in self.root.iterdir()
                      if d.is_dir() and _NAME_RE.match(d.name))
