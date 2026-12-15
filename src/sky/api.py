"""Coordinator HTTP API: workers on other machines claim tasks and report back via HTTP."""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .policy import Policy
from .profiles import ProfileStore
from .tasks import TaskStore

ROOT = Path(__file__).resolve().parents[2]


def make_handler(db_path: str, *, policy_path: str | None = None, token: str | None = None,
                 max_per_site: int | None = 1, site_cooldown: float = 0.0):
    token = token or os.environ.get("SKY_API_TOKEN")
    policy_file = policy_path or str(ROOT / ".state" / "policy.json")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # noqa: D401
            pass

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
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return {}

        def _auth_ok(self) -> bool:
            if not token:
                return True
            return self.headers.get("X-Sky-Token") == token

        # -- routes ---------------------------------------------------------
        def do_GET(self):
            if not self._auth_ok():
                return self._json(401, {"error": "unauthorized"})
            u = urlparse(self.path)
            st = TaskStore(db_path)
            try:
                if u.path == "/api/health":
                    return self._json(200, {"ok": True})
                if u.path == "/api/tasks":
                    return self._json(200, {"tasks": st.list()})
                if u.path == "/api/workers":
                    return self._json(200, {"workers": st.list_workers()})
                if u.path == "/api/steps_day":
                    profile = (parse_qs(u.query).get("profile") or [""])[0]
                    return self._json(200, {"count": st.count_steps_day(profile)})
                if u.path == "/api/box_cache":
                    from urllib.parse import parse_qs as _pq
                    key = (_pq(u.query).get("key") or [""])[0]
                    v = st.get_box_cache(key) if key else None
                    return self._json(200, {"hit": v is not None, "value": v})
                if u.path == "/api/steps":
                    tid = int((parse_qs(u.query).get("task_id") or ["0"])[0])
                    return self._json(200, {"steps": st.list_steps(tid)})
            finally:
                st.close()
            self._json(404, {"error": "not found"})

        def do_POST(self):
            if not self._auth_ok():
                return self._json(401, {"error": "unauthorized"})
            u = urlparse(self.path)
            body = self._body()
            st = TaskStore(db_path)
            try:
                if u.path == "/api/claim":
                    policy = Policy.load(policy_file)

                    def accept(t):
                        return policy.site_allowed(t.get("site") or "")

                    for t in st.list("queued"):
                        if not accept(t):
                            st.mark_denied(t["id"], "site not allowed by current policy")
                    task = st.claim_next(str(body.get("worker") or "remote"),
                                         max_per_site=max_per_site, site_cooldown=site_cooldown,
                                         accept=accept)
                    if task is None:
                        return self._json(204, None)
                    st.touch_worker(str(body.get("worker") or "remote"), task["assignment_id"])
                    profile_store = ProfileStore(ROOT / ".profiles")
                    prof = profile_store.load(task["profile"]).to_dict()
                    budget = None
                    if policy.max_steps_per_profile_per_day is not None:
                        budget = policy.max_steps_per_profile_per_day - st.count_steps_day(task["profile"])
                    return self._json(200, {"task": task, "assignment_id": task["assignment_id"],
                                            "profile": prof, "step_budget": budget})
                if u.path == "/api/heartbeat":
                    aid = int(body["assignment_id"])
                    st.heartbeat(aid)
                    row = st.conn.execute("SELECT worker FROM assignments WHERE id=?", (aid,)).fetchone()
                    if row:
                        st.touch_worker(str(row["worker"]), aid)
                    return self._json(200, {"ok": True})
                if u.path == "/api/finish":
                    st.finish(int(body["task_id"]), str(body.get("status", "failed")),
                              body.get("report"), assignment_id=body.get("assignment_id"))
                    if body.get("assignment_id") is not None:
                        st.clear_assignment(int(body["assignment_id"]),
                                            done=body.get("status") == "done")
                    return self._json(200, {"ok": True})
                if u.path == "/api/step":
                    sid = st.add_step(int(body["task_id"]), int(body["step_no"]), body.get("action") or {},
                                      assignment_id=body.get("assignment_id"),
                                      grounded=body.get("grounded"), outcome=body.get("outcome"),
                                      before_path=body.get("before_path"), after_path=body.get("after_path"),
                                      latency_ms=body.get("latency_ms"))
                    return self._json(200, {"ok": True, "id": sid})
                if u.path == "/api/attention":
                    aid = st.raise_attention(int(body["task_id"]), str(body.get("kind", "blocked")),
                                             str(body.get("question", "")))
                    return self._json(200, {"ok": True, "id": aid})
                if u.path == "/api/box_cache":
                    st.put_box_cache(str(body.get("key", "")), body.get("box") or {},
                                     body.get("confidence"))
                    return self._json(200, {"ok": True})
                if u.path == "/api/event":
                    st.add_event(str(body.get("type", "event")), body.get("detail"))
                    return self._json(200, {"ok": True})
            finally:
                st.close()
            self._json(404, {"error": "not found"})

    return Handler


def serve(db_path: str, *, host: str = "127.0.0.1", port: int = 8770,
          policy_path: str | None = None, token: str | None = None,
          max_per_site: int | None = 1, site_cooldown: float = 0.0) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, port), make_handler(db_path, policy_path=policy_path, token=token,
                                                          max_per_site=max_per_site,
                                                          site_cooldown=site_cooldown))
    return srv
