#!/usr/bin/env python3
"""CLI: verify the exit IP/country/timezone seen through a profile's proxy."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.egress import check_egress, summarize_egress  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--proxy", default=None, help="http://[user:pass@]host:port (omit = direct)")
    ap.add_argument("--timezone", default=None, help="expected profile timezone, e.g. Asia/Shanghai")
    ap.add_argument("--url", default=None)
    args = ap.parse_args()
    kwargs = {"timeout": 15.0}
    if args.url:
        kwargs["url"] = args.url
    info = check_egress(args.proxy, **kwargs)
    print(json.dumps(summarize_egress(info, expected_timezone=args.timezone), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
