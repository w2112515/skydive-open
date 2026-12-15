#!/usr/bin/env python3
"""Start the coordinator HTTP API (workers on other machines claim tasks here)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.api import serve  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / ".state" / "skydive.db"))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--policy", default=str(ROOT / ".state" / "policy.json"))
    ap.add_argument("--token", default=None)
    args = ap.parse_args()
    srv = serve(args.db, host=args.host, port=args.port, policy_path=args.policy, token=args.token)
    print(f"coordinator: http://{args.host}:{args.port}", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
