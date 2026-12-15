#!/usr/bin/env python3
"""Live view for operators: every task with its latest screenshot, STOP / RESUME, and the open
attention items (approve / reject a risk review, requeue a blocked task).

  python3 scripts/live_view.py --port 8765        -> http://127.0.0.1:8765

Run it next to the coordinator (remote workers upload their frames there) or the local
scheduler. STOP and review answers go through the task store, so they reach local and remote
workers alike (workers see a stop within one heartbeat, ~5 s).

Protection: binds 127.0.0.1 by default; every request must carry an expected Host header
(blocks DNS rebinding) and every POST the per-process form token (blocks cross-site requests
from pages open in any browser on this machine, including the agent's own).
"""
from __future__ import annotations

import argparse
import hmac
import html
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.tasks import TaskStore  # noqa: E402

SHOTS = ROOT / ".screenshots" / "tasks"
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


def latest_shot(task_id: int) -> Path | None:
    d = SHOTS / f"task-{task_id}"
    if not d.exists():
        return None
    files = [p for p in d.iterdir() if p.suffix.lower() in IMAGE_TYPES]
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def make_handler(db_path: str, *, csrf: str, allowed_hosts: set[str]):
    esc = html.escape

    def form(action: str, label: str, **fields) -> str:
        hidden = "".join(f'<input type="hidden" name="{esc(k)}" value="{esc(str(v))}">' for k, v in fields.items())
        return (f'<form method="post" action="{action}" style="display:inline">'
                f'<input type="hidden" name="csrf" value="{csrf}">{hidden}<button>{esc(label)}</button></form>')

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # noqa: D401
            pass

        def _send(self, code: int, body, ctype: str = "text/html; charset=utf-8", headers: dict | None = None):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Frame-Options", "DENY")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self) -> bool:
            return (self.headers.get("Host") or "").strip().lower() in allowed_hosts

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, "unexpected Host header", "text/plain")
            u = urlparse(self.path)
            if u.path == "/":
                return self._send(200, self._page())
            if u.path.startswith("/shot/"):
                try:
                    tid = int(u.path.split("/")[2])
                except (IndexError, ValueError):
                    return self._send(400, "bad task id", "text/plain")
                f = latest_shot(tid)
                if not f:
                    return self._send(404, "no screenshot", "text/plain")
                return self._send(200, f.read_bytes(), IMAGE_TYPES[f.suffix.lower()])
            self._send(404, "not found", "text/plain")

        def _page(self) -> str:
            st = TaskStore(db_path)
            try:
                tasks = st.list()
                attention = st.list_attention(open_only=True)
            finally:
                st.close()
            rows = []
            for t in reversed(tasks[-100:]):
                shot = latest_shot(t["id"])
                img = f'<img src="/shot/{t["id"]}?t={int(time.time())}" width="320">' if shot else ""
                status = esc(str(t["status"])) + (" (stop requested)" if t.get("stop_requested") else "")
                actions = ""
                if t["status"] in ("running", "queued"):
                    actions = form("/stop", "STOP", task=t["id"]) + " " + form("/resume", "RESUME", task=t["id"])
                rows.append(f'<tr><td>{t["id"]}</td><td>{esc(t["profile"])}</td><td>{esc(t["site"] or "")}</td>'
                            f'<td>{status}</td><td>{esc((t["goal"] or "")[:160])}</td>'
                            f'<td>{img}<br>{actions}</td></tr>')
            att_rows = []
            for a in attention:
                if a["kind"] == "risk_review":
                    buttons = (form("/answer", "APPROVE", attention=a["id"], answer="approve") + " "
                               + form("/answer", "REJECT", attention=a["id"], answer="reject"))
                else:
                    buttons = form("/answer", "REQUEUE", attention=a["id"], answer="requeued from live view")
                att_rows.append(f'<tr><td>{a["id"]}</td><td>{a["task_id"]}</td><td>{esc(a["kind"])}</td>'
                                f'<td>{esc(a["question"])}</td><td>{esc(a["created_at"])}</td><td>{buttons}</td></tr>')
            return ('<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="5">'
                    '<title>skydive-open live</title><h1>skydive-open live</h1>'
                    f'<p>{form("/stop", "STOP ALL RUNNING", all=1)}</p>'
                    '<h2>Needs a human</h2><table border="1"><tr><th>id</th><th>task</th><th>kind</th>'
                    '<th>question</th><th>since</th><th></th></tr>' + "".join(att_rows) + "</table>"
                    '<h2>Tasks</h2><table border="1"><tr><th>id</th><th>profile</th><th>site</th><th>status</th>'
                    '<th>goal</th><th>screen</th></tr>' + "".join(rows) + "</table>")

        def do_POST(self):
            if not self._host_ok():
                return self._send(403, "unexpected Host header", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            if n > 65536:
                return self._send(413, "too large", "text/plain")
            q = parse_qs(self.rfile.read(n).decode("utf-8", "replace")) if n > 0 else {}

            def arg(name: str) -> str | None:
                return (q.get(name) or [None])[0]

            if not hmac.compare_digest((arg("csrf") or "").encode(), csrf.encode()):
                return self._send(403, "missing or wrong form token (reload the page)", "text/plain")
            path = urlparse(self.path).path
            st = TaskStore(db_path)
            try:
                if path == "/stop" and arg("all") == "1":
                    st.request_stop(None)
                elif path in ("/stop", "/resume") and arg("task"):
                    st.request_stop(int(arg("task")), stop=(path == "/stop"))
                elif path == "/answer" and arg("attention") and arg("answer"):
                    st.answer_attention(int(arg("attention")), str(arg("answer")))
                else:
                    return self._send(400, "bad request", "text/plain")
            except ValueError as exc:
                return self._send(400, str(exc), "text/plain")
            finally:
                st.close()
            self._send(303, "", "text/plain", {"Location": "/"})

    return H


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / ".state" / "skydive.db"))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--allow-host", action="append", default=[],
                    help="extra Host header value to accept, e.g. myhost:8765 (when not on localhost)")
    args = ap.parse_args()
    hosts = {f"{args.host}:{args.port}", f"127.0.0.1:{args.port}", f"localhost:{args.port}"}
    hosts |= {h.lower() for h in args.allow_host}
    srv = ThreadingHTTPServer((args.host, args.port),
                              make_handler(args.db, csrf=secrets.token_urlsafe(24), allowed_hosts=hosts))
    print(f"live view: http://{args.host}:{args.port}", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
