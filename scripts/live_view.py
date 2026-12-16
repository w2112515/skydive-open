#!/usr/bin/env python3
"""Tiny live preview: latest screenshot per task + STOP / RESUME buttons.

  python3 scripts/live_view.py --port 8765
  GET  /            task table (auto refresh 3s)
  GET  /shot/<id>   latest screenshot for task
  POST /stop?task=N     write .state/STOP-<N> (worker stops at the next step)
  POST /resume?task=N   remove the stop file
"""
from __future__ import annotations

import argparse
import html
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.tasks import TaskStore  # noqa: E402

SHOTS = ROOT / ".screenshots" / "tasks"
STATE = ROOT / ".state"


def latest_shot(task_id: int) -> Path | None:
    d = SHOTS / f"task-{task_id}"
    if not d.exists():
        return None
    files = sorted(
        [*d.glob("*.jpg"), *d.glob("*.jpeg"), *d.glob("*.png")],
        key=lambda p: p.stat().st_mtime,
    )
    return files[-1] if files else None


def make_handler(db_path: str):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # noqa: D401
            pass

        def _send(self, code: int, body, ctype: str = "text/html; charset=utf-8"):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/":
                st = TaskStore(db_path)
                tasks = st.list()
                st.close()
                rows = []
                for t in tasks:
                    shot = latest_shot(t["id"])
                    img = f'<img src="/shot/{t["id"]}?t={int(time.time())}" width="320">' if shot else ""
                    rows.append(
                        f'<tr><td>{t["id"]}</td><td>{html.escape(t["profile"])}</td><td>{t["status"]}</td>'
                        f'<td>{img}<br>'
                        f'<form method="post" action="/stop?task={t["id"]}" style="display:inline">'
                        f'<button>STOP</button></form> '
                        f'<form method="post" action="/resume?task={t["id"]}" style="display:inline">'
                        f'<button>RESUME</button></form></td></tr>')
                page = ('<meta http-equiv="refresh" content="3"><h1>skydive-open live</h1>'
                        '<table border="1">' + "".join(rows) + "</table>")
                self._send(200, page)
            elif u.path.startswith("/shot/"):
                try:
                    tid = int(u.path.split("/")[2])
                except (IndexError, ValueError):
                    return self._send(400, "bad task id", "text/plain")
                f = latest_shot(tid)
                if not f:
                    return self._send(404, "no screenshot", "text/plain")
                mime = "image/png" if f.suffix.lower() == ".png" else "image/jpeg"
                self._send(200, f.read_bytes(), mime)
            else:
                self._send(404, "not found", "text/plain")

        def do_POST(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            tid = (q.get("task") or [None])[0]
            if u.path == "/stop" and tid:
                p = STATE / f"STOP-{tid}"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(str(time.time()))
                return self._send(200, f"STOP written for task {tid}")
            if u.path == "/approve" and tid:
                p = STATE / f"APPROVE-{tid}"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(str(time.time()))
                return self._send(200, f"APPROVED task {tid}")
            if u.path == "/resume" and tid:
                p = STATE / f"STOP-{tid}"
                if p.exists():
                    p.unlink()
                return self._send(200, f"RESUMED task {tid}")
            self._send(400, "task required", "text/plain")

    return H


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / ".state" / "skydive.db"))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), make_handler(args.db))
    print(f"live view: http://{args.host}:{args.port}", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
