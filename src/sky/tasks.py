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
import mimetypes
import random
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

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
  idle_streak INTEGER NOT NULL DEFAULT 0,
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

CREATE TABLE IF NOT EXISTS visual_skills (
  skill_key TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  site TEXT NOT NULL,
  skill_name TEXT NOT NULL,
  params_json TEXT NOT NULL DEFAULT '[]',
  postcondition_kind TEXT NOT NULL DEFAULT 'screen_changed',
  variants_json TEXT NOT NULL,
  runs INTEGER NOT NULL DEFAULT 0,
  hits INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL,
  UNIQUE(tenant_id, site, skill_name)
);

CREATE TABLE IF NOT EXISTS task_artifacts (
  artifact_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  task_id INTEGER NOT NULL,
  profile TEXT NOT NULL,
  filename TEXT NOT NULL,
  mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
  size_bytes INTEGER NOT NULL DEFAULT 0,
  sha256 TEXT NOT NULL DEFAULT '',
  host_path TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS interaction_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  profile TEXT NOT NULL,
  site TEXT NOT NULL DEFAULT '',
  task_id INTEGER,
  action_kind TEXT NOT NULL DEFAULT 'reply',
  target_key TEXT NOT NULL DEFAULT '',
  target_url TEXT NOT NULL DEFAULT '',
  reply_text TEXT NOT NULL DEFAULT '',
  created_ts REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_status_site ON tasks(status, site, id);
CREATE INDEX IF NOT EXISTS idx_tasks_campaign ON tasks(campaign_id, status, id);
CREATE INDEX IF NOT EXISTS idx_tasks_tenant_profile ON tasks(tenant_id, profile, status);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at, profile, site);
CREATE INDEX IF NOT EXISTS idx_steps_task_created ON steps(task_id, created_at);
CREATE INDEX IF NOT EXISTS idx_assignments_status_hb ON assignments(status, heartbeat_at);
CREATE INDEX IF NOT EXISTS idx_missions_wake ON missions(status, next_wake_at);
CREATE INDEX IF NOT EXISTS idx_usage_tenant ON usage_ledger(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_artifacts_task ON task_artifacts(tenant_id, task_id, created_at);
CREATE INDEX IF NOT EXISTS idx_interactions_target ON interaction_ledger(tenant_id, site, target_key, created_ts);
CREATE INDEX IF NOT EXISTS idx_interactions_profile ON interaction_ledger(tenant_id, profile, site, created_ts);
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


def compute_mission_idle_backoff_factor(idle_streak: int) -> float:
    """3-tier adaptive idle pulse backoff (`1.0x` active -> `2.0x` at >=3 noops -> `4.0x` at >=6 noops)."""
    s = max(0, int(idle_streak or 0))
    if s >= 6:
        return 4.0
    if s >= 3:
        return 2.0
    return 1.0


def notify_task_state_change() -> None:
    with _TASK_EVENTS_COND:
        _TASK_EVENTS_COND.notify_all()


def canonical_interaction_target_key(site: str, raw_url_or_text: str) -> str:
    """Normalize thread/post URLs or card titles into a deterministic, idempotent fleet deduplication key."""
    raw = (raw_url_or_text or "").strip()
    if not raw:
        return ""
    if raw.startswith("text:"):
        return raw[:200]
    norm_site = (site or "generic").strip().lower()
    if re.match(r"^[a-z0-9.-]+\.[a-z]{2,}/[^\s]*$", raw, re.IGNORECASE):
        raw = f"https://{raw}"
    if raw.startswith(("http://", "https://")):
        try:
            u = urlparse(raw)
        except ValueError:
            return ""
        host = (u.hostname or "").lower().strip(".")
        if host.startswith("www."):
            host = host[4:]
        if host == "old.reddit.com":
            host = "reddit.com"
        if host == "twitter.com":
            host = "x.com"
        path = re.sub(r"/+", "/", (u.path or "/")).rstrip("/")
        # Reddit thread root: `/r/<sub>/comments/<post_id>[/<slug>[/<comment_id>]]` -> `reddit.com/r/<sub>/comments/<post_id>`
        m_red = re.match(r"^(/r/[^/]+/comments/[A-Za-z0-9]+)", path, re.IGNORECASE)
        if m_red and "reddit" in host:
            return f"reddit.com{m_red.group(1).lower()}"
        # X/Twitter status root: `/<handle>/status/<id>` -> `x.com/status/<id>`
        m_x = re.search(r"/status/(\d+)", path, re.IGNORECASE)
        if m_x and host in ("x.com", "mobile.x.com"):
            return f"x.com/status/{m_x.group(1)}"
        # Discourse topic root: `/t/<slug>/<topic_id>[/<floor>]` or `/t/<topic_id>` -> `<host>/t/<topic_id>`
        m_disc = re.match(r"^/t/(?:[^/]+/)?(\d+)(?:/\d+)?$", path, re.IGNORECASE)
        if m_disc:
            return f"{host}/t/{m_disc.group(1)}"
        # Xiaohongshu note root: `/explore/<note_id>` or `/discovery/item/<note_id>`
        m_xhs = re.search(r"/(?:explore|discovery/item)/([A-Za-z0-9]+)", path)
        if m_xhs and "xiaohongshu" in host:
            return f"xiaohongshu.com/explore/{m_xhs.group(1)}"
        return f"{host}{path}".lower()[:200]

    norm_txt = re.sub(r"\s+", " ", raw).strip().lower()
    if len(norm_txt) < 6:
        return ""
    return f"text:{norm_site}:{norm_txt[:120]}"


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
                if "idle_streak" not in mcols:
                    self.conn.execute(
                        "ALTER TABLE missions ADD COLUMN idle_streak INTEGER NOT NULL DEFAULT 0"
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
            if self.conn.in_transaction:
                self.conn.commit()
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

    def last_ended_assignment_status(self, task_id: int) -> str | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT status FROM assignments WHERE task_id=? AND status != 'running' ORDER BY id DESC LIMIT 1",
                (int(task_id),),
            ).fetchone()
            return str(row["status"]) if row else None

    def defer_task_for_cooldown(
        self,
        task_id: int,
        retry_after_s: float,
        *,
        assignment_id: int | None = None,
        reason: str = "rate_limited",
        max_deferrals: int = 3,
    ) -> bool:
        """Return task to `'queued'` with `not_before_ts` so rate-limited accounts release slots in 0 Tokens.

        Returns `False` if the task has already hit `max_deferrals` so caller can mark it `'blocked'`.
        """
        now_iso = _now()
        wake_ts = round(time.time() + max(10.0, min(7200.0, float(retry_after_s))), 2)
        with self._lock:
            prev_n = int(
                self.conn.execute(
                    "SELECT COUNT(*) FROM assignments WHERE task_id=? AND status='cooldown_deferred'",
                    (int(task_id),),
                ).fetchone()[0]
            )
            if prev_n >= int(max_deferrals):
                return False
            rep = json.dumps(
                {
                    "status": "cooldown_deferred",
                    "retry_at_ts": wake_ts,
                    "deferral_count": prev_n + 1,
                    "reason": str(reason)[:180],
                },
                ensure_ascii=False,
            )
            if assignment_id is not None:
                self.conn.execute(
                    "UPDATE assignments SET status='cooldown_deferred', ended_at=?, report=? WHERE id=?",
                    (now_iso, rep, int(assignment_id)),
                )
            else:
                self.conn.execute(
                    "UPDATE assignments SET status='cooldown_deferred', ended_at=?, report=? "
                    "WHERE task_id=? AND status='running'",
                    (now_iso, rep, int(task_id)),
                )
            self.conn.execute(
                "UPDATE tasks SET status='queued', not_before_ts=?, report=?, updated_at=? WHERE id=?",
                (wake_ts, rep, now_iso, int(task_id)),
            )
            self.conn.commit()
        notify_task_state_change()
        return True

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

    def list_active_epoch_steps(self, task_id: int) -> list[dict]:
        """Return steps strictly AFTER the latest `'cooldown_deferred'` assignment so fresh retries never mix stale steps."""
        with self._lock:
            cd_row = self.conn.execute(
                "SELECT MAX(id) AS max_cd_id FROM assignments WHERE task_id=? AND status='cooldown_deferred'",
                (int(task_id),),
            ).fetchone()
            max_cd_id = int(cd_row["max_cd_id"]) if (cd_row and cd_row["max_cd_id"] is not None) else None
            if max_cd_id is None:
                rows = self.conn.execute("SELECT * FROM steps WHERE task_id=? ORDER BY id", (int(task_id),)).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM steps WHERE task_id=? AND assignment_id IS NOT NULL AND assignment_id > ? ORDER BY id",
                    (int(task_id), max_cd_id),
                ).fetchall()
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
                if action == "resume":
                    self.conn.execute(
                        "UPDATE missions SET status=?, idle_streak=0, next_wake_at=?, updated_at=? WHERE id=?",
                        (new_st, wake, _now(), int(mission_id)),
                    )
                else:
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

    def _scaled_mission_intervals(self, m_row: Any, *, idle_streak: int) -> tuple[int, int]:
        factor = compute_mission_idle_backoff_factor(idle_streak)
        base_min = max(1, int(m_row["interval_min_s"]))
        base_max = max(base_min, int(m_row["interval_max_s"]))
        cap_s = max(base_max, 14400)
        eff_min = min(cap_s, int(round(base_min * factor)))
        eff_max = min(cap_s, max(eff_min, int(round(base_max * factor))))
        return eff_min, eff_max

    def update_mission_cursor(
        self,
        mission_id: int,
        *,
        cursor_dhash: str | None = None,
        cursor_summary: str | None = None,
        idle_pulse: bool | None = None,
        now_ts: float | None = None,
    ) -> None:
        with self._lock:
            if idle_pulse is None:
                self.conn.execute(
                    "UPDATE missions SET cursor_dhash=COALESCE(?, cursor_dhash), "
                    "cursor_summary=COALESCE(?, cursor_summary), updated_at=? WHERE id=?",
                    (cursor_dhash, cursor_summary, _now(), int(mission_id)),
                )
                self.conn.commit()
                return

            row = self.conn.execute("SELECT * FROM missions WHERE id=?", (int(mission_id),)).fetchone()
            if not row:
                return
            prev_streak = int(row["idle_streak"] or 0) if "idle_streak" in row.keys() else 0
            new_streak = (prev_streak + 1) if idle_pulse else 0
            base_time = time.time() if now_ts is None else float(now_ts)
            need_reschedule = (idle_pulse and new_streak >= 3) or ((not idle_pulse) and prev_streak >= 3)
            if need_reschedule:
                eff_min, eff_max = self._scaled_mission_intervals(row, idle_streak=new_streak)
                nxt_wake = self._compute_next_wake(
                    base_time,
                    eff_min,
                    eff_max,
                    int(row["active_hour_start"]),
                    int(row["active_hour_end"]),
                    row["timezone_id"],
                )
                self.conn.execute(
                    "UPDATE missions SET cursor_dhash=COALESCE(?, cursor_dhash), "
                    "cursor_summary=COALESCE(?, cursor_summary), idle_streak=?, next_wake_at=?, updated_at=? WHERE id=?",
                    (cursor_dhash, cursor_summary, new_streak, nxt_wake, _now(), int(mission_id)),
                )
            else:
                self.conn.execute(
                    "UPDATE missions SET cursor_dhash=COALESCE(?, cursor_dhash), "
                    "cursor_summary=COALESCE(?, cursor_summary), idle_streak=?, updated_at=? WHERE id=?",
                    (cursor_dhash, cursor_summary, new_streak, _now(), int(mission_id)),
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
                cur_streak = int(m["idle_streak"] or 0) if "idle_streak" in m.keys() else 0
                eff_min, eff_max = self._scaled_mission_intervals(m, idle_streak=cur_streak)
                nxt = self._compute_next_wake(
                    ts, eff_min, eff_max,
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
                "playbook_id=excluded.playbook_id, semantic_sop=excluded.semantic_sop, "
                "runs=CASE WHEN excluded.version > visual_playbooks.version THEN 0 ELSE visual_playbooks.runs END, "
                "hits=CASE WHEN excluded.version > visual_playbooks.version THEN 0 ELSE visual_playbooks.hits END, "
                "fallbacks=CASE WHEN excluded.version > visual_playbooks.version THEN 0 ELSE visual_playbooks.fallbacks END, "
                "version=excluded.version, playbook_json=excluded.playbook_json, updated_at=excluded.updated_at",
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
                    "SELECT playbook_json, version, runs, hits, fallbacks FROM visual_playbooks "
                    "WHERE tenant_id=? AND site=? AND intent_sig=? AND viewport_bucket IN (?, 'any') "
                    "ORDER BY (viewport_bucket = ?) DESC, hits DESC, updated_at DESC LIMIT 1",
                    (tenant_id, norm_site, intent_sig, vb, vb),
                ).fetchone()
            else:
                row = self.conn.execute(
                    "SELECT playbook_json, version, runs, hits, fallbacks FROM visual_playbooks "
                    "WHERE tenant_id=? AND site=? AND intent_sig=? "
                    "ORDER BY (viewport_bucket = 'any') DESC, hits DESC, updated_at DESC LIMIT 1",
                    (tenant_id, norm_site, intent_sig),
                ).fetchone()
            if not row:
                return None
            try:
                pb = json.loads(row["playbook_json"])
            except ValueError:
                return None
            pb["version"] = int(row["version"])
            pb["runs"] = int(row["runs"])
            pb["hits"] = int(row["hits"])
            pb["fallbacks"] = int(row["fallbacks"])
            return pb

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

    def find_compatible_playbook(
        self,
        site: str,
        intent_sig: str,
        *,
        tenant_id: str = "default",
        viewport_bucket: str | None = None,
    ) -> dict[str, Any] | None:
        """Resolve exact `(intent_sig, viewport_bucket)` first, then canonical `{p0}` / cross-viewport Landmark match."""
        exact = self.get_playbook(site, intent_sig, tenant_id=tenant_id, viewport_bucket=viewport_bucket)
        if exact is not None:
            return exact

        from .playbook import canonical_positional_intent_sig

        norm_site = (site or "generic").strip().lower()
        vb = (viewport_bucket or "any").strip().lower()
        target_canon = canonical_positional_intent_sig(intent_sig)
        with self._lock:
            rows = self.conn.execute(
                "SELECT viewport_bucket, version, hits, runs, fallbacks, playbook_json FROM visual_playbooks "
                "WHERE tenant_id=? AND site=? ORDER BY (viewport_bucket = ?) DESC, hits DESC, updated_at DESC",
                (tenant_id, norm_site, vb),
            ).fetchall()
        for r in rows:
            try:
                pb = json.loads(r["playbook_json"])
            except ValueError:
                continue
            pb_canon = pb.get("canonical_sig") or canonical_positional_intent_sig(str(pb.get("intent_sig") or ""))
            if pb_canon == target_canon:
                pb["version"] = int(r["version"])
                pb["runs"] = int(r["runs"])
                pb["hits"] = int(r["hits"])
                pb["fallbacks"] = int(r["fallbacks"])
                return pb
        return None

    # -- TR-CSA Polymorphic Micro-Skills (`GuardedVisualSkill` Registry) ----
    def upsert_visual_skill(
        self,
        tenant_id: str,
        site: str,
        skill_def: dict[str, Any],
        *,
        viewport: tuple[int, int] | list[int] | None = None,
        mined: bool = False,
    ) -> str:
        from .skills import sanitize_skill_name

        tid = str(tenant_id or "default")
        norm_site = (site or skill_def.get("site") or "generic").strip().lower()
        sname = sanitize_skill_name(str(skill_def.get("skill_name") or ""))
        params = [sanitize_skill_name(str(p)) for p in (skill_def.get("params") or [])[:8]]
        post_kind = sanitize_skill_name(str(skill_def.get("postcondition_kind") or "screen_changed"))
        steps = list(skill_def.get("steps") or [])
        vp_list = [int(viewport[0]), int(viewport[1])] if (viewport and len(viewport) >= 2) else skill_def.get("viewport")
        step_sig = hashlib.sha1(
            json.dumps(
                [(s.get("op"), s.get("target_template"), s.get("key"), vp_list) for s in steps],
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()[:12]
        init_count = 1 if mined else 2
        new_var = {
            "variant_id": f"v_{step_sig}",
            "viewport": vp_list,
            "steps": steps,
            "runs": init_count,
            "hits": init_count,
        }
        skey = f"{tid}||{norm_site}||{sname}"
        now = _now()
        with self._lock:
            row = self.conn.execute(
                "SELECT variants_json, runs, hits FROM visual_skills WHERE tenant_id=? AND site=? AND skill_name=?",
                (tid, norm_site, sname),
            ).fetchone()
            if row is None:
                variants = [new_var]
                self.conn.execute(
                    "INSERT INTO visual_skills(skill_key, tenant_id, site, skill_name, params_json, "
                    "postcondition_kind, variants_json, runs, hits, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        skey,
                        tid,
                        norm_site,
                        sname,
                        json.dumps(params, ensure_ascii=False),
                        post_kind,
                        json.dumps(variants, ensure_ascii=False),
                        init_count,
                        init_count,
                        now,
                    ),
                )
            else:
                try:
                    variants = list(json.loads(row["variants_json"]) or [])
                except ValueError:
                    variants = []
                replaced = False
                for idx, v in enumerate(variants):
                    if v.get("variant_id") == new_var["variant_id"]:
                        variants[idx] = {
                            **v,
                            "steps": steps,
                            "viewport": vp_list or v.get("viewport"),
                            "runs": int(v.get("runs", 0)) + 1,
                            "hits": int(v.get("hits", 0)) + 1,
                        }
                        replaced = True
                        break
                if not replaced:
                    if len(variants) >= 4:
                        # Evict lowest empirical hit-rate variant to bound Polymorphic Inline Cache at K<=4
                        worst_i = min(
                            range(len(variants)),
                            key=lambda i: (float(variants[i].get("hits", 0)) + 1.0)
                            / (float(variants[i].get("runs", 0)) + 2.0),
                        )
                        variants[worst_i] = {**new_var, "runs": 1, "hits": 1}
                    else:
                        variants.append({**new_var, "runs": 1, "hits": 1})
                self.conn.execute(
                    "UPDATE visual_skills SET params_json=?, postcondition_kind=?, variants_json=?, "
                    "runs=runs+1, hits=hits+1, updated_at=? "
                    "WHERE tenant_id=? AND site=? AND skill_name=?",
                    (
                        json.dumps(params, ensure_ascii=False),
                        post_kind,
                        json.dumps(variants, ensure_ascii=False),
                        now,
                        tid,
                        norm_site,
                        sname,
                    ),
                )
            self.conn.commit()
        return skey

    def get_visual_skill(
        self,
        site: str,
        skill_name: str,
        *,
        tenant_id: str = "default",
    ) -> dict[str, Any] | None:
        from .skills import sanitize_skill_name

        norm_site = (site or "generic").strip().lower()
        sname = sanitize_skill_name(skill_name)
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM visual_skills WHERE tenant_id=? AND site=? AND skill_name=?",
                (tenant_id, norm_site, sname),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["params"] = json.loads(d.get("params_json") or "[]")
        except ValueError:
            d["params"] = []
        try:
            d["variants"] = json.loads(d.get("variants_json") or "[]")
        except ValueError:
            d["variants"] = []
        return d

    def list_visual_skills(
        self,
        site: str,
        *,
        tenant_id: str = "default",
        promoted_only: bool = False,
    ) -> list[dict[str, Any]]:
        from .skills import wilson_lower_bound

        norm_site = (site or "generic").strip().lower()
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM visual_skills WHERE tenant_id=? AND site=? ORDER BY skill_name ASC",
                (tenant_id, norm_site),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["params"] = json.loads(d.get("params_json") or "[]")
            except ValueError:
                d["params"] = []
            try:
                d["variants"] = json.loads(d.get("variants_json") or "[]")
            except ValueError:
                d["variants"] = []
            d["wilson_lb"] = wilson_lower_bound(int(d.get("hits", 0)), int(d.get("runs", 0)))
            if promoted_only and (int(d.get("runs", 0)) < 2 or d["wilson_lb"] < 0.40):
                continue
            out.append(d)
        return out

    def record_visual_skill_run(
        self,
        site: str,
        skill_name: str,
        *,
        hit: bool,
        variant_index: int | None = None,
        tenant_id: str = "default",
    ) -> None:
        from .skills import sanitize_skill_name

        norm_site = (site or "generic").strip().lower()
        sname = sanitize_skill_name(skill_name)
        now = _now()
        with self._lock:
            row = self.conn.execute(
                "SELECT variants_json, runs, hits FROM visual_skills WHERE tenant_id=? AND site=? AND skill_name=?",
                (tenant_id, norm_site, sname),
            ).fetchone()
            if not row:
                return
            try:
                variants = list(json.loads(row["variants_json"]) or [])
            except ValueError:
                variants = []
            if variant_index is not None and 0 <= int(variant_index) < len(variants):
                v = dict(variants[int(variant_index)])
                v["runs"] = int(v.get("runs", 0)) + 1
                if hit:
                    v["hits"] = int(v.get("hits", 0)) + 1
                variants[int(variant_index)] = v
            self.conn.execute(
                "UPDATE visual_skills SET runs=runs+1, hits=hits+?, variants_json=?, updated_at=? "
                "WHERE tenant_id=? AND site=? AND skill_name=?",
                (
                    1 if hit else 0,
                    json.dumps(variants, ensure_ascii=False),
                    now,
                    tenant_id,
                    norm_site,
                    sname,
                ),
            )
            self.conn.commit()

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

    # -- downloaded task artifacts (`#20`) ----------------------------------
    @staticmethod
    def _public_artifact_dict(row_dict: dict[str, Any]) -> dict[str, Any]:
        aid = str(row_dict["artifact_id"])
        return {
            "artifact_id": aid,
            "tenant_id": row_dict.get("tenant_id") or "default",
            "task_id": int(row_dict["task_id"]),
            "profile": str(row_dict["profile"]),
            "filename": str(row_dict["filename"]),
            "mime_type": str(row_dict.get("mime_type") or "application/octet-stream"),
            "size_bytes": int(row_dict.get("size_bytes") or 0),
            "sha256": str(row_dict.get("sha256") or ""),
            "download_path": f"/api/v1/artifacts/{aid}",
            "created_at": row_dict.get("created_at"),
        }

    def register_artifact(
        self,
        *,
        tenant_id: str,
        task_id: int,
        profile: str,
        file_path: str | Path,
    ) -> dict[str, Any]:
        fp = Path(file_path).resolve()
        if not fp.is_file():
            raise FileNotFoundError(f"artifact file not found: {fp}")
        h = hashlib.sha256()
        size = 0
        with fp.open("rb") as fh:
            while True:
                blk = fh.read(65536)
                if not blk:
                    break
                size += len(blk)
                h.update(blk)
        sha = h.hexdigest()
        aid = f"art_{int(task_id)}_{sha[:12]}"
        mime = mimetypes.guess_type(fp.name)[0] or "application/octet-stream"
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT INTO task_artifacts(artifact_id, tenant_id, task_id, profile, filename, mime_type, "
                "size_bytes, sha256, host_path, created_at) VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(artifact_id) DO UPDATE SET size_bytes=excluded.size_bytes, "
                "host_path=excluded.host_path, created_at=excluded.created_at",
                (aid, tenant_id, int(task_id), profile, fp.name, mime, size, sha, str(fp), now),
            )
            self.conn.commit()
        return self._public_artifact_dict({
            "artifact_id": aid,
            "tenant_id": tenant_id,
            "task_id": int(task_id),
            "profile": profile,
            "filename": fp.name,
            "mime_type": mime,
            "size_bytes": size,
            "sha256": sha,
            "created_at": now,
        })

    def list_task_artifacts(self, task_id: int, *, tenant_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if tenant_id is not None:
                rows = self.conn.execute(
                    "SELECT * FROM task_artifacts WHERE task_id=? AND tenant_id=? ORDER BY created_at ASC, artifact_id ASC",
                    (int(task_id), tenant_id),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM task_artifacts WHERE task_id=? ORDER BY created_at ASC, artifact_id ASC",
                    (int(task_id),),
                ).fetchall()
        return [self._public_artifact_dict(dict(r)) for r in rows]

    def get_artifact(
        self,
        artifact_id: str,
        *,
        tenant_id: str | None = None,
        include_host_path: bool = False,
    ) -> dict[str, Any] | None:
        with self._lock:
            if tenant_id is not None:
                row = self.conn.execute(
                    "SELECT * FROM task_artifacts WHERE artifact_id=? AND tenant_id=?",
                    (str(artifact_id), tenant_id),
                ).fetchone()
            else:
                row = self.conn.execute(
                    "SELECT * FROM task_artifacts WHERE artifact_id=?",
                    (str(artifact_id),),
                ).fetchone()
        if not row:
            return None
        rd = dict(row)
        out = self._public_artifact_dict(rd)
        if include_host_path:
            out["host_path"] = str(rd["host_path"])
        return out

    # -- longitudinal episodic memory & fleet anti-dogpile ledger (`#21`) ---
    def record_interaction(
        self,
        *,
        tenant_id: str,
        profile: str,
        site: str,
        action_kind: str = "reply",
        target_key: str = "",
        target_url: str = "",
        reply_text: str = "",
        task_id: int | None = None,
    ) -> int:
        norm_site = (site or "generic").strip().lower()
        t_url = (target_url or "").strip()[:500]
        eff_key = (
            canonical_interaction_target_key(norm_site, target_key)
            if target_key
            else canonical_interaction_target_key(norm_site, t_url)
        )
        r_txt = (reply_text or "").strip()[:1000]
        now_s = _now()
        now_ts = time.time()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO interaction_ledger(tenant_id, profile, site, task_id, action_kind, "
                "target_key, target_url, reply_text, created_ts, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant_id or "default",
                    profile,
                    norm_site,
                    int(task_id) if task_id is not None else None,
                    str(action_kind or "reply"),
                    eff_key,
                    t_url,
                    r_txt,
                    now_ts,
                    now_s,
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def check_target_claimed(
        self,
        tenant_id: str,
        site: str,
        target_key_or_url: str,
        *,
        profile: str | None = None,
        fleet_dedup: bool = True,
        within_seconds: float = 30 * 86400.0,
    ) -> dict[str, Any] | None:
        """Return existing engagement record if `(tenant_id, site, target_key)` was already engaged by this profile or fleet."""
        norm_site = (site or "generic").strip().lower()
        eff_key = (
            target_key_or_url
            if target_key_or_url.startswith("text:")
            else canonical_interaction_target_key(norm_site, target_key_or_url)
        )
        if not eff_key:
            return None
        cutoff = time.time() - max(0.0, float(within_seconds))
        with self._lock:
            if fleet_dedup or not profile:
                row = self.conn.execute(
                    "SELECT * FROM interaction_ledger "
                    "WHERE tenant_id=? AND site=? AND target_key=? AND created_ts>=? "
                    "AND action_kind IN ('reply', 'post') "
                    "ORDER BY id DESC LIMIT 1",
                    (tenant_id or "default", norm_site, eff_key, cutoff),
                ).fetchone()
            else:
                row = self.conn.execute(
                    "SELECT * FROM interaction_ledger "
                    "WHERE tenant_id=? AND site=? AND profile=? AND target_key=? AND created_ts>=? "
                    "AND action_kind IN ('reply', 'post') "
                    "ORDER BY id DESC LIMIT 1",
                    (tenant_id or "default", norm_site, profile, eff_key, cutoff),
                ).fetchone()
        return dict(row) if row else None

    def list_recent_interactions(
        self,
        tenant_id: str,
        *,
        site: str = "",
        profile: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        norm_site = (site or "").strip().lower()
        clauses = ["tenant_id=?"]
        args: list[Any] = [tenant_id or "default"]
        if norm_site:
            clauses.append("site=?")
            args.append(norm_site)
        if profile:
            clauses.append("profile=?")
            args.append(profile)
        args.append(max(1, min(200, int(limit))))
        sql = (
            f"SELECT * FROM interaction_ledger WHERE {' AND '.join(clauses)} "
            "ORDER BY id DESC LIMIT ?"
        )
        with self._lock:
            rows = self.conn.execute(sql, args).fetchall()
        return [dict(r) for r in reversed(rows)]

    def close(self) -> None:
        with self._lock:
            self.conn.close()
