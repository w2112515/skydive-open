#!/usr/bin/env python3
"""Human-attention items and stop switches from the command line.

  attention_cli.py list                         open items (blocked tasks, risk reviews)
  attention_cli.py answer --id N --text approve answer an item: 'approve'/'reject' for a risk
                                                review; any text re-queues a blocked task
  attention_cli.py stop --task N | --all        ask running task(s) to stop (seen via heartbeat)
  attention_cli.py resume --task N              clear a stop request
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.tasks import TaskStore  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / ".state" / "skydive.db"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    a = sub.add_parser("answer")
    a.add_argument("--id", type=int, required=True)
    a.add_argument("--text", required=True)
    s = sub.add_parser("stop")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--task", type=int)
    g.add_argument("--all", action="store_true")
    r = sub.add_parser("resume")
    r.add_argument("--task", type=int, required=True)
    args = ap.parse_args()
    st = TaskStore(args.db)
    try:
        if args.cmd == "list":
            print(json.dumps(st.list_attention(open_only=True), ensure_ascii=False, indent=2))
        elif args.cmd == "answer":
            try:
                print(json.dumps(st.answer_attention(args.id, args.text), ensure_ascii=False))
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        elif args.cmd == "stop":
            n = st.request_stop(None if args.all else args.task)
            print(f"stop requested for {n} task(s)")
        else:
            n = st.request_stop(args.task, stop=False)
            print(f"stop cleared for {n} task(s)")
    finally:
        st.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
