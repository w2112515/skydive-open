#!/usr/bin/env python3
"""List or answer human-attention items (blocked tasks). Answering re-queues the task."""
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
    args = ap.parse_args()
    st = TaskStore(args.db)
    if args.cmd == "list":
        print(json.dumps(st.list_attention(open_only=True), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(st.answer_attention(args.id, args.text), ensure_ascii=False))
    st.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
