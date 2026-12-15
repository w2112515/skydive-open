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
  stop_requested INTEGER NOT NULL DEFAULT 0,  -- set by the live view / CLI, read via heartbeat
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
  answer TEXT,
  assignment_id INTEGER,   -- risk reviews: which lease / step / action the answer applies to
  step_no INTEGER,
  action TEXT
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

# created after the column migrations below (old databases get the columns first)
INDEXES = """
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, id);
CREATE INDEX IF NOT EXISTS idx_tasks_profile ON tasks(profile, status);
CREATE INDEX IF NOT EXISTS idx_tasks_site ON tasks(site, status);
CREATE INDEX IF NOT EXISTS idx_assign_task ON assignments(task_id, status);
CREATE INDEX IF NOT EXISTS idx_assign_status ON assignments(status, heartbeat_at);
CREATE INDEX IF NOT EXISTS idx_steps_task ON steps(task_id, step_no);
CREATE INDEX IF NOT EXISTS idx_plans_task ON plans(task_id, id);
CREATE INDEX IF NOT EXISTS idx_attention_open ON attention(answered_at, id);
"""

_MIGRATIONS = (
    ("tasks", "site", "TEXT NOT NULL DEFAULT ''"),
    ("tasks", "stop_requested", "INTEGER NOT NULL DEFAULT 0"),
    ("attention", "assignment_id", "INTEGER"),
    ("attention", "step_no", "INTEGER"),
    ("attention", "action", "TEXT"),
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TaskStore:
    def __init__(self, path: str | Path, *, init_schema: bool = True):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        if init_schema:
            self.conn.executescript(SCHEMA)
            for table, col, decl in _MIGRATIONS:
                cols = [r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")]
                if col not in cols:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            self.conn.executescript(INDEXES)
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
        """Atomically hand out the next queued task that respects per-site limits.

        At most one task per profile runs at a time: a Chrome profile directory can only be
        opened by one browser, a second Chrome on the same directory exits at once and hands
        its URL to the first one (the second worker would then act on an empty screen)."""
        old_level = self.conn.isolation_level
        self.conn.isolation_level = None
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._pick_claimable(max_per_site, site_cooldown, accept)
                if row is None:
                    self.conn.execute("ROLLBACK")
                    return None
                now = _now()
                self.conn.execute(
                    "UPDATE tasks SET status='running', updated_at=? WHERE id=?", (now, row["id"])
                )
                cur = self.conn.execute(
                    "INSERT INTO assignments(task_id, worker, status, heartbeat_at, started_at)"
                    " VALUES (?,?, 'running', ?, ?)",
                    (row["id"], worker, time.time(), now),
                )
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
        finally:
            self.conn.isolation_level = old_level
        d = dict(row)
        d["status"] = "running"
        d["assignment_id"] = cur.lastrowid
        return d

    def _pick_claimable(self, max_per_site, site_cooldown, accept):
        rows = self.conn.execute("SELECT * FROM tasks WHERE status='queued' ORDER BY id").fetchall()
        now_ts = time.time()
        for cand in rows:
            busy = self.conn.execute(
                "SELECT 1 FROM tasks WHERE profile=? AND status='running' LIMIT 1", (cand["profile"],)
            ).fetchone()
            if busy:
                continue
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
            return cand
        return None

    def heartbeat(self, assignment_id: int) -> dict:
        """Renew the lease. The answer carries the control signals for the worker:
        lease 'lost' (the assignment was recovered and the task requeued: stop acting now)
        and stop (an operator asked this task to stop)."""
        cur = self.conn.execute(
            "UPDATE assignments SET heartbeat_at=? WHERE id=? AND status='running'",
            (time.time(), assignment_id),
        )
        alive = cur.rowcount > 0
        stop = False
        if alive:
            row = self.conn.execute(
                "SELECT t.stop_requested FROM tasks t JOIN assignments a ON a.task_id=t.id WHERE a.id=?",
                (assignment_id,),
            ).fetchone()
            stop = bool(row and row[0])
        self.conn.commit()
        return {"lease": "ok" if alive else "lost", "stop": stop}

    def finish(self, task_id: int, status: str, report: str | None = None,
               assignment_id: int | None = None) -> bool:
        """Record a task result. Returns False (and changes nothing) when `assignment_id` no
        longer holds the lease: a worker whose stale lease was recovered must not overwrite
        the state of a task that has since been requeued or claimed by another worker."""
        now = _now()
        if assignment_id is not None:
            cur = self.conn.execute(
                "UPDATE assignments SET status='ended', ended_at=?, report=?"
                " WHERE id=? AND task_id=? AND status='running'",
                (now, report, assignment_id, task_id),
            )
            if cur.rowcount == 0:
                self.conn.rollback()
                return False
        else:
            self.conn.execute(
                "UPDATE assignments SET status='ended', ended_at=?, report=? WHERE task_id=? AND status='running'",
                (now, report, task_id),
            )
        self.conn.execute(
            "UPDATE tasks SET status=?, report=?, stop_requested=0, updated_at=? WHERE id=?",
            (status, report, now, task_id),
        )
        row = self.conn.execute("SELECT site FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row and row["site"]:
            self.conn.execute(
                "INSERT INTO site_state(site, last_finished) VALUES(?, ?)"
                " ON CONFLICT(site) DO UPDATE SET last_finished=excluded.last_finished",
                (row["site"], time.time()),
            )
        self.conn.commit()
        return True

    def assignment_alive(self, assignment_id: int, task_id: int | None = None) -> bool:
        row = self.conn.execute("SELECT status, task_id FROM assignments WHERE id=?", (assignment_id,)).fetchone()
        if not row or row["status"] != "running":
            return False
        return task_id is None or int(row["task_id"]) == int(task_id)

    def request_stop(self, task_id: int | None, stop: bool = True) -> int:
        """Ask a task (or, with task_id=None, every running task) to stop; workers see the
        flag in their next heartbeat answer. stop=False clears the flag again."""
        if task_id is None:
            cur = self.conn.execute("UPDATE tasks SET stop_requested=? WHERE status='running'", (int(stop),))
        else:
            cur = self.conn.execute("UPDATE tasks SET stop_requested=? WHERE id=?", (int(stop), task_id))
        self.conn.commit()
        return cur.rowcount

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
    def requeue_stale(self, max_age_seconds: float = 120.0) -> int:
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

    def raise_attention(self, task_id: int, kind: str, question: str, *,
                        assignment_id: int | None = None, step_no: int | None = None,
                        action: dict | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO attention(task_id, kind, question, created_at, assignment_id, step_no, action)"
            " VALUES (?,?,?,?,?,?,?)",
            (task_id, kind, question, _now(), assignment_id, step_no,
             json.dumps(action, ensure_ascii=False) if action is not None else None))
        self.conn.commit()
        return int(cur.lastrowid)

    def get_attention(self, attention_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM attention WHERE id=?", (attention_id,)).fetchone()
        return dict(row) if row else None

    def list_attention(self, open_only: bool = True) -> list[dict]:
        q = "SELECT * FROM attention" + (" WHERE answered_at IS NULL" if open_only else "") + " ORDER BY id"
        return [dict(r) for r in self.conn.execute(q)]

    def answer_attention(self, attention_id: int, answer: str) -> dict:
        """A human answer. A blocked task goes back to the queue; a running task's worker
        (waiting on a risk review) reads the answer itself."""
        row = self.conn.execute("SELECT * FROM attention WHERE id=?", (attention_id,)).fetchone()
        if not row:
            raise ValueError("attention not found")
        now = _now()
        cur = self.conn.execute("UPDATE attention SET answered_at=?, answer=? WHERE id=? AND answered_at IS NULL",
                                (now, answer, attention_id))
        if cur.rowcount == 0:
            # the first answer is the one a worker may already have acted on (or 'expired')
            raise ValueError(f"attention {attention_id} was already answered: {row['answer']}")
        self.conn.execute(
            "UPDATE tasks SET status='queued', report=?, updated_at=? WHERE id=? AND status='blocked'",
            (f"human answered: {answer}", now, row["task_id"]))
        self.conn.commit()
        return {"task_id": row["task_id"], "answer": answer}

    def close_attention(self, attention_id: int, answer: str) -> dict | None:
        """Close an item nobody answered (e.g. a review that timed out) without requeueing.
        Returns the row as it ends up: if a human answered first, their answer is kept."""
        self.conn.execute("UPDATE attention SET answered_at=?, answer=? WHERE id=? AND answered_at IS NULL",
                          (_now(), answer, attention_id))
        self.conn.commit()
        return self.get_attention(attention_id)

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
