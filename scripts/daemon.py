#!/usr/bin/env python3
"""Always-on pass loop: each tick evaluates Sources (through Policy), then drains the queue."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.policy import Policy  # noqa: E402
from sky.scheduler import run_queue  # noqa: E402
from sky.tasks import TaskStore  # noqa: E402
from sky.triggers import evaluate_sources  # noqa: E402
from sky.worker import browser_preflight  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / ".state" / "skydive.db"))
    ap.add_argument("--sources", default=str(ROOT / ".state" / "sources.json"))
    ap.add_argument("--policy", default=str(ROOT / ".state" / "policy.json"))
    ap.add_argument("--interval", type=float, default=5.0)
    ap.add_argument("--max-workers", type=int, default=2)
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()

    try:
        browser_preflight()
    except Exception as exc:  # noqa: BLE001  (would fail every task it starts)
        print(f"[daemon] the browser cannot start here: {exc}", file=sys.stderr, flush=True)
        return 3
    sources_path = Path(args.sources)
    last_error = None
    while True:
        policy = Policy.load(args.policy)  # re-read every tick: edits apply without a restart
        sources = []
        if sources_path.exists():
            try:
                sources = json.loads(sources_path.read_text(encoding="utf-8"))
                last_error = None
            except json.JSONDecodeError as exc:
                if str(exc) != last_error:  # say it once per distinct error, not every tick
                    print(f"[daemon] {sources_path} is not valid JSON ({exc}); no sources are evaluated "
                          "until it is fixed", file=sys.stderr, flush=True)
                last_error = str(exc)
                sources = []
        store = TaskStore(args.db)
        created = evaluate_sources(store, policy, sources)
        queued = store.count("queued")
        store.close()
        if created or queued:
            print(f"[daemon] triggered={created} queued={queued}", flush=True)
            run_queue(args.db, max_workers=args.max_workers, policy_path=args.policy)
        if args.once:
            break
        time.sleep(args.interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
