"""High-concurrency durable SQLite WAL ledger with multi-tenant isolation, WFQ, and VSCR playbooks.

Upgrades over v0:
1. Per-file schema memoization + `PRAGMA synchronous=NORMAL; busy_timeout=10000` + 6 composite indexes
   (eliminates per-request 11-table DDL re-execution and full-table `substr()` scans).
2. Strict `per-profile` atomic mutual exclusion + Multi-Tenant Round-Robin Fair Queueing (WFQ) inside
   `claim_next()` so a 100-account batch from Tenant A never starves Tenant B or corrupts profile Cookies.
3. Built-in tables for `tenants`, `missions` (`pulse_24x7` circadian scheduler), `rescue_tokens`,
   `usage_ledger`, and `visual_playbooks` (VSCR zero-Token reflex engine).
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  api_key_hash TEXT NOT NULL UNIQUE,
  last_claimed_at REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  goal TEXT NOT NULL,
  profile TEXT NOT NULL,
  planner TEXT NOT NULL DEFAULT 'auto',
  status TEXT NOT NULL DEFAULT 'queued',   -- queued | running | waiting_rescue | done | failed | blocked | denied | cancelled
  report TEXT,
  site TEXT NOT NULL DEFAULT '',
  result_schema TEXT,
  result_json TEXT,
  mission_id INTEGER,
  campaign_id INTEGER,
  role TEXT NOT NULL DEFAULT 'single',     -- single | canary | follower
  intent_key TEXT,
  params_json TEXT,
  not_before_ts REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS site_state (
  site TEXT PRIMARY KEY,
  last_finished REAL
);

CREATE TABLE IF NOT EXISTS tenant_site_state (
  tenant_id TEXT NOT NULL,
  site TEXT NOT NULL,
  last_started REAL,
  last_finished REAL,
  PRIMARY KEY(tenant_id, site)
);

CREATE TABLE IF NOT EXISTS campaigns (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  name TEXT NOT NULL DEFAULT '',
  site TEXT NOT NULL DEFAULT '',
  goal_template TEXT NOT NULL,
  intent_sig TEXT NOT NULL,
  viewport_bucket TEXT NOT NULL DEFAULT '1366x768',
  status TEXT NOT NULL DEFAULT 'canary_exploring', -- canary_exploring | wave_running | completed | partial | canary_halted
  total_targets INTEGER NOT NULL DEFAULT 0,
  canary_task_id INTEGER,
  stagger_min_s REAL NOT NULL DEFAULT 45.0,
  stagger_max_s REAL NOT NULL DEFAULT 110.0,
  webhook_url TEXT,
  summary_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS account_roster (
  tenant_id TEXT NOT NULL,
  profile TEXT NOT NULL,
  site TEXT NOT NULL DEFAULT '',
  handle TEXT NOT NULL DEFAULT '',
  mailbox_ref TEXT NOT NULL DEFAULT '',
  proxy_group TEXT NOT NULL DEFAULT 'direct',
  os_fingerprint TEXT NOT NULL DEFAULT 'macos',
  viewport_bucket TEXT NOT NULL DEFAULT '1366x768',
  stage TEXT NOT NULL DEFAULT 'provisioned',       -- provisioned | initializing | active | paused | needs_rescue
  notes TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  PRIMARY KEY(tenant_id, profile)
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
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

CREATE TABLE IF NOT EXISTS missions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  profile TEXT NOT NULL,
  site TEXT NOT NULL DEFAULT '',
  goal TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',   -- active | paused | stopped
  interval_min_s INTEGER NOT NULL DEFAULT 1500,
  interval_max_s INTEGER NOT NULL DEFAULT 2700,
  active_hour_start INTEGER NOT NULL DEFAULT 8,
  active_hour_end INTEGER NOT NULL DEFAULT 23,
  timezone_id TEXT NOT NULL DEFAULT 'UTC',
  max_steps_per_pulse INTEGER NOT NULL DEFAULT 15,
  watch_signals_json TEXT,
  signal_threshold REAL NOT NULL DEFAULT 0.65,
  cursor_dhash TEXT,
  cursor_summary TEXT,
  pulses_run INTEGER NOT NULL DEFAULT 0,
  next_wake_at REAL NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rescue_tokens (
  token_hash TEXT PRIMARY KEY,
  task_id INTEGER NOT NULL,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  reason TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  expires_at REAL NOT NULL,
  used_at TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  task_id INTEGER,
  profile TEXT NOT NULL DEFAULT '',
  steps INTEGER NOT NULL DEFAULT 0,
  reflex_steps INTEGER NOT NULL DEFAULT 0,
  desktop_seconds REAL NOT NULL DEFAULT 0.0,
  ds_in_tok INTEGER NOT NULL DEFAULT 0,
  ds_cache_tok INTEGER NOT NULL DEFAULT 0,
  ds_out_tok INTEGER NOT NULL DEFAULT 0,
  jev_calls INTEGER NOT NULL DEFAULT 0,
  decision_in_tok INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS visual_playbooks (
  playbook_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  site TEXT NOT NULL,
  intent_sig TEXT NOT NULL,
  viewport_bucket TEXT NOT NULL DEFAULT 'any',
  semantic_sop TEXT NOT NULL DEFAULT '',
  version INTEGER NOT NULL DEFAULT 1,
  playbook_json TEXT NOT NULL,
  runs INTEGER NOT NULL DEFAULT 0,
  hits INTEGER NOT NULL DEFAULT 0,
  fallbacks INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL,
  UNIQUE(tenant_id, site, intent_sig, viewport_bucket)
);

CREATE INDEX IF NOT EXISTS idx_tasks_status_site ON tasks(status, site, id);
CREATE INDEX IF NOT EXISTS idx_tasks_campaign ON tasks(campaign_id, status, id);
CREATE INDEX IF NOT EXISTS idx_tasks_tenant_profile ON tasks(tenant_id, profile, status);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at, profile, site);
CREATE INDEX IF NOT EXISTS idx_steps_task_created ON steps(task_id, created_at);
CREATE INDEX IF NOT EXISTS idx_assignments_status_hb ON assignments(status, heartbeat_at);
CREATE INDEX IF NOT EXISTS idx_missions_wake ON missions(status, next_wake_at);
CREATE INDEX IF NOT EXISTS idx_usage_tenant ON usage_ledger(tenant_id, created_at);
"""

