"""Client for the coordinator API — same surface as the parts of TaskStore a worker uses."""
from __future__ import annotations

import base64
import json
import ssl
import urllib.error
import urllib.request
from urllib.parse import quote


class RemoteStore:
    def __init__(self, base: str, token: str | None = None, timeout: float = 30.0,
                 cafile: str | None = None):
        self.base = base.rstrip("/")
        self.token = token
        self.timeout = timeout
        # https coordinator: verify its certificate (cafile = its self-signed cert or private CA)
        self.ctx = ssl.create_default_context(cafile=cafile) if self.base.startswith("https") else None

    def _call(self, method: str, path: str, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"content-type": "application/json"}
        if self.token:
            headers["X-Sky-Token"] = self.token
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout, context=self.ctx) as r:
            raw = r.read()
            return json.loads(raw.decode("utf-8")) if raw else None

    def claim(self, worker: str):
        return self._call("POST", "/api/claim", {"worker": worker})

    def heartbeat(self, assignment_id: int) -> dict:
        return self._call("POST", "/api/heartbeat", {"assignment_id": assignment_id}) or {}

    def finish(self, task_id: int, status: str, report: str | None = None,
               assignment_id: int | None = None) -> bool:
        """False when the coordinator rejected the result because the lease was lost."""
        try:
            self._call("POST", "/api/finish", {"task_id": task_id, "status": status, "report": report,
                                               "assignment_id": assignment_id})
        except urllib.error.HTTPError as e:
            if e.code == 409:
                return False
            raise
        return True

    def add_step(self, task_id: int, step_no: int, action: dict, *, assignment_id=None,
                 grounded=None, outcome=None, before_path=None, after_path=None, latency_ms=None) -> None:
        self._call("POST", "/api/step", {
            "task_id": task_id, "step_no": step_no, "action": action,
            "assignment_id": assignment_id, "grounded": grounded, "outcome": outcome,
            "before_path": before_path, "after_path": after_path, "latency_ms": latency_ms,
        })

    def add_plan(self, task_id: int, steps: list[dict]) -> None:
        self._call("POST", "/api/plan", {"task_id": task_id, "steps": steps})

    def recent_plans(self, task_id: int, limit: int = 3) -> list[dict]:
        data = self._call("GET", f"/api/plans?task_id={int(task_id)}&limit={int(limit)}")
        return list((data or {}).get("plans", []))

    def raise_attention(self, task_id: int, kind: str, question: str, *, assignment_id=None,
                        step_no=None, action=None) -> int:
        data = self._call("POST", "/api/attention", {
            "task_id": task_id, "kind": kind, "question": question,
            "assignment_id": assignment_id, "step_no": step_no, "action": action})
        return int((data or {}).get("id", 0))

    def get_attention(self, attention_id: int) -> dict | None:
        return (self._call("GET", f"/api/attention?id={int(attention_id)}") or {}).get("attention")

    def close_attention(self, attention_id: int, answer: str) -> dict | None:
        data = self._call("POST", "/api/attention/close", {"id": attention_id, "answer": answer})
        return (data or {}).get("attention")

    def put_frame(self, task_id: int, assignment_id: int | None, name: str, data: bytes) -> None:
        self._call("POST", "/api/frame", {"task_id": task_id, "assignment_id": assignment_id,
                                          "name": name, "data": base64.b64encode(data).decode()})

    def add_event(self, type_: str, detail: str | None = None) -> None:
        self._call("POST", "/api/event", {"type": type_, "detail": detail})

    def count_steps_day(self, profile: str) -> int:
        data = self._call("GET", "/api/steps_day?profile=" + quote(profile))
        return int((data or {}).get("count", 0))

    def list_steps(self, task_id: int) -> list[dict]:
        data = self._call("GET", f"/api/steps?task_id={int(task_id)}")
        return list((data or {}).get("steps", []))
