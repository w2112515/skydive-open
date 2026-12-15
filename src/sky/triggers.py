"""Sources and Triggers (from dsh-superagent): schedule + inbox JSONL.

Every candidate goes through the Policy gate (enqueue_gated) before it becomes a task.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .policy import Policy, enqueue_gated


def evaluate_sources(store, policy: Policy, sources: list[dict], *, now: float | None = None) -> list[int]:
    created: list[int] = []
    now = time.time() if now is None else now
    for src in sources or []:
        kind = src.get("type")
        sid = str(src.get("id") or "")
        if not sid:
            continue
        if kind == "schedule":
            every = float(src.get("every_seconds", 3600))
            st = store.get_source_state(sid)
            last = st.get("last_fired")
            if last is None or now - float(last) >= every:
                store.set_source_state(sid, last_fired=now)
                tid = enqueue_gated(store, policy, src.get("goal", ""), src["profile"],
                                    site=src.get("site", ""), planner=src.get("planner", "auto"))
                if tid:
                    created.append(tid)
        elif kind == "inbox":
            path = Path(os_expand(src.get("path", "")))
            if not path.exists():
                continue
            st = store.get_source_state(sid)
            pos = int(st.get("cursor") or 0)
            with path.open("r", encoding="utf-8") as f:
                f.seek(pos)
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    tid = enqueue_gated(store, policy, item.get("goal", ""), str(item.get("profile", "")),
                                        site=item.get("site", ""), planner=item.get("planner", "auto"))
                    if tid:
                        created.append(tid)
                pos = f.tell()
            store.set_source_state(sid, cursor=str(pos))
    return created


def os_expand(p: str) -> str:
    import os
    return os.path.expanduser(p)
