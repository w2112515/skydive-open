"""Policy / mandate gate (from dsh-superagent's Policy + Eval): decide whether a candidate
trigger becomes an authorized task before it ever reaches a worker."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class Policy:
    allowed_sites: list[str] | None = None          # None = allow any; e.g. ["example.com", ".reddit.com"]
    max_tasks_per_profile_per_day: int | None = None
    max_tasks_per_site_per_day: int | None = None
    max_steps_per_profile_per_day: int | None = None
    max_steps_per_task: int = 15
    max_task_tokens: int | None = None
    risk_threshold: float = 0.7

    @classmethod
    def load(cls, path: str | Path | None) -> "Policy":
        if not path:
            return cls()
        p = Path(path)
        if not p.exists():
            return cls()
        return cls(**json.loads(p.read_text(encoding="utf-8")))

    def site_allowed(self, site: str) -> bool:
        if self.allowed_sites is None:
            return True
        s = (site or "").strip().lower()
        if not s:
            return False
        for rule in self.allowed_sites:
            r = str(rule).strip().lower()
            if r.startswith("."):
                if s == r[1:] or s.endswith(r):
                    return True
            elif s == r or s.endswith("." + r):
                return True
        return False


def admit(store, policy: Policy, goal: str, profile: str, site: str = "", planner: str = "auto") -> tuple[bool, str]:
    """Gate a candidate task. On denial, records a policy_denied event and returns (False, reason)."""
    if not policy.site_allowed(site):
        rec = {"reason": "site not allowed", "site": site, "profile": profile}
        store.add_event("policy_denied", json.dumps(rec, ensure_ascii=False))
        return False, "site not allowed"
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if policy.max_tasks_per_profile_per_day is not None:
        n = store.count_tasks_day(profile=profile, day=day)
        if n >= policy.max_tasks_per_profile_per_day:
            rec = {"reason": "profile daily budget", "profile": profile, "used": n}
            store.add_event("policy_denied", json.dumps(rec, ensure_ascii=False))
            return False, "profile daily budget exceeded"
    if policy.max_tasks_per_site_per_day is not None and site:
        n = store.count_tasks_day(site=site, day=day)
        if n >= policy.max_tasks_per_site_per_day:
            rec = {"reason": "site daily budget", "site": site, "used": n}
            store.add_event("policy_denied", json.dumps(rec, ensure_ascii=False))
            return False, "site daily budget exceeded"
    return True, ""


def enqueue_gated(store, policy: Policy, goal: str, profile: str, *, site: str = "",
                  planner: str = "auto") -> int | None:
    ok, _ = admit(store, policy, goal, profile, site, planner)
    if not ok:
        return None
    return store.enqueue(goal, profile, planner, site=site)
