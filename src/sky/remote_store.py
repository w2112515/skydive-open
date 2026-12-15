"""Client for the coordinator API — same surface as the parts of TaskStore a worker uses."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request


class RemoteStore:
    def __init__(self, base: str, token: str | None = None, timeout: float = 30.0):
        self.base = base.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _call(self, method: str, path: str, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"content-type": "application/json"}
        if self.token:
            headers["X-Sky-Token"] = self.token
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                return json.loads(raw.decode("utf-8")) if raw else None
        except urllib.error.HTTPError as e:
            if e.code == 204:
                return None
            raise

    def claim(self, worker: str):
        return self._call("POST", "/api/claim", {"worker": worker})

    def heartbeat(self, assignment_id: int) -> None:
        self._call("POST", "/api/heartbeat", {"assignment_id": assignment_id})

    def finish(self, task_id: int, status: str, report: str | None = None,
               assignment_id: int | None = None) -> None:
        self._call("POST", "/api/finish", {"task_id": task_id, "status": status, "report": report,
                                           "assignment_id": assignment_id})

    def add_step(self, task_id: int, step_no: int, action: dict, *, assignment_id=None,
                 grounded=None, outcome=None, before_path=None, after_path=None, latency_ms=None) -> None:
        self._call("POST", "/api/step", {
            "task_id": task_id, "step_no": step_no, "action": action,
            "assignment_id": assignment_id, "grounded": grounded, "outcome": outcome,
            "before_path": before_path, "after_path": after_path, "latency_ms": latency_ms,
        })

    def raise_attention(self, task_id: int, kind: str, question: str) -> None:
        self._call("POST", "/api/attention", {"task_id": task_id, "kind": kind, "question": question})

    def add_event(self, type_: str, detail: str | None = None) -> None:
        self._call("POST", "/api/event", {"type": type_, "detail": detail})

    def count_steps_day(self, profile: str) -> int:
        from urllib.parse import quote
        data = self._call("GET", "/api/steps_day?profile=" + quote(profile))
        return int((data or {}).get("count", 0))

    def list_steps(self, task_id: int) -> list[dict]:
        data = self._call("GET", f"/api/steps?task_id={int(task_id)}")
        return list((data or {}).get("steps", []))

    def get_box_cache(self, key: str) -> dict | None:
        from urllib.parse import quote
        data = self._call("GET", "/api/box_cache?key=" + quote(key))
        return (data or {}).get("value")

    def put_box_cache(self, key: str, box: dict, confidence: float | None = None) -> None:
        self._call("POST", "/api/box_cache", {"key": key, "box": box, "confidence": confidence})