_INITIALIZED_DBS: set[tuple[str, int]] = set()
_INIT_LOCK = threading.Lock()
_TASK_EVENTS_COND = threading.Condition()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _day_bounds(day: str | None) -> tuple[str, str]:
    d_str = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    dt = datetime.strptime(d_str[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    nxt = dt + timedelta(days=1)
    return dt.isoformat(timespec="seconds"), nxt.isoformat(timespec="seconds")


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def notify_task_state_change() -> None:
    with _TASK_EVENTS_COND:
        _TASK_EVENTS_COND.notify_all()


class TaskStore:
    def __init__(self, path: str | Path):
        p = Path(path).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        self.path = str(p)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, timeout=30.0, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=10000")

        inode = p.stat().st_ino if p.exists() else 0
        sig = (self.path, inode)
        if sig not in _INITIALIZED_DBS:
            with _INIT_LOCK:
                if sig not in _INITIALIZED_DBS:
                    self._migrate_schema()
                    _INITIALIZED_DBS.add((self.path, p.stat().st_ino if p.exists() else 0))

    def _migrate_schema(self) -> None:
        with self._lock:
            # Ensure legacy `tasks` table gets new columns BEFORE creating composite indexes on them!
            existing_tables = {
                r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if "tasks" in existing_tables:
                cols = {r[1] for r in self.conn.execute("PRAGMA table_info(tasks)")}
                migrations = [
                    ("site", "TEXT NOT NULL DEFAULT ''"),
                    ("tenant_id", "TEXT NOT NULL DEFAULT 'default'"),
                    ("result_schema", "TEXT"),
                    ("result_json", "TEXT"),
                    ("mission_id", "INTEGER"),
                    ("campaign_id", "INTEGER"),
                    ("role", "TEXT NOT NULL DEFAULT 'single'"),
                    ("intent_key", "TEXT"),
                    ("params_json", "TEXT"),
                    ("not_before_ts", "REAL NOT NULL DEFAULT 0"),
                ]
                for col_name, col_def in migrations:
                    if col_name not in cols:
                        self.conn.execute(f"ALTER TABLE tasks ADD COLUMN {col_name} {col_def}")
            if "events" in existing_tables:
                ecols = {r[1] for r in self.conn.execute("PRAGMA table_info(events)")}
                if "tenant_id" not in ecols:
                    self.conn.execute("ALTER TABLE events ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'")
            if "missions" in existing_tables:
                mcols = {r[1] for r in self.conn.execute("PRAGMA table_info(missions)")}
                if "watch_signals_json" not in mcols:
                    self.conn.execute("ALTER TABLE missions ADD COLUMN watch_signals_json TEXT")
                if "signal_threshold" not in mcols:
                    self.conn.execute(
                        "ALTER TABLE missions ADD COLUMN signal_threshold REAL NOT NULL DEFAULT 0.65"
                    )
            if "usage_ledger" in existing_tables:
                ucols = {r[1] for r in self.conn.execute("PRAGMA table_info(usage_ledger)")}
                if "decision_in_tok" not in ucols:
                    self.conn.execute(
                        "ALTER TABLE usage_ledger ADD COLUMN decision_in_tok INTEGER NOT NULL DEFAULT 0"
                    )
            if "visual_playbooks" in existing_tables:
                vp_cols = {r[1] for r in self.conn.execute("PRAGMA table_info(visual_playbooks)")}
                if "tenant_id" not in vp_cols or "viewport_bucket" not in vp_cols or "semantic_sop" not in vp_cols:
                    tid_expr = "tenant_id" if "tenant_id" in vp_cols else "'default'"
                    vb_expr = "viewport_bucket" if "viewport_bucket" in vp_cols else "'any'"
                    sop_expr = "semantic_sop" if "semantic_sop" in vp_cols else "''"
                    self.conn.executescript(
                        f"""
                        CREATE TABLE visual_playbooks_v3 (
                          playbook_id TEXT PRIMARY KEY,
                          tenant_id TEXT NOT NULL DEFAULT 'default',
                          site TEXT NOT NULL,
                          intent_sig TEXT NOT NULL,
                          viewport_bucket TEXT NOT NULL DEFAULT 'any',
                          semantic_sop TEXT NOT NULL DEFAULT '',
                          version INTEGER NOT NULL DEFAULT 1,
                          playbook_json TEXT NOT NULL,
                          runs INTEGER NOT NULL DEFAULT 0,
                          hits INTEGER NOT NULL DEFAULT 0,
                          fallbacks INTEGER NOT NULL DEFAULT 0,
                          updated_at TEXT NOT NULL,
                          UNIQUE(tenant_id, site, intent_sig, viewport_bucket)
                        );
                        INSERT OR IGNORE INTO visual_playbooks_v3
                          (playbook_id, tenant_id, site, intent_sig, viewport_bucket, semantic_sop, version, playbook_json, runs, hits, fallbacks, updated_at)
                          SELECT playbook_id, {tid_expr}, site, intent_sig, {vb_expr}, {sop_expr}, version, playbook_json, runs, hits, fallbacks, updated_at
                          FROM visual_playbooks;
                        DROP TABLE visual_playbooks;
                        ALTER TABLE visual_playbooks_v3 RENAME TO visual_playbooks;
                        """
                    )

            self.conn.executescript(SCHEMA)
            self.conn.commit()

    # -- multi-tenant auth --------------------------------------------------
    def create_tenant(self, name: str, *, tenant_id: str | None = None,
                      raw_api_key: str | None = None) -> dict[str, str]:
        tid = (tenant_id or f"t_{secrets.token_hex(4)}").strip()
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$", tid):
            raise ValueError(f"invalid tenant_id: {tenant_id!r} (expected [A-Za-z0-9_.-], 1..64 chars)")
        key = raw_api_key or f"sk_sky_{secrets.token_urlsafe(24)}"
        kh = hash_api_key(key)
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT INTO tenants(id, name, api_key_hash, last_claimed_at, created_at)"
                " VALUES (?,?,?,0,?)"
                " ON CONFLICT(id) DO UPDATE SET name=excluded.name, api_key_hash=excluded.api_key_hash",
                (tid, name, kh, now),
            )
            self.conn.commit()
        return {"tenant_id": tid, "name": name, "api_key": key}

    def authenticate_api_key(self, raw_api_key: str | None) -> dict | None:
        if not raw_api_key:
            return None
        kh = hash_api_key(raw_api_key.strip())
        with self._lock:
            row = self.conn.execute("SELECT * FROM tenants WHERE api_key_hash=?", (kh,)).fetchone()
            return dict(row) if row else None

    # -- task queue & fair multi-tenant claiming ----------------------------
    def enqueue(
        self,
        goal: str,
        profile: str,
        planner: str = "auto",
        site: str = "",
        *,
        tenant_id: str = "default",
        result_schema: dict | None = None,
        mission_id: int | None = None,
        campaign_id: int | None = None,
        role: str = "single",
        status: str = "queued",
        intent_key: str | None = None,
        task_params: dict[str, Any] | None = None,
        not_before_ts: float = 0.0,
    ) -> int:
        now = _now()
        schema_str = json.dumps(result_schema, ensure_ascii=False) if result_schema else None
        params_str = json.dumps(task_params, ensure_ascii=False) if task_params else None
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO tasks(tenant_id, goal, profile, planner, status, site, result_schema, mission_id, "
                "campaign_id, role, intent_key, params_json, not_before_ts, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant_id, goal, profile, planner, status, site, schema_str, mission_id,
                    campaign_id, role, intent_key, params_str, float(not_before_ts or 0.0), now, now,
                ),
            )
            self.conn.commit()
            tid = int(cur.lastrowid)
        notify_task_state_change()
        return tid

    def claim_next(
        self,
        worker: str,
        *,
        max_per_site: int | None = None,
        site_cooldown: float = 0.0,
        accept=None,
    ) -> dict | None:
        """Atomically claim the next queued task with WFQ tenant fairness + per-profile exclusivity."""
        with self._lock:
            prev_iso = self.conn.isolation_level
            self.conn.isolation_level = None
            try:
                self.conn.execute("BEGIN IMMEDIATE")
                rows = self.conn.execute(
                    "SELECT t.*, COALESCE(tn.last_claimed_at, 0) AS tenant_last_claim "
                    "FROM tasks t LEFT JOIN tenants tn ON tn.id = t.tenant_id "
                    "WHERE t.status='queued' "
                    "ORDER BY tenant_last_claim ASC, t.id ASC"
                ).fetchall()
                if not rows:
                    self.conn.execute("ROLLBACK")
                    return None

                # Pre-fetch currently active/frozen profiles & per-tenant running site counts in single indexed queries
                busy_profiles = {
                    (r[0], r[1])
                    for r in self.conn.execute(
                        "SELECT tenant_id, profile FROM tasks WHERE status IN ('running', 'waiting_rescue')"
                    ).fetchall()
                }
                site_running: dict[tuple[str, str], int] = {}
                if max_per_site is not None:
                    for t_name, s_name, cnt in self.conn.execute(
                        "SELECT tenant_id, site, COUNT(*) FROM tasks WHERE status='running' AND site!='' GROUP BY tenant_id, site"
                    ).fetchall():
                        site_running[(t_name or "default", s_name)] = int(cnt)

                row = None
                now_ts = time.time()
                for cand in rows:
                    nb_ts = float(cand["not_before_ts"] or 0.0)
                    if nb_ts > now_ts:
                        continue
                    t_id = cand["tenant_id"] or "default"
                    prof = cand["profile"]
                    # Hard per-profile exclusivity: never open two sandboxes on the same profile!
                    if (t_id, prof) in busy_profiles:
                        continue
                    site = cand["site"] or ""
                    if site:
                        if max_per_site is not None and site_running.get((t_id, site), 0) >= max_per_site:
                            continue
                        if site_cooldown > 0:
                            st = self.conn.execute(
                                "SELECT last_finished FROM tenant_site_state WHERE tenant_id=? AND site=?",
                                (t_id, site),
                            ).fetchone()
                            last_fin = float(st[0]) if (st is not None and st[0]) else None
                            if t_id == "default" and last_fin is not None:
                                leg = self.conn.execute(
                                    "SELECT last_finished FROM site_state WHERE site=?", (site,)
                                ).fetchone()
                                if leg is not None and leg[0] is not None:
                                    last_fin = min(last_fin, float(leg[0]))
                            if last_fin is not None and now_ts - last_fin < site_cooldown:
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
                    "UPDATE tasks SET status='running', updated_at=? WHERE id=?",
                    (now, row["id"]),
                )
                self.conn.execute(
                    "UPDATE tenants SET last_claimed_at=? WHERE id=?",
                    (now_ts, row["tenant_id"] or "default"),
                )
                cur = self.conn.execute(
                    "INSERT INTO assignments(task_id, worker, status, heartbeat_at, started_at) VALUES (?,?, 'running', ?, ?)",
                    (row["id"], worker, now_ts, now),
                )
                self.conn.execute("COMMIT")
                d = dict(row)
                d.pop("tenant_last_claim", None)
                d["status"] = "running"
                d["assignment_id"] = cur.lastrowid
            except Exception:
                try:
                    self.conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                self.conn.isolation_level = prev_iso

        notify_task_state_change()
        return d

    def set_task_status(self, task_id: int, status: str, *, report: str | None = None) -> None:
        now = _now()
        with self._lock:
            if report is not None:
                self.conn.execute(
                    "UPDATE tasks SET status=?, report=?, updated_at=? WHERE id=?",
                    (status, report, now, int(task_id)),
                )
            else:
                self.conn.execute(
                    "UPDATE tasks SET status=?, updated_at=? WHERE id=?",
                    (status, now, int(task_id)),
                )
            self.conn.commit()
        notify_task_state_change()

    def heartbeat(self, assignment_id: int) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE assignments SET heartbeat_at=? WHERE id=?", (time.time(), assignment_id)
            )
            self.conn.commit()

    def finish(
        self,
        task_id: int,
        status: str,
        report: str | None = None,
        assignment_id: int | None = None,
        *,
        result: Any = None,
    ) -> None:
        now = _now()
        res_str = json.dumps(result, ensure_ascii=False) if result is not None else None
        with self._lock:
            self.conn.execute(
                "UPDATE tasks SET status=?, report=?, result_json=COALESCE(?, result_json), updated_at=? WHERE id=?",
                (status, report, res_str, now, task_id),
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
            row = self.conn.execute("SELECT tenant_id, site FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row and row["site"]:
                fin_ts = time.time()
                t_id = row["tenant_id"] or "default"
                self.conn.execute(
                    "INSERT INTO site_state(site, last_finished) VALUES(?, ?)"
                    " ON CONFLICT(site) DO UPDATE SET last_finished=excluded.last_finished",
                    (row["site"], fin_ts),
                )
                self.conn.execute(
                    "INSERT INTO tenant_site_state(tenant_id, site, last_finished) VALUES(?, ?, ?)"
                    " ON CONFLICT(tenant_id, site) DO UPDATE SET last_finished=excluded.last_finished",
                    (t_id, row["site"], fin_ts),
                )
            self.conn.commit()
        notify_task_state_change()

    def wait_for_task(
        self,
        task_id: int,
        *,
        tenant_id: str | None = None,
        timeout: float = 45.0,
        wake_on_rescue: bool = True,
    ) -> dict | None:
        """Zero-Token server-side blocking long-poll for MCP `sky_dispatch` & `sky_task_wait`."""
        terminal = {"done", "failed", "blocked", "denied", "cancelled"}
        if wake_on_rescue:
            terminal.add("waiting_rescue")

        deadline = time.time() + max(0.0, min(120.0, float(timeout)))
        while True:
            t = self.get(task_id, tenant_id=tenant_id)
            if t is None:
                return None
            if t.get("status") in terminal or time.time() >= deadline:
                return t
            rem = deadline - time.time()
            with _TASK_EVENTS_COND:
                _TASK_EVENTS_COND.wait(timeout=min(0.4, max(0.05, rem)))

    def assignment_alive(self, assignment_id: int) -> bool:
        with self._lock:
            row = self.conn.execute("SELECT status FROM assignments WHERE id=?", (assignment_id,)).fetchone()
            return bool(row and row["status"] == "running")

    def add_step(
        self,
        task_id: int,
        step_no: int,
        action: dict,
        *,
        assignment_id: int | None = None,
        grounded: dict | None = None,
        outcome: dict | None = None,
        before_path: str | None = None,
        after_path: str | None = None,
        latency_ms: int | None = None,
    ) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO steps(task_id, assignment_id, step_no, action, grounded, outcome, before_path, after_path, latency_ms, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    task_id, assignment_id, step_no,
                    json.dumps(action, ensure_ascii=False),
                    json.dumps(grounded, ensure_ascii=False) if grounded is not None else None,
                    json.dumps(outcome, ensure_ascii=False) if outcome is not None else None,
                    before_path, after_path, latency_ms, _now(),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def list_steps(self, task_id: int) -> list[dict]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM steps WHERE task_id=? ORDER BY id", (task_id,)).fetchall()
            return [dict(r) for r in rows]

    # -- reads (tenant-scoped when `tenant_id` is passed) -------------------
    def get(self, task_id: int, *, tenant_id: str | None = None) -> dict | None:
        with self._lock:
            if tenant_id is not None:
                row = self.conn.execute(
                    "SELECT * FROM tasks WHERE id=? AND tenant_id=?", (int(task_id), tenant_id)
                ).fetchone()
            else:
                row = self.conn.execute("SELECT * FROM tasks WHERE id=?", (int(task_id),)).fetchone()
            if not row:
                return None
            d = dict(row)
            if d.get("result_json"):
                try:
                    d["result"] = json.loads(d["result_json"])
                except ValueError:
                    d["result"] = d["result_json"]
            return d

    def list(self, status: str | None = None, *, tenant_id: str | None = None, limit: int = 200) -> list[dict]:
        with self._lock:
            clauses = []
            args: list[Any] = []
            if status:
                clauses.append("t.status=?")
                args.append(status)
            if tenant_id is not None:
                clauses.append("t.tenant_id=?")
                args.append(tenant_id)
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = self.conn.execute(
                "SELECT t.*, (SELECT COUNT(*) FROM steps s WHERE s.task_id=t.id) AS steps_count "
                f"FROM tasks t{where} ORDER BY t.id DESC LIMIT ?",
                [*args, int(limit)],
            ).fetchall()
            # Preserve ascending order for legacy callers that did not specify tenant_id
            items = [dict(r) for r in rows]
            if tenant_id is None:
                items.reverse()
            return items

    def count(self, status: str, *, tenant_id: str | None = None) -> int:
        with self._lock:
            if tenant_id is not None:
                return int(self.conn.execute(
                    "SELECT COUNT(*) FROM tasks WHERE status=? AND tenant_id=?", (status, tenant_id)
                ).fetchone()[0])
            return int(self.conn.execute("SELECT COUNT(*) FROM tasks WHERE status=?", (status,)).fetchone()[0])

    # -- recovery -----------------------------------------------------------
    def recover_orphaned_rescues(self) -> int:
        """Unlock any `waiting_rescue` tasks left behind by a crashed/restarted gateway process."""
        now = _now()
        with self._lock:
            rows = self.conn.execute(
                "SELECT id FROM tasks WHERE status='waiting_rescue'"
            ).fetchall()
            if not rows:
                return 0
            for r in rows:
                tid = int(r["id"])
                self.conn.execute(
                    "UPDATE assignments SET status='ended', ended_at=?, report='daemon restarted during rescue' "
                    "WHERE task_id=? AND status='running'",
                    (now, tid),
                )
                self.conn.execute(
                    "UPDATE rescue_tokens SET status='expired', used_at=? WHERE task_id=? AND status='pending'",
                    (now, tid),
                )
                self.conn.execute(
                    "UPDATE tasks SET status='blocked', updated_at=?, "
                    "report='rescue session expired after service restart' WHERE id=? AND status='waiting_rescue'",
                    (now, tid),
                )
                self._cascade_canary_halt_locked(tid, now)
            self.conn.commit()
        notify_task_state_change()
        return len(rows)

    def _cascade_canary_halt_locked(self, task_id: int, now_iso: str) -> None:
        """Cascade expired/orphaned Canary failure to waiting followers so no campaign ever deadlocks."""
        c_row = self.conn.execute(
            "SELECT tenant_id, profile, campaign_id, role FROM tasks WHERE id=?", (int(task_id),)
        ).fetchone()
        if not c_row:
            return
        self.conn.execute(
            "UPDATE account_roster SET stage='paused', updated_at=? WHERE tenant_id=? AND profile=?",
            (now_iso, c_row["tenant_id"] or "default", c_row["profile"]),
        )
        if c_row["campaign_id"] and c_row["role"] == "canary":
            cid = int(c_row["campaign_id"])
            cur = self.conn.execute(
                "UPDATE tasks SET status='cancelled', report='halted_by_canary_failure', updated_at=? "
                "WHERE campaign_id=? AND status='awaiting_canary'",
                (now_iso, cid),
            )
            summary = json.dumps({
                "canary_task_id": int(task_id),
                "canary_status": "blocked",
                "halted_followers": int(cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0),
            }, ensure_ascii=False)
            self.conn.execute(
                "UPDATE campaigns SET status='canary_halted', summary_json=?, updated_at=? "
                "WHERE id=? AND status='canary_exploring'",
                (summary, now_iso, cid),
            )

    def requeue_stale(self, max_age_seconds: float = 600.0) -> int:
        now_ts = time.time()
        cutoff = now_ts - max_age_seconds
        with self._lock:
            rows = self.conn.execute(
                "SELECT a.id, a.task_id FROM assignments a JOIN tasks t ON t.id=a.task_id "
                "WHERE a.status='running' AND t.status='running' AND COALESCE(a.heartbeat_at, 0) < ?",
                (cutoff,),
            ).fetchall()
            stale_rescues = self.conn.execute(
                "SELECT t.id AS task_id FROM tasks t "
                "WHERE t.status='waiting_rescue' AND ("
                "  NOT EXISTS (SELECT 1 FROM assignments a WHERE a.task_id=t.id AND a.status='running' AND COALESCE(a.heartbeat_at, 0) >= ?) "
                "  OR (EXISTS (SELECT 1 FROM rescue_tokens rt WHERE rt.task_id=t.id) "
                "      AND NOT EXISTS (SELECT 1 FROM rescue_tokens rt WHERE rt.task_id=t.id AND rt.status='pending' AND rt.expires_at >= ?))"
                ")",
                (cutoff, now_ts),
            ).fetchall()
            if not rows and not stale_rescues:
                return 0
            now = _now()
            for r in rows:
                self.conn.execute(
                    "UPDATE assignments SET status='ended', ended_at=?, report='stale lease requeued' WHERE id=?",
                    (now, r["id"]),
                )
                self.conn.execute(
                    "UPDATE tasks SET status='queued', updated_at=?, report='requeued after stale lease' "
                    "WHERE id=? AND status='running'",
                    (now, r["task_id"]),
                )
            for sr in stale_rescues:
                tid = int(sr["task_id"])
                self.conn.execute(
                    "UPDATE assignments SET status='ended', ended_at=?, report='stale rescue expired' "
                    "WHERE task_id=? AND status='running'",
                    (now, tid),
                )
                self.conn.execute(
                    "UPDATE rescue_tokens SET status='expired', used_at=? WHERE task_id=? AND status='pending'",
                    (now, tid),
                )
                self.conn.execute(
                    "UPDATE tasks SET status='blocked', updated_at=?, report='rescue_expired_or_stale' "
                    "WHERE id=? AND status='waiting_rescue'",
                    (now, tid),
                )
                self._cascade_canary_halt_locked(tid, now)
            self.conn.commit()
        notify_task_state_change()
        return len(rows) + len(stale_rescues)

    # -- `pulse_24x7` circadian missions ------------------------------------
    @staticmethod
    def _compute_next_wake(
        now_ts: float,
        interval_min_s: int,
        interval_max_s: int,
        active_start: int,
        active_end: int,
        timezone_id: str,
    ) -> float:
        jitter = random.uniform(max(5, interval_min_s), max(interval_min_s + 1, interval_max_s))
        cand_ts = now_ts + jitter
        tz = timezone.utc
        if ZoneInfo is not None and timezone_id:
            try:
                tz = ZoneInfo(timezone_id)
            except Exception:  # noqa: BLE001
                tz = timezone.utc
        local_dt = datetime.fromtimestamp(cand_ts, tz=tz)
        if active_start < active_end:
            if local_dt.hour < active_start:
                wake_dt = local_dt.replace(hour=active_start, minute=random.randint(0, 25), second=0)
                return wake_dt.timestamp()
            if local_dt.hour >= active_end:
                nxt_day = (local_dt + timedelta(days=1)).replace(
                    hour=active_start, minute=random.randint(0, 25), second=0
                )
                return nxt_day.timestamp()
        elif active_start > active_end:
            # Cross-midnight window (e.g. 22..6): quiet hours are [active_end, active_start) on the same day
            if active_end <= local_dt.hour < active_start:
                wake_dt = local_dt.replace(hour=active_start, minute=random.randint(0, 25), second=0)
                return wake_dt.timestamp()
        return cand_ts

    @staticmethod
    def _hydrate_mission_row(row: Any) -> dict[str, Any] | None:
        if not row:
            return None
        d = dict(row)
        raw_sig = d.get("watch_signals_json")
        if raw_sig:
            try:
                parsed = json.loads(raw_sig)
                d["watch_signals"] = [str(s) for s in parsed if str(s).strip()] if isinstance(parsed, list) else []
            except (TypeError, ValueError):
                d["watch_signals"] = []
        else:
            d["watch_signals"] = []
        return d

    def create_mission(
        self,
        *,
        tenant_id: str,
        profile: str,
        goal: str,
        site: str = "",
        interval_min_s: int = 1500,
        interval_max_s: int = 2700,
        active_hour_start: int = 8,
        active_hour_end: int = 23,
        timezone_id: str = "UTC",
        max_steps_per_pulse: int = 15,
        watch_signals: list[str] | None = None,
        signal_threshold: float = 0.65,
        wake_immediately: bool = True,
    ) -> int:
        clean_signals: list[str] = []
        if watch_signals is not None:
            if not isinstance(watch_signals, (list, tuple)):
                raise ValueError("watch_signals must be a list of non-empty strings")
            for item in watch_signals:
                s = str(item or "").strip()
                if s:
                    clean_signals.append(s[:500])
            if len(clean_signals) > 2000:
                raise ValueError("watch_signals supports at most 2000 signal questions per mission")
        thresh = max(0.05, min(0.99, float(0.65 if signal_threshold is None else signal_threshold)))
        signals_json = json.dumps(clean_signals, ensure_ascii=False) if clean_signals else None

        now = _now()
        now_ts = time.time()
        next_wake = now_ts if wake_immediately else self._compute_next_wake(
            now_ts, interval_min_s, interval_max_s, active_hour_start, active_hour_end, timezone_id
        )
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO missions(tenant_id, profile, site, goal, status, interval_min_s, interval_max_s, "
                "active_hour_start, active_hour_end, timezone_id, max_steps_per_pulse, watch_signals_json, "
                "signal_threshold, next_wake_at, created_at, updated_at) "
                "VALUES (?,?,?,?,'active',?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant_id, profile, site, goal,
                    int(interval_min_s), int(interval_max_s),
                    int(active_hour_start), int(active_hour_end),
                    timezone_id or "UTC", int(max_steps_per_pulse),
                    signals_json, round(thresh, 4),
                    next_wake, now, now,
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def control_mission(self, mission_id: int, action: str, *, tenant_id: str | None = None) -> dict | None:
        status_map = {"pause": "paused", "resume": "active", "stop": "stopped"}
        if action not in status_map and action != "status":
            raise ValueError(f"unsupported mission action: {action!r}")
        with self._lock:
            q = "SELECT * FROM missions WHERE id=?" + (" AND tenant_id=?" if tenant_id else "")
            args = (int(mission_id), tenant_id) if tenant_id else (int(mission_id),)
            row = self.conn.execute(q, args).fetchone()
            if not row:
                return None
            if action != "status":
                new_st = status_map[action]
                wake = time.time() if action == "resume" else float(row["next_wake_at"])
                self.conn.execute(
                    "UPDATE missions SET status=?, next_wake_at=?, updated_at=? WHERE id=?",
                    (new_st, wake, _now(), int(mission_id)),
                )
                self.conn.commit()
                row = self.conn.execute("SELECT * FROM missions WHERE id=?", (int(mission_id),)).fetchone()
            return self._hydrate_mission_row(row)

    def get_mission(self, mission_id: int, *, tenant_id: str | None = None) -> dict | None:
        with self._lock:
            if tenant_id is not None:
                row = self.conn.execute(
                    "SELECT * FROM missions WHERE id=? AND tenant_id=?", (int(mission_id), tenant_id)
                ).fetchone()
            else:
                row = self.conn.execute("SELECT * FROM missions WHERE id=?", (int(mission_id),)).fetchone()
            return self._hydrate_mission_row(row)

    def list_missions(self, *, tenant_id: str | None = None) -> list[dict]:
        with self._lock:
            if tenant_id is not None:
                rows = self.conn.execute(
                    "SELECT * FROM missions WHERE tenant_id=? ORDER BY id DESC", (tenant_id,)
                ).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM missions ORDER BY id DESC").fetchall()
            return [m for m in (self._hydrate_mission_row(r) for r in rows) if m is not None]

    def update_mission_cursor(self, mission_id: int, *, cursor_dhash: str | None = None,
                              cursor_summary: str | None = None) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE missions SET cursor_dhash=COALESCE(?, cursor_dhash), "
                "cursor_summary=COALESCE(?, cursor_summary), updated_at=? WHERE id=?",
                (cursor_dhash, cursor_summary, _now(), int(mission_id)),
            )
            self.conn.commit()

    def trigger_due_missions(self, now_ts: float | None = None, *, tenant_id: str | None = None) -> list[int]:
        """Enqueue one pulse task for each active mission whose `next_wake_at` has arrived."""
        ts = time.time() if now_ts is None else float(now_ts)
        spawned: list[int] = []
        with self._lock:
            if tenant_id is not None:
                due = self.conn.execute(
                    "SELECT * FROM missions WHERE status='active' AND tenant_id=? AND next_wake_at <= ? "
                    "ORDER BY next_wake_at ASC",
                    (tenant_id, ts),
                ).fetchall()
            else:
                due = self.conn.execute(
                    "SELECT * FROM missions WHERE status='active' AND next_wake_at <= ? ORDER BY next_wake_at ASC",
                    (ts,),
                ).fetchall()
            for m in due:
                mid = int(m["id"])
                tid = m["tenant_id"]
                prof = m["profile"]
                # Skip if previous pulse for this profile is still queued/running/waiting_rescue
                inflight = self.conn.execute(
                    "SELECT COUNT(*) FROM tasks WHERE tenant_id=? AND profile=? "
                    "AND status IN ('queued','running','waiting_rescue')",
                    (tid, prof),
                ).fetchone()[0]
                nxt = self._compute_next_wake(
                    ts, int(m["interval_min_s"]), int(m["interval_max_s"]),
                    int(m["active_hour_start"]), int(m["active_hour_end"]), m["timezone_id"],
                )
                now = _now()
                if inflight == 0:
                    goal = m["goal"]
                    if m["cursor_summary"]:
                        goal = f"{goal} [Last pulse cursor: {m['cursor_summary'][:180]}]"
                    cur = self.conn.execute(
                        "INSERT INTO tasks(tenant_id, goal, profile, planner, status, site, mission_id, created_at, updated_at) "
                        "VALUES (?,?,?,'auto','queued',?,?,?,?)",
                        (tid, goal, prof, m["site"], mid, now, now),
                    )
                    spawned.append(int(cur.lastrowid))
                    self.conn.execute(
                        "UPDATE missions SET pulses_run=pulses_run+1, next_wake_at=?, updated_at=? WHERE id=?",
                        (nxt, now, mid),
                    )
                else:
                    self.conn.execute(
                        "UPDATE missions SET next_wake_at=?, updated_at=? WHERE id=?",
                        (nxt, now, mid),
                    )
            if due:
                self.conn.commit()
        if spawned:
            notify_task_state_change()
        return spawned

    # -- usage ledger & rescue tokens & VSCR playbooks ----------------------
    def record_usage(
        self,
        *,
        tenant_id: str,
        task_id: int | None = None,
        profile: str = "",
        steps: int = 0,
        reflex_steps: int = 0,
        desktop_seconds: float = 0.0,
        ds_in_tok: int = 0,
        ds_cache_tok: int = 0,
        ds_out_tok: int = 0,
        jev_calls: int = 0,
        decision_in_tok: int = 0,
    ) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO usage_ledger(tenant_id, task_id, profile, steps, reflex_steps, desktop_seconds, "
                "ds_in_tok, ds_cache_tok, ds_out_tok, jev_calls, decision_in_tok, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant_id, task_id, profile, int(steps), int(reflex_steps),
                    round(float(desktop_seconds), 2),
                    int(ds_in_tok), int(ds_cache_tok), int(ds_out_tok),
                    int(jev_calls), int(decision_in_tok), _now(),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def summarize_usage(self, tenant_id: str = "default") -> dict[str, Any]:
        with self._lock:
            row = self.conn.execute(
                "SELECT COUNT(*) AS runs, COALESCE(SUM(steps),0) AS steps, "
                "COALESCE(SUM(reflex_steps),0) AS reflex_steps, "
                "COALESCE(SUM(desktop_seconds),0.0) AS desktop_seconds, "
                "COALESCE(SUM(ds_in_tok),0) AS ds_in_tok, "
                "COALESCE(SUM(ds_cache_tok),0) AS ds_cache_tok, "
                "COALESCE(SUM(ds_out_tok),0) AS ds_out_tok, "
                "COALESCE(SUM(jev_calls),0) AS jev_calls, "
                "COALESCE(SUM(decision_in_tok),0) AS decision_in_tok "
                "FROM usage_ledger WHERE tenant_id=?",
                (tenant_id,),
            ).fetchone()
            return dict(row) if row else {}

    def save_rescue_token(self, *, token_hash: str, task_id: int, tenant_id: str,
                          reason: str, expires_at: float) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO rescue_tokens(token_hash, task_id, tenant_id, reason, status, expires_at, created_at) "
                "VALUES (?,?,?,?,'pending',?,?) "
                "ON CONFLICT(token_hash) DO UPDATE SET status='pending', expires_at=excluded.expires_at",
                (token_hash, int(task_id), tenant_id, reason, float(expires_at), _now()),
            )
            self.conn.commit()

    def consume_rescue_token(self, token_hash: str, *, status: str) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE rescue_tokens SET status=?, used_at=? WHERE token_hash=?",
                (status, _now(), token_hash),
            )
            self.conn.commit()

    def save_playbook(self, pb: dict[str, Any], *, tenant_id: str | None = None) -> None:
        tid = str(tenant_id or pb.get("tenant_id") or "default")
        vb = str(pb.get("viewport_bucket") or "any").strip().lower()
        sop = str(pb.get("semantic_sop") or "")
        t_suffix = hashlib.sha1(f"{tid}:{vb}".encode("utf-8")).hexdigest()[:8]
        raw_pb_id = str(pb["playbook_id"])
        scoped_id = raw_pb_id if raw_pb_id.endswith(f"_{t_suffix}") else f"{raw_pb_id}_{t_suffix}"
        stored_pb = {**pb, "playbook_id": scoped_id, "tenant_id": tid, "viewport_bucket": vb, "semantic_sop": sop}
        with self._lock:
            self.conn.execute(
                "INSERT INTO visual_playbooks(playbook_id, tenant_id, site, intent_sig, viewport_bucket, semantic_sop, "
                "version, playbook_json, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id, site, intent_sig, viewport_bucket) DO UPDATE SET "
                "playbook_id=excluded.playbook_id, semantic_sop=excluded.semantic_sop, version=excluded.version, "
                "playbook_json=excluded.playbook_json, updated_at=excluded.updated_at",
                (
                    scoped_id,
                    tid,
                    stored_pb["site"],
                    stored_pb["intent_sig"],
                    vb,
                    sop,
                    int(stored_pb.get("version", 1)),
                    json.dumps(stored_pb, ensure_ascii=False),
                    _now(),
                ),
            )
            self.conn.commit()

    def get_playbook(
        self,
        site: str,
        intent_sig: str,
        *,
        tenant_id: str = "default",
        viewport_bucket: str | None = None,
    ) -> dict[str, Any] | None:
        norm_site = (site or "generic").strip().lower()
        vb = (viewport_bucket or "").strip().lower()
        with self._lock:
            if vb and vb != "any":
                row = self.conn.execute(
                    "SELECT playbook_json FROM visual_playbooks "
                    "WHERE tenant_id=? AND site=? AND intent_sig=? AND viewport_bucket IN (?, 'any') "
                    "ORDER BY (viewport_bucket = ?) DESC, hits DESC, updated_at DESC LIMIT 1",
                    (tenant_id, norm_site, intent_sig, vb, vb),
                ).fetchone()
            else:
                row = self.conn.execute(
                    "SELECT playbook_json FROM visual_playbooks "
                    "WHERE tenant_id=? AND site=? AND intent_sig=? "
                    "ORDER BY (viewport_bucket = 'any') DESC, hits DESC, updated_at DESC LIMIT 1",
                    (tenant_id, norm_site, intent_sig),
                ).fetchone()
            if not row:
                return None
            try:
                return json.loads(row["playbook_json"])
            except ValueError:
                return None

    def record_playbook_run(self, playbook_id: str, *, hit: bool, tenant_id: str | None = None) -> None:
        with self._lock:
            t_clause = " AND tenant_id=?" if tenant_id is not None else ""
            t_args = (_now(), playbook_id, tenant_id) if tenant_id is not None else (_now(), playbook_id)
            if hit:
                self.conn.execute(
                    f"UPDATE visual_playbooks SET runs=runs+1, hits=hits+1, updated_at=? WHERE playbook_id=?{t_clause}",
                    t_args,
                )
            else:
                self.conn.execute(
                    f"UPDATE visual_playbooks SET runs=runs+1, fallbacks=fallbacks+1, updated_at=? WHERE playbook_id=?{t_clause}",
                    t_args,
                )
            self.conn.commit()

    def list_playbooks(self, *, tenant_id: str = "default") -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT playbook_id, tenant_id, site, intent_sig, viewport_bucket, semantic_sop, "
                "version, runs, hits, fallbacks, updated_at "
                "FROM visual_playbooks WHERE tenant_id=? ORDER BY hits DESC, updated_at DESC",
                (tenant_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # -- Campaigns & Tenant Account Roster ----------------------------------
    def create_campaign(
        self,
        *,
        tenant_id: str,
        name: str,
        site: str,
        goal_template: str,
        intent_sig: str,
        viewport_bucket: str,
        status: str,
        total_targets: int,
        stagger_min_s: float = 45.0,
        stagger_max_s: float = 110.0,
        webhook_url: str | None = None,
    ) -> int:
        now = _now()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO campaigns(tenant_id, name, site, goal_template, intent_sig, viewport_bucket, "
                "status, total_targets, stagger_min_s, stagger_max_s, webhook_url, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant_id, name, site, goal_template, intent_sig, viewport_bucket,
                    status, int(total_targets), float(stagger_min_s), float(stagger_max_s),
                    webhook_url, now, now,
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def set_campaign_canary(self, campaign_id: int, canary_task_id: int) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE campaigns SET canary_task_id=?, updated_at=? WHERE id=?",
                (int(canary_task_id), _now(), int(campaign_id)),
            )
            self.conn.commit()

    def get_campaign(self, campaign_id: int, *, tenant_id: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            if tenant_id is not None:
                row = self.conn.execute(
                    "SELECT * FROM campaigns WHERE id=? AND tenant_id=?", (int(campaign_id), tenant_id)
                ).fetchone()
            else:
                row = self.conn.execute("SELECT * FROM campaigns WHERE id=?", (int(campaign_id),)).fetchone()
            if not row:
                return None
            return self._attach_campaign_counts(dict(row))

    def _attach_campaign_counts(self, camp: dict[str, Any]) -> dict[str, Any]:
        cid = int(camp["id"])
        raw_hook = camp.pop("webhook_url", None)
        camp["webhook_configured"] = bool(raw_hook)
        counts: dict[str, int] = {}
        for st, cnt in self.conn.execute(
            "SELECT status, COUNT(*) FROM tasks WHERE campaign_id=? GROUP BY status", (cid,)
        ).fetchall():
            counts[str(st)] = int(cnt)
        camp["counts"] = {
            "done": counts.get("done", 0),
            "running": counts.get("running", 0),
            "queued": counts.get("queued", 0),
            "awaiting_canary": counts.get("awaiting_canary", 0),
            "waiting_rescue": counts.get("waiting_rescue", 0),
            "failed": counts.get("failed", 0) + counts.get("blocked", 0) + counts.get("denied", 0),
            "cancelled": counts.get("cancelled", 0),
        }
        pb = self.get_playbook(
            camp.get("site") or "generic",
            camp.get("intent_sig") or "",
            tenant_id=camp.get("tenant_id") or "default",
            viewport_bucket=camp.get("viewport_bucket") or "any",
        )
        camp["playbook_compiled"] = pb is not None
        camp["playbook_id"] = pb.get("playbook_id") if pb else None
        return camp

    def list_campaigns(self, *, tenant_id: str = "default", limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM campaigns WHERE tenant_id=? ORDER BY id DESC LIMIT ?",
                (tenant_id, int(limit)),
            ).fetchall()
            return [self._attach_campaign_counts(dict(r)) for r in rows]

    def list_campaign_tasks(self, campaign_id: int, *, tenant_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if tenant_id is not None:
                rows = self.conn.execute(
                    "SELECT * FROM tasks WHERE campaign_id=? AND tenant_id=? ORDER BY id ASC",
                    (int(campaign_id), tenant_id),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM tasks WHERE campaign_id=? ORDER BY id ASC",
                    (int(campaign_id),),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                if d.get("result_json"):
                    try:
                        d["result"] = json.loads(d["result_json"])
                    except ValueError:
                        d["result"] = d["result_json"]
                out.append(d)
            return out

    def wait_for_campaign(
        self,
        campaign_id: int,
        *,
        tenant_id: str | None = None,
        timeout: float = 45.0,
        wake_on_rescue: bool = True,
    ) -> dict[str, Any] | None:
        terminal = {"completed", "partial", "canary_halted"}
        deadline = time.time() + max(0.0, min(120.0, float(timeout)))
        while True:
            c = self.get_campaign(campaign_id, tenant_id=tenant_id)
            if c is None:
                return None
            if c.get("status") in terminal or time.time() >= deadline:
                return c
            if wake_on_rescue and (c.get("counts") or {}).get("waiting_rescue", 0) > 0:
                return c
            rem = deadline - time.time()
            with _TASK_EVENTS_COND:
                _TASK_EVENTS_COND.wait(timeout=min(0.4, max(0.05, rem)))

    def upsert_roster_account(
        self,
        *,
        tenant_id: str,
        profile: str,
        site: str = "",
        handle: str = "",
        mailbox_ref: str = "",
        proxy_group: str = "direct",
        os_fingerprint: str = "macos",
        viewport_bucket: str = "1366x768",
        stage: str = "provisioned",
        notes: str = "",
    ) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO account_roster(tenant_id, profile, site, handle, mailbox_ref, proxy_group, "
                "os_fingerprint, viewport_bucket, stage, notes, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id, profile) DO UPDATE SET "
                "site=CASE WHEN excluded.site!='' THEN excluded.site ELSE account_roster.site END, "
                "handle=CASE WHEN excluded.handle!='' THEN excluded.handle ELSE account_roster.handle END, "
                "mailbox_ref=CASE WHEN excluded.mailbox_ref!='' THEN excluded.mailbox_ref ELSE account_roster.mailbox_ref END, "
                "proxy_group=excluded.proxy_group, "
                "os_fingerprint=excluded.os_fingerprint, "
                "viewport_bucket=excluded.viewport_bucket, "
                "stage=excluded.stage, "
                "notes=CASE WHEN excluded.notes!='' THEN excluded.notes ELSE account_roster.notes END, "
                "updated_at=excluded.updated_at",
                (
                    tenant_id, profile, site, handle, mailbox_ref, proxy_group,
                    os_fingerprint, viewport_bucket, stage, notes, _now(),
                ),
            )
            self.conn.commit()

    def update_roster_stage(self, tenant_id: str, profile: str, stage: str) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE account_roster SET stage=?, updated_at=? WHERE tenant_id=? AND profile=?",
                (stage, _now(), tenant_id, profile),
            )
            self.conn.commit()

    def list_roster(self, *, tenant_id: str = "default") -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM account_roster WHERE tenant_id=? ORDER BY profile ASC",
                (tenant_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # -- policy events / attention / sources (indexed range queries) --------
    def add_event(self, type_: str, detail: str | None = None, *, tenant_id: str = "default") -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO events(tenant_id, type, detail, created_at) VALUES (?,?,?,?)",
                (tenant_id, type_, detail, _now()),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def list_events(self, limit: int = 100, *, tenant_id: str | None = None) -> list[dict]:
        with self._lock:
            if tenant_id is not None:
                rows = self.conn.execute(
                    "SELECT * FROM events WHERE tenant_id=? ORDER BY id DESC LIMIT ?",
                    (tenant_id, limit),
                ).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    def count_tasks_day(self, *, profile: str | None = None, site: str | None = None,
                        day: str | None = None) -> int:
        lo, hi = _day_bounds(day)
        sql = "SELECT COUNT(*) FROM tasks WHERE created_at >= ? AND created_at < ?"
        args: list[Any] = [lo, hi]
        if profile is not None:
            sql += " AND profile=?"
            args.append(profile)
        if site is not None:
            sql += " AND site=?"
            args.append(site)
        with self._lock:
            return int(self.conn.execute(sql, args).fetchone()[0])

    def raise_attention(self, task_id: int, kind: str, question: str) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO attention(task_id, kind, question, created_at) VALUES (?,?,?,?)",
                (task_id, kind, question, _now()),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def list_attention(self, open_only: bool = True) -> list[dict]:
        q = "SELECT * FROM attention" + (" WHERE answered_at IS NULL" if open_only else "") + " ORDER BY id"
        with self._lock:
            return [dict(r) for r in self.conn.execute(q).fetchall()]

    def answer_attention(self, attention_id: int, answer: str) -> dict:
        with self._lock:
            row = self.conn.execute("SELECT * FROM attention WHERE id=?", (attention_id,)).fetchone()
            if not row:
                raise ValueError("attention not found")
            now = _now()
            self.conn.execute("UPDATE attention SET answered_at=?, answer=? WHERE id=?", (now, answer, attention_id))
            self.conn.execute(
                "UPDATE tasks SET status='queued', report=?, updated_at=? WHERE id=? AND status IN ('blocked','waiting_rescue')",
                (f"human answered: {answer}", now, row["task_id"]),
            )
            self.conn.commit()
        notify_task_state_change()
        return {"task_id": row["task_id"], "answer": answer}

    def get_source_state(self, source_id: str) -> dict:
        with self._lock:
            row = self.conn.execute("SELECT * FROM source_state WHERE source_id=?", (source_id,)).fetchone()
            return dict(row) if row else {"source_id": source_id, "last_fired": None, "cursor": None}

    def set_source_state(self, source_id: str, *, last_fired: float | None = None,
                         cursor: str | None = None) -> None:
        with self._lock:
            cur = self.get_source_state(source_id)
            lf = cur["last_fired"] if last_fired is None else last_fired
            c = cur["cursor"] if cursor is None else cursor
            self.conn.execute(
                "INSERT INTO source_state(source_id, last_fired, cursor) VALUES (?,?,?)"
                " ON CONFLICT(source_id) DO UPDATE SET last_fired=excluded.last_fired, cursor=excluded.cursor",
                (source_id, lf, c),
            )
            self.conn.commit()

    def count_steps_day(self, profile: str, day: str | None = None) -> int:
        lo, hi = _day_bounds(day)
        with self._lock:
            row = self.conn.execute(
                "SELECT COUNT(*) FROM steps s JOIN tasks t ON t.id=s.task_id"
                " WHERE t.profile=? AND s.created_at >= ? AND s.created_at < ?",
                (profile, lo, hi),
            ).fetchone()
            return int(row[0])

    def mark_denied(self, task_id: int, reason: str) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE tasks SET status='denied', report=?, updated_at=? WHERE id=? AND status='queued'",
                (reason, _now(), task_id),
            )
            self.conn.commit()
        self.add_event("policy_denied_at_claim", json.dumps({"task_id": task_id, "reason": reason}, ensure_ascii=False))
        notify_task_state_change()

    # -- plan history / worker registry / grounding cache / sheets ----------
    def add_plan(self, task_id: int, steps: list[dict]) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO plans(task_id, steps, created_at) VALUES (?,?,?)",
                (task_id, json.dumps(steps, ensure_ascii=False), _now()),
            )
            self.conn.execute(
                "DELETE FROM plans WHERE task_id=? AND id NOT IN"
                " (SELECT id FROM plans WHERE task_id=? ORDER BY id DESC LIMIT 50)",
                (task_id, task_id),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def recent_plans(self, task_id: int, limit: int = 3) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, steps, created_at FROM plans WHERE task_id=? ORDER BY id DESC LIMIT ?",
                (task_id, int(limit)),
            ).fetchall()
        out = []
        for r in reversed(rows):
            try:
                steps = json.loads(r["steps"])
            except (ValueError, TypeError):
                steps = []
            out.append({"id": r["id"], "steps": steps, "created_at": r["created_at"]})
        return out

    def touch_worker(self, worker_id: str, assignment_id: int | None = None) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO workers(worker_id, last_seen, current_assignment) VALUES (?,?,?)"
                " ON CONFLICT(worker_id) DO UPDATE SET last_seen=excluded.last_seen,"
                " current_assignment=excluded.current_assignment",
                (worker_id, time.time(), assignment_id),
            )
            self.conn.commit()

    def clear_assignment(self, assignment_id: int, *, done: bool = False) -> None:
        with self._lock:
            if done:
                self.conn.execute(
                    "UPDATE workers SET current_assignment=NULL, last_seen=?, tasks_done=tasks_done+1"
                    " WHERE current_assignment=?",
                    (time.time(), assignment_id),
                )
            else:
                self.conn.execute(
                    "UPDATE workers SET current_assignment=NULL, last_seen=?"
                    " WHERE current_assignment=?",
                    (time.time(), assignment_id),
                )
            self.conn.commit()

    def list_workers(self, *, alive_within: float = 30.0) -> list[dict]:
        now = time.time()
        with self._lock:
            rows = self.conn.execute("SELECT * FROM workers ORDER BY worker_id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["alive"] = bool(d.get("last_seen") and now - float(d["last_seen"]) <= alive_within)
            out.append(d)
        return out

    def get_box_cache(self, key: str) -> dict | None:
        with self._lock:
            row = self.conn.execute("SELECT box, confidence FROM box_cache WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        try:
            return {"box": json.loads(row["box"]), "confidence": row["confidence"]}
        except (ValueError, TypeError):
            return None

    def put_box_cache(self, key: str, box: dict, confidence: float | None = None) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO box_cache(key, box, confidence, created_at) VALUES (?,?,?,?)"
                " ON CONFLICT(key) DO UPDATE SET box=excluded.box, confidence=excluded.confidence,"
                " created_at=excluded.created_at",
                (key, json.dumps(box, ensure_ascii=False), confidence, _now()),
            )
            # Bounded LRU-like eviction so `box_cache` never grows unbounded
            cnt = int(self.conn.execute("SELECT COUNT(*) FROM box_cache").fetchone()[0])
            if cnt > 2500:
                self.conn.execute(
                    "DELETE FROM box_cache WHERE key IN "
                    "(SELECT key FROM box_cache ORDER BY created_at ASC LIMIT 500)"
                )
            self.conn.commit()

    def get_sheet(self, task_id: int) -> dict | None:
        with self._lock:
            row = self.conn.execute("SELECT sheet FROM sheets WHERE task_id=?", (int(task_id),)).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["sheet"])
        except (ValueError, TypeError):
            return None

    def set_sheet(self, task_id: int, sheet: dict) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO sheets(task_id, sheet, updated_at) VALUES (?,?,?)"
                " ON CONFLICT(task_id) DO UPDATE SET sheet=excluded.sheet, updated_at=excluded.updated_at",
                (int(task_id), json.dumps(sheet, ensure_ascii=False), _now()),
            )
            self.conn.commit()

    def close(self) -> None:
        with self._lock:
            self.conn.close()
