"""Falsifiable Conditional Site Packs (`site_packs/*.json`) with Automatic Quarantine Self-Healing.

Architecture rules (v1.4 Slice 3):
  - Creator-center UI quirks change frequently; keep only timeless physical UI laws in code and
    externalize site-specific rules into `site_packs/<site>.json`.
  - If a canary fails twice consecutively (`consecutive_failures >= 2`) under `pack_version`,
    automatically mark that `(tenant_id, site, pack_version)` as `quarantined`, return `""`
    from `get_prompt_block(...)`, and drop back to pure-vision bare exploration (`need_guide=False`).
  - A successful canary outcome resets `consecutive_failures` back to `0`.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from .media_router import normalize_site_domain
from .profiles import default_root

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class SitePackRegistry:
    """Tenant-scoped site-pack loader, prompt-block formatter, and canary quarantine ledger."""

    def __init__(
        self,
        state_root: Path | str | None = None,
        *,
        packs_dir: Path | str | None = None,
        failure_threshold: int = 2,
    ) -> None:
        self.state_root = Path(state_root) if state_root is not None else (default_root() / "_site_pack_state")
        self.state_root.mkdir(parents=True, exist_ok=True)
        self.packs_dir = Path(packs_dir) if packs_dir is not None else (Path(__file__).resolve().parent / "site_packs")
        self.failure_threshold = max(1, int(failure_threshold))
        self._lock = threading.Lock()

    @staticmethod
    def _clean_id(val: str, label: str) -> str:
        clean = (val or "").strip()
        if not _SAFE_ID_RE.match(clean):
            raise ValueError(f"invalid {label}: {val!r}")
        return clean

    def _state_path(self, tenant_id: str, site: str) -> Path:
        tid = self._clean_id(tenant_id, "tenant_id")
        norm_site = normalize_site_domain(site)
        skey = self._clean_id(norm_site, "site")
        base = self.state_root.resolve()
        p = (base / tid / f"{skey}.json").resolve()
        if base not in p.parents:
            raise PermissionError("site pack state path traversal blocked")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def list_sites(self) -> list[str]:
        if not self.packs_dir.is_dir():
            return []
        return sorted(p.stem for p in self.packs_dir.glob("*.json") if p.is_file())

    def load_pack(self, site: str) -> dict[str, Any] | None:
        norm_site = normalize_site_domain(site)
        if not norm_site:
            return None
        p = (self.packs_dir / f"{norm_site}.json").resolve()
        if self.packs_dir.resolve() not in p.parents or not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(data, dict):
            return None
        data.setdefault("site", norm_site)
        data.setdefault("version", "1.0.0")
        data.setdefault("rules", [])
        data.setdefault("guardrails", {})
        return data

    def _read_state_unlocked(self, tenant_id: str, site: str) -> dict[str, Any]:
        p = self._state_path(tenant_id, site)
        if not p.is_file():
            return {
                "tenant_id": tenant_id,
                "site": normalize_site_domain(site),
                "consecutive_failures": 0,
                "last_version": "",
                "quarantined_versions": [],
                "updated_at": 0.0,
            }
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("consecutive_failures", 0)
                raw.setdefault("last_version", "")
                raw.setdefault("quarantined_versions", [])
                return raw
        except Exception:  # noqa: BLE001
            pass
        return {
            "tenant_id": tenant_id,
            "site": normalize_site_domain(site),
            "consecutive_failures": 0,
            "last_version": "",
            "quarantined_versions": [],
            "updated_at": 0.0,
        }

    def _write_state_unlocked(self, tenant_id: str, site: str, state: dict[str, Any]) -> None:
        p = self._state_path(tenant_id, site)
        tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)

    def get_state(self, tenant_id: str, site: str) -> dict[str, Any]:
        with self._lock:
            return dict(self._read_state_unlocked(tenant_id, site))

    def is_quarantined(self, tenant_id: str, site: str, *, pack_version: str | None = None) -> bool:
        pack = self.load_pack(site)
        ver = pack_version if pack_version is not None else (str(pack.get("version") or "") if pack else "")
        if not ver:
            return False
        st = self.get_state(tenant_id, site)
        return ver in set(st.get("quarantined_versions") or [])

    def get_prompt_block(
        self,
        tenant_id: str,
        site: str,
        *,
        need_guide: bool = True,
    ) -> str:
        """Return compact prompt block for `(tenant_id, site)`, or `""` when quarantined or `need_guide=False`."""
        if not need_guide:
            return ""
        pack = self.load_pack(site)
        if not pack:
            return ""
        ver = str(pack.get("version") or "")
        if self.is_quarantined(tenant_id, site, pack_version=ver):
            return ""

        rules = [str(r).strip() for r in (pack.get("rules") or []) if str(r).strip()]
        guardrails = pack.get("guardrails") if isinstance(pack.get("guardrails"), dict) else {}
        lines = [f"[SITE-PACK {pack['site']} v{ver}]"]
        for idx, rule in enumerate(rules, start=1):
            lines.append(f"{idx}. {rule}")
        if guardrails:
            compact_kv = ", ".join(f"{k}={v}" for k, v in sorted(guardrails.items()))
            lines.append(f"Guardrails: {compact_kv}")
        return "\n".join(lines)

    def resolve_pack_run(self, tenant_id: str, site: str) -> dict[str, Any]:
        """Return active prompt block and effective `need_guide` flag for execution."""
        pack = self.load_pack(site)
        if not pack:
            return {
                "site": normalize_site_domain(site),
                "version": "",
                "quarantined": False,
                "need_guide": False,
                "prompt_block": "",
            }
        ver = str(pack.get("version") or "")
        quarantined = self.is_quarantined(tenant_id, site, pack_version=ver)
        need_guide = not quarantined
        prompt_block = self.get_prompt_block(tenant_id, site, need_guide=need_guide)
        return {
            "site": pack["site"],
            "version": ver,
            "quarantined": quarantined,
            "need_guide": need_guide,
            "prompt_block": prompt_block,
        }

    def record_canary_outcome(
        self,
        tenant_id: str,
        site: str,
        *,
        success: bool,
        pack_version: str | None = None,
    ) -> dict[str, Any]:
        """Update canary outcome; 2 consecutive failures auto-quarantine `pack_version`, success resets count."""
        norm_site = normalize_site_domain(site)
        ver = str(pack_version or "").strip()
        if not ver:
            pack = self.load_pack(norm_site)
            ver = str((pack or {}).get("version") or "").strip()
            if not ver:
                return {
                    "site": norm_site,
                    "pack_version": "",
                    "quarantined": False,
                    "need_guide": False,
                }

        with self._lock:
            state = self._read_state_unlocked(tenant_id, norm_site)
            q_list = list(state.get("quarantined_versions") or [])
            prev_ver = str(state.get("last_version") or "")

            if success:
                state["consecutive_failures"] = 0
                state["last_success_at"] = round(time.time(), 2)
            else:
                if prev_ver and prev_ver != ver:
                    failures = 1
                else:
                    failures = int(state.get("consecutive_failures") or 0) + 1
                state["consecutive_failures"] = failures
                state["last_failure_at"] = round(time.time(), 2)
                if failures >= self.failure_threshold and ver not in q_list:
                    q_list.append(ver)

            state["last_version"] = ver
            state["quarantined_versions"] = q_list
            state["updated_at"] = round(time.time(), 2)
            self._write_state_unlocked(tenant_id, norm_site, state)

        quarantined = ver in q_list
        return {
            **state,
            "quarantined": quarantined,
            "need_guide": not quarantined,
        }
