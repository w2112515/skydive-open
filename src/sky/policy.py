"""Policy / mandate gate (from dsh-superagent's Policy + Eval): decide whether a candidate
trigger becomes an authorized task before it ever reaches a worker."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit


@dataclass
class Policy:
    allowed_sites: list[str] | None = None          # None = allow any; e.g. ["example.com", ".reddit.com"]
    max_tasks_per_profile_per_day: int | None = None
    max_tasks_per_site_per_day: int | None = None
    max_steps_per_profile_per_day: int | None = None
    max_steps_per_task: int = 30       # step cap of one task run (workers use it; daily budget may lower it)
    risk_threshold: float = 0.7        # JEV risk score at/above which an action needs a human review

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

    def url_allowed(self, url: str | None) -> bool:
        """A profile's start URL must point at an allowed site when an allowlist is set
        (the allowlist would otherwise only check the task's `site` label). No URL = the
        bundled local demo page, which is always allowed."""
        if self.allowed_sites is None or not url:
            return True
        u = urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            return False
        return self.site_allowed(u.hostname)

    def task_allowed(self, task: dict, start_url: str | None) -> tuple[bool, str]:
        if not self.site_allowed(task.get("site") or ""):
            return False, "site not allowed by current policy"
        if not self.url_allowed(start_url):
            return False, f"profile start_url not allowed by current policy: {start_url}"
        return True, ""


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
