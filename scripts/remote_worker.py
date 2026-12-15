#!/usr/bin/env python3
"""Remote worker: polls the coordinator for a task, runs it in a local Xvfb desktop,
reports steps/heartbeat/finish over HTTP. Runs anywhere that can reach the coordinator.

  python3 scripts/remote_worker.py --coordinator https://coord:8770 --ca coord-ca.pem
  (token from --token or SKY_API_TOKEN)"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.profiles import Profile, ProfileStore  # noqa: E402
from sky.remote_store import RemoteStore  # noqa: E402
from sky.worker import browser_preflight, run_claimed_task  # noqa: E402


def process(claim: dict, store: RemoteStore) -> str:
    task = claim["task"]
    profile = Profile.from_dict(claim.get("profile") or {"name": task["profile"]})
    if claim.get("secrets_withheld"):
        print(f"task {task['id']}: the coordinator withheld the profile secrets (no TLS); "
              "{{secret:...}} placeholders need SKY_SECRET_<NAME> on this machine", flush=True)
    limits = claim.get("limits") or {}
    pstore = ProfileStore(ROOT / ".profiles")
    pstore.save(profile)
    return run_claimed_task(store, task, profile, assignment_id=claim["assignment_id"], pstore=pstore,
                            hb_store_factory=lambda: store,
                            max_steps=int(limits.get("max_steps_per_task", 15)),
                            risk_threshold=float(limits.get("risk_threshold", 0.7)),
                            step_budget=claim.get("step_budget"), upload_frames=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--coordinator", required=True)
    ap.add_argument("--token", default=os.environ.get("SKY_API_TOKEN"))
    ap.add_argument("--ca", default=None, help="CA/cert file to trust for an https coordinator")
    ap.add_argument("--worker-id", default=None)
    ap.add_argument("--poll", type=float, default=2.0)
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()
    worker = args.worker_id or f"remote-{socket.gethostname()}-{os.getpid()}"
    try:
        browser_preflight()
    except Exception as exc:  # noqa: BLE001
        print(f"remote worker: the browser cannot start here, not claiming tasks: {exc}\n"
              "  (in a container see README 'Docker': Chrome's sandbox needs user namespaces)",
              file=sys.stderr, flush=True)
        return 3
    store = RemoteStore(args.coordinator, args.token, cafile=args.ca)
    while True:
        try:
            claim = store.claim(worker)
        except Exception as exc:  # noqa: BLE001  (coordinator down / network): retry, say why
            print(f"claim failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            if args.once:
                return 1
            time.sleep(max(args.poll, 5.0))
            continue
        if claim:
            process(claim, store)
            if args.once:
                break
        else:
            if args.once:
                break
            time.sleep(args.poll)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
