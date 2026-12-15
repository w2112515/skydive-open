#!/usr/bin/env python3
"""Start the coordinator HTTP API (workers on other machines claim tasks here).

  python3 scripts/coordinator.py                       # 127.0.0.1 only, token optional
  SKY_API_TOKEN=... python3 scripts/coordinator.py --host 0.0.0.0 \\
      --tls-cert coord.pem --tls-key coord.key           # off localhost: token required, TLS advised
"""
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
    ap.add_argument("--token", default=None, help="shared worker token (default: SKY_API_TOKEN)")
    ap.add_argument("--tls-cert", default=None)
    ap.add_argument("--tls-key", default=None)
    ap.add_argument("--max-per-site", type=int, default=1)
    ap.add_argument("--site-cooldown", type=float, default=0.0)
    ap.add_argument("--stale-after", type=float, default=120.0,
                    help="seconds without heartbeat before a lease is recovered and the task requeued")
    ap.add_argument("--allow-plain-secrets", action="store_true",
                    help="also send profile secrets to non-loopback workers without TLS "
                         "(only inside an encrypted network such as a VPN)")
    args = ap.parse_args()
    try:
        srv = serve(args.db, host=args.host, port=args.port, policy_path=args.policy, token=args.token,
                    max_per_site=args.max_per_site, site_cooldown=args.site_cooldown,
                    stale_after=args.stale_after, tls_cert=args.tls_cert, tls_key=args.tls_key,
                    plain_secrets=args.allow_plain_secrets)
    except ValueError as exc:
        print(f"coordinator: {exc}", file=sys.stderr)
        return 2
    scheme = "https" if args.tls_cert else "http"
    print(f"coordinator: {scheme}://{args.host}:{args.port}", flush=True)
    if scheme == "http" and args.host not in ("127.0.0.1", "localhost", "::1"):
        print("coordinator: WARNING plain HTTP on a network interface - the worker token and task "
              "data travel unencrypted; profile secrets are withheld from remote workers "
              "(use --tls-cert/--tls-key)", file=sys.stderr, flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
