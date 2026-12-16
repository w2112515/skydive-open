#!/usr/bin/env python3
"""Non-blocking always-on daemon: evaluates Sources + `pulse_24x7` Missions concurrently with workers.

Fixes v0 starvation bug where `run_queue()` blocked `evaluate_sources()` until the entire queue drained.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.policy import Policy  # noqa: E402
from sky.profiles import ProfileStore  # noqa: E402
from sky.scheduler import SkyServiceEngine, run_queue  # noqa: E402
from sky.tasks import TaskStore  # noqa: E402
from sky.triggers import evaluate_sources  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / ".state" / "skydive.db"))
    ap.add_argument("--tenants-dir", default=str(ROOT / ".tenants"))
    ap.add_argument("--sources", default=str(ROOT / ".state" / "sources.json"))
    ap.add_argument("--policy", default=str(ROOT / ".state" / "policy.json"))
    ap.add_argument("--interval", type=float, default=3.0)
    ap.add_argument("--max-workers", type=int, default=2)
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()

    sources_path = Path(args.sources)
    policy = Policy.load(args.policy)
    store = TaskStore(args.db)

    if args.once:
        sources = []
        if sources_path.exists():
            try:
                sources = json.loads(sources_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                sources = []
        evaluate_sources(store, policy, sources)
        store.trigger_due_missions()
        store.close()
        run_queue(args.db, max_workers=args.max_workers, policy_path=args.policy)
        return 0

    pstore = ProfileStore(args.tenants_dir)
    engine = SkyServiceEngine(store, pstore, max_active_slots=args.max_workers).start()
    try:
        while True:
            sources = []
            if sources_path.exists():
                try:
                    sources = json.loads(sources_path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    sources = []
            if sources:
                evaluate_sources(store, policy, sources)
            store.trigger_due_missions()
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
