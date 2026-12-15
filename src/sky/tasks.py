"""Durable task store (SQLite). Modeled on dsh-superagent's Ticket/Assignment split:
a task's lifecycle is independent of the worker that executes it. Only this module
writes the tables; claims are transactional so several schedulers can share a DB."""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  goal TEXT NOT NULL,
  profile TEXT NOT NULL,
  planner TEXT NOT NULL DEFAULT 'auto',
  status TEXT NOT NULL DEFAULT 'queued',   -- queued | running | done | failed | blocked
  report TEXT,
  site TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS site_state (
  site TEXT PRIMARY KEY,
  last_finished REAL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT NOT NULL,
  detail TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attention (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  question TEXT NOT NULL,
  created_at TEXT NOT NULL,
  answered_at TEXT,
  answer TEXT
);
CREATE TABLE IF NOT EXISTS workers (
  worker_id TEXT PRIMARY KEY,
  last_seen REAL,
  current_assignment INTEGER,
  tasks_done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sheets (
  task_id INTEGER PRIMARY KEY,
  sheet TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS box_cache (
  key TEXT PRIMARY KEY,
  box TEXT NOT NULL,
  confidence REAL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL,
  steps TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_state (
  source_id TEXT PRIMARY KEY,
  last_fired REAL,
  cursor TEXT
);
CREATE TABLE IF NOT EXISTS steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL,
  assignment_id INTEGER,
  step_no INTEGER NOT NULL,
  action TEXT NOT NULL,
  grounded TEXT,
  outcome TEXT,
  before_path TEXT,
  after_path TEXT,
  latency_ms INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assignments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL,
  worker TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'running',  -- running | ended
  heartbeat_at REAL,
  started_at TEXT NOT NULL,
  ended_at TEXT,
  report TEXT
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TaskStore:
    def __init__(self, path: str | Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(tasks)")]
        if "site" not in cols:
            self.conn.execute("ALTER TABLE tasks ADD COLUMN site TEXT NOT NULL DEFAULT ''")
        self.conn.commit()

    # -- writes -------------------------------------------------------------
    def enqueue(self, goal: str, profile: str, planner: str = "auto", site: str = "") -> int:
        now = _now()
        cur = self.conn.execute(
            "INSERT INTO tasks(goal, profile, planner, status, site, created_at, updated_at)"
            " VALUES (?,?,?,'queued',?,?,?)",
            (goal, profile, planner, site, now, now),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def claim_next(self, worker: str, *, max_per_site: int | None = None,
                   site_cooldown: float = 0.0, accept=None) -> dict | None:
        """Atomically hand out the next queued task that respects per-site limits."""
        self.conn.isolation_level = None
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            rows = self.conn.execute(
                "SELECT * FROM tasks WHERE status='queued' ORDER BY id"
            ).fetchall()
            row = None
            now_ts = time.time()
            for cand in rows:
                site = cand["site"] or ""
                if site:
                    if max_per_site is not None:
                        running = self.conn.execute(
                            "SELECT COUNT(*) FROM tasks WHERE site=? AND status='running'", (site,)
                        ).fetchone()[0]
                        if running >= max_per_site:
                            continue
                    if site_cooldown > 0:
                        st = self.conn.execute(
                            "SELECT last_finished FROM site_state WHERE site=?", (site,)
                        ).fetchone()
                        if st is not None and st[0] and now_ts - st[0] < site_cooldown:
                            continue
                if accept is not None and not accept(dict(cand)):
                    continue
                row = cand
                break
            if row is None:
                self.conn.execute("ROLLBACK")
                return None
            now = _now()
            self.conn.execute(
                "UPDATE tasks SET status='running', updated_at=? WHERE id=?", (now, row["id"])
            )
            cur = self.conn.execute(
                "INSERT INTO assignments(task_id, worker, status, heartbeat_at, started_at) VALUES (?,?, 'running', ?, ?)",
                (row["id"], worker, time.time(), now),
            )
            self.conn.execute("COMMIT")
            d = dict(row)
            d["status"] = "running"
            d["assignment_id"] = cur.lastrowid
            return d
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def heartbeat(self, assignment_id: int) -> None:
        self.conn.execute(
            "UPDATE assignments SET heartbeat_at=? WHERE id=?", (time.time(), assignment_id)
        )
        self.conn.commit()

    def finish(self, task_id: int, status: str, report: str | None = None,
               assignment_id: int | None = None) -> None:
        now = _now()
        self.conn.execute(
            "UPDATE tasks SET status=?, report=?, updated_at=? WHERE id=?", (status, report, now, task_id)
        )
        if assignment_id is not None:
            self.conn.execute(
                "UPDATE assignments SET status='ended', ended_at=?, report=? WHERE id=?",
                (now, report, assignment_id),
            )
        else:
            self.conn.execute(
                "UPDATE assignments SET status='ended', ended_at=?, report=? WHERE task_id=? AND status='running'",
                (now, report, task_id),
            )
        row = self.conn.execute("SELECT site FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row and row["site"]:
            self.conn.execute(
                "INSERT INTO site_state(site, last_finished) VALUES(?, ?)"
                " ON CONFLICT(site) DO UPDATE SET last_finished=excluded.last_finished",
                (row["site"], time.time()),
            )
        self.conn.commit()

    def assignment_alive(self, assignment_id: int) -> bool:
        row = self.conn.execute("SELECT status FROM assignments WHERE id=?", (assignment_id,)).fetchone()
        return bool(row and row["status"] == "running")

    def add_step(self, task_id: int, step_no: int, action: dict, *, assignment_id: int | None = None,
                 grounded: dict | None = None, outcome: dict | None = None,
                 before_path: str | None = None, after_path: str | None = None,
                 latency_ms: int | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO steps(task_id, assignment_id, step_no, action, grounded, outcome, before_path, after_path, latency_ms, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (task_id, assignment_id, step_no,
             json.dumps(action, ensure_ascii=False),
             json.dumps(grounded, ensure_ascii=False) if grounded is not None else None,
             json.dumps(outcome, ensure_ascii=False) if outcome is not None else None,
             before_path, after_path, latency_ms, _now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_steps(self, task_id: int) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM steps WHERE task_id=? ORDER BY id", (task_id,))
        return [dict(r) for r in rows]

    # -- reads --------------------------------------------------------------
    def get(self, task_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return dict(row) if row else None

    def list(self, status: str | None = None) -> list[dict]:
        if status:
            rows = self.conn.execute("SELECT * FROM tasks WHERE status=? ORDER BY id", (status,))
        else:
            rows = self.conn.execute("SELECT * FROM tasks ORDER BY id")
        return [dict(r) for r in rows]

    def count(self, status: str) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM tasks WHERE status=?", (status,)).fetchone()[0])

    # -- recovery -----------------------------------------------------------
    def requeue_stale(self, max_age_seconds: float = 600.0) -> int:
        """Assignments whose worker stopped heartbeating: end the lease and requeue the task."""
        cutoff = time.time() - max_age_seconds
        rows = self.conn.execute(
            "SELECT id, task_id FROM assignments WHERE status='running' AND COALESCE(heartbeat_at, 0) < ?",
            (cutoff,),
        ).fetchall()
        now = _now()
        for r in rows:
            self.conn.execute(
                "UPDATE assignments SET status='ended', ended_at=?, report='stale lease requeued' WHERE id=?",
                (now, r["id"]),
            )
            self.conn.execute(
                "UPDATE tasks SET status='queued', updated_at=?, report='requeued after stale lease' WHERE id=? AND status='running'",
                (now, r["task_id"]),
            )
        self.conn.commit()
        return len(rows)


    # -- policy events / attention / sources --------------------------------
    def add_event(self, type_: str, detail: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO events(type, detail, created_at) VALUES (?,?,?)", (type_, detail, _now()))
        self.conn.commit()
        return int(cur.lastrowid)

    def list_events(self, limit: int = 100) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def count_tasks_day(self, *, profile: str | None = None, site: str | None = None,
                        day: str | None = None) -> int:
        day = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        sql = "SELECT COUNT(*) FROM tasks WHERE substr(created_at,1,10)=?"
        args: list = [day]
        if profile is not None:
            sql += " AND profile=?"
            args.append(profile)
        if site is not None:
            sql += " AND site=?"
            args.append(site)
        return int(self.conn.execute(sql, args).fetchone()[0])

    def raise_attention(self, task_id: int, kind: str, question: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO attention(task_id, kind, question, created_at) VALUES (?,?,?,?)",
            (task_id, kind, question, _now()))
        self.conn.commit()
        return int(cur.lastrowid)

    def list_attention(self, open_only: bool = True) -> list[dict]:
        q = "SELECT * FROM attention" + (" WHERE answered_at IS NULL" if open_only else "") + " ORDER BY id"
        return [dict(r) for r in self.conn.execute(q)]

    def answer_attention(self, attention_id: int, answer: str) -> dict:
        row = self.conn.execute("SELECT * FROM attention WHERE id=?", (attention_id,)).fetchone()
        if not row:
            raise ValueError("attention not found")
        now = _now()
        self.conn.execute("UPDATE attention SET answered_at=?, answer=? WHERE id=?", (now, answer, attention_id))
        self.conn.execute(
            "UPDATE tasks SET status='queued', report=?, updated_at=? WHERE id=? AND status='blocked'",
            (f"human answered: {answer}", now, row["task_id"]))
        self.conn.commit()
        return {"task_id": row["task_id"], "answer": answer}

    def get_source_state(self, source_id: str) -> dict:
        row = self.conn.execute("SELECT * FROM source_state WHERE source_id=?", (source_id,)).fetchone()
        return dict(row) if row else {"source_id": source_id, "last_fired": None, "cursor": None}

    def set_source_state(self, source_id: str, *, last_fired: float | None = None,
                         cursor: str | None = None) -> None:
        cur = self.get_source_state(source_id)
        lf = cur["last_fired"] if last_fired is None else last_fired
        c = cur["cursor"] if cursor is None else cursor
        self.conn.execute(
            "INSERT INTO source_state(source_id, last_fired, cursor) VALUES (?,?,?)"
            " ON CONFLICT(source_id) DO UPDATE SET last_fired=excluded.last_fired, cursor=excluded.cursor",
            (source_id, lf, c))
        self.conn.commit()

    def count_steps_day(self, profile: str, day: str | None = None) -> int:
        day = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        row = self.conn.execute(
            "SELECT COUNT(*) FROM steps s JOIN tasks t ON t.id=s.task_id"
            " WHERE t.profile=? AND substr(s.created_at,1,10)=?", (profile, day)).fetchone()
        return int(row[0])

    def mark_denied(self, task_id: int, reason: str) -> None:
        self.conn.execute("UPDATE tasks SET status='denied', report=?, updated_at=? WHERE id=? AND status='queued'",
                          (reason, _now(), task_id))
        self.add_event("policy_denied_at_claim", json.dumps({"task_id": task_id, "reason": reason}, ensure_ascii=False))
        self.conn.commit()

    # -- plan history -------------------------------------------------------
    def add_plan(self, task_id: int, steps: list[dict]) -> int:
        cur = self.conn.execute("INSERT INTO plans(task_id, steps, created_at) VALUES (?,?,?)",
                                (task_id, json.dumps(steps, ensure_ascii=False), _now()))
        # keep only the newest 50 plans per task
        self.conn.execute("DELETE FROM plans WHERE task_id=? AND id NOT IN"
                          " (SELECT id FROM plans WHERE task_id=? ORDER BY id DESC LIMIT 50)",
                          (task_id, task_id))
        self.conn.commit()
        return int(cur.lastrowid)

    def recent_plans(self, task_id: int, limit: int = 3) -> list[dict]:
        rows = self.conn.execute("SELECT id, steps, created_at FROM plans WHERE task_id=?"
                                 " ORDER BY id DESC LIMIT ?", (task_id, int(limit))).fetchall()
        out = []
        for r in reversed(rows):  # oldest -> newest
            try:
                steps = json.loads(r["steps"])
            except (ValueError, TypeError):
                steps = []
            out.append({"id": r["id"], "steps": steps, "created_at": r["created_at"]})
        return out

    # -- worker registry -----------------------------------------------------
    def touch_worker(self, worker_id: str, assignment_id: int | None = None) -> None:
        self.conn.execute(
            "INSERT INTO workers(worker_id, last_seen, current_assignment) VALUES (?,?,?)"
            " ON CONFLICT(worker_id) DO UPDATE SET last_seen=excluded.last_seen,"
            " current_assignment=excluded.current_assignment",
            (worker_id, time.time(), assignment_id))
        self.conn.commit()

    def clear_assignment(self, assignment_id: int, *, done: bool = False) -> None:
        if done:
            self.conn.execute("UPDATE workers SET current_assignment=NULL, last_seen=?, tasks_done=tasks_done+1"
                              " WHERE current_assignment=?", (time.time(), assignment_id))
        else:
            self.conn.execute("UPDATE workers SET current_assignment=NULL, last_seen=?"
                              " WHERE current_assignment=?", (time.time(), assignment_id))
        self.conn.commit()

    def list_workers(self, *, alive_within: float = 30.0) -> list[dict]:
        now = time.time()
        rows = self.conn.execute("SELECT * FROM workers ORDER BY worker_id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["alive"] = bool(d.get("last_seen") and now - float(d["last_seen"]) <= alive_within)
            out.append(d)
        return out

    # -- grounding cache -----------------------------------------------------
    def get_box_cache(self, key: str) -> dict | None:
        row = self.conn.execute("SELECT box, confidence FROM box_cache WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        try:
            return {"box": json.loads(row["box"]), "confidence": row["confidence"]}
        except (ValueError, TypeError):
            return None

    def put_box_cache(self, key: str, box: dict, confidence: float | None = None) -> None:
        self.conn.execute(
            "INSERT INTO box_cache(key, box, confidence, created_at) VALUES (?,?,?,?)"
            " ON CONFLICT(key) DO UPDATE SET box=excluded.box, confidence=excluded.confidence,"
            " created_at=excluded.created_at",
            (key, json.dumps(box, ensure_ascii=False), confidence, _now()))
        self.conn.commit()

    # -- persistent task sheet ------------------------------------------------
    def get_sheet(self, task_id: int) -> dict | None:
        row = self.conn.execute("SELECT sheet FROM sheets WHERE task_id=?", (int(task_id),)).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["sheet"])
        except (ValueError, TypeError):
            return None

    def set_sheet(self, task_id: int, sheet: dict) -> None:
        self.conn.execute(
            "INSERT INTO sheets(task_id, sheet, updated_at) VALUES (?,?,?)"
            " ON CONFLICT(task_id) DO UPDATE SET sheet=excluded.sheet, updated_at=excluded.updated_at",
            (int(task_id), json.dumps(sheet, ensure_ascii=False), _now()))
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()
