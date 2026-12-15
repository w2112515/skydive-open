"""Coordinator HTTP API: workers on other machines claim tasks and report back via HTTP.

Security: every request must carry the shared token (X-Sky-Token, compared in constant time);
serve() refuses a non-loopback address without one. Claims return the profile - proxy
credentials and secrets included - so off localhost use TLS (tls_cert/tls_key here, or a TLS
reverse proxy). Results are fenced by lease: a worker whose stale assignment was recovered
gets 409 on /api/finish and can no longer upload frames.
"""
from __future__ import annotations

import base64
import binascii
import hmac
import ipaddress
import json
import os
import re
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .policy import Policy
from .profiles import ProfileStore
from .tasks import TaskStore

ROOT = Path(__file__).resolve().parents[2]
MAX_BODY = 8 * 1024 * 1024
_FRAME_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,80}\.(?:jpg|jpeg|png)")


class _HttpError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):  # ::ffff:127.0.0.1
        ip = ip.ipv4_mapped
    return ip.is_loopback


def make_handler(db_path: str, *, policy_path: str | None = None, token: str | None = None,
                 max_per_site: int | None = 1, site_cooldown: float = 0.0, stale_after: float = 120.0,
                 profiles_root: str | Path | None = None, shots_root: str | Path | None = None,
                 tls: bool = False, plain_secrets: bool = False):
    token = token or os.environ.get("SKY_API_TOKEN")
    policy_file = policy_path or str(ROOT / ".state" / "policy.json")
    profile_store = ProfileStore(profiles_root or ROOT / ".profiles")
    shots_dir = Path(shots_root or ROOT / ".screenshots" / "tasks")

    class Handler(BaseHTTPRequestHandler):
        timeout = 60  # per connection (also bounds a TLS handshake)

        def log_message(self, *a):  # noqa: D401
            pass

        def setup(self):
            super().setup()
            if isinstance(self.connection, ssl.SSLSocket):
                self.connection.do_handshake()  # in this thread, not in the accept loop

        # -- helpers --------------------------------------------------------
        def _json(self, code: int, payload):
            body = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return {}
            if n > MAX_BODY:
                raise _HttpError(413, "request body too large")
            try:
                data = json.loads(self.rfile.read(n).decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise _HttpError(400, f"invalid JSON: {exc}") from exc
            if not isinstance(data, dict):
                raise _HttpError(400, "JSON object expected")
            return data

        def _auth_ok(self) -> bool:
            if not token:
                return True
            got = self.headers.get("X-Sky-Token") or ""
            return hmac.compare_digest(got.encode("utf-8"), token.encode("utf-8"))

        def _dispatch(self, fn):
            if not self._auth_ok():
                return self._json(401, {"error": "unauthorized"})
            st = TaskStore(db_path, init_schema=False)
            try:
                code, payload = fn(st, urlparse(self.path))
            except _HttpError as exc:
                code, payload = exc.code, {"error": str(exc)}
            except (KeyError, TypeError, ValueError) as exc:
                code, payload = 400, {"error": f"bad request: {type(exc).__name__}: {exc}"}
            except Exception as exc:  # noqa: BLE001
                code, payload = 500, {"error": f"{type(exc).__name__}: {exc}"}
            finally:
                st.close()
            self._json(code, payload)

        # -- routes ---------------------------------------------------------
        def do_GET(self):
            self._dispatch(self._get)

        def do_POST(self):
            self._dispatch(self._post)

        def _get(self, st: TaskStore, u):
            q = parse_qs(u.query)

            def arg(name: str, default: str = "") -> str:
                return (q.get(name) or [default])[0]

            if u.path == "/api/health":
                return 200, {"ok": True}
            if u.path == "/api/tasks":
                return 200, {"tasks": st.list()}
            if u.path == "/api/workers":
                return 200, {"workers": st.list_workers()}
            if u.path == "/api/steps_day":
                return 200, {"count": st.count_steps_day(arg("profile"))}
            if u.path == "/api/steps":
                return 200, {"steps": st.list_steps(int(arg("task_id", "0")))}
            if u.path == "/api/plans":
                return 200, {"plans": st.recent_plans(int(arg("task_id", "0")), int(arg("limit", "3")))}
            if u.path == "/api/attention":
                return 200, {"attention": st.get_attention(int(arg("id", "0")))}
            return 404, {"error": "not found"}

        def _post(self, st: TaskStore, u):
            body = self._body()
            if u.path == "/api/claim":
                return self._claim(st, str(body.get("worker") or "remote"))
            if u.path == "/api/heartbeat":
                aid = int(body["assignment_id"])
                ans = st.heartbeat(aid)
                row = st.conn.execute("SELECT worker FROM assignments WHERE id=?", (aid,)).fetchone()
                if row and ans.get("lease") == "ok":
                    st.touch_worker(str(row["worker"]), aid)
                return 200, ans
            if u.path == "/api/finish":
                aid = body.get("assignment_id")
                ok = st.finish(int(body["task_id"]), str(body.get("status", "failed")), body.get("report"),
                               assignment_id=int(aid) if aid is not None else None)
                if not ok:
                    return 409, {"error": "lease lost: the assignment is no longer running"}
                if aid is not None:
                    st.clear_assignment(int(aid), done=body.get("status") == "done")
                return 200, {"ok": True}
            if u.path == "/api/step":
                sid = st.add_step(int(body["task_id"]), int(body["step_no"]), body.get("action") or {},
                                  assignment_id=body.get("assignment_id"),
                                  grounded=body.get("grounded"), outcome=body.get("outcome"),
                                  before_path=body.get("before_path"), after_path=body.get("after_path"),
                                  latency_ms=body.get("latency_ms"))
                return 200, {"ok": True, "id": sid}
            if u.path == "/api/plan":
                return 200, {"ok": True, "id": st.add_plan(int(body["task_id"]), list(body.get("steps") or []))}
            if u.path == "/api/attention":
                aid = st.raise_attention(int(body["task_id"]), str(body.get("kind", "blocked")),
                                         str(body.get("question", "")),
                                         assignment_id=body.get("assignment_id"),
                                         step_no=body.get("step_no"), action=body.get("action"))
                return 200, {"ok": True, "id": aid}
            if u.path == "/api/attention/close":
                return 200, {"attention": st.close_attention(int(body["id"]), str(body.get("answer", "expired")))}
            if u.path == "/api/frame":
                return self._frame(st, body)
            if u.path == "/api/event":
                st.add_event(str(body.get("type", "event")), body.get("detail"))
                return 200, {"ok": True}
            return 404, {"error": "not found"}

        def _claim(self, st: TaskStore, worker: str):
            st.requeue_stale(stale_after)  # recover leases of workers that went silent
            policy = Policy.load(policy_file)
            start_urls: dict[str, str | None] = {}

            def check(t: dict) -> tuple[bool, str]:
                name = t["profile"]
                if name not in start_urls:
                    start_urls[name] = profile_store.load(name).start_url
                return policy.task_allowed(t, start_urls[name])

            for t in st.list("queued"):  # policy may have changed since enqueue
                ok, reason = check(t)
                if not ok:
                    st.mark_denied(t["id"], reason)
            task = st.claim_next(worker, max_per_site=max_per_site, site_cooldown=site_cooldown,
                                 accept=lambda t: check(t)[0])
            if task is None:
                return 204, None
            st.touch_worker(worker, task["assignment_id"])
            budget = None
            if policy.max_steps_per_profile_per_day is not None:
                budget = policy.max_steps_per_profile_per_day - st.count_steps_day(task["profile"])
            prof = profile_store.load(task["profile"]).to_dict()
            # profile secrets leave this machine only over TLS (or to a loopback client, e.g. the
            # end of an SSH tunnel), unless the operator opted out with --allow-plain-secrets
            withheld = bool(prof.get("secrets")) and not (tls or plain_secrets
                                                          or _is_loopback(self.client_address[0]))
            if withheld:
                prof["secrets"] = None
            return 200, {"task": task, "assignment_id": task["assignment_id"],
                         "profile": prof, "secrets_withheld": withheld,
                         "step_budget": budget,
                         "limits": {"max_steps_per_task": policy.max_steps_per_task,
                                    "risk_threshold": policy.risk_threshold}}

        def _frame(self, st: TaskStore, body: dict):
            task_id = int(body["task_id"])
            aid = body.get("assignment_id")
            if aid is None or not st.assignment_alive(int(aid), task_id):
                return 409, {"error": "lease lost: the assignment is no longer running"}
            name = str(body.get("name", ""))
            if not _FRAME_NAME.fullmatch(name):
                raise _HttpError(400, "bad frame name")
            try:
                data = base64.b64decode(str(body.get("data", "")), validate=True)
            except (binascii.Error, ValueError) as exc:
                raise _HttpError(400, "frame data is not base64") from exc
            d = shots_dir / f"task-{task_id}"
            d.mkdir(parents=True, exist_ok=True)
            (d / name).write_bytes(data)
            return 200, {"ok": True}

    return Handler


def serve(db_path: str, *, host: str = "127.0.0.1", port: int = 8770,
          policy_path: str | None = None, token: str | None = None,
          max_per_site: int | None = 1, site_cooldown: float = 0.0, stale_after: float = 120.0,
          tls_cert: str | None = None, tls_key: str | None = None,
          plain_secrets: bool = False) -> ThreadingHTTPServer:
    token = token or os.environ.get("SKY_API_TOKEN")
    if not token and not _is_loopback(host):
        raise ValueError(f"refusing to listen on {host} without a token (set --token or SKY_API_TOKEN)")
    TaskStore(db_path).close()  # create / migrate the schema once; requests skip it
    srv = ThreadingHTTPServer((host, port), make_handler(db_path, policy_path=policy_path, token=token,
                                                          max_per_site=max_per_site,
                                                          site_cooldown=site_cooldown,
                                                          stale_after=stale_after,
                                                          tls=bool(tls_cert), plain_secrets=plain_secrets))
    if tls_cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(tls_cert, tls_key)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
    return srv
