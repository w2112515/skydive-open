"""Per-identity browser profile store (one browser profile == one identity)."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def default_root() -> Path:
    env = os.environ.get("SKY_PROFILES_DIR")
    return Path(env) if env else Path.home() / ".sky" / "profiles"


@dataclass
class Profile:
    name: str
    locale: str = "en-US"
    timezone_id: str | None = "Asia/Shanghai"
    viewport: tuple[int, int] = (1366, 768)
    window: tuple[int, int] = (1366, 800)
    proxy: str | None = None  # e.g. "http://user:pass@host:port" or "socks5://host:port"
    user_agent: str | None = None
    headless: bool = False
    args: list[str] = field(default_factory=list)
    start_url: str | None = None
    speed: float = 2.0
    privacy_mode: str = "full"  # full = save screenshots; hash = only hashes; none = nothing
    allowed_apps: list[str] | None = None  # X11 WM_CLASS allowlist for pointer clicks (None = any)
    mode: str = "assist"  # assist = act | guide = dry-run (plan only) | review = approve every click/press

    def validate(self) -> None:
        if not _NAME_RE.match(self.name):
            raise ValueError(f"invalid profile name: {self.name!r} (use [A-Za-z0-9_.-])")

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        d["viewport"] = list(self.viewport)
        d["window"] = list(self.window)
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "Profile":
        data = dict(data)
        for key in ("viewport", "window"):
            if key in data and isinstance(data[key], list):
                data[key] = tuple(data[key])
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
        return p

    def load(self, name: str) -> Profile:
        p = self.meta_path(name)
        if not p.exists():
            return Profile(name=name)
        return Profile.from_dict(json.loads(p.read_text(encoding="utf-8")))

    def list_names(self) -> list[str]:
        return sorted(d.name for d in self.root.iterdir()
                      if d.is_dir() and _NAME_RE.match(d.name))
