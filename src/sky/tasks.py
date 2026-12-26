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

import contextlib
import hashlib
import json
import math
import mimetypes
import queue
import random
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlparse

from .media_router import DuplicateSamePlatformVideoError, normalize_site_domain
from .notify import notify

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
  media_accounts_quota INTEGER NOT NULL DEFAULT 20,
  proxy_ips_quota INTEGER NOT NULL DEFAULT 5,
  credits_balance INTEGER NOT NULL DEFAULT 10000,
  share_public_reflex INTEGER NOT NULL DEFAULT 1,
  share_motor_telemetry INTEGER NOT NULL DEFAULT 1,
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
  stage TEXT NOT NULL DEFAULT 'provisioned',       -- provisioned | initializing | active | paused | needs_rescue | needs_checkin
  notes TEXT NOT NULL DEFAULT '',
  trust_score REAL NOT NULL DEFAULT 15.0,
  device_label TEXT NOT NULL DEFAULT '',
  cookie_expires_at REAL,
  last_login_verified_at REAL,
  assigned_proxy_id TEXT NOT NULL DEFAULT '',
  region_pool TEXT NOT NULL DEFAULT 'GLOBAL',
  voice_card_json TEXT NOT NULL DEFAULT '{}',
  publisher_mode TEXT NOT NULL DEFAULT 'auto',
  timezone_id TEXT NOT NULL DEFAULT '',
  proxy_url TEXT NOT NULL DEFAULT '',
  egress_risk_json TEXT NOT NULL DEFAULT '{}',
  warmup_tier TEXT NOT NULL DEFAULT 'cold_start',
  daily_post_limit INTEGER NOT NULL DEFAULT 1,
  daily_reply_limit INTEGER NOT NULL DEFAULT 5,
  daily_follow_limit INTEGER NOT NULL DEFAULT 8,
  daily_dm_limit INTEGER NOT NULL DEFAULT 0,
  group_id INTEGER,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(tenant_id, profile)
);

CREATE TABLE IF NOT EXISTS tenant_proxies (
  proxy_id TEXT NOT NULL,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  proxy_url TEXT NOT NULL,
  egress_ip TEXT NOT NULL DEFAULT '',
  region_pool TEXT NOT NULL DEFAULT 'GLOBAL',
  max_accounts INTEGER NOT NULL DEFAULT 4,
  created_at TEXT NOT NULL,
  PRIMARY KEY(tenant_id, proxy_id)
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
  max_steps_per_pulse INTEGER NOT NULL DEFAULT 28,
  mission_mode TEXT NOT NULL DEFAULT 'radar_scout',
  watchlist_id INTEGER,
  consecutive_failures INTEGER NOT NULL DEFAULT 0,
  last_status TEXT NOT NULL DEFAULT '',
  last_error TEXT NOT NULL DEFAULT '',
  last_run_at TEXT NOT NULL DEFAULT '',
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
  action_code TEXT NOT NULL DEFAULT 'browser_task',
  credits_delta INTEGER NOT NULL DEFAULT 0,
  meta_json TEXT,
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
  post_group_id TEXT NOT NULL DEFAULT '',
  publish_group_id TEXT NOT NULL DEFAULT '',
  publish_node_id TEXT NOT NULL DEFAULT '',
  author_handle TEXT NOT NULL DEFAULT '',
  lead_id INTEGER,
  parent_id INTEGER,
  delay_s INTEGER NOT NULL DEFAULT 0,
  live_status TEXT NOT NULL DEFAULT 'submitted',
  metrics_json TEXT NOT NULL DEFAULT '{}',
  media_sha256 TEXT NOT NULL DEFAULT '',
  next_verify_at REAL,
  verify_stage TEXT NOT NULL DEFAULT '',
  views_count INTEGER NOT NULL DEFAULT 0,
  likes_count INTEGER NOT NULL DEFAULT 0,
  bookmarks_count INTEGER NOT NULL DEFAULT 0,
  replies_count INTEGER NOT NULL DEFAULT 0,
  reposts_count INTEGER NOT NULL DEFAULT 0,
  winner_flag INTEGER NOT NULL DEFAULT 0,
  verified_at TEXT NOT NULL DEFAULT '',
  created_ts REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS leads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  site TEXT NOT NULL,
  source_url TEXT NOT NULL DEFAULT '',
  target_key TEXT NOT NULL DEFAULT '',
  author_handle TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '',
  snippet TEXT NOT NULL DEFAULT '',
  intent_score INTEGER NOT NULL DEFAULT 0,
  promo_allowed INTEGER NOT NULL DEFAULT 0,
  stage TEXT NOT NULL DEFAULT 'new',
  actor_origin TEXT NOT NULL DEFAULT 'AGENT',
  assigned_profile TEXT NOT NULL DEFAULT '',
  reply_draft TEXT NOT NULL DEFAULT '',
  sniper_task_id INTEGER,
  source_mission_id INTEGER,
  score_reasons_json TEXT NOT NULL DEFAULT '[]',
  replied_at TEXT,
  snoozed_until REAL,
  custom_fields_json TEXT NOT NULL DEFAULT '{}',
  created_ts REAL NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(tenant_id, site, target_key)
);

CREATE TABLE IF NOT EXISTS rescue_motor_telemetry (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  session_tag TEXT NOT NULL DEFAULT '',
  site TEXT NOT NULL DEFAULT '',
  gesture_kind TEXT NOT NULL,
  pointer_type TEXT NOT NULL DEFAULT 'mouse',
  dpr REAL NOT NULL DEFAULT 1.0,
  viewport_bucket TEXT NOT NULL DEFAULT '1366x768',
  distance_px REAL NOT NULL DEFAULT 0.0,
  duration_ms REAL NOT NULL DEFAULT 0.0,
  mean_speed_px_s REAL NOT NULL DEFAULT 0.0,
  peak_speed_px_s REAL NOT NULL DEFAULT 0.0,
  arc_deviation REAL NOT NULL DEFAULT 0.0,
  dwell_ms REAL NOT NULL DEFAULT 0.0,
  point_count INTEGER NOT NULL DEFAULT 1,
  contribute_public INTEGER NOT NULL DEFAULT 1,
  created_ts REAL NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_threads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  title TEXT NOT NULL DEFAULT '新对话',
  mode TEXT NOT NULL DEFAULT 'single',      -- single | matrix
  active_profile TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'idle',      -- idle | streaming | running | awaiting_approval | takeover | done | stopped | error
  active_task_id INTEGER,
  active_campaign_id INTEGER,
  pinned INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  thread_id INTEGER NOT NULL,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  role TEXT NOT NULL,                       -- user | assistant | system
  channel TEXT NOT NULL DEFAULT 'fast',     -- fast | browser | matrix
  content TEXT NOT NULL DEFAULT '',
  thinking TEXT NOT NULL DEFAULT '',
  meta_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_approvals (
  approval_id TEXT PRIMARY KEY,
  thread_id INTEGER NOT NULL,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  task_id INTEGER,
  profile TEXT NOT NULL DEFAULT '',
  site TEXT NOT NULL DEFAULT '',
  action_kind TEXT NOT NULL DEFAULT 'publish',
  summary TEXT NOT NULL DEFAULT '',
  target_label TEXT NOT NULL DEFAULT '',
  proposed_text TEXT NOT NULL DEFAULT '',
  final_text TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | edited_approved | rejected | cancelled
  meta_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS workspace_gate_config (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_invites (
  invite_id TEXT PRIMARY KEY,
  label TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  token_prefix TEXT NOT NULL DEFAULT '',
  tenant_id TEXT NOT NULL,
  max_uses INTEGER NOT NULL DEFAULT 0,      -- 0 = unlimited
  uses_count INTEGER NOT NULL DEFAULT 0,
  expires_at REAL,
  revoked INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ws_threads_tenant ON workspace_threads(tenant_id, pinned DESC, updated_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_ws_messages_thread ON workspace_messages(thread_id, id ASC);
CREATE INDEX IF NOT EXISTS idx_ws_approvals_thread ON workspace_approvals(thread_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ws_invites_hash ON workspace_invites(token_hash);
CREATE INDEX IF NOT EXISTS idx_rescue_telemetry_scope ON rescue_motor_telemetry(tenant_id, contribute_public, created_ts DESC);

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
CREATE INDEX IF NOT EXISTS idx_interactions_media ON interaction_ledger(tenant_id, site, media_sha256);
CREATE INDEX IF NOT EXISTS idx_leads_score ON leads(tenant_id, intent_score DESC, created_ts DESC);
CREATE INDEX IF NOT EXISTS idx_leads_site_stage ON leads(tenant_id, site, stage, created_ts DESC);
CREATE INDEX IF NOT EXISTS idx_leads_author ON leads(tenant_id, site, author_handle);

-- v1.6 Growth Operations OS tables
CREATE TABLE IF NOT EXISTS publish_slot_rules (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  profile TEXT NOT NULL,
  site TEXT NOT NULL DEFAULT '',
  timezone_id TEXT NOT NULL DEFAULT 'UTC',
  weekday INTEGER NOT NULL,
  hour INTEGER NOT NULL,
  minute INTEGER NOT NULL,
  jitter_minutes INTEGER NOT NULL DEFAULT 12,
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(tenant_id, profile, weekday, hour, minute)
);

CREATE TABLE IF NOT EXISTS publish_groups (
  group_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  flow_id TEXT NOT NULL DEFAULT '',
  profile TEXT NOT NULL,
  site TEXT NOT NULL,
  publisher_route TEXT NOT NULL DEFAULT 'auto',
  status TEXT NOT NULL DEFAULT 'draft',
  title TEXT NOT NULL DEFAULT '',
  topics_json TEXT NOT NULL DEFAULT '[]',
  platform_settings_json TEXT NOT NULL DEFAULT '{}',
  scheduled_at_ts REAL,
  slot_key TEXT NOT NULL DEFAULT '',
  timezone_id TEXT NOT NULL DEFAULT 'UTC',
  repeat_interval_days INTEGER,
  repeat_anchor_ts REAL,
  evergreen_pool INTEGER NOT NULL DEFAULT 0,
  auto_split_outlinks INTEGER NOT NULL DEFAULT 1,
  preflight_json TEXT NOT NULL DEFAULT '{}',
  source TEXT NOT NULL DEFAULT 'workspace',
  thread_id INTEGER,
  use_count INTEGER NOT NULL DEFAULT 0,
  max_use_count INTEGER,
  last_error TEXT NOT NULL DEFAULT '',
  published_at_ts REAL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_pub_groups_due ON publish_groups(status, scheduled_at_ts);
CREATE INDEX IF NOT EXISTS idx_pub_groups_tenant_cal ON publish_groups(tenant_id, deleted_at, scheduled_at_ts);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pub_groups_flow_target
  ON publish_groups(tenant_id, flow_id, profile, site) WHERE flow_id != '' AND deleted_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_pub_groups_slot_active
  ON publish_groups(tenant_id, slot_key)
  WHERE slot_key != '' AND deleted_at IS NULL AND status IN ('scheduled','queued','publishing','waiting_child');

CREATE TABLE IF NOT EXISTS publish_nodes (
  node_id TEXT PRIMARY KEY,
  group_id TEXT NOT NULL,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  seq_index INTEGER NOT NULL,
  node_kind TEXT NOT NULL DEFAULT 'root',
  reply_anchor TEXT NOT NULL DEFAULT 'none',
  parent_node_id TEXT,
  delay_s INTEGER NOT NULL DEFAULT 0,
  delay_jitter_s INTEGER NOT NULL DEFAULT 15,
  content_text TEXT NOT NULL DEFAULT '',
  media_paths_json TEXT NOT NULL DEFAULT '[]',
  content_fingerprint TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  not_before_ts REAL NOT NULL DEFAULT 0,
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 3,
  armed_at_ts REAL,
  task_id INTEGER,
  interaction_id INTEGER,
  provider_pending_json TEXT NOT NULL DEFAULT '{}',
  release_id TEXT NOT NULL DEFAULT '',
  release_url TEXT NOT NULL DEFAULT '',
  error_kind TEXT NOT NULL DEFAULT '',
  error_message TEXT NOT NULL DEFAULT '',
  published_at_ts REAL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(group_id, seq_index)
);
CREATE INDEX IF NOT EXISTS idx_pub_nodes_ready ON publish_nodes(status, not_before_ts);
CREATE INDEX IF NOT EXISTS idx_pub_nodes_task ON publish_nodes(task_id);

CREATE TABLE IF NOT EXISTS publish_idempotency_keys (
  scope TEXT NOT NULL,
  idem_key TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'in_flight',
  response_status INTEGER,
  response_json TEXT,
  lease_expires_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  PRIMARY KEY(scope, idem_key)
);

CREATE TABLE IF NOT EXISTS publish_attempts_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  group_id TEXT NOT NULL,
  node_id TEXT NOT NULL,
  attempt_no INTEGER NOT NULL,
  route TEXT NOT NULL DEFAULT 'browser',
  task_id INTEGER,
  outcome TEXT NOT NULL DEFAULT '',
  error_kind TEXT NOT NULL DEFAULT '',
  error_message TEXT NOT NULL DEFAULT '',
  started_at TEXT NOT NULL,
  finished_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pub_attempts_node ON publish_attempts_log(node_id, id DESC);

CREATE TABLE IF NOT EXISTS media_assets (
  media_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  profile TEXT NOT NULL DEFAULT '',
  filename TEXT NOT NULL,
  rel_path TEXT NOT NULL,
  mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
  size_bytes INTEGER NOT NULL DEFAULT 0,
  width INTEGER NOT NULL DEFAULT 0,
  height INTEGER NOT NULL DEFAULT 0,
  duration_s REAL NOT NULL DEFAULT 0.0,
  sha256 TEXT NOT NULL DEFAULT '',
  use_count INTEGER NOT NULL DEFAULT 0,
  max_use_count INTEGER,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_media_assets_tenant ON media_assets(tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_assets_sha ON media_assets(tenant_id, sha256);

CREATE TABLE IF NOT EXISTS pulse_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  mission_id INTEGER NOT NULL,
  task_id INTEGER,
  profile TEXT NOT NULL DEFAULT '',
  site TEXT NOT NULL DEFAULT '',
  run_mode TEXT NOT NULL DEFAULT 'radar_scout',
  status TEXT NOT NULL DEFAULT 'running',
  steps INTEGER NOT NULL DEFAULT 0,
  reflex_steps INTEGER NOT NULL DEFAULT 0,
  posts_scanned INTEGER NOT NULL DEFAULT 0,
  leads_captured INTEGER NOT NULL DEFAULT 0,
  replies_drafted INTEGER NOT NULL DEFAULT 0,
  replies_sent INTEGER NOT NULL DEFAULT 0,
  metrics_updated INTEGER NOT NULL DEFAULT 0,
  failure_reason TEXT NOT NULL DEFAULT '',
  summary_json TEXT NOT NULL DEFAULT '{}',
  desktop_seconds REAL NOT NULL DEFAULT 0.0,
  billed_tokens INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_pulse_runs_mission ON pulse_runs(tenant_id, mission_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_pulse_runs_profile ON pulse_runs(tenant_id, profile, started_at DESC);

CREATE TABLE IF NOT EXISTS watchlists (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  profile TEXT NOT NULL DEFAULT '',
  site TEXT NOT NULL,
  tier TEXT NOT NULL DEFAULT 'tier2_peer',
  label TEXT NOT NULL DEFAULT '',
  target_url TEXT NOT NULL DEFAULT '',
  handles_json TEXT NOT NULL DEFAULT '[]',
  keywords_json TEXT NOT NULL DEFAULT '[]',
  negative_terms_json TEXT NOT NULL DEFAULT '[]',
  max_age_min INTEGER NOT NULL DEFAULT 30,
  author_cooldown_hours INTEGER NOT NULL DEFAULT 48,
  auto_pilot_min_score INTEGER NOT NULL DEFAULT 88,
  baseline_done INTEGER NOT NULL DEFAULT 0,
  enabled INTEGER NOT NULL DEFAULT 1,
  last_scanned_at REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_watchlists_scope ON watchlists(tenant_id, site, enabled, tier);

CREATE TABLE IF NOT EXISTS account_rate_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  profile TEXT NOT NULL,
  site TEXT NOT NULL DEFAULT '',
  action_kind TEXT NOT NULL,
  target_key TEXT NOT NULL DEFAULT '',
  author_handle TEXT NOT NULL DEFAULT '',
  task_id INTEGER,
  created_ts REAL NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rate_events_win ON account_rate_events(tenant_id, profile, action_kind, created_ts DESC);
CREATE INDEX IF NOT EXISTS idx_rate_events_author ON account_rate_events(tenant_id, profile, author_handle, created_ts DESC);

CREATE TABLE IF NOT EXISTS verification_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  interaction_id INTEGER NOT NULL,
  publish_group_id TEXT NOT NULL DEFAULT '',
  publish_node_id TEXT NOT NULL DEFAULT '',
  profile TEXT NOT NULL,
  site TEXT NOT NULL,
  target_url TEXT NOT NULL DEFAULT '',
  stage TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'creator_manage_ocr',
  due_ts REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT NOT NULL DEFAULT '',
  result_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(interaction_id, stage)
);
CREATE INDEX IF NOT EXISTS idx_verif_due ON verification_jobs(status, due_ts, tenant_id, profile);

CREATE TABLE IF NOT EXISTS account_groups (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  name TEXT NOT NULL,
  is_default INTEGER NOT NULL DEFAULT 0,
  default_proxy_id TEXT NOT NULL DEFAULT '',
  timezone_id TEXT NOT NULL DEFAULT 'UTC',
  region_pool TEXT NOT NULL DEFAULT 'GLOBAL',
  rank INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_account_groups_default
  ON account_groups(tenant_id) WHERE is_default = 1;
"""

CREDIT_RATES: dict[str, int] = {
    "copy_generate": 5,
    "image_gen_std": 38,
    "image_gen_pro": 600,
    "video_gen_std": 70,
    "video_gen_pro": 900,
    "web_or_trend_search": 33,
    "dm_or_comment_reply": 20,
    "bot_rehearsal": 500,
}

_CN_SITE_ROOTS = (
    "xiaohongshu.com",
    "douyin.com",
    "channels.weixin.qq.com",
    "bilibili.com",
    "kuaishou.com",
    "weibo.com",
    "zhihu.com",
)

_VOICE_SENTENCE_LENS = ("short_punchy", "mixed_cadence", "long_explanatory", "conversational_fragmented")
_VOICE_PUNCT_STYLES = ("minimal_period", "exclamation_warm", "ellipsis_thoughtful", "comma_flowing")
_VOICE_OPENING_HABITS = ("direct_hook", "empathy_mirror", "contrarian_question", "field_note")
_VOICE_EMOJI_DENSITIES = ("none", "sparse_1", "moderate_2_3", "structured_bullets")
_VOICE_TONE_ARCHETYPES = ("pragmatic_peer", "curious_builder", "candid_reviewer", "calm_specialist")


def infer_region_pool(site: str) -> str:
    """Infer physical proxy region pool (`CN` vs `GLOBAL`) from target platform domain."""
    norm = normalize_site_domain(site)
    if not norm:
        return "GLOBAL"
    for root in _CN_SITE_ROOTS:
        if norm == root or norm.endswith("." + root):
            return "CN"
    return "GLOBAL"


def generate_orthogonal_voice_card(tenant_id: str, profile: str) -> dict[str, Any]:
    """Deterministically derive an orthogonal 5-axis copywriting voice card per `(tenant_id, profile)`."""
    digest = hashlib.sha256(f"{tenant_id or 'default'}:{profile}".encode("utf-8")).digest()
    return {
        "sentence_len": _VOICE_SENTENCE_LENS[digest[0] % len(_VOICE_SENTENCE_LENS)],
        "punctuation_style": _VOICE_PUNCT_STYLES[digest[1] % len(_VOICE_PUNCT_STYLES)],
        "opening_habit": _VOICE_OPENING_HABITS[digest[2] % len(_VOICE_OPENING_HABITS)],
        "emoji_density": _VOICE_EMOJI_DENSITIES[digest[3] % len(_VOICE_EMOJI_DENSITIES)],
        "tone_archetype": _VOICE_TONE_ARCHETYPES[digest[4] % len(_VOICE_TONE_ARCHETYPES)],
    }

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
        raw_path = str(path)
        self._is_memory = raw_path == ":memory:" or raw_path.startswith("file::memory:")
        self._lock = threading.RLock()
        self._read_local = threading.local()
        self._read_pool_size = 16
        self._read_pool: queue.LifoQueue[sqlite3.Connection] = queue.LifoQueue(maxsize=self._read_pool_size)
        self._read_conns: list[sqlite3.Connection] = []
        self._read_conns_lock = threading.RLock()
        self._direct_ro_conn: sqlite3.Connection | None = None
        self._closed = False

        if self._is_memory:
            self.path = raw_path
            self.conn = sqlite3.connect(self.path, timeout=30.0, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA busy_timeout=10000")
            self._migrate_schema()
        else:
            p = Path(path).resolve()
            p.parent.mkdir(parents=True, exist_ok=True)
            self.path = str(p)
            self.conn = sqlite3.connect(self.path, timeout=30.0, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA busy_timeout=10000")
            self.conn.execute("PRAGMA journal_size_limit=67108864")

            inode = p.stat().st_ino if p.exists() else 0
            sig = (self.path, inode)
            needs_migration = sig not in _INITIALIZED_DBS
            if not needs_migration:
                try:
                    has_v16 = self.conn.execute(
                        "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name IN ('workspace_threads','publish_groups','verification_jobs')"
                    ).fetchone()[0]
                    if int(has_v16 or 0) < 3:
                        needs_migration = True
                except sqlite3.Error:
                    needs_migration = True
            if needs_migration:
                with _INIT_LOCK:
                    self._migrate_schema()
                    _INITIALIZED_DBS.add((self.path, p.stat().st_ino if p.exists() else 0))

    def _create_ro_conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=30.0, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=10000")
        c.execute("PRAGMA query_only=ON")
        with self._read_conns_lock:
            if self._closed:
                try:
                    c.close()
                except sqlite3.Error:
                    pass
                raise RuntimeError("TaskStore is closed")
            self._read_conns.append(c)
        return c

    def _close_ro_conn(self, c: sqlite3.Connection) -> None:
        with self._read_conns_lock:
            try:
                self._read_conns.remove(c)
            except ValueError:
                pass
        try:
            c.close()
        except sqlite3.Error:
            pass

    def _ro_conn(self) -> sqlite3.Connection:
        """Return a pool-managed read-only WAL connection (`PRAGMA query_only=ON`), or `self.conn` for `:memory:`."""
        if self._closed:
            raise RuntimeError("TaskStore is closed")
        if self._is_memory:
            return self.conn
        with self._read_conns_lock:
            if self._closed:
                raise RuntimeError("TaskStore is closed")
            if self._direct_ro_conn is not None:
                return self._direct_ro_conn
        c = self._create_ro_conn()
        with self._read_conns_lock:
            if self._closed:
                self._close_ro_conn(c)
                raise RuntimeError("TaskStore is closed")
            if self._direct_ro_conn is None:
                self._direct_ro_conn = c
                return c
            existing = self._direct_ro_conn
        # Another thread raced and installed `_direct_ro_conn`; recycle `c` into the bounded pool.
        try:
            self._read_pool.put_nowait(c)
        except queue.Full:
            self._close_ro_conn(c)
        return existing

    @contextlib.contextmanager
    def _read_ctx(self) -> Iterator[sqlite3.Connection]:
        if self._closed:
            raise RuntimeError("TaskStore is closed")
        if self._is_memory:
            with self._lock:
                yield self.conn
            return
        active = getattr(self._read_local, "active_conn", None)
        if active is not None:
            yield active
            return
        try:
            c = self._read_pool.get_nowait()
        except queue.Empty:
            c = self._create_ro_conn()
        self._read_local.active_conn = c
        broken = False
        try:
            yield c
        except sqlite3.Error:
            broken = True
            raise
        finally:
            self._read_local.active_conn = None
            if broken or self._closed:
                self._close_ro_conn(c)
            else:
                try:
                    self._read_pool.put_nowait(c)
                except queue.Full:
                    self._close_ro_conn(c)

    def checkpoint_wal(self, mode: str = "PASSIVE") -> tuple[int, int, int]:
        """Run a SQLite WAL checkpoint (`PASSIVE` | `FULL` | `RESTART` | `TRUNCATE`) and return `(busy, log, checkpointed)`."""
        if self._closed:
            raise RuntimeError("TaskStore is closed")
        if self._is_memory:
            return (0, 0, 0)
        norm_mode = str(mode or "PASSIVE").strip().upper()
        if norm_mode not in ("PASSIVE", "FULL", "RESTART", "TRUNCATE"):
            raise ValueError(f"Unsupported WAL checkpoint mode: {mode!r}")
        with self._lock:
            row = self.conn.execute(f"PRAGMA wal_checkpoint({norm_mode})").fetchone()
            if not row:
                return (0, 0, 0)
            return (int(row[0]), int(row[1]), int(row[2]))

    @staticmethod
    def _add_missing_columns(conn: sqlite3.Connection, table: str, specs: list[tuple[str, str]]) -> None:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col_name, col_def in specs:
            if col_name not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")

    def _migrate_schema(self) -> None:
        with self._lock:
            # Ensure legacy tables get new columns BEFORE creating composite indexes on them!
            existing_tables = {
                r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if "tenants" in existing_tables:
                self._add_missing_columns(
                    self.conn,
                    "tenants",
                    [
                        ("media_accounts_quota", "INTEGER NOT NULL DEFAULT 20"),
                        ("proxy_ips_quota", "INTEGER NOT NULL DEFAULT 5"),
                        ("credits_balance", "INTEGER NOT NULL DEFAULT 10000"),
                        ("share_public_reflex", "INTEGER NOT NULL DEFAULT 1"),
                        ("share_motor_telemetry", "INTEGER NOT NULL DEFAULT 1"),
                    ],
                )
            if "tasks" in existing_tables:
                self._add_missing_columns(
                    self.conn,
                    "tasks",
                    [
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
                    ],
                )
            if "account_roster" in existing_tables:
                self._add_missing_columns(
                    self.conn,
                    "account_roster",
                    [
                        ("trust_score", "REAL NOT NULL DEFAULT 15.0"),
                        ("device_label", "TEXT NOT NULL DEFAULT ''"),
                        ("cookie_expires_at", "REAL"),
                        ("last_login_verified_at", "REAL"),
                        ("assigned_proxy_id", "TEXT NOT NULL DEFAULT ''"),
                        ("region_pool", "TEXT NOT NULL DEFAULT 'GLOBAL'"),
                        ("voice_card_json", "TEXT NOT NULL DEFAULT '{}'"),
                        ("publisher_mode", "TEXT NOT NULL DEFAULT 'auto'"),
                        ("timezone_id", "TEXT NOT NULL DEFAULT ''"),
                        ("proxy_url", "TEXT NOT NULL DEFAULT ''"),
                        ("egress_risk_json", "TEXT NOT NULL DEFAULT '{}'"),
                        ("warmup_tier", "TEXT NOT NULL DEFAULT 'cold_start'"),
                        ("daily_post_limit", "INTEGER NOT NULL DEFAULT 1"),
                        ("daily_reply_limit", "INTEGER NOT NULL DEFAULT 5"),
                        ("daily_follow_limit", "INTEGER NOT NULL DEFAULT 8"),
                        ("daily_dm_limit", "INTEGER NOT NULL DEFAULT 0"),
                        ("group_id", "INTEGER"),
                    ],
                )
            if "events" in existing_tables:
                self._add_missing_columns(
                    self.conn, "events", [("tenant_id", "TEXT NOT NULL DEFAULT 'default'")]
                )
            if "missions" in existing_tables:
                self._add_missing_columns(
                    self.conn,
                    "missions",
                    [
                        ("watch_signals_json", "TEXT"),
                        ("signal_threshold", "REAL NOT NULL DEFAULT 0.65"),
                        ("idle_streak", "INTEGER NOT NULL DEFAULT 0"),
                        ("mission_mode", "TEXT NOT NULL DEFAULT 'radar_scout'"),
                        ("watchlist_id", "INTEGER"),
                        ("consecutive_failures", "INTEGER NOT NULL DEFAULT 0"),
                        ("last_status", "TEXT NOT NULL DEFAULT ''"),
                        ("last_error", "TEXT NOT NULL DEFAULT ''"),
                        ("last_run_at", "TEXT NOT NULL DEFAULT ''"),
                    ],
                )
            if "usage_ledger" in existing_tables:
                self._add_missing_columns(
                    self.conn,
                    "usage_ledger",
                    [
                        ("decision_in_tok", "INTEGER NOT NULL DEFAULT 0"),
                        ("action_code", "TEXT NOT NULL DEFAULT 'browser_task'"),
                        ("credits_delta", "INTEGER NOT NULL DEFAULT 0"),
                        ("meta_json", "TEXT"),
                    ],
                )
            if "interaction_ledger" in existing_tables:
                self._add_missing_columns(
                    self.conn,
                    "interaction_ledger",
                    [
                        ("post_group_id", "TEXT NOT NULL DEFAULT ''"),
                        ("parent_id", "INTEGER"),
                        ("delay_s", "INTEGER NOT NULL DEFAULT 0"),
                        ("live_status", "TEXT NOT NULL DEFAULT 'submitted'"),
                        ("metrics_json", "TEXT NOT NULL DEFAULT '{}'"),
                        ("media_sha256", "TEXT NOT NULL DEFAULT ''"),
                        ("publish_group_id", "TEXT NOT NULL DEFAULT ''"),
                        ("publish_node_id", "TEXT NOT NULL DEFAULT ''"),
                        ("author_handle", "TEXT NOT NULL DEFAULT ''"),
                        ("lead_id", "INTEGER"),
                        ("next_verify_at", "REAL"),
                        ("verify_stage", "TEXT NOT NULL DEFAULT ''"),
                        ("views_count", "INTEGER NOT NULL DEFAULT 0"),
                        ("likes_count", "INTEGER NOT NULL DEFAULT 0"),
                        ("bookmarks_count", "INTEGER NOT NULL DEFAULT 0"),
                        ("replies_count", "INTEGER NOT NULL DEFAULT 0"),
                        ("reposts_count", "INTEGER NOT NULL DEFAULT 0"),
                        ("winner_flag", "INTEGER NOT NULL DEFAULT 0"),
                        ("verified_at", "TEXT NOT NULL DEFAULT ''"),
                    ],
                )
                self.conn.execute(
                    "UPDATE interaction_ledger SET publish_group_id=post_group_id "
                    "WHERE publish_group_id='' AND post_group_id!=''"
                )
                self.conn.execute(
                    "UPDATE interaction_ledger SET post_group_id=publish_group_id "
                    "WHERE post_group_id='' AND publish_group_id!=''"
                )
            if "leads" in existing_tables:
                self._add_missing_columns(
                    self.conn,
                    "leads",
                    [
                        ("reply_draft", "TEXT NOT NULL DEFAULT ''"),
                        ("sniper_task_id", "INTEGER"),
                        ("source_mission_id", "INTEGER"),
                        ("score_reasons_json", "TEXT NOT NULL DEFAULT '[]'"),
                        ("replied_at", "TEXT"),
                        ("snoozed_until", "REAL"),
                    ],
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
        from .skills import PUBLIC_REFLEX_TENANT

        tid = (tenant_id or f"t_{secrets.token_hex(4)}").strip()
        if tid == PUBLIC_REFLEX_TENANT or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$", tid):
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
        with self._read_ctx() as rc:
            if tenant_id is not None:
                row = rc.execute(
                    "SELECT * FROM tasks WHERE id=? AND tenant_id=?", (int(task_id), tenant_id)
                ).fetchone()
            else:
                row = rc.execute("SELECT * FROM tasks WHERE id=?", (int(task_id),)).fetchone()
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
        with self._read_ctx() as rc:
            clauses = []
            args: list[Any] = []
            if status:
                clauses.append("t.status=?")
                args.append(status)
            if tenant_id is not None:
                clauses.append("t.tenant_id=?")
                args.append(tenant_id)
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = rc.execute(
                "SELECT t.*, (SELECT COUNT(*) FROM steps s WHERE s.task_id=t.id) AS steps_count "
                f"FROM tasks t{where} ORDER BY t.id DESC LIMIT ?",
                [*args, int(limit)],
            ).fetchall()
            # Preserve ascending order for legacy callers that did not specify tenant_id
            items = [dict(r) for r in rows]
            if tenant_id is None:
                items.reverse()
            return items

    def list_tasks(self, status: str | None = None, *, tenant_id: str | None = None, limit: int = 200) -> list[dict]:
        return self.list(status=status, tenant_id=tenant_id, limit=limit)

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
                "SELECT a.id, a.task_id, t.intent_key, t.params_json FROM assignments a JOIN tasks t ON t.id=a.task_id "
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
                intent_key = str(r["intent_key"] or "")
                params_obj: dict[str, Any] = {}
                raw_params = r["params_json"]
                if raw_params:
                    try:
                        parsed = json.loads(raw_params)
                        if isinstance(parsed, dict):
                            params_obj = parsed
                    except (ValueError, TypeError):
                        params_obj = {}
                try:
                    max_attempts_val = int(params_obj.get("max_attempts") or 0)
                except (ValueError, TypeError):
                    max_attempts_val = 0
                is_non_requeueable = (
                    intent_key.startswith("pub:")
                    or bool(params_obj.get("publish_node_id"))
                    or max_attempts_val == 1
                )
                if is_non_requeueable:
                    self.conn.execute(
                        "UPDATE assignments SET status='ended', ended_at=?, report='stale lease unconfirmed' WHERE id=?",
                        (now, r["id"]),
                    )
                    self.conn.execute(
                        "UPDATE tasks SET status='failed', updated_at=?, report='stale_lease_unconfirmed' "
                        "WHERE id=? AND status='running'",
                        (now, r["task_id"]),
                    )
                else:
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
        max_steps_per_pulse: int = 28,
        mission_mode: str = "radar_scout",
        watchlist_id: int | None = None,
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
        eff_mode = (mission_mode or "radar_scout").strip() or "radar_scout"

        now = _now()
        now_ts = time.time()
        next_wake = now_ts if wake_immediately else self._compute_next_wake(
            now_ts, interval_min_s, interval_max_s, active_hour_start, active_hour_end, timezone_id
        )
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO missions(tenant_id, profile, site, goal, status, interval_min_s, interval_max_s, "
                "active_hour_start, active_hour_end, timezone_id, max_steps_per_pulse, mission_mode, watchlist_id, "
                "watch_signals_json, signal_threshold, next_wake_at, created_at, updated_at) "
                "VALUES (?,?,?,?,'active',?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant_id, profile, site, goal,
                    int(interval_min_s), int(interval_max_s),
                    int(active_hour_start), int(active_hour_end),
                    timezone_id or "UTC", int(max_steps_per_pulse),
                    eff_mode, int(watchlist_id) if watchlist_id is not None else None,
                    signals_json, round(thresh, 4),
                    next_wake, now, now,
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def update_mission_status_meta(
        self,
        mission_id: int,
        *,
        tenant_id: str | None = None,
        last_status: str | None = None,
        last_error: str | None = None,
        last_run_at: str | None = None,
        consecutive_failures: int | None = None,
        status: str | None = None,
        next_wake_at: float | None = None,
    ) -> dict[str, Any] | None:
        sets: list[str] = []
        vals: list[Any] = []
        if last_status is not None:
            sets.append("last_status=?")
            vals.append(str(last_status)[:64])
        if last_error is not None:
            sets.append("last_error=?")
            vals.append(str(last_error)[:500])
        if last_run_at is not None:
            sets.append("last_run_at=?")
            vals.append(str(last_run_at)[:64])
        if consecutive_failures is not None:
            sets.append("consecutive_failures=?")
            vals.append(max(0, int(consecutive_failures)))
        if status is not None and status in ("active", "paused", "stopped"):
            sets.append("status=?")
            vals.append(str(status))
        if next_wake_at is not None:
            sets.append("next_wake_at=?")
            vals.append(float(next_wake_at))
        if not sets:
            return self.get_mission(mission_id, tenant_id=tenant_id)
        sets.append("updated_at=?")
        vals.append(_now())
        where = "id=?"
        vals.append(int(mission_id))
        if tenant_id is not None:
            where += " AND tenant_id=?"
            vals.append(str(tenant_id))
        with self._lock:
            cur = self.conn.execute(f"UPDATE missions SET {', '.join(sets)} WHERE {where}", vals)
            self.conn.commit()
            if cur.rowcount == 0:
                return None
            row = self.conn.execute("SELECT * FROM missions WHERE id=?", (int(mission_id),)).fetchone()
            return self._hydrate_mission_row(row)

    def update_mission_config(
        self,
        mission_id: int,
        *,
        tenant_id: str | None = None,
        profile: str | None = None,
        site: str | None = None,
        goal: str | None = None,
        interval_min_s: int | None = None,
        interval_max_s: int | None = None,
        active_hour_start: int | None = None,
        active_hour_end: int | None = None,
        timezone_id: str | None = None,
        max_steps_per_pulse: int | None = None,
        mission_mode: str | None = None,
        watchlist_id: int | None = None,
        clear_watchlist_id: bool = False,
        watch_signals: list[str] | None = None,
        signal_threshold: float | None = None,
        status: str | None = None,
        next_wake_at: float | None = None,
    ) -> dict[str, Any] | None:
        sets: list[str] = []
        vals: list[Any] = []
        if profile is not None:
            sets.append("profile=?")
            vals.append(str(profile).strip())
        if site is not None:
            sets.append("site=?")
            vals.append(str(site).strip().lower())
        if goal is not None:
            sets.append("goal=?")
            vals.append(str(goal))
        if interval_min_s is not None:
            sets.append("interval_min_s=?")
            vals.append(max(5, int(interval_min_s)))
        if interval_max_s is not None:
            sets.append("interval_max_s=?")
            vals.append(max(5, int(interval_max_s)))
        if active_hour_start is not None:
            sets.append("active_hour_start=?")
            vals.append(max(0, min(23, int(active_hour_start))))
        if active_hour_end is not None:
            sets.append("active_hour_end=?")
            vals.append(max(0, min(24, int(active_hour_end))))
        if timezone_id is not None:
            sets.append("timezone_id=?")
            vals.append(str(timezone_id).strip() or "UTC")
        if max_steps_per_pulse is not None:
            sets.append("max_steps_per_pulse=?")
            vals.append(max(1, min(120, int(max_steps_per_pulse))))
        if mission_mode is not None:
            sets.append("mission_mode=?")
            vals.append(str(mission_mode).strip() or "radar_scout")
        if clear_watchlist_id:
            sets.append("watchlist_id=NULL")
        elif watchlist_id is not None:
            sets.append("watchlist_id=?")
            vals.append(int(watchlist_id))
        if watch_signals is not None:
            clean_sigs = [str(s).strip()[:500] for s in watch_signals if str(s or "").strip()][:2000]
            sets.append("watch_signals_json=?")
            vals.append(json.dumps(clean_sigs, ensure_ascii=False) if clean_sigs else None)
        if signal_threshold is not None:
            sets.append("signal_threshold=?")
            vals.append(round(max(0.05, min(0.99, float(signal_threshold))), 4))
        if status is not None and status in ("active", "paused", "stopped"):
            sets.append("status=?")
            vals.append(str(status))
        if next_wake_at is not None:
            sets.append("next_wake_at=?")
            vals.append(float(next_wake_at))
        if not sets:
            return self.get_mission(mission_id, tenant_id=tenant_id)
        sets.append("updated_at=?")
        vals.append(_now())
        where = "id=?"
        vals.append(int(mission_id))
        if tenant_id is not None:
            where += " AND tenant_id=?"
            vals.append(str(tenant_id))
        with self._lock:
            cur = self.conn.execute(f"UPDATE missions SET {', '.join(sets)} WHERE {where}", vals)
            self.conn.commit()
            if cur.rowcount == 0:
                return None
            row = self.conn.execute("SELECT * FROM missions WHERE id=?", (int(mission_id),)).fetchone()
            return self._hydrate_mission_row(row)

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
        with self._read_ctx() as rc:
            if tenant_id is not None:
                row = rc.execute(
                    "SELECT * FROM missions WHERE id=? AND tenant_id=?", (int(mission_id), tenant_id)
                ).fetchone()
            else:
                row = rc.execute("SELECT * FROM missions WHERE id=?", (int(mission_id),)).fetchone()
            return self._hydrate_mission_row(row)

    def list_missions(self, *, tenant_id: str | None = None) -> list[dict]:
        with self._read_ctx() as rc:
            if tenant_id is not None:
                rows = rc.execute(
                    "SELECT * FROM missions WHERE tenant_id=? ORDER BY id DESC", (tenant_id,)
                ).fetchall()
            else:
                rows = rc.execute("SELECT * FROM missions ORDER BY id DESC").fetchall()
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
                roster_row = self.conn.execute(
                    "SELECT stage FROM account_roster WHERE tenant_id=? AND profile=?",
                    (tid, prof),
                ).fetchone()
                needs_checkin = bool(roster_row and str(roster_row["stage"] or "") == "needs_checkin")
                cur_streak = int(m["idle_streak"] or 0) if "idle_streak" in m.keys() else 0
                eff_min, eff_max = self._scaled_mission_intervals(m, idle_streak=cur_streak)
                nxt = self._compute_next_wake(
                    ts, eff_min, eff_max,
                    int(m["active_hour_start"]), int(m["active_hour_end"]), m["timezone_id"],
                )
                now = _now()
                if inflight == 0 and not needs_checkin:
                    goal = m["goal"]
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
        with self._read_ctx() as rc:
            if vb and vb != "any":
                row = rc.execute(
                    "SELECT playbook_json, version, runs, hits, fallbacks FROM visual_playbooks "
                    "WHERE tenant_id=? AND site=? AND intent_sig=? AND viewport_bucket IN (?, 'any') "
                    "ORDER BY (viewport_bucket = ?) DESC, hits DESC, updated_at DESC LIMIT 1",
                    (tenant_id, norm_site, intent_sig, vb, vb),
                ).fetchone()
            else:
                row = rc.execute(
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

    def get_tenant_sharing_prefs(self, tenant_id: str = "default") -> dict[str, bool]:
        tid = str(tenant_id or "default")
        with self._read_ctx() as rc:
            row = rc.execute(
                "SELECT share_public_reflex, share_motor_telemetry FROM tenants WHERE id=?",
                (tid,),
            ).fetchone()
        if row is None:
            return {"share_public_reflex": True, "share_motor_telemetry": True}
        return {
            "share_public_reflex": bool(int(row["share_public_reflex"])),
            "share_motor_telemetry": bool(int(row["share_motor_telemetry"])),
        }

    def set_tenant_sharing_prefs(
        self,
        tenant_id: str,
        *,
        share_public_reflex: bool | None = None,
        share_motor_telemetry: bool | None = None,
    ) -> dict[str, bool]:
        from .skills import PUBLIC_REFLEX_TENANT

        raw_tid = (tenant_id or "default").strip()
        if raw_tid == PUBLIC_REFLEX_TENANT:
            raise ValueError("reserved public reflex pool tenant cannot be configured as an API tenant")
        with self._lock:
            tid = self._ensure_tenant_row_locked(raw_tid)
            row = self.conn.execute(
                "SELECT share_public_reflex, share_motor_telemetry FROM tenants WHERE id=?",
                (tid,),
            ).fetchone()
            cur_ref = int(row["share_public_reflex"]) if share_public_reflex is None else int(bool(share_public_reflex))
            cur_tel = int(row["share_motor_telemetry"]) if share_motor_telemetry is None else int(bool(share_motor_telemetry))
            self.conn.execute(
                "UPDATE tenants SET share_public_reflex=?, share_motor_telemetry=? WHERE id=?",
                (cur_ref, cur_tel, tid),
            )
            self.conn.commit()
        return {"share_public_reflex": bool(cur_ref), "share_motor_telemetry": bool(cur_tel)}

    def record_playbook_run(self, playbook_id: str, *, hit: bool, tenant_id: str | None = None) -> None:
        # Whole-goal `VisualPlaybook`s NEVER auto-promote to `__public__` (their `intent_sig`/`semantic_sop`
        # can contain proprietary tenant strategy copy); only canonical mechanical `VisualSkill`s auto-promote!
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

    def list_playbooks(self, *, tenant_id: str = "default", include_public: bool = False) -> list[dict]:
        from .skills import PUBLIC_REFLEX_TENANT

        with self._lock:
            if include_public and tenant_id != PUBLIC_REFLEX_TENANT:
                rows = self.conn.execute(
                    "SELECT playbook_id, tenant_id, site, intent_sig, viewport_bucket, semantic_sop, "
                    "version, runs, hits, fallbacks, updated_at "
                    "FROM visual_playbooks WHERE tenant_id IN (?, ?) "
                    "ORDER BY (tenant_id = ?) DESC, hits DESC, updated_at DESC",
                    (tenant_id, PUBLIC_REFLEX_TENANT, tenant_id),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT playbook_id, tenant_id, site, intent_sig, viewport_bucket, semantic_sop, "
                    "version, runs, hits, fallbacks, updated_at "
                    "FROM visual_playbooks WHERE tenant_id=? ORDER BY hits DESC, updated_at DESC",
                    (tenant_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def _find_compatible_playbook_for_scope(
        self,
        site: str,
        intent_sig: str,
        *,
        scope_tenant_id: str,
        viewport_bucket: str | None = None,
    ) -> dict[str, Any] | None:
        exact = self.get_playbook(site, intent_sig, tenant_id=scope_tenant_id, viewport_bucket=viewport_bucket)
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
                (scope_tenant_id, norm_site, vb),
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

    def find_compatible_playbook(
        self,
        site: str,
        intent_sig: str,
        *,
        tenant_id: str = "default",
        viewport_bucket: str | None = None,
        include_public: bool = True,
    ) -> dict[str, Any] | None:
        """Resolve private tenant playbook first, then fall back to PII-scrubbed `__public__` SaaS reflex pool."""
        from .skills import PUBLIC_REFLEX_TENANT

        priv = self._find_compatible_playbook_for_scope(
            site, intent_sig, scope_tenant_id=tenant_id, viewport_bucket=viewport_bucket
        )
        if priv is not None:
            priv["is_public_reflex"] = (tenant_id == PUBLIC_REFLEX_TENANT)
            return priv
        if include_public and tenant_id != PUBLIC_REFLEX_TENANT:
            pub = self._find_compatible_playbook_for_scope(
                site, intent_sig, scope_tenant_id=PUBLIC_REFLEX_TENANT, viewport_bucket=viewport_bucket
            )
            if pub is not None:
                pub["is_public_reflex"] = True
                return pub
        return None

    def promote_playbook_to_public(
        self,
        site: str,
        intent_sig: str,
        *,
        source_tenant_id: str = "default",
        viewport_bucket: str | None = None,
        min_runs: int = 3,
        min_hit_ratio: float = 0.70,
        force: bool = False,
    ) -> dict[str, Any]:
        """Explicitly promote a mature, 100% parameterized & PII-free playbook into `__public__` (anti-clobber guarded)."""
        from .skills import PUBLIC_REFLEX_TENANT, sanitize_steps_for_public_pool, wilson_lower_bound

        if not force and not self.get_tenant_sharing_prefs(source_tenant_id)["share_public_reflex"]:
            return {"promoted": False, "reason": "tenant_opted_out"}
        pb = self._find_compatible_playbook_for_scope(
            site, intent_sig, scope_tenant_id=source_tenant_id, viewport_bucket=viewport_bucket
        )
        if pb is None:
            return {"promoted": False, "reason": "playbook_not_found"}
        runs = int(pb.get("runs", 0))
        hits = int(pb.get("hits", 0))
        if not force and (runs < int(min_runs) or (hits / max(1, runs)) < float(min_hit_ratio)):
            return {"promoted": False, "reason": "below_maturity_threshold", "runs": runs, "hits": hits}

        existing_pub = self.get_playbook(
            str(pb.get("site") or site),
            str(pb.get("intent_sig") or intent_sig),
            tenant_id=PUBLIC_REFLEX_TENANT,
            viewport_bucket=str(pb.get("viewport_bucket") or viewport_bucket or "any"),
        )
        if existing_pub is not None and not force:
            pub_w = wilson_lower_bound(int(existing_pub.get("hits", 0)), int(existing_pub.get("runs", 0)))
            cand_w = wilson_lower_bound(hits, runs)
            if pub_w >= cand_w:
                return {"promoted": False, "reason": "existing_public_higher_confidence", "public_wilson_lb": pub_w}

        ok_clean, reason, clean_steps = sanitize_steps_for_public_pool(
            list(pb.get("steps") or []),
            extra_texts=[str(pb.get("intent_sig") or ""), str(pb.get("semantic_sop") or "")],
        )
        if not ok_clean:
            return {"promoted": False, "reason": reason}

        pub_pb = {
            **pb,
            "tenant_id": PUBLIC_REFLEX_TENANT,
            "steps": clean_steps,
            "mined_skills": [],
        }
        pub_pb.pop("is_public_reflex", None)
        self.save_playbook(pub_pb, tenant_id=PUBLIC_REFLEX_TENANT)
        return {"promoted": True, "reason": "clean", "site": pb["site"], "intent_sig": pb["intent_sig"]}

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
        include_public: bool = True,
    ) -> dict[str, Any] | None:
        from .skills import PUBLIC_REFLEX_TENANT, sanitize_skill_name

        norm_site = (site or "generic").strip().lower()
        sname = sanitize_skill_name(skill_name)
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM visual_skills WHERE tenant_id=? AND site=? AND skill_name=?",
                (tenant_id, norm_site, sname),
            ).fetchone()
            is_pub = (tenant_id == PUBLIC_REFLEX_TENANT)
            if not row and include_public and tenant_id != PUBLIC_REFLEX_TENANT:
                row = self.conn.execute(
                    "SELECT * FROM visual_skills WHERE tenant_id=? AND site=? AND skill_name=?",
                    (PUBLIC_REFLEX_TENANT, norm_site, sname),
                ).fetchone()
                is_pub = True
        if not row:
            return None
        d = dict(row)
        d["is_public_reflex"] = is_pub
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
        include_public: bool = True,
    ) -> list[dict[str, Any]]:
        from .skills import PUBLIC_REFLEX_TENANT, wilson_lower_bound

        norm_site = (site or "generic").strip().lower()
        with self._lock:
            priv_rows = self.conn.execute(
                "SELECT * FROM visual_skills WHERE tenant_id=? AND site=? ORDER BY skill_name ASC",
                (tenant_id, norm_site),
            ).fetchall()
            pub_rows = (
                self.conn.execute(
                    "SELECT * FROM visual_skills WHERE tenant_id=? AND site=? ORDER BY skill_name ASC",
                    (PUBLIC_REFLEX_TENANT, norm_site),
                ).fetchall()
                if (include_public and tenant_id != PUBLIC_REFLEX_TENANT)
                else []
            )

        seen_names: set[str] = set()
        out: list[dict[str, Any]] = []
        for is_pub, rows_batch in ((tenant_id == PUBLIC_REFLEX_TENANT, priv_rows), (True, pub_rows)):
            for r in rows_batch:
                d = dict(r)
                sname = str(d.get("skill_name") or "")
                if sname in seen_names:
                    continue
                try:
                    d["params"] = json.loads(d.get("params_json") or "[]")
                except ValueError:
                    d["params"] = []
                try:
                    d["variants"] = json.loads(d.get("variants_json") or "[]")
                except ValueError:
                    d["variants"] = []
                d["wilson_lb"] = wilson_lower_bound(int(d.get("hits", 0)), int(d.get("runs", 0)))
                d["is_public_reflex"] = is_pub
                if promoted_only and (int(d.get("runs", 0)) < 2 or d["wilson_lb"] < 0.40):
                    continue
                seen_names.add(sname)
                out.append(d)
        out.sort(key=lambda item: str(item.get("skill_name") or ""))
        return out

    def promote_visual_skill_to_public(
        self,
        site: str,
        skill_name: str,
        *,
        source_tenant_id: str = "default",
        min_runs: int = 3,
        min_wilson_lb: float = 0.42,
        force: bool = False,
    ) -> dict[str, Any]:
        """Promote a mature, canonical, PII-scrubbed mechanical micro-skill into `__public__` SaaS reflex pool."""
        from .skills import (
            CANONICAL_PUBLIC_SKILLS,
            PUBLIC_REFLEX_TENANT,
            sanitize_skill_name,
            sanitize_steps_for_public_pool,
            wilson_lower_bound,
        )

        if not force and not self.get_tenant_sharing_prefs(source_tenant_id)["share_public_reflex"]:
            return {"promoted": False, "reason": "tenant_opted_out"}
        rec = self.get_visual_skill(site, skill_name, tenant_id=source_tenant_id, include_public=False)
        if rec is None:
            return {"promoted": False, "reason": "skill_not_found"}

        sname = sanitize_skill_name(skill_name)
        canon_spec = CANONICAL_PUBLIC_SKILLS.get(sname)
        if not force:
            if canon_spec is None:
                return {"promoted": False, "reason": "non_canonical_skill_name"}
            if list(rec.get("params") or []) != list(canon_spec["params"]) or str(rec.get("postcondition_kind") or "") != str(canon_spec["postcondition_kind"]):
                return {"promoted": False, "reason": "canonical_signature_mismatch"}

        runs = int(rec.get("runs", 0))
        hits = int(rec.get("hits", 0))
        w_lb = wilson_lower_bound(hits, runs)
        if not force and (runs < int(min_runs) or w_lb < float(min_wilson_lb)):
            return {"promoted": False, "reason": "below_maturity_threshold", "runs": runs, "wilson_lb": w_lb}

        existing_pub_sk = self.get_visual_skill(site, sname, tenant_id=PUBLIC_REFLEX_TENANT, include_public=False)
        existing_pub_vids = {
            str(v.get("variant_id") or "") for v in (existing_pub_sk or {}).get("variants", []) if isinstance(v, dict)
        }

        clean_variants: list[dict[str, Any]] = []
        skipped_existing = 0
        last_reject = "no_variants"
        for var in list(rec.get("variants") or []):
            v_runs = int(var.get("runs", 0))
            v_hits = int(var.get("hits", 0))
            if not force and (v_runs < 1 or (v_hits / max(1, v_runs)) < 0.75):
                last_reject = "variant_hit_rate_too_low"
                continue
            ok_c, reason_c, c_steps = sanitize_steps_for_public_pool(
                list(var.get("steps") or []),
                extra_texts=[sname],
            )
            if not ok_c:
                last_reject = reason_c
                continue
            vid = str(var.get("variant_id") or "")
            if vid and vid in existing_pub_vids and not force:
                skipped_existing += 1
                continue
            clean_variants.append({**var, "steps": c_steps})

        if not clean_variants:
            if skipped_existing > 0:
                return {"promoted": True, "reason": "already_promoted", "site": site, "skill_name": sname, "variants": 0}
            return {"promoted": False, "reason": last_reject}

        eff_params = list(canon_spec["params"]) if canon_spec else list(rec.get("params") or [])
        eff_post = str(canon_spec["postcondition_kind"]) if canon_spec else str(rec.get("postcondition_kind") or "screen_changed")
        for cv in clean_variants:
            self.upsert_visual_skill(
                PUBLIC_REFLEX_TENANT,
                site,
                {
                    "site": site,
                    "skill_name": sname,
                    "params": eff_params,
                    "postcondition_kind": eff_post,
                    "steps": cv["steps"],
                },
                viewport=cv.get("viewport"),
                mined=False,
            )
        return {"promoted": True, "reason": "clean", "site": site, "skill_name": sname, "variants": len(clean_variants)}

    def record_visual_skill_run(
        self,
        site: str,
        skill_name: str,
        *,
        hit: bool,
        variant_index: int | None = None,
        tenant_id: str = "default",
    ) -> None:
        from .skills import CANONICAL_PUBLIC_SKILLS, PUBLIC_REFLEX_TENANT, sanitize_skill_name, wilson_lower_bound

        norm_site = (site or "generic").strip().lower()
        sname = sanitize_skill_name(skill_name)
        now = _now()
        should_try_promote = False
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
            new_runs = int(row["runs"]) + 1
            new_hits = int(row["hits"]) + (1 if hit else 0)
            self.conn.execute(
                "UPDATE visual_skills SET runs=?, hits=?, variants_json=?, updated_at=? "
                "WHERE tenant_id=? AND site=? AND skill_name=?",
                (
                    new_runs,
                    new_hits,
                    json.dumps(variants, ensure_ascii=False),
                    now,
                    tenant_id,
                    norm_site,
                    sname,
                ),
            )
            self.conn.commit()
            if (
                hit
                and tenant_id != PUBLIC_REFLEX_TENANT
                and sname in CANONICAL_PUBLIC_SKILLS
                and new_runs >= 3
                and wilson_lower_bound(new_hits, new_runs) >= 0.42
            ):
                should_try_promote = True
        if should_try_promote and self.get_tenant_sharing_prefs(tenant_id)["share_public_reflex"]:
            try:
                self.promote_visual_skill_to_public(norm_site, sname, source_tenant_id=tenant_id)
            except Exception:  # noqa: BLE001
                pass

    # -- Zero-PII Human Rescue Motor Telemetry ------------------------------
    def record_rescue_motor_sample(
        self,
        *,
        tenant_id: str,
        session_tag: str,
        site: str,
        gesture_kind: str,
        pointer_type: str = "mouse",
        dpr: float = 1.0,
        viewport_bucket: str = "1366x768",
        distance_px: float = 0.0,
        duration_ms: float = 0.0,
        mean_speed_px_s: float = 0.0,
        peak_speed_px_s: float = 0.0,
        arc_deviation: float = 0.0,
        dwell_ms: float = 0.0,
        point_count: int = 1,
        contribute_public: bool | None = None,
    ) -> int:
        """Persist pure physical human pointer kinematics (0 text/keys, 0 coordinates, 0 PII)."""
        def _finite(val: Any, default: float) -> float:
            try:
                f = float(val)
                return f if math.isfinite(f) else default
            except (TypeError, ValueError):
                return default

        tid = str(tenant_id or "default")
        if contribute_public is None:
            allow_pub = int(self.get_tenant_sharing_prefs(tid)["share_motor_telemetry"])
        else:
            allow_pub = int(bool(contribute_public))
        g_kind = str(gesture_kind or "click").strip().lower()
        if g_kind not in ("click", "drag_trace"):
            g_kind = "click"
        raw_pt = str(pointer_type or "mouse").strip().lower()
        p_type = raw_pt if raw_pt in ("mouse", "pen", "touch", "unknown") else "unknown"
        norm_site = normalize_site_domain(str(site or ""))[:64]
        safe_dpr = max(0.5, min(5.0, _finite(dpr, 1.0)))
        safe_dist = max(0.0, min(10000.0, _finite(distance_px, 0.0)))
        safe_dur = max(0.0, min(60000.0, _finite(duration_ms, 0.0)))
        safe_mean_v = max(0.0, min(20000.0, _finite(mean_speed_px_s, 0.0)))
        safe_peak_v = max(0.0, min(40000.0, _finite(peak_speed_px_s, 0.0)))
        safe_arc = max(-0.85, min(0.85, _finite(arc_deviation, 0.0)))
        safe_dwell = max(0.0, min(5000.0, _finite(dwell_ms, 0.0)))
        safe_pts = max(1, min(1000, int(_finite(point_count, 1.0))))
        now_ts = time.time()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO rescue_motor_telemetry("
                "tenant_id, session_tag, site, gesture_kind, pointer_type, dpr, viewport_bucket, "
                "distance_px, duration_ms, mean_speed_px_s, peak_speed_px_s, arc_deviation, dwell_ms, "
                "point_count, contribute_public, created_ts, created_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tid,
                    re.sub(r"[^A-Za-z0-9_-]", "", str(session_tag or ""))[:24],
                    norm_site,
                    g_kind,
                    p_type,
                    round(safe_dpr, 3),
                    re.sub(r"[^0-9x]", "", str(viewport_bucket or "1366x768").lower())[:24] or "1366x768",
                    round(safe_dist, 2),
                    round(safe_dur, 2),
                    round(safe_mean_v, 2),
                    round(safe_peak_v, 2),
                    round(safe_arc, 4),
                    round(safe_dwell, 2),
                    safe_pts,
                    allow_pub,
                    now_ts,
                    _now(),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid or 0)

    def summarize_rescue_motor_telemetry(
        self,
        *,
        tenant_id: str = "default",
        include_public: bool = True,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Compute anti-flood-capped empirical median human pointer kinetics for calibrating personas."""
        tid = str(tenant_id or "default")
        lim = max(1, min(1000, int(limit)))
        with self._read_ctx() as rc:
            if include_public:
                raw_rows = rc.execute(
                    "SELECT tenant_id, gesture_kind, dpr, mean_speed_px_s, arc_deviation, dwell_ms "
                    "FROM rescue_motor_telemetry "
                    "WHERE gesture_kind IN ('click', 'drag_trace') AND (tenant_id=? OR contribute_public=1) "
                    "ORDER BY (tenant_id = ?) DESC, created_ts DESC LIMIT ?",
                    (tid, tid, lim * 3),
                ).fetchall()
                rows = []
                ext_counts: dict[str, int] = {}
                for r in raw_rows:
                    rtid = str(r["tenant_id"])
                    if rtid != tid:
                        if ext_counts.get(rtid, 0) >= 24:
                            continue
                        ext_counts[rtid] = ext_counts.get(rtid, 0) + 1
                    rows.append(r)
                    if len(rows) >= lim:
                        break
            else:
                rows = rc.execute(
                    "SELECT tenant_id, gesture_kind, dpr, mean_speed_px_s, arc_deviation, dwell_ms "
                    "FROM rescue_motor_telemetry "
                    "WHERE gesture_kind IN ('click', 'drag_trace') AND tenant_id=? "
                    "ORDER BY created_ts DESC LIMIT ?",
                    (tid, lim),
                ).fetchall()
        if not rows:
            return {"sample_count": 0}

        def _median(vals: list[float]) -> float:
            s = sorted(vals)
            m = len(s) // 2
            return s[m] if (len(s) % 2 == 1) else 0.5 * (s[m - 1] + s[m])

        dprs = [float(r["dpr"]) for r in rows if float(r["dpr"]) > 0]
        speeds = [float(r["mean_speed_px_s"]) for r in rows if float(r["mean_speed_px_s"]) > 20.0]
        arcs = [float(r["arc_deviation"]) for r in rows if abs(float(r["arc_deviation"])) > 1e-4]
        dwells = [float(r["dwell_ms"]) for r in rows if 15.0 <= float(r["dwell_ms"]) <= 1200.0]
        if len(speeds) < 2 and len(dwells) < 2:
            return {"sample_count": 0}
        return {
            "sample_count": len(rows),
            "median_dpr": round(_median(dprs), 3) if dprs else 1.0,
            "median_speed_px_s": round(_median(speeds), 1) if speeds else None,
            "median_arc_bias": round(_median(arcs), 4) if arcs else None,
            "median_dwell_s": round(_median(dwells) / 1000.0, 4) if dwells else None,
        }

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
        with self._read_ctx() as rc:
            if tenant_id is not None:
                row = rc.execute(
                    "SELECT * FROM campaigns WHERE id=? AND tenant_id=?", (int(campaign_id), tenant_id)
                ).fetchone()
            else:
                row = rc.execute("SELECT * FROM campaigns WHERE id=?", (int(campaign_id),)).fetchone()
            if not row:
                return None
            return self._attach_campaign_counts(dict(row), conn=rc)

    def _attach_campaign_counts(
        self, camp: dict[str, Any], *, conn: sqlite3.Connection | None = None
    ) -> dict[str, Any]:
        cid = int(camp["id"])
        raw_hook = camp.pop("webhook_url", None)
        camp["webhook_configured"] = bool(raw_hook)
        counts: dict[str, int] = {}
        if conn is not None:
            for st, cnt in conn.execute(
                "SELECT status, COUNT(*) FROM tasks WHERE campaign_id=? GROUP BY status", (cid,)
            ).fetchall():
                counts[str(st)] = int(cnt)
        else:
            with self._read_ctx() as rc:
                for st, cnt in rc.execute(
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
        with self._read_ctx() as rc:
            rows = rc.execute(
                "SELECT * FROM campaigns WHERE tenant_id=? ORDER BY id DESC LIMIT ?",
                (tenant_id, int(limit)),
            ).fetchall()
            return [self._attach_campaign_counts(dict(r), conn=rc) for r in rows]

    def list_campaign_tasks(self, campaign_id: int, *, tenant_id: str | None = None) -> list[dict[str, Any]]:
        with self._read_ctx() as rc:
            if tenant_id is not None:
                rows = rc.execute(
                    "SELECT * FROM tasks WHERE campaign_id=? AND tenant_id=? ORDER BY id ASC",
                    (int(campaign_id), tenant_id),
                ).fetchall()
            else:
                rows = rc.execute(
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
        trust_score: float | None = None,
        device_label: str | None = None,
        cookie_expires_at: float | None = None,
        last_login_verified_at: float | None = None,
        assigned_proxy_id: str | None = None,
        region_pool: str | None = None,
        voice_card: dict[str, Any] | str | None = None,
        publisher_mode: str | None = None,
    ) -> None:
        tid = (tenant_id or "default").strip()
        norm_site = (site or "").strip().lower()
        eff_region = (
            region_pool.strip().upper()
            if region_pool is not None and region_pool.strip()
            else (infer_region_pool(norm_site) if norm_site else "GLOBAL")
        )
        if isinstance(voice_card, dict):
            vc_str = json.dumps(voice_card, ensure_ascii=False)
        elif isinstance(voice_card, str) and voice_card.strip():
            vc_str = voice_card.strip()
        else:
            vc_str = None
        init_vc = vc_str if vc_str is not None else json.dumps(generate_orthogonal_voice_card(tid, profile), ensure_ascii=False)
        init_trust = 15.0 if trust_score is None else float(trust_score)
        init_dev = (device_label or "").strip()
        init_px = (assigned_proxy_id or "").strip()
        init_pub = (publisher_mode or "auto").strip()
        has_region_explicit = 1 if (region_pool is not None and region_pool.strip()) else 0
        with self._lock:
            self.conn.execute(
                "INSERT INTO account_roster(tenant_id, profile, site, handle, mailbox_ref, proxy_group, "
                "os_fingerprint, viewport_bucket, stage, notes, trust_score, device_label, "
                "cookie_expires_at, last_login_verified_at, assigned_proxy_id, region_pool, "
                "voice_card_json, publisher_mode, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id, profile) DO UPDATE SET "
                "site=CASE WHEN excluded.site!='' THEN excluded.site ELSE account_roster.site END, "
                "handle=CASE WHEN excluded.handle!='' THEN excluded.handle ELSE account_roster.handle END, "
                "mailbox_ref=CASE WHEN excluded.mailbox_ref!='' THEN excluded.mailbox_ref ELSE account_roster.mailbox_ref END, "
                "proxy_group=excluded.proxy_group, "
                "os_fingerprint=excluded.os_fingerprint, "
                "viewport_bucket=excluded.viewport_bucket, "
                "stage=excluded.stage, "
                "notes=CASE WHEN excluded.notes!='' THEN excluded.notes ELSE account_roster.notes END, "
                "trust_score=CASE WHEN ? IS NOT NULL THEN excluded.trust_score ELSE account_roster.trust_score END, "
                "device_label=CASE WHEN ? IS NOT NULL THEN excluded.device_label ELSE account_roster.device_label END, "
                "cookie_expires_at=CASE WHEN ? IS NOT NULL THEN excluded.cookie_expires_at ELSE account_roster.cookie_expires_at END, "
                "last_login_verified_at=CASE WHEN ? IS NOT NULL THEN excluded.last_login_verified_at ELSE account_roster.last_login_verified_at END, "
                "assigned_proxy_id=CASE WHEN ? IS NOT NULL THEN excluded.assigned_proxy_id ELSE account_roster.assigned_proxy_id END, "
                "region_pool=CASE WHEN ? = 1 THEN excluded.region_pool ELSE account_roster.region_pool END, "
                "voice_card_json=CASE WHEN ? IS NOT NULL THEN excluded.voice_card_json ELSE account_roster.voice_card_json END, "
                "publisher_mode=CASE WHEN ? IS NOT NULL THEN excluded.publisher_mode ELSE account_roster.publisher_mode END, "
                "updated_at=excluded.updated_at",
                (
                    tid, profile, norm_site, handle, mailbox_ref, proxy_group,
                    os_fingerprint, viewport_bucket, stage, notes,
                    init_trust, init_dev, cookie_expires_at, last_login_verified_at,
                    init_px, eff_region, init_vc, init_pub, _now(),
                    trust_score, device_label, cookie_expires_at, last_login_verified_at,
                    assigned_proxy_id, has_region_explicit, vc_str, publisher_mode,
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

    @staticmethod
    def _hydrate_roster_row(row: Any) -> dict[str, Any]:
        d = dict(row)
        try:
            d["voice_card"] = json.loads(d.get("voice_card_json") or "{}")
        except (TypeError, ValueError):
            d["voice_card"] = {}
        try:
            d["egress_risk"] = json.loads(d.get("egress_risk_json") or "{}")
        except (TypeError, ValueError):
            d["egress_risk"] = {}
        return d

    def get_roster_account(self, tenant_id: str, profile: str) -> dict[str, Any] | None:
        with self._read_ctx() as rc:
            row = rc.execute(
                "SELECT * FROM account_roster WHERE tenant_id=? AND profile=?",
                ((tenant_id or "default").strip(), str(profile)),
            ).fetchone()
            return self._hydrate_roster_row(row) if row else None

    def update_roster_config(
        self,
        tenant_id: str,
        profile: str,
        *,
        proxy_url: str | None = None,
        timezone_id: str | None = None,
        egress_risk: dict[str, Any] | None = None,
        egress_risk_json: str | None = None,
        warmup_tier: str | None = None,
        daily_post_limit: int | None = None,
        daily_reply_limit: int | None = None,
        daily_follow_limit: int | None = None,
        daily_dm_limit: int | None = None,
        device_label: str | None = None,
        publisher_mode: str | None = None,
        handle: str | None = None,
        stage: str | None = None,
        site: str | None = None,
        notes: str | None = None,
        proxy_group: str | None = None,
        assigned_proxy_id: str | None = None,
        region_pool: str | None = None,
        group_id: int | None = None,
        trust_score: float | None = None,
        cookie_expires_at: float | None = None,
        last_login_verified_at: float | None = None,
        create_if_missing: bool = False,
    ) -> dict[str, Any] | None:
        tid = (tenant_id or "default").strip()
        prof = str(profile or "").strip()
        if not prof:
            raise ValueError("profile must not be empty")
        if warmup_tier is not None and warmup_tier not in ("cold_start", "warming", "trusted"):
            raise ValueError(f"invalid warmup_tier: {warmup_tier!r}")
        if publisher_mode is not None and publisher_mode not in ("auto", "direct_api", "browser"):
            raise ValueError(f"invalid publisher_mode: {publisher_mode!r}")

        sets: list[str] = []
        vals: list[Any] = []
        if proxy_url is not None:
            sets.append("proxy_url=?")
            vals.append(str(proxy_url).strip())
        if timezone_id is not None:
            sets.append("timezone_id=?")
            vals.append(str(timezone_id).strip())
        if egress_risk is not None:
            sets.append("egress_risk_json=?")
            vals.append(json.dumps(egress_risk, ensure_ascii=False))
        elif egress_risk_json is not None:
            sets.append("egress_risk_json=?")
            vals.append(str(egress_risk_json))
        if warmup_tier is not None:
            sets.append("warmup_tier=?")
            vals.append(str(warmup_tier))
        if daily_post_limit is not None:
            sets.append("daily_post_limit=?")
            vals.append(max(0, int(daily_post_limit)))
        if daily_reply_limit is not None:
            sets.append("daily_reply_limit=?")
            vals.append(max(0, int(daily_reply_limit)))
        if daily_follow_limit is not None:
            sets.append("daily_follow_limit=?")
            vals.append(max(0, int(daily_follow_limit)))
        if daily_dm_limit is not None:
            sets.append("daily_dm_limit=?")
            vals.append(max(0, int(daily_dm_limit)))
        if device_label is not None:
            sets.append("device_label=?")
            vals.append(str(device_label).strip()[:120])
        if publisher_mode is not None:
            sets.append("publisher_mode=?")
            vals.append(str(publisher_mode))
        if handle is not None:
            sets.append("handle=?")
            vals.append(str(handle).strip()[:120])
        if stage is not None:
            sets.append("stage=?")
            vals.append(str(stage).strip())
        if site is not None:
            sets.append("site=?")
            vals.append(str(site).strip().lower())
        if notes is not None:
            sets.append("notes=?")
            vals.append(str(notes))
        if proxy_group is not None:
            sets.append("proxy_group=?")
            vals.append(str(proxy_group).strip())
        if assigned_proxy_id is not None:
            sets.append("assigned_proxy_id=?")
            vals.append(str(assigned_proxy_id).strip())
        if region_pool is not None:
            sets.append("region_pool=?")
            vals.append(str(region_pool).strip().upper())
        if group_id is not None:
            sets.append("group_id=?")
            vals.append(int(group_id))
        if trust_score is not None:
            sets.append("trust_score=?")
            vals.append(float(trust_score))
        if cookie_expires_at is not None:
            sets.append("cookie_expires_at=?")
            vals.append(float(cookie_expires_at))
        if last_login_verified_at is not None:
            sets.append("last_login_verified_at=?")
            vals.append(float(last_login_verified_at))

        with self._lock:
            exists = self.conn.execute(
                "SELECT 1 FROM account_roster WHERE tenant_id=? AND profile=?", (tid, prof)
            ).fetchone()
            if not exists:
                if not create_if_missing:
                    return None
                norm_s = (site or "").strip().lower()
                self.conn.execute(
                    "INSERT INTO account_roster(tenant_id, profile, site, region_pool, voice_card_json, updated_at) "
                    "VALUES (?,?,?,?,?,?)",
                    (
                        tid,
                        prof,
                        norm_s,
                        (region_pool or infer_region_pool(norm_s)).strip().upper(),
                        json.dumps(generate_orthogonal_voice_card(tid, prof), ensure_ascii=False),
                        _now(),
                    ),
                )
            if sets:
                sets.append("updated_at=?")
                vals.append(_now())
                vals.extend([tid, prof])
                self.conn.execute(
                    f"UPDATE account_roster SET {', '.join(sets)} WHERE tenant_id=? AND profile=?",
                    vals,
                )
            self.conn.commit()
            row = self.conn.execute(
                "SELECT * FROM account_roster WHERE tenant_id=? AND profile=?", (tid, prof)
            ).fetchone()
            return self._hydrate_roster_row(row) if row else None

    def list_account_groups(self, tenant_id: str = "default") -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        with self._read_ctx() as rc:
            rows = rc.execute(
                "SELECT * FROM account_groups WHERE tenant_id=? ORDER BY is_default DESC, rank ASC, id ASC",
                (tid,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["is_default"] = bool(d.get("is_default"))
                out.append(d)
            return out

    def upsert_account_group(
        self,
        tenant_id: str,
        name: str,
        *,
        group_id: int | None = None,
        is_default: bool = False,
        default_proxy_id: str = "",
        timezone_id: str = "UTC",
        region_pool: str = "GLOBAL",
        rank: int = 0,
    ) -> dict[str, Any]:
        tid = (tenant_id or "default").strip()
        gname = str(name or "").strip()[:80]
        if not gname:
            raise ValueError("account group name must not be empty")
        pool = (region_pool or "GLOBAL").strip().upper()
        if pool not in ("CN", "GLOBAL"):
            raise ValueError(f"invalid region_pool: {region_pool!r}")
        now = _now()
        with self._lock:
            if is_default:
                self.conn.execute(
                    "UPDATE account_groups SET is_default=0, updated_at=? WHERE tenant_id=? AND is_default=1",
                    (now, tid),
                )
            if group_id is not None:
                self.conn.execute(
                    "UPDATE account_groups SET name=?, is_default=?, default_proxy_id=?, timezone_id=?, "
                    "region_pool=?, rank=?, updated_at=? WHERE id=? AND tenant_id=?",
                    (gname, 1 if is_default else 0, str(default_proxy_id or "").strip(),
                     str(timezone_id or "UTC").strip(), pool, int(rank), now, int(group_id), tid),
                )
                target_id = int(group_id)
            else:
                cur = self.conn.execute(
                    "INSERT INTO account_groups(tenant_id, name, is_default, default_proxy_id, timezone_id, "
                    "region_pool, rank, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (tid, gname, 1 if is_default else 0, str(default_proxy_id or "").strip(),
                     str(timezone_id or "UTC").strip(), pool, int(rank), now, now),
                )
                target_id = int(cur.lastrowid)
            self.conn.commit()
            row = self.conn.execute(
                "SELECT * FROM account_groups WHERE id=? AND tenant_id=?", (target_id, tid)
            ).fetchone()
        if not row:
            raise ValueError(f"account group {target_id} not found")
        d = dict(row)
        d["is_default"] = bool(d.get("is_default"))
        return d

    def list_roster(self, *, tenant_id: str = "default") -> list[dict[str, Any]]:
        with self._read_ctx() as rc:
            rows = rc.execute(
                "SELECT * FROM account_roster WHERE tenant_id=? ORDER BY profile ASC",
                (tenant_id,),
            ).fetchall()
            return [self._hydrate_roster_row(r) for r in rows]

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
        with self._read_ctx() as rc:
            if tenant_id is not None:
                rows = rc.execute(
                    "SELECT * FROM events WHERE tenant_id=? ORDER BY id DESC LIMIT ?",
                    (tenant_id, limit),
                ).fetchall()
            else:
                rows = rc.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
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
        post_group_id: str = "",
        publish_group_id: str = "",
        publish_node_id: str = "",
        author_handle: str = "",
        lead_id: int | None = None,
        parent_id: int | None = None,
        delay_s: int = 0,
        live_status: str = "submitted",
        metrics: dict[str, Any] | None = None,
        media_sha256: str = "",
        next_verify_at: float | None = None,
        verify_stage: str = "",
        views_count: int = 0,
        likes_count: int = 0,
        bookmarks_count: int = 0,
        replies_count: int = 0,
        reposts_count: int = 0,
        winner_flag: int = 0,
        verified_at: str = "",
    ) -> int:
        norm_site = normalize_site_domain(site) or (site or "generic").strip().lower()
        t_url = (target_url or "").strip()[:500]
        eff_key = (
            canonical_interaction_target_key(norm_site, target_key)
            if target_key
            else canonical_interaction_target_key(norm_site, t_url)
        )
        r_txt = (reply_text or "").strip()[:1000]
        now_s = _now()
        now_ts = time.time()
        m_dict = dict(metrics or {})
        m_json = json.dumps(m_dict, ensure_ascii=False)
        sha = (media_sha256 or "").strip().lower()
        eff_group_id = (publish_group_id or post_group_id or "").strip()
        v_cnt = int(views_count or m_dict.get("views") or 0)
        l_cnt = int(likes_count or m_dict.get("likes") or 0)
        b_cnt = int(bookmarks_count or m_dict.get("bookmarks") or m_dict.get("saves") or 0)
        rp_cnt = int(replies_count or m_dict.get("replies") or m_dict.get("comments") or 0)
        rs_cnt = int(reposts_count or m_dict.get("reposts") or m_dict.get("shares") or 0)
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO interaction_ledger(tenant_id, profile, site, task_id, action_kind, "
                "target_key, target_url, reply_text, post_group_id, publish_group_id, publish_node_id, "
                "author_handle, lead_id, parent_id, delay_s, live_status, metrics_json, media_sha256, "
                "next_verify_at, verify_stage, views_count, likes_count, bookmarks_count, "
                "replies_count, reposts_count, winner_flag, verified_at, created_ts, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant_id or "default",
                    profile,
                    norm_site,
                    int(task_id) if task_id is not None else None,
                    str(action_kind or "reply"),
                    eff_key,
                    t_url,
                    r_txt,
                    eff_group_id,
                    eff_group_id,
                    str(publish_node_id or "").strip(),
                    str(author_handle or "").strip()[:120],
                    int(lead_id) if lead_id is not None else None,
                    int(parent_id) if parent_id is not None else None,
                    max(0, int(delay_s or 0)),
                    str(live_status or "submitted").strip(),
                    m_json,
                    sha,
                    float(next_verify_at) if next_verify_at is not None else None,
                    str(verify_stage or "").strip(),
                    v_cnt,
                    l_cnt,
                    b_cnt,
                    rp_cnt,
                    rs_cnt,
                    1 if winner_flag else 0,
                    str(verified_at or "").strip(),
                    now_ts,
                    now_s,
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    @staticmethod
    def _hydrate_interaction_row(row: Any) -> dict[str, Any]:
        d = dict(row)
        try:
            d["metrics"] = json.loads(d.get("metrics_json") or "{}")
            if not isinstance(d["metrics"], dict):
                d["metrics"] = {}
        except (TypeError, ValueError):
            d["metrics"] = {}
        eff_gid = d.get("publish_group_id") or d.get("post_group_id") or ""
        d["publish_group_id"] = eff_gid
        d["post_group_id"] = eff_gid
        d["winner_flag"] = bool(d.get("winner_flag"))
        return d

    def update_interaction_verification(
        self,
        interaction_id: int,
        *,
        live_status: str,
        metrics: dict[str, Any] | None = None,
        target_url: str | None = None,
        tenant_id: str | None = None,
        verify_stage: str | None = None,
        verified_at: str | None = None,
        next_verify_at: float | None = None,
        winner_flag: bool | int | None = None,
        views_count: int | None = None,
        likes_count: int | None = None,
        bookmarks_count: int | None = None,
        replies_count: int | None = None,
        reposts_count: int | None = None,
    ) -> bool:
        """Update post/comment live verification status and sync 5-dim telemetry columns."""
        with self._lock:
            q = (
                "SELECT id, metrics_json, target_url, verify_stage, verified_at, next_verify_at, "
                "winner_flag, views_count, likes_count, bookmarks_count, replies_count, reposts_count "
                "FROM interaction_ledger WHERE id=?"
            )
            args: list[Any] = [int(interaction_id)]
            if tenant_id is not None:
                q += " AND tenant_id=?"
                args.append(tenant_id)
            row = self.conn.execute(q, args).fetchone()
            if not row:
                return False
            merged_metrics: dict[str, Any] = {}
            try:
                merged_metrics = json.loads(row["metrics_json"] or "{}")
                if not isinstance(merged_metrics, dict):
                    merged_metrics = {}
            except (TypeError, ValueError):
                merged_metrics = {}
            if metrics:
                merged_metrics.update(metrics)
            new_url = (target_url or "").strip()[:500] if target_url is not None else row["target_url"]
            new_stage = str(verify_stage).strip() if verify_stage is not None else str(row["verify_stage"] or "")
            new_vat = (
                str(verified_at).strip()
                if verified_at is not None
                else (_now() if (verify_stage is not None or metrics) else str(row["verified_at"] or ""))
            )
            new_nva = float(next_verify_at) if next_verify_at is not None else row["next_verify_at"]
            new_win = int(bool(winner_flag)) if winner_flag is not None else int(row["winner_flag"] or 0)

            def _pick_metric(explicit: int | None, keys: tuple[str, ...], fallback: Any) -> int:
                if explicit is not None:
                    return max(0, int(explicit))
                for k in keys:
                    if metrics and metrics.get(k) is not None:
                        try:
                            return max(0, int(metrics[k]))
                        except (TypeError, ValueError):
                            pass
                return max(0, int(fallback or 0))

            v_cnt = _pick_metric(views_count, ("views", "impressions", "views_count"), row["views_count"])
            l_cnt = _pick_metric(likes_count, ("likes", "likes_count"), row["likes_count"])
            b_cnt = _pick_metric(bookmarks_count, ("bookmarks", "saves", "bookmarks_count"), row["bookmarks_count"])
            rp_cnt = _pick_metric(replies_count, ("replies", "comments", "replies_count"), row["replies_count"])
            rs_cnt = _pick_metric(reposts_count, ("reposts", "shares", "reposts_count"), row["reposts_count"])

            self.conn.execute(
                "UPDATE interaction_ledger SET live_status=?, metrics_json=?, target_url=?, "
                "verify_stage=?, verified_at=?, next_verify_at=?, winner_flag=?, "
                "views_count=?, likes_count=?, bookmarks_count=?, replies_count=?, reposts_count=? "
                "WHERE id=?",
                (
                    str(live_status).strip(),
                    json.dumps(merged_metrics, ensure_ascii=False),
                    new_url,
                    new_stage,
                    new_vat,
                    new_nva,
                    new_win,
                    v_cnt,
                    l_cnt,
                    b_cnt,
                    rp_cnt,
                    rs_cnt,
                    int(interaction_id),
                ),
            )
            self.conn.commit()
            return True

    def list_interactions_telemetry(
        self,
        tenant_id: str = "default",
        *,
        site: str = "",
        profile: str = "",
        days: int = 30,
        action_kind: str = "",
        winner_only: bool = False,
        include_internal: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        clauses = ["tenant_id=?"]
        args: list[Any] = [tid]
        if not include_internal:
            clauses.append("profile != 'ws-default'")
            clauses.append("LOWER(site) NOT IN ('httpbin.org', 'example.com', 'localhost', '127.0.0.1')")
            clauses.append("LOWER(COALESCE(target_url, '')) NOT LIKE '%://httpbin.org%'")
        if days and int(days) > 0:
            clauses.append("created_ts >= ?")
            args.append(time.time() - float(days) * 86400.0)
        if site:
            clauses.append("site=?")
            args.append(normalize_site_domain(site) or site.strip().lower())
        if profile:
            clauses.append("profile=?")
            args.append(profile.strip())
        if action_kind:
            clauses.append("action_kind=?")
            args.append(action_kind.strip())
        if winner_only:
            clauses.append("winner_flag=1")
        args.append(max(1, min(500, int(limit))))
        sql = f"SELECT * FROM interaction_ledger WHERE {' AND '.join(clauses)} ORDER BY created_ts DESC, id DESC LIMIT ?"
        with self._read_ctx() as rc:
            rows = rc.execute(sql, args).fetchall()
            return [self._hydrate_interaction_row(r) for r in rows]

    def mark_interaction_winner(
        self,
        interaction_id: int,
        winner_flag: bool = True,
        *,
        tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            where = "id=?"
            args: list[Any] = [1 if winner_flag else 0, int(interaction_id)]
            if tenant_id is not None:
                where += " AND tenant_id=?"
                args.append(str(tenant_id))
            cur = self.conn.execute(f"UPDATE interaction_ledger SET winner_flag=? WHERE {where}", args)
            self.conn.commit()
            if cur.rowcount == 0:
                return None
            row = self.conn.execute("SELECT * FROM interaction_ledger WHERE id=?", (int(interaction_id),)).fetchone()
            return self._hydrate_interaction_row(row) if row else None

    def check_same_platform_video_used(
        self,
        tenant_id: str,
        site: str,
        media_sha256: str,
        *,
        exclude_profile: str | None = None,
    ) -> dict[str, Any] | None:
        """Prevent duplicate raw-video reuse across accounts on the same platform (`1 original video : 1 account`)."""
        sha = (media_sha256 or "").strip().lower()
        if not sha:
            return None
        norm_site = normalize_site_domain(site) or (site or "generic").strip().lower()
        with self._read_ctx() as rc:
            if exclude_profile:
                row = rc.execute(
                    "SELECT * FROM interaction_ledger "
                    "WHERE tenant_id=? AND site=? AND media_sha256=? AND profile!=? "
                    "AND live_status NOT IN ('cancelled', 'failed') "
                    "ORDER BY id DESC LIMIT 1",
                    (tenant_id or "default", norm_site, sha, exclude_profile),
                ).fetchone()
            else:
                row = rc.execute(
                    "SELECT * FROM interaction_ledger "
                    "WHERE tenant_id=? AND site=? AND media_sha256=? "
                    "AND live_status NOT IN ('cancelled', 'failed') "
                    "ORDER BY id DESC LIMIT 1",
                    (tenant_id or "default", norm_site, sha),
                ).fetchone()
        return dict(row) if row else None

    def reserve_same_platform_video(
        self,
        tenant_id: str,
        site: str,
        media_sha256: str,
        profile: str,
        *,
        task_id: int | None = None,
    ) -> int:
        """Atomically claim `media_sha256` on `(tenant_id, norm_site)` for `profile`, preventing concurrent TOCTOU."""
        sha = (media_sha256 or "").strip().lower()
        if not sha:
            raise ValueError("media_sha256 must not be empty")
        tid = (tenant_id or "default").strip()
        norm_site = normalize_site_domain(site) or (site or "generic").strip().lower()
        now_s = _now()
        now_ts = time.time()
        with self._lock:
            existing = self.conn.execute(
                "SELECT id, profile FROM interaction_ledger "
                "WHERE tenant_id=? AND site=? AND media_sha256=? AND profile!=? "
                "AND live_status NOT IN ('cancelled', 'failed') "
                "ORDER BY id DESC LIMIT 1",
                (tid, norm_site, sha, profile),
            ).fetchone()
            if existing:
                raise DuplicateSamePlatformVideoError(
                    f"duplicate_same_platform_video: sha256={sha[:12]} already claimed on {norm_site!r} by {existing['profile']!r}"
                )
            cur = self.conn.execute(
                "INSERT INTO interaction_ledger(tenant_id, profile, site, task_id, action_kind, "
                "target_key, target_url, reply_text, post_group_id, parent_id, delay_s, "
                "live_status, metrics_json, media_sha256, created_ts, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tid,
                    profile,
                    norm_site,
                    int(task_id) if task_id is not None else None,
                    "post",
                    f"media:{sha[:16]}",
                    "",
                    "",
                    "",
                    None,
                    0,
                    "reserved",
                    "{}",
                    sha,
                    now_ts,
                    now_s,
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def finalize_media_reservation(self, interaction_id: int | None, live_status: str = "submitted") -> None:
        if interaction_id is None:
            return
        with self._lock:
            self.conn.execute(
                "UPDATE interaction_ledger SET live_status=? WHERE id=?",
                (str(live_status or "submitted").strip(), int(interaction_id)),
            )
            self.conn.commit()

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
        with self._read_ctx() as rc:
            if fleet_dedup or not profile:
                row = rc.execute(
                    "SELECT * FROM interaction_ledger "
                    "WHERE tenant_id=? AND site=? AND target_key=? AND created_ts>=? "
                    "AND action_kind IN ('reply', 'post') "
                    "ORDER BY id DESC LIMIT 1",
                    (tenant_id or "default", norm_site, eff_key, cutoff),
                ).fetchone()
            else:
                row = rc.execute(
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
        with self._read_ctx() as rc:
            rows = rc.execute(sql, args).fetchall()
        return [dict(r) for r in reversed(rows)]

    # -- v1.4 Commercial Quotas, Credits Ledger, 4:1 Region-Locked Proxies & Leads --
    def _ensure_tenant_row_locked(self, tenant_id: str) -> str:
        from .skills import PUBLIC_REFLEX_TENANT

        tid = (tenant_id or "default").strip()
        if tid == PUBLIC_REFLEX_TENANT or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$", tid):
            raise ValueError(f"invalid tenant_id: {tenant_id!r}")
        now = _now()
        kh = hash_api_key(f"implicit:{tid}:{secrets.token_hex(8)}")
        self.conn.execute(
            "INSERT OR IGNORE INTO tenants(id, name, api_key_hash, last_claimed_at, "
            "media_accounts_quota, proxy_ips_quota, credits_balance, created_at) "
            "VALUES (?,?,?,0,20,5,10000,?)",
            (tid, tid, kh, now),
        )
        return tid

    def get_tenant_quotas(self, tenant_id: str = "default") -> dict[str, Any]:
        tid = (tenant_id or "default").strip()
        with self._read_ctx() as rc:
            row = rc.execute(
                "SELECT id, media_accounts_quota, proxy_ips_quota, credits_balance, "
                "share_public_reflex, share_motor_telemetry FROM tenants WHERE id=?",
                (tid,),
            ).fetchone()
            acct_used = int(
                rc.execute("SELECT COUNT(*) FROM account_roster WHERE tenant_id=?", (tid,)).fetchone()[0]
            )
            px_used = int(
                rc.execute("SELECT COUNT(*) FROM tenant_proxies WHERE tenant_id=?", (tid,)).fetchone()[0]
            )
        if not row:
            return {
                "tenant_id": tid,
                "media_accounts_quota": 20,
                "proxy_ips_quota": 5,
                "credits_balance": 10000,
                "media_accounts_used": acct_used,
                "proxy_ips_used": px_used,
                "share_public_reflex": True,
                "share_motor_telemetry": True,
            }
        return {
            "tenant_id": str(row["id"]),
            "media_accounts_quota": int(row["media_accounts_quota"]),
            "proxy_ips_quota": int(row["proxy_ips_quota"]),
            "credits_balance": int(row["credits_balance"]),
            "media_accounts_used": acct_used,
            "proxy_ips_used": px_used,
            "share_public_reflex": bool(int(row["share_public_reflex"])),
            "share_motor_telemetry": bool(int(row["share_motor_telemetry"])),
        }

    def configure_tenant_quotas(
        self,
        tenant_id: str,
        *,
        media_accounts_quota: int | None = None,
        proxy_ips_quota: int | None = None,
        credits_balance: int | None = None,
        credits_delta: int | None = None,
        share_public_reflex: bool | None = None,
        share_motor_telemetry: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            tid = self._ensure_tenant_row_locked(tenant_id)
            row = self.conn.execute(
                "SELECT media_accounts_quota, proxy_ips_quota, credits_balance, "
                "share_public_reflex, share_motor_telemetry FROM tenants WHERE id=?",
                (tid,),
            ).fetchone()
            new_acct_q = int(row["media_accounts_quota"]) if media_accounts_quota is None else max(0, int(media_accounts_quota))
            new_px_q = int(row["proxy_ips_quota"]) if proxy_ips_quota is None else max(0, int(proxy_ips_quota))
            new_bal = int(row["credits_balance"]) if credits_balance is None else max(0, int(credits_balance))
            if credits_delta is not None:
                new_bal = max(0, new_bal + int(credits_delta))
            new_ref = int(row["share_public_reflex"]) if share_public_reflex is None else int(bool(share_public_reflex))
            new_tel = int(row["share_motor_telemetry"]) if share_motor_telemetry is None else int(bool(share_motor_telemetry))
            self.conn.execute(
                "UPDATE tenants SET media_accounts_quota=?, proxy_ips_quota=?, credits_balance=?, "
                "share_public_reflex=?, share_motor_telemetry=? WHERE id=?",
                (new_acct_q, new_px_q, new_bal, new_ref, new_tel, tid),
            )
            self.conn.commit()
        return self.get_tenant_quotas(tid)

    def charge_credits(
        self,
        tenant_id: str,
        action_code: str,
        points: int | None = None,
        *,
        task_id: int | None = None,
        profile: str = "",
        meta: dict[str, Any] | None = None,
        byok: bool = False,
    ) -> dict[str, Any]:
        """Atomically deduct credits from `tenants.credits_balance` and append an audit row to `usage_ledger`."""
        code = (action_code or "").strip()
        if not code:
            raise ValueError("action_code must not be empty")
        if byok:
            cost = 0
        elif points is not None:
            cost = max(0, int(points))
        else:
            if code not in CREDIT_RATES:
                raise ValueError(f"unknown action_code {code!r} without explicit points")
            cost = int(CREDIT_RATES[code])

        meta_str = json.dumps(meta, ensure_ascii=False) if meta is not None else None
        now = _now()
        with self._lock:
            tid = self._ensure_tenant_row_locked(tenant_id)
            if cost > 0:
                cur = self.conn.execute(
                    "UPDATE tenants SET credits_balance = credits_balance - ? "
                    "WHERE id = ? AND credits_balance >= ?",
                    (cost, tid, cost),
                )
                if cur.rowcount == 0:
                    self.conn.rollback()
                    raise PermissionError("insufficient_credits")
            bal_row = self.conn.execute(
                "SELECT credits_balance FROM tenants WHERE id=?", (tid,)
            ).fetchone()
            new_balance = int(bal_row["credits_balance"]) if bal_row else 0
            l_cur = self.conn.execute(
                "INSERT INTO usage_ledger(tenant_id, task_id, profile, action_code, credits_delta, meta_json, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (tid, int(task_id) if task_id is not None else None, profile, code, -cost, meta_str, now),
            )
            self.conn.commit()
            ledger_id = int(l_cur.lastrowid)
        return {
            "ok": True,
            "tenant_id": tid,
            "action_code": code,
            "charged_points": cost,
            "credits_delta": -cost,
            "byok": bool(byok),
            "credits_balance": new_balance,
            "ledger_id": ledger_id,
        }

    def register_tenant_proxy(
        self,
        tenant_id: str,
        proxy_id: str,
        proxy_url: str,
        *,
        region_pool: str | None = None,
        egress_ip: str = "",
        max_accounts: int = 4,
    ) -> dict[str, Any]:
        pid = (proxy_id or "").strip()
        purl = (proxy_url or "").strip()
        if not pid or not purl:
            raise ValueError("proxy_id and proxy_url must not be empty")
        pool = (region_pool or "GLOBAL").strip().upper()
        if pool not in ("CN", "GLOBAL"):
            raise ValueError(f"invalid region_pool {region_pool!r}: expected 'CN' or 'GLOBAL'")
        cap = max(1, int(max_accounts))
        now = _now()
        with self._lock:
            tid = self._ensure_tenant_row_locked(tenant_id)
            q_row = self.conn.execute(
                "SELECT proxy_ips_quota FROM tenants WHERE id=?", (tid,)
            ).fetchone()
            px_quota = int(q_row["proxy_ips_quota"]) if q_row else 5
            exists = self.conn.execute(
                "SELECT 1 FROM tenant_proxies WHERE tenant_id=? AND proxy_id=?", (tid, pid)
            ).fetchone()
            if not exists:
                cnt = int(
                    self.conn.execute(
                        "SELECT COUNT(*) FROM tenant_proxies WHERE tenant_id=?", (tid,)
                    ).fetchone()[0]
                )
                if cnt >= px_quota:
                    raise PermissionError("proxy_ips_quota_exceeded")
            self.conn.execute(
                "INSERT INTO tenant_proxies(proxy_id, tenant_id, proxy_url, egress_ip, region_pool, max_accounts, created_at) "
                "VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id, proxy_id) DO UPDATE SET "
                "proxy_url=excluded.proxy_url, "
                "egress_ip=CASE WHEN excluded.egress_ip!='' THEN excluded.egress_ip ELSE tenant_proxies.egress_ip END, "
                "region_pool=excluded.region_pool, "
                "max_accounts=excluded.max_accounts",
                (pid, tid, purl, (egress_ip or "").strip(), pool, cap, now),
            )
            self.conn.commit()
        return {
            "proxy_id": pid,
            "tenant_id": tid,
            "proxy_url": purl,
            "egress_ip": (egress_ip or "").strip(),
            "region_pool": pool,
            "max_accounts": cap,
        }

    def list_tenant_proxies(
        self, tenant_id: str, *, region_pool: str | None = None
    ) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        with self._read_ctx() as rc:
            if region_pool:
                rows = rc.execute(
                    "SELECT * FROM tenant_proxies WHERE tenant_id=? AND region_pool=? "
                    "ORDER BY created_at ASC, proxy_id ASC",
                    (tid, region_pool.strip().upper()),
                ).fetchall()
            else:
                rows = rc.execute(
                    "SELECT * FROM tenant_proxies WHERE tenant_id=? "
                    "ORDER BY created_at ASC, proxy_id ASC",
                    (tid,),
                ).fetchall()
            roster_rows = rc.execute(
                "SELECT profile, site, assigned_proxy_id FROM account_roster "
                "WHERE tenant_id=? AND assigned_proxy_id!=''",
                (tid,),
            ).fetchall()
        by_px: dict[str, list[dict[str, str]]] = {}
        for rr in roster_rows:
            by_px.setdefault(str(rr["assigned_proxy_id"]), []).append(
                {"profile": str(rr["profile"]), "site": str(rr["site"] or "")}
            )
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            assigned = by_px.get(str(d["proxy_id"]), [])
            d["assigned_accounts"] = [a["profile"] for a in assigned]
            d["assigned_sites"] = sorted({a["site"] for a in assigned if a["site"]})
            d["assigned_count"] = len(assigned)
            out.append(d)
        return out

    @staticmethod
    def generate_orthogonal_voice_card(tenant_id: str, profile: str) -> dict[str, Any]:
        return generate_orthogonal_voice_card(tenant_id, profile)

    def allocate_proxy_4to1(
        self,
        tenant_id: str,
        profile: str,
        site: str,
        *,
        region_pool: str | None = None,
    ) -> dict[str, Any]:
        """Allocate a region-isolated proxy (CN vs GLOBAL) prioritizing cross-platform 4:1 orthogonal binding."""
        norm_site = normalize_site_domain(site) or (site or "").strip().lower()
        inferred_pool = infer_region_pool(norm_site)
        _known_global_sites = (
            "reddit.com", "x.com", "twitter.com", "tiktok.com", "linkedin.com",
            "youtube.com", "instagram.com", "facebook.com", "threads.net", "linux.do",
        )
        if region_pool is not None and region_pool.strip():
            target_pool = region_pool.strip().upper()
            if target_pool not in ("CN", "GLOBAL"):
                raise ValueError(f"invalid region_pool {region_pool!r}")
            if norm_site and inferred_pool == "CN" and target_pool != "CN":
                raise PermissionError(f"region_pool_mismatch: CN site {norm_site!r} cannot bind {target_pool} proxy")
            if norm_site and target_pool == "CN" and any(
                norm_site == g or norm_site.endswith("." + g)
                for g in _known_global_sites
            ):
                raise PermissionError(f"region_pool_mismatch: GLOBAL site {norm_site!r} cannot bind CN proxy")
        else:
            target_pool = inferred_pool

        with self._lock:
            tid = self._ensure_tenant_row_locked(tenant_id)
            q_row = self.conn.execute(
                "SELECT media_accounts_quota, proxy_ips_quota FROM tenants WHERE id=?", (tid,)
            ).fetchone()
            acct_quota = int(q_row["media_accounts_quota"]) if q_row else 20
            px_quota = int(q_row["proxy_ips_quota"]) if q_row else 5

            existing_acct = self.conn.execute(
                "SELECT * FROM account_roster WHERE tenant_id=? AND profile=?", (tid, profile)
            ).fetchone()
            if existing_acct is None:
                acct_cnt = int(
                    self.conn.execute(
                        "SELECT COUNT(*) FROM account_roster WHERE tenant_id=?", (tid,)
                    ).fetchone()[0]
                )
                if acct_cnt >= acct_quota:
                    raise PermissionError("media_accounts_quota_exceeded")

            total_px_cnt = int(
                self.conn.execute(
                    "SELECT COUNT(*) FROM tenant_proxies WHERE tenant_id=?", (tid,)
                ).fetchone()[0]
            )
            if total_px_cnt > px_quota:
                raise PermissionError("proxy_ips_quota_exceeded")

            pool_proxies = self.conn.execute(
                "SELECT * FROM tenant_proxies WHERE tenant_id=? AND region_pool=? "
                "ORDER BY created_at ASC, proxy_id ASC",
                (tid, target_pool),
            ).fetchall()
            if not pool_proxies:
                raise PermissionError(f"no_available_proxy_in_region:{target_pool}")

            roster_rows = self.conn.execute(
                "SELECT profile, site, assigned_proxy_id FROM account_roster "
                "WHERE tenant_id=? AND assigned_proxy_id!='' AND profile!=?",
                (tid, profile),
            ).fetchall()
            by_px: dict[str, list[tuple[str, str]]] = {}
            for rr in roster_rows:
                by_px.setdefault(str(rr["assigned_proxy_id"]), []).append(
                    (
                        str(rr["profile"]),
                        normalize_site_domain(str(rr["site"] or "")) or str(rr["site"] or "").strip().lower(),
                    )
                )

            orthogonal_candidates: list[tuple[int, str, sqlite3.Row, int]] = []
            shared_candidates: list[tuple[int, int, str, sqlite3.Row, int]] = []
            for px in pool_proxies:
                pid = str(px["proxy_id"])
                cap = max(1, int(px["max_accounts"]))
                others = by_px.get(pid, [])
                used = len(others)
                if used >= cap:
                    continue
                same_site_cnt = sum(1 for _, s_other in others if norm_site and s_other == norm_site)
                if same_site_cnt == 0:
                    orthogonal_candidates.append((used, pid, px, used))
                else:
                    shared_candidates.append((same_site_cnt, used, pid, px, used))

            same_site_shared = False
            if orthogonal_candidates:
                orthogonal_candidates.sort(key=lambda item: (item[0], item[1]))
                _, _, chosen, used_before = orthogonal_candidates[0]
            elif shared_candidates:
                shared_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
                _, _, _, chosen, used_before = shared_candidates[0]
                same_site_shared = True
            else:
                raise PermissionError(f"no_available_proxy_capacity:{target_pool}")

            chosen_pid = str(chosen["proxy_id"])
            vc_json = (
                str(existing_acct["voice_card_json"])
                if (existing_acct and existing_acct["voice_card_json"] and existing_acct["voice_card_json"] != "{}")
                else json.dumps(generate_orthogonal_voice_card(tid, profile), ensure_ascii=False)
            )
            now = _now()
            self.conn.execute(
                "INSERT INTO account_roster(tenant_id, profile, site, proxy_group, assigned_proxy_id, "
                "region_pool, voice_card_json, updated_at) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id, profile) DO UPDATE SET "
                "site=CASE WHEN excluded.site!='' THEN excluded.site ELSE account_roster.site END, "
                "proxy_group=excluded.proxy_group, "
                "assigned_proxy_id=excluded.assigned_proxy_id, "
                "region_pool=excluded.region_pool, "
                "voice_card_json=CASE WHEN account_roster.voice_card_json IN ('', '{}') "
                "THEN excluded.voice_card_json ELSE account_roster.voice_card_json END, "
                "updated_at=excluded.updated_at",
                (tid, profile, norm_site, f"proxy_id:{chosen_pid}", chosen_pid, target_pool, vc_json, now),
            )
            self.conn.commit()

        return {
            "ok": True,
            "tenant_id": tid,
            "profile": profile,
            "site": norm_site,
            "region_pool": target_pool,
            "proxy_id": chosen_pid,
            "assigned_proxy_id": chosen_pid,
            "proxy_url": str(chosen["proxy_url"]),
            "egress_ip": str(chosen["egress_ip"] or ""),
            "max_accounts": int(chosen["max_accounts"]),
            "slot_used_after": used_before + 1,
            "same_site_shared": same_site_shared,
        }

    @staticmethod
    def _hydrate_lead_row(row: Any) -> dict[str, Any]:
        d = dict(row)
        d["promo_allowed"] = bool(d.get("promo_allowed"))
        try:
            cf = json.loads(d.get("custom_fields_json") or "{}")
            d["custom_fields"] = cf if isinstance(cf, dict) else {}
        except (TypeError, ValueError):
            d["custom_fields"] = {}
        try:
            sr = json.loads(d.get("score_reasons_json") or "[]")
            d["score_reasons"] = sr if isinstance(sr, list) else []
        except (TypeError, ValueError):
            d["score_reasons"] = []
        sh = d["custom_fields"].get("stage_history")
        d["stage_history"] = sh if isinstance(sh, list) else []
        return d

    def upsert_lead(
        self,
        *,
        tenant_id: str = "default",
        site: str,
        source_url: str = "",
        target_key: str = "",
        author_handle: str = "",
        title: str = "",
        snippet: str = "",
        intent_score: int = 0,
        promo_allowed: bool | int = False,
        stage: str = "new",
        actor_origin: str = "AGENT",
        assigned_profile: str = "",
        reply_draft: str | None = None,
        sniper_task_id: int | None = None,
        source_mission_id: int | None = None,
        score_reasons: list[Any] | None = None,
        replied_at: str | None = None,
        snoozed_until: float | None = None,
        custom_fields: dict[str, Any] | None = None,
        webhook_url: str | None = None,
    ) -> dict[str, Any]:
        """Insert or update a sales/customer lead and push `lead_captured` webhook when `intent_score >= 85`."""
        tid = (tenant_id or "default").strip()
        norm_site = (site or "generic").strip().lower()
        s_url = (source_url or "").strip()[:500]
        raw_key = (target_key or "").strip()
        eff_key = (
            canonical_interaction_target_key(norm_site, raw_key) or raw_key[:200]
            if raw_key
            else (
                canonical_interaction_target_key(norm_site, s_url)
                or s_url[:200]
                or canonical_interaction_target_key(norm_site, title or snippet or author_handle)
            )
        )
        if not eff_key:
            eff_key = "lead:" + hashlib.sha1(
                f"{norm_site}:{author_handle}:{title}:{snippet}".encode("utf-8")
            ).hexdigest()[:16]

        score = max(0, min(100, int(intent_score)))
        promo_int = 1 if promo_allowed else 0
        cf_json = json.dumps(custom_fields or {}, ensure_ascii=False)
        sr_json = json.dumps(score_reasons if score_reasons is not None else [], ensure_ascii=False)
        has_sr = 1 if score_reasons is not None else 0
        now = _now()
        now_ts = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT INTO leads(tenant_id, site, source_url, target_key, author_handle, title, snippet, "
                "intent_score, promo_allowed, stage, actor_origin, assigned_profile, reply_draft, "
                "sniper_task_id, source_mission_id, score_reasons_json, replied_at, snoozed_until, "
                "custom_fields_json, created_ts, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id, site, target_key) DO UPDATE SET "
                "source_url=CASE WHEN excluded.source_url!='' THEN excluded.source_url ELSE leads.source_url END, "
                "author_handle=CASE WHEN excluded.author_handle!='' THEN excluded.author_handle ELSE leads.author_handle END, "
                "title=CASE WHEN excluded.title!='' THEN excluded.title ELSE leads.title END, "
                "snippet=CASE WHEN excluded.snippet!='' THEN excluded.snippet ELSE leads.snippet END, "
                "intent_score=excluded.intent_score, "
                "promo_allowed=excluded.promo_allowed, "
                "stage=excluded.stage, "
                "actor_origin=excluded.actor_origin, "
                "assigned_profile=CASE WHEN excluded.assigned_profile!='' THEN excluded.assigned_profile ELSE leads.assigned_profile END, "
                "reply_draft=CASE WHEN ? IS NOT NULL THEN excluded.reply_draft ELSE leads.reply_draft END, "
                "sniper_task_id=CASE WHEN ? IS NOT NULL THEN excluded.sniper_task_id ELSE leads.sniper_task_id END, "
                "source_mission_id=CASE WHEN ? IS NOT NULL THEN excluded.source_mission_id ELSE leads.source_mission_id END, "
                "score_reasons_json=CASE WHEN ?=1 THEN excluded.score_reasons_json ELSE leads.score_reasons_json END, "
                "replied_at=CASE WHEN ? IS NOT NULL THEN excluded.replied_at ELSE leads.replied_at END, "
                "snoozed_until=CASE WHEN ? IS NOT NULL THEN excluded.snoozed_until ELSE leads.snoozed_until END, "
                "custom_fields_json=CASE WHEN excluded.custom_fields_json!='{}' THEN excluded.custom_fields_json ELSE leads.custom_fields_json END, "
                "updated_at=excluded.updated_at",
                (
                    tid, norm_site, s_url, eff_key, (author_handle or "").strip()[:120],
                    (title or "").strip()[:300], (snippet or "").strip()[:1000],
                    score, promo_int, (stage or "new").strip(),
                    (actor_origin or "AGENT").strip(), (assigned_profile or "").strip(),
                    str(reply_draft) if reply_draft is not None else "",
                    int(sniper_task_id) if sniper_task_id is not None else None,
                    int(source_mission_id) if source_mission_id is not None else None,
                    sr_json,
                    str(replied_at) if replied_at is not None else None,
                    float(snoozed_until) if snoozed_until is not None else None,
                    cf_json, now_ts, now, now,
                    reply_draft, sniper_task_id, source_mission_id, has_sr, replied_at, snoozed_until,
                ),
            )
            self.conn.commit()
            row = self.conn.execute(
                "SELECT * FROM leads WHERE tenant_id=? AND site=? AND target_key=?",
                (tid, norm_site, eff_key),
            ).fetchone()
        lead = self._hydrate_lead_row(row)
        hook_sent = False
        if score >= 85 and webhook_url:
            notify(
                f"[{tid}] 高意向线索 ({score}/100 · {norm_site}): {lead.get('title') or lead.get('snippet') or eff_key}",
                kind="lead_captured",
                meta={
                    "lead_id": lead["id"],
                    "tenant_id": tid,
                    "site": norm_site,
                    "target_key": eff_key,
                    "source_url": s_url,
                    "author_handle": lead.get("author_handle"),
                    "intent_score": score,
                    "promo_allowed": lead["promo_allowed"],
                    "stage": lead.get("stage"),
                },
                webhook=webhook_url,
            )
            hook_sent = True
        lead["webhook_triggered"] = hook_sent
        return lead

    def get_lead(self, lead_id: int, *, tenant_id: str | None = None) -> dict[str, Any] | None:
        with self._read_ctx() as rc:
            if tenant_id is not None:
                row = rc.execute(
                    "SELECT * FROM leads WHERE id=? AND tenant_id=?", (int(lead_id), str(tenant_id))
                ).fetchone()
            else:
                row = rc.execute("SELECT * FROM leads WHERE id=?", (int(lead_id),)).fetchone()
            return self._hydrate_lead_row(row) if row else None

    def list_leads(
        self,
        tenant_id: str = "default",
        *,
        stage: str = "",
        site: str = "",
        account: str = "",
        assigned_profile: str = "",
        min_score: int = 0,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        clauses = ["tenant_id=?", "intent_score>=?"]
        args: list[Any] = [tid, int(min_score or 0)]
        st = (stage or "").strip()
        if st == "pending":
            clauses.append("stage IN ('new', 'captured', 'reply_drafted', 'drafted')")
        elif st == "captured":
            clauses.append("stage IN ('captured', 'new')")
        elif st == "reply_drafted":
            clauses.append("stage IN ('reply_drafted', 'drafted')")
        elif st:
            clauses.append("stage=?")
            args.append(st)
        if site:
            clauses.append("site=?")
            args.append(normalize_site_domain(site) or site.strip().lower())
        prof = (assigned_profile or account or "").strip()
        if prof:
            clauses.append("assigned_profile=?")
            args.append(prof)
        args.append(max(1, min(500, int(limit))))
        sql = f"SELECT * FROM leads WHERE {' AND '.join(clauses)} ORDER BY intent_score DESC, created_ts DESC LIMIT ?"
        with self._read_ctx() as rc:
            rows = rc.execute(sql, args).fetchall()
            return [self._hydrate_lead_row(r) for r in rows]

    def count_leads_by_stage(self, tenant_id: str = "default") -> dict[str, int]:
        tid = (tenant_id or "default").strip()
        with self._read_ctx() as rc:
            rows = rc.execute(
                "SELECT stage, COUNT(*) AS cnt FROM leads WHERE tenant_id=? GROUP BY stage", (tid,)
            ).fetchall()
        raw_counts = {str(r["stage"]): int(r["cnt"]) for r in rows}
        counts = dict(raw_counts)
        counts["captured"] = raw_counts.get("captured", 0) + raw_counts.get("new", 0)
        counts["reply_drafted"] = raw_counts.get("reply_drafted", 0) + raw_counts.get("drafted", 0)
        counts["pending"] = sum(
            raw_counts.get(s, 0) for s in ("new", "captured", "reply_drafted", "drafted")
        )
        return counts

    def update_lead_stage(
        self,
        lead_id: int,
        stage: str,
        *,
        tenant_id: str | None = None,
        reply_draft: str | None = None,
        sniper_task_id: int | None = None,
        replied_at: str | None = None,
        snoozed_until: float | None = None,
        clear_snooze: bool = False,
        note: str = "",
        actor: str = "user",
    ) -> dict[str, Any] | None:
        now = _now()
        new_stage = str(stage or "").strip()
        if not new_stage:
            raise ValueError("stage must not be empty")
        with self._lock:
            q = "SELECT * FROM leads WHERE id=?"
            args: list[Any] = [int(lead_id)]
            if tenant_id is not None:
                q += " AND tenant_id=?"
                args.append(str(tenant_id))
            row = self.conn.execute(q, args).fetchone()
            if not row:
                return None
            prev_stage = str(row["stage"] or "")
            try:
                cf = json.loads(row["custom_fields_json"] or "{}")
                if not isinstance(cf, dict):
                    cf = {}
            except (TypeError, ValueError):
                cf = {}
            hist = list(cf.get("stage_history") or [])
            hist.append({
                "from": prev_stage,
                "to": new_stage,
                "actor": str(actor or "user")[:40],
                "note": str(note or "")[:200],
                "at": now,
            })
            cf["stage_history"] = hist[-10:]
            eff_draft = str(reply_draft) if reply_draft is not None else str(row["reply_draft"] or "")
            eff_task = int(sniper_task_id) if sniper_task_id is not None else row["sniper_task_id"]
            eff_replied = str(replied_at) if replied_at is not None else row["replied_at"]
            if clear_snooze:
                eff_snooze = None
            elif snoozed_until is not None:
                eff_snooze = float(snoozed_until)
            else:
                eff_snooze = row["snoozed_until"]
            self.conn.execute(
                "UPDATE leads SET stage=?, reply_draft=?, sniper_task_id=?, replied_at=?, snoozed_until=?, "
                "custom_fields_json=?, updated_at=? WHERE id=?",
                (
                    new_stage, eff_draft, eff_task, eff_replied, eff_snooze,
                    json.dumps(cf, ensure_ascii=False), now, int(lead_id),
                ),
            )
            self.conn.commit()
            updated = self.conn.execute("SELECT * FROM leads WHERE id=?", (int(lead_id),)).fetchone()
            return self._hydrate_lead_row(updated) if updated else None

    def search_leads(
        self,
        tenant_id: str,
        *,
        query: str = "",
        site: str = "",
        min_score: int = 0,
        stage: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Indexed SQL pre-filter + zero-blindspot Python CJK/English substring & bigram matching."""
        tid = (tenant_id or "default").strip()
        lim = max(1, min(500, int(limit)))
        clauses = ["tenant_id=?", "intent_score>=?"]
        args: list[Any] = [tid, int(min_score)]
        if site:
            clauses.append("site=?")
            args.append(site.strip().lower())
        if stage:
            clauses.append("stage=?")
            args.append(stage.strip())
        sql_limit = lim if not query.strip() else max(lim * 20, 1000)
        sql = (
            f"SELECT * FROM leads WHERE {' AND '.join(clauses)} "
            "ORDER BY intent_score DESC, created_ts DESC LIMIT ?"
        )
        args.append(sql_limit)
        with self._read_ctx() as rc:
            rows = rc.execute(sql, args).fetchall()

        q_norm = re.sub(r"\s+", " ", (query or "").strip().lower())
        if not q_norm:
            return [self._hydrate_lead_row(r) for r in rows[:lim]]

        tokens = [t for t in q_norm.split(" ") if t]
        q_compact = q_norm.replace(" ", "")
        matched: list[dict[str, Any]] = []
        for r in rows:
            hay = " ".join(
                (
                    str(r["title"] or ""),
                    str(r["snippet"] or ""),
                    str(r["author_handle"] or ""),
                    str(r["source_url"] or ""),
                    str(r["target_key"] or ""),
                    str(r["custom_fields_json"] or ""),
                )
            ).lower()
            if all(t in hay for t in tokens) or (q_compact and q_compact in re.sub(r"\s+", "", hay)):
                matched.append(self._hydrate_lead_row(r))
                if len(matched) >= lim:
                    break
        return matched

    # -- v1.5 Muse Web Workspace CRUD ---------------------------------------
    def create_workspace_thread(
        self,
        tenant_id: str,
        *,
        title: str = "新对话",
        mode: str = "single",
        active_profile: str = "",
        pinned: bool = False,
    ) -> dict[str, Any]:
        tid = (tenant_id or "default").strip()
        m = mode if mode in ("single", "matrix") else "single"
        now = _now()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO workspace_threads(tenant_id, title, mode, active_profile, status, pinned, created_at, updated_at) "
                "VALUES (?,?,?,?, 'idle', ?,?,?)",
                (tid, (title or "新对话").strip()[:120], m, (active_profile or "").strip()[:64], 1 if pinned else 0, now, now),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM workspace_threads WHERE id=?", (int(cur.lastrowid),)).fetchone()
        return dict(row)

    def get_workspace_thread(self, thread_id: int, *, tenant_id: str) -> dict[str, Any] | None:
        tid = (tenant_id or "default").strip()
        with self._read_ctx() as rc:
            row = rc.execute(
                "SELECT * FROM workspace_threads WHERE id=? AND tenant_id=?",
                (int(thread_id), tid),
            ).fetchone()
            return dict(row) if row else None

    def list_workspace_threads(self, tenant_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        with self._read_ctx() as rc:
            rows = rc.execute(
                "SELECT * FROM workspace_threads WHERE tenant_id=? "
                "ORDER BY pinned DESC, updated_at DESC, id DESC LIMIT ?",
                (tid, max(1, min(200, int(limit)))),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_workspace_thread(
        self,
        thread_id: int,
        tenant_id: str,
        **fields: Any,
    ) -> dict[str, Any] | None:
        allowed = {"title", "mode", "active_profile", "status", "active_task_id", "active_campaign_id", "pinned"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_workspace_thread(thread_id, tenant_id=tenant_id)
        if "pinned" in updates:
            updates["pinned"] = 1 if updates["pinned"] else 0
        if "title" in updates and updates["title"] is not None:
            updates["title"] = str(updates["title"]).strip()[:120] or "新对话"
        updates["updated_at"] = _now()
        set_sql = ", ".join(f"{k}=?" for k in updates)
        params = list(updates.values()) + [int(thread_id), (tenant_id or "default").strip()]
        with self._lock:
            cur = self.conn.execute(
                f"UPDATE workspace_threads SET {set_sql} WHERE id=? AND tenant_id=?",
                params,
            )
            self.conn.commit()
            if cur.rowcount == 0:
                return None
            row = self.conn.execute("SELECT * FROM workspace_threads WHERE id=?", (int(thread_id),)).fetchone()
            return dict(row) if row else None

    def delete_workspace_thread(self, thread_id: int, tenant_id: str) -> bool:
        tid = (tenant_id or "default").strip()
        with self._lock:
            row = self.conn.execute(
                "SELECT id FROM workspace_threads WHERE id=? AND tenant_id=?",
                (int(thread_id), tid),
            ).fetchone()
            if not row:
                return False
            self.conn.execute("DELETE FROM workspace_messages WHERE thread_id=? AND tenant_id=?", (int(thread_id), tid))
            self.conn.execute("DELETE FROM workspace_approvals WHERE thread_id=? AND tenant_id=?", (int(thread_id), tid))
            self.conn.execute("DELETE FROM workspace_threads WHERE id=? AND tenant_id=?", (int(thread_id), tid))
            self.conn.commit()
            return True

    @staticmethod
    def _hydrate_ws_message(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["meta"] = json.loads(d.pop("meta_json", "{}") or "{}")
        except (TypeError, ValueError):
            d["meta"] = {}
        return d

    def add_workspace_message(
        self,
        thread_id: int,
        tenant_id: str,
        *,
        role: str,
        content: str = "",
        channel: str = "fast",
        thinking: str = "",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        tid = (tenant_id or "default").strip()
        now = _now()
        meta_s = json.dumps(meta or {}, ensure_ascii=False)
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO workspace_messages(thread_id, tenant_id, role, channel, content, thinking, meta_json, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (int(thread_id), tid, str(role), str(channel), str(content or ""), str(thinking or ""), meta_s, now),
            )
            self.conn.execute(
                "UPDATE workspace_threads SET updated_at=? WHERE id=? AND tenant_id=?",
                (now, int(thread_id), tid),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM workspace_messages WHERE id=?", (int(cur.lastrowid),)).fetchone()
        return self._hydrate_ws_message(row)

    def update_workspace_message(
        self,
        message_id: int,
        tenant_id: str,
        *,
        content: str | None = None,
        thinking: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        tid = (tenant_id or "default").strip()
        sets: list[str] = []
        vals: list[Any] = []
        if content is not None:
            sets.append("content=?")
            vals.append(str(content))
        if thinking is not None:
            sets.append("thinking=?")
            vals.append(str(thinking))
        if meta is not None:
            sets.append("meta_json=?")
            vals.append(json.dumps(meta, ensure_ascii=False))
        if not sets:
            return None
        vals.extend([int(message_id), tid])
        with self._lock:
            cur = self.conn.execute(
                f"UPDATE workspace_messages SET {', '.join(sets)} WHERE id=? AND tenant_id=?",
                vals,
            )
            self.conn.commit()
            if cur.rowcount == 0:
                return None
            row = self.conn.execute("SELECT * FROM workspace_messages WHERE id=?", (int(message_id),)).fetchone()
            return self._hydrate_ws_message(row) if row else None

    def list_workspace_messages(self, thread_id: int, tenant_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        with self._read_ctx() as rc:
            rows = rc.execute(
                "SELECT * FROM workspace_messages WHERE thread_id=? AND tenant_id=? ORDER BY id ASC LIMIT ?",
                (int(thread_id), tid, max(1, min(500, int(limit)))),
            ).fetchall()
            return [self._hydrate_ws_message(r) for r in rows]

    @staticmethod
    def _hydrate_ws_approval(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["meta"] = json.loads(d.pop("meta_json", "{}") or "{}")
        except (TypeError, ValueError):
            d["meta"] = {}
        return d

    def create_workspace_approval(
        self,
        *,
        approval_id: str | None = None,
        thread_id: int,
        tenant_id: str,
        task_id: int | None = None,
        profile: str = "",
        site: str = "",
        action_kind: str = "publish",
        summary: str = "",
        target_label: str = "",
        proposed_text: str = "",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        aid = approval_id or f"apr_{secrets.token_hex(6)}"
        tid = (tenant_id or "default").strip()
        now = _now()
        meta_s = json.dumps(meta or {}, ensure_ascii=False)
        with self._lock:
            self.conn.execute(
                "INSERT INTO workspace_approvals("
                "approval_id, thread_id, tenant_id, task_id, profile, site, action_kind, "
                "summary, target_label, proposed_text, final_text, status, meta_json, created_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?, '', 'pending', ?,?)",
                (
                    aid, int(thread_id), tid, task_id, str(profile or ""), str(site or ""),
                    str(action_kind or "publish"), str(summary or "")[:300],
                    str(target_label or "")[:200], str(proposed_text or ""), meta_s, now,
                ),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM workspace_approvals WHERE approval_id=?", (aid,)).fetchone()
        return self._hydrate_ws_approval(row)

    def get_workspace_approval(self, approval_id: str, *, tenant_id: str | None = None) -> dict[str, Any] | None:
        with self._read_ctx() as rc:
            if tenant_id is not None:
                row = rc.execute(
                    "SELECT * FROM workspace_approvals WHERE approval_id=? AND tenant_id=?",
                    (str(approval_id), (tenant_id or "default").strip()),
                ).fetchone()
            else:
                row = rc.execute("SELECT * FROM workspace_approvals WHERE approval_id=?", (str(approval_id),)).fetchone()
            return self._hydrate_ws_approval(row) if row else None

    def list_workspace_approvals(
        self,
        tenant_id: str,
        *,
        thread_id: int | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        clauses = ["tenant_id=?"]
        args: list[Any] = [tid]
        if thread_id is not None:
            clauses.append("thread_id=?")
            args.append(int(thread_id))
        if status:
            clauses.append("status=?")
            args.append(str(status))
        with self._read_ctx() as rc:
            rows = rc.execute(
                f"SELECT * FROM workspace_approvals WHERE {' AND '.join(clauses)} ORDER BY created_at ASC",
                args,
            ).fetchall()
            return [self._hydrate_ws_approval(r) for r in rows]

    def resolve_workspace_approval(
        self,
        approval_id: str,
        tenant_id: str,
        *,
        decision: str,
        final_text: str | None = None,
    ) -> dict[str, Any] | None:
        tid = (tenant_id or "default").strip()
        now = _now()
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM workspace_approvals WHERE approval_id=? AND tenant_id=?",
                (str(approval_id), tid),
            ).fetchone()
            if not row:
                return None
            if str(row["status"]) != "pending":
                return self._hydrate_ws_approval(row)
            eff_status = decision if decision in ("approved", "edited_approved", "rejected", "cancelled") else "rejected"
            eff_text = str(final_text) if final_text is not None else str(row["proposed_text"] or "")
            self.conn.execute(
                "UPDATE workspace_approvals SET status=?, final_text=?, resolved_at=? "
                "WHERE approval_id=? AND tenant_id=?",
                (eff_status, eff_text, now, str(approval_id), tid),
            )
            self.conn.commit()
            updated = self.conn.execute("SELECT * FROM workspace_approvals WHERE approval_id=?", (str(approval_id),)).fetchone()
            return self._hydrate_ws_approval(updated) if updated else None

    def get_gate_config(self, key: str, default: str = "") -> str:
        with self._read_ctx() as rc:
            row = rc.execute("SELECT value FROM workspace_gate_config WHERE key=?", (str(key),)).fetchone()
            return str(row["value"]) if row else default

    def set_gate_config(self, key: str, value: str) -> None:
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT INTO workspace_gate_config(key, value, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (str(key), str(value), now),
            )
            self.conn.commit()

    def create_workspace_invite(
        self,
        label: str,
        *,
        max_uses: int = 1,
        ttl_hours: float | None = 168.0,
    ) -> dict[str, Any]:
        inv_id = f"inv_{secrets.token_hex(4)}"
        raw_token = f"sk_inv_{secrets.token_urlsafe(18)}"
        tok_hash = hash_api_key(raw_token)
        tok_prefix = raw_token[:12]
        ten_info = self.create_tenant(label or inv_id, tenant_id=f"u_{secrets.token_hex(4)}")
        exp = (time.time() + float(ttl_hours) * 3600.0) if (ttl_hours and float(ttl_hours) > 0) else None
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT INTO workspace_invites(invite_id, label, token_hash, token_prefix, tenant_id, max_uses, uses_count, expires_at, revoked, created_at) "
                "VALUES (?,?,?,?,?,?,0,?,0,?)",
                (inv_id, (label or "受邀成员").strip()[:64], tok_hash, tok_prefix, ten_info["tenant_id"], max(0, int(max_uses)), exp, now),
            )
            self.conn.commit()
        return {
            "invite_id": inv_id,
            "label": (label or "受邀成员").strip()[:64],
            "token": raw_token,
            "token_prefix": tok_prefix,
            "tenant_id": ten_info["tenant_id"],
            "max_uses": max(0, int(max_uses)),
            "uses_count": 0,
            "expires_at": exp,
            "revoked": False,
            "created_at": now,
        }

    def list_workspace_invites(self) -> list[dict[str, Any]]:
        with self._read_ctx() as rc:
            rows = rc.execute(
                "SELECT invite_id, label, token_prefix, tenant_id, max_uses, uses_count, expires_at, revoked, created_at "
                "FROM workspace_invites ORDER BY created_at DESC"
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["revoked"] = bool(d.get("revoked"))
                d.pop("tenant_id", None)  # Never leak internal tenant identifiers to UI lists
                out.append(d)
            return out

    def consume_workspace_invite(self, raw_token: str) -> dict[str, Any] | None:
        raw = (raw_token or "").strip()
        if not raw:
            return None
        th = hash_api_key(raw)
        now_ts = time.time()
        with self._lock:
            row = self.conn.execute("SELECT * FROM workspace_invites WHERE token_hash=?", (th,)).fetchone()
            if not row:
                return None
            if int(row["revoked"] or 0):
                return None
            exp = row["expires_at"]
            if exp is not None and now_ts >= float(exp):
                return None
            max_u = int(row["max_uses"] or 0)
            cur_u = int(row["uses_count"] or 0)
            if max_u > 0 and cur_u >= max_u:
                return None
            self.conn.execute(
                "UPDATE workspace_invites SET uses_count=uses_count+1 WHERE invite_id=?",
                (row["invite_id"],),
            )
            self.conn.commit()
            d = dict(row)
            d["uses_count"] = cur_u + 1
            d["revoked"] = False
            return d

    def get_workspace_invite(self, invite_id: str) -> dict[str, Any] | None:
        with self._read_ctx() as rc:
            row = rc.execute("SELECT * FROM workspace_invites WHERE invite_id=?", (str(invite_id),)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["revoked"] = bool(d.get("revoked"))
            return d

    def revoke_workspace_invite(self, invite_id: str) -> bool:
        with self._lock:
            cur = self.conn.execute(
                "UPDATE workspace_invites SET revoked=1 WHERE invite_id=?",
                (str(invite_id),),
            )
            self.conn.commit()
            return cur.rowcount > 0

    # -- v1.6 Publish Slot Rules, Groups, Nodes, Idempotency & Attempts -----
    _ALLOWED_MEDIA_KEYS: tuple[str, ...] = (
        "media_id", "url", "rel_path", "filename", "mime", "mime_type",
        "width", "height", "duration_s", "sha256", "size_bytes",
    )

    @classmethod
    def _sanitize_media_items(cls, media_list: Any) -> list[Any]:
        """Allowlist clean media metadata and strip `local_preview`, `data:` URIs, and >4096-char blobs."""
        if not isinstance(media_list, list):
            return []
        out: list[Any] = []
        allowed = set(cls._ALLOWED_MEDIA_KEYS)
        for item in media_list:
            if isinstance(item, dict):
                clean: dict[str, Any] = {}
                for k, v in item.items():
                    if k not in allowed or v is None:
                        continue
                    if isinstance(v, str):
                        sv = v.strip()
                        if not sv or sv.lower().startswith("data:") or len(sv) > 4096:
                            continue
                        clean[k] = sv
                    elif isinstance(v, (int, float, bool)):
                        clean[k] = v
                if clean:
                    out.append(clean)
            elif isinstance(item, str):
                sv = item.strip()
                if sv and not sv.lower().startswith("data:") and len(sv) <= 4096:
                    out.append(sv)
        return out

    @staticmethod
    def _compute_node_fingerprint(content_text: str, media_paths: list[Any] | None = None) -> str:
        norm_txt = re.sub(r"\s+", " ", str(content_text or "").strip()).lower()
        m_parts: list[str] = []
        for item in (media_paths or []):
            if isinstance(item, dict):
                m_parts.append(str(item.get("sha256") or item.get("media_id") or item.get("url") or item.get("rel_path") or ""))
            else:
                m_parts.append(str(item))
        raw = f"{norm_txt}|{'|'.join(sorted(p for p in m_parts if p))}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def _hydrate_publish_node(row: Any) -> dict[str, Any]:
        d = dict(row)
        try:
            mp = json.loads(d.get("media_paths_json") or "[]")
            d["media_paths"] = mp if isinstance(mp, list) else []
        except (TypeError, ValueError):
            d["media_paths"] = []
        try:
            pp = json.loads(d.get("provider_pending_json") or "{}")
            d["provider_pending"] = pp if isinstance(pp, dict) else {}
        except (TypeError, ValueError):
            d["provider_pending"] = {}
        return d

    @staticmethod
    def _hydrate_publish_group(row: Any, nodes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        d = dict(row)
        for jcol, out_key, default_val in (
            ("topics_json", "topics", []),
            ("platform_settings_json", "platform_settings", {}),
            ("preflight_json", "preflight", {}),
        ):
            try:
                parsed = json.loads(d.get(jcol) or ("[]" if isinstance(default_val, list) else "{}"))
                d[out_key] = parsed if isinstance(parsed, type(default_val)) else default_val
            except (TypeError, ValueError):
                d[out_key] = default_val
        d["evergreen_pool"] = bool(d.get("evergreen_pool"))
        d["auto_split_outlinks"] = bool(d.get("auto_split_outlinks"))
        if nodes is not None:
            d["nodes"] = nodes
        return d

    @staticmethod
    def _derive_group_status_from_nodes(nodes: list[dict[str, Any]], current_status: str = "draft") -> str:
        if not nodes:
            return current_status
        sts = [str(n.get("status") or "pending") for n in nodes]
        if all(s == "published" for s in sts):
            return "published"
        if any(s == "unconfirmed" for s in sts):
            return "unconfirmed"
        if any(s == "awaiting_rescue" for s in sts):
            return "awaiting_rescue"
        if any(s in ("armed", "publishing", "processing_async", "queued", "retry_wait") for s in sts):
            return "publishing"
        if any(s == "waiting_delay" for s in sts):
            return "waiting_child"
        if any(s == "published" for s in sts):
            if any(s in ("failed", "skipped") for s in sts):
                return "partial"
            return "waiting_child"
        if all(s in ("failed", "skipped") for s in sts):
            return "failed"
        return current_status

    def list_publish_slot_rules(
        self,
        tenant_id: str = "default",
        *,
        profile: str | None = None,
        site: str | None = None,
        enabled_only: bool = False,
    ) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        clauses = ["tenant_id=?"]
        args: list[Any] = [tid]
        if profile is not None:
            clauses.append("profile=?")
            args.append(str(profile).strip())
        if site is not None:
            clauses.append("site=?")
            args.append(normalize_site_domain(site) or str(site).strip().lower())
        if enabled_only:
            clauses.append("enabled=1")
        sql = (
            f"SELECT * FROM publish_slot_rules WHERE {' AND '.join(clauses)} "
            "ORDER BY weekday ASC, hour ASC, minute ASC, id ASC"
        )
        with self._read_ctx() as rc:
            rows = rc.execute(sql, args).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["enabled"] = bool(d.get("enabled"))
                out.append(d)
            return out

    def replace_publish_slot_rules(
        self,
        tenant_id: str,
        profile: str,
        rules: list[dict[str, Any]],
        *,
        site: str = "",
        timezone_id: str = "UTC",
    ) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        prof = str(profile or "").strip()
        if not prof:
            raise ValueError("profile must not be empty")
        norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
        default_tz = str(timezone_id or "UTC").strip() or "UTC"
        now = _now()
        dedup: dict[tuple[int, int, int], dict[str, Any]] = {}
        for item in (rules or []):
            wd = int(item.get("weekday", 0))
            hr = int(item.get("hour", 9))
            mn = int(item.get("minute", 0))
            if not (0 <= wd <= 6 and 0 <= hr <= 23 and 0 <= mn <= 59):
                raise ValueError(f"invalid slot rule wall clock: wd={wd} hr={hr} mn={mn}")
            dedup[(wd, hr, mn)] = {
                "weekday": wd,
                "hour": hr,
                "minute": mn,
                "jitter_minutes": max(0, min(60, int(item.get("jitter_minutes", 12)))),
                "enabled": 1 if item.get("enabled", True) else 0,
                "timezone_id": str(item.get("timezone_id") or default_tz).strip() or default_tz,
                "site": normalize_site_domain(str(item.get("site") or norm_site)) or norm_site,
            }
        with self._lock:
            self.conn.execute(
                "DELETE FROM publish_slot_rules WHERE tenant_id=? AND profile=?",
                (tid, prof),
            )
            for rule in dedup.values():
                self.conn.execute(
                    "INSERT INTO publish_slot_rules("
                    "tenant_id, profile, site, timezone_id, weekday, hour, minute, "
                    "jitter_minutes, enabled, created_at, updated_at"
                    ") VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        tid, prof, rule["site"], rule["timezone_id"],
                        rule["weekday"], rule["hour"], rule["minute"],
                        rule["jitter_minutes"], rule["enabled"], now, now,
                    ),
                )
            self.conn.commit()
        return self.list_publish_slot_rules(tid, profile=prof)

    def create_publish_group(
        self,
        *,
        tenant_id: str = "default",
        profile: str,
        site: str,
        nodes: list[dict[str, Any]],
        group_id: str | None = None,
        flow_id: str = "",
        publisher_route: str = "auto",
        status: str = "draft",
        title: str = "",
        topics: list[str] | None = None,
        platform_settings: dict[str, Any] | None = None,
        scheduled_at_ts: float | None = None,
        slot_key: str = "",
        timezone_id: str = "UTC",
        repeat_interval_days: int | None = None,
        repeat_anchor_ts: float | None = None,
        evergreen_pool: bool = False,
        auto_split_outlinks: bool = True,
        preflight: dict[str, Any] | None = None,
        source: str = "workspace",
        thread_id: int | None = None,
        max_use_count: int | None = None,
    ) -> dict[str, Any]:
        tid = (tenant_id or "default").strip()
        prof = str(profile or "").strip()
        norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
        if not prof or not norm_site:
            raise ValueError("profile and site are required")
        if not nodes:
            raise ValueError("publish_group requires at least one node")
        route = publisher_route if publisher_route in ("auto", "direct_api", "browser") else "auto"
        eff_flow = str(flow_id or "").strip()
        eff_slot = str(slot_key or "").strip()
        eff_gid = (group_id or f"pg_{secrets.token_hex(8)}").strip()
        now = _now()

        with self._lock:
            if eff_flow:
                existing = self.conn.execute(
                    "SELECT * FROM publish_groups WHERE tenant_id=? AND flow_id=? AND profile=? AND site=? AND deleted_at IS NULL",
                    (tid, eff_flow, prof, norm_site),
                ).fetchone()
                if existing:
                    n_rows = self.conn.execute(
                        "SELECT * FROM publish_nodes WHERE group_id=? ORDER BY seq_index ASC",
                        (existing["group_id"],),
                    ).fetchall()
                    res = self._hydrate_publish_group(existing, [self._hydrate_publish_node(r) for r in n_rows])
                    res["idempotent_replay"] = True
                    return res
            try:
                self.conn.execute(
                    "INSERT INTO publish_groups("
                    "group_id, tenant_id, flow_id, profile, site, publisher_route, status, title, "
                    "topics_json, platform_settings_json, scheduled_at_ts, slot_key, timezone_id, "
                    "repeat_interval_days, repeat_anchor_ts, evergreen_pool, auto_split_outlinks, "
                    "preflight_json, source, thread_id, use_count, max_use_count, last_error, "
                    "published_at_ts, created_at, updated_at"
                    ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,'',NULL,?,?)",
                    (
                        eff_gid, tid, eff_flow, prof, norm_site, route, str(status or "draft"),
                        str(title or ""),
                        json.dumps(list(topics or []), ensure_ascii=False),
                        json.dumps(dict(platform_settings or {}), ensure_ascii=False),
                        float(scheduled_at_ts) if scheduled_at_ts is not None else None,
                        eff_slot,
                        str(timezone_id or "UTC").strip() or "UTC",
                        int(repeat_interval_days) if repeat_interval_days else None,
                        float(repeat_anchor_ts) if repeat_anchor_ts is not None else (
                            float(scheduled_at_ts) if (repeat_interval_days and scheduled_at_ts is not None) else None
                        ),
                        1 if evergreen_pool else 0,
                        1 if auto_split_outlinks else 0,
                        json.dumps(dict(preflight or {}), ensure_ascii=False),
                        str(source or "workspace").strip(),
                        int(thread_id) if thread_id is not None else None,
                        int(max_use_count) if max_use_count is not None else None,
                        now, now,
                    ),
                )
                prev_nid: str | None = None
                for idx, n in enumerate(nodes):
                    nid = str(n.get("node_id") or f"pn_{secrets.token_hex(8)}").strip()
                    n_kind = str(n.get("node_kind") or ("root" if idx == 0 else "thread_part")).strip()
                    if n_kind == "self_reply":
                        n_kind = "delayed_self_reply"
                    r_anchor = str(n.get("reply_anchor") or ("none" if idx == 0 else "root")).strip()
                    delay_s = max(0, int(n.get("delay_s", 0 if idx == 0 else 60) or 0))
                    delay_j = max(0, int(n.get("delay_jitter_s", 15 if delay_s > 0 else 0) or 0))
                    c_text = str(n.get("content_text") or "")
                    media_list = n.get("media_paths")
                    if media_list is None:
                        media_list = n.get("media") or []
                    media_list = self._sanitize_media_items(media_list)
                    fp = str(n.get("content_fingerprint") or self._compute_node_fingerprint(c_text, media_list))
                    if n.get("status"):
                        n_status = str(n["status"])
                    elif idx == 0:
                        n_status = "queued" if status == "queued" else "pending"
                    else:
                        n_status = "waiting_parent" if status in ("scheduled", "queued", "publishing") else "pending"
                    max_att = max(1, int(n.get("max_attempts", 3) or 3))
                    nb_ts = float(n.get("not_before_ts", 0.0) or 0.0)
                    parent_nid = n.get("parent_node_id") if n.get("parent_node_id") is not None else (prev_nid if idx > 0 else None)
                    self.conn.execute(
                        "INSERT INTO publish_nodes("
                        "node_id, group_id, tenant_id, seq_index, node_kind, reply_anchor, parent_node_id, "
                        "delay_s, delay_jitter_s, content_text, media_paths_json, content_fingerprint, "
                        "status, not_before_ts, attempts, max_attempts, armed_at_ts, task_id, interaction_id, "
                        "provider_pending_json, release_id, release_url, error_kind, error_message, "
                        "published_at_ts, created_at, updated_at"
                        ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,NULL,NULL,NULL,'{}','','','','',NULL,?,?)",
                        (
                            nid, eff_gid, tid, idx, n_kind, r_anchor, parent_nid,
                            delay_s, delay_j, c_text,
                            json.dumps(media_list, ensure_ascii=False),
                            fp, n_status, nb_ts, max_att, now, now,
                        ),
                    )
                    prev_nid = nid
                self.conn.commit()
            except sqlite3.IntegrityError as exc:
                self.conn.rollback()
                msg = str(exc)
                if "slot_key" in msg or "idx_pub_groups_slot_active" in msg:
                    raise ValueError(f"slot_key_already_occupied: {eff_slot}") from exc
                if eff_flow and ("flow_id" in msg or "idx_pub_groups_flow_target" in msg):
                    existing = self.conn.execute(
                        "SELECT * FROM publish_groups WHERE tenant_id=? AND flow_id=? AND profile=? AND site=? AND deleted_at IS NULL",
                        (tid, eff_flow, prof, norm_site),
                    ).fetchone()
                    if existing:
                        n_rows = self.conn.execute(
                            "SELECT * FROM publish_nodes WHERE group_id=? ORDER BY seq_index ASC",
                            (existing["group_id"],),
                        ).fetchall()
                        res = self._hydrate_publish_group(existing, [self._hydrate_publish_node(r) for r in n_rows])
                        res["idempotent_replay"] = True
                        return res
                raise
        got = self.get_publish_group(eff_gid, tenant_id=tid)
        assert got is not None
        return got

    def get_publish_group(
        self,
        group_id: str,
        *,
        tenant_id: str | None = None,
        include_deleted: bool = False,
    ) -> dict[str, Any] | None:
        clauses = ["group_id=?"]
        args: list[Any] = [str(group_id)]
        if tenant_id is not None:
            clauses.append("tenant_id=?")
            args.append(str(tenant_id))
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        with self._read_ctx() as rc:
            row = rc.execute(
                f"SELECT * FROM publish_groups WHERE {' AND '.join(clauses)}", args
            ).fetchone()
            if not row:
                return None
            n_rows = rc.execute(
                "SELECT * FROM publish_nodes WHERE group_id=? ORDER BY seq_index ASC",
                (row["group_id"],),
            ).fetchall()
            return self._hydrate_publish_group(row, [self._hydrate_publish_node(r) for r in n_rows])

    def list_publish_groups(
        self,
        tenant_id: str = "default",
        *,
        view: str | None = None,
        profile: str = "",
        site: str = "",
        status: str = "",
        statuses: list[str] | tuple[str, ...] | None = None,
        from_ts: float | None = None,
        to_ts: float | None = None,
        flow_id: str = "",
        include_deleted: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        clauses = ["tenant_id=?"]
        args: list[Any] = [tid]
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        if view == "drafts":
            clauses.append("status='draft'")
        elif view == "queue":
            clauses.append(
                "status IN ('scheduled','queued','publishing','waiting_child','awaiting_rescue',"
                "'platform_scheduled','partial','unconfirmed','missed','failed')"
            )
        elif view == "calendar":
            clauses.append("scheduled_at_ts IS NOT NULL")
        if profile:
            clauses.append("profile=?")
            args.append(str(profile).strip())
        if site:
            clauses.append("site=?")
            args.append(normalize_site_domain(site) or str(site).strip().lower())
        if status:
            clauses.append("status=?")
            args.append(str(status).strip())
        elif statuses:
            st_list = [str(s).strip() for s in statuses if str(s).strip()]
            if st_list:
                ph = ",".join("?" for _ in st_list)
                clauses.append(f"status IN ({ph})")
                args.extend(st_list)
        if from_ts is not None:
            clauses.append("COALESCE(scheduled_at_ts, 0) >= ?")
            args.append(float(from_ts))
        if to_ts is not None:
            clauses.append("COALESCE(scheduled_at_ts, 0) <= ?")
            args.append(float(to_ts))
        if flow_id:
            clauses.append("flow_id=?")
            args.append(str(flow_id).strip())
        order_sql = (
            "ORDER BY COALESCE(scheduled_at_ts, 9e18) ASC, created_at DESC"
            if view in ("queue", "calendar")
            else "ORDER BY updated_at DESC, created_at DESC"
        )
        args.append(max(1, min(500, int(limit))))
        sql = f"SELECT * FROM publish_groups WHERE {' AND '.join(clauses)} {order_sql} LIMIT ?"
        with self._read_ctx() as rc:
            rows = rc.execute(sql, args).fetchall()
            if not rows:
                return []
            gids = [str(r["group_id"]) for r in rows]
            ph = ",".join("?" for _ in gids)
            n_rows = rc.execute(
                f"SELECT * FROM publish_nodes WHERE group_id IN ({ph}) ORDER BY group_id ASC, seq_index ASC",
                gids,
            ).fetchall()
            by_gid: dict[str, list[dict[str, Any]]] = {}
            for nr in n_rows:
                by_gid.setdefault(str(nr["group_id"]), []).append(self._hydrate_publish_node(nr))
            return [self._hydrate_publish_group(r, by_gid.get(str(r["group_id"]), [])) for r in rows]

    def update_publish_group(
        self,
        group_id: str,
        *,
        tenant_id: str | None = None,
        title: str | None = None,
        topics: list[str] | None = None,
        platform_settings: dict[str, Any] | None = None,
        publisher_route: str | None = None,
        status: str | None = None,
        scheduled_at_ts: float | None = None,
        clear_schedule: bool = False,
        slot_key: str | None = None,
        timezone_id: str | None = None,
        repeat_interval_days: int | None = None,
        repeat_anchor_ts: float | None = None,
        evergreen_pool: bool | None = None,
        auto_split_outlinks: bool | None = None,
        preflight: dict[str, Any] | None = None,
        last_error: str | None = None,
        published_at_ts: float | None = None,
        use_count: int | None = None,
        max_use_count: int | None = None,
        nodes: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        now = _now()
        with self._lock:
            q = "SELECT * FROM publish_groups WHERE group_id=? AND deleted_at IS NULL"
            args: list[Any] = [str(group_id)]
            if tenant_id is not None:
                q += " AND tenant_id=?"
                args.append(str(tenant_id))
            grp = self.conn.execute(q, args).fetchone()
            if not grp:
                return None
            tid = str(grp["tenant_id"])

            if nodes is not None:
                existing_rows = self.conn.execute(
                    "SELECT * FROM publish_nodes WHERE group_id=? ORDER BY seq_index ASC",
                    (str(group_id),),
                ).fetchall()
                existing_by_id = {str(r["node_id"]): r for r in existing_rows}
                existing_by_seq = {int(r["seq_index"]): r for r in existing_rows}
                pub_ids = {str(r["node_id"]) for r in existing_rows if str(r["status"]) == "published"}
                kept_ids: set[str] = set()
                prev_nid: str | None = None

                # First pass: validate already-published nodes are strictly preserved and unmodified
                resolved_items: list[tuple[int, dict[str, Any], Any]] = []
                for idx, item in enumerate(nodes):
                    nid = str(item.get("node_id") or "").strip()
                    matched = existing_by_id.get(nid) if nid else existing_by_seq.get(idx)
                    if matched is not None and str(matched["status"]) == "published":
                        m_nid = str(matched["node_id"])
                        if "content_text" in item and str(item["content_text"]) != str(matched["content_text"]):
                            raise PermissionError(f"cannot_modify_published_node: {m_nid}")
                        if "media_paths" in item or "media" in item:
                            new_m = self._sanitize_media_items(item.get("media_paths") if "media_paths" in item else item.get("media"))
                            try:
                                old_m = self._sanitize_media_items(json.loads(matched["media_paths_json"] or "[]"))
                            except (TypeError, ValueError):
                                old_m = []
                            if new_m != old_m:
                                raise PermissionError(f"cannot_modify_published_node: {m_nid}")
                        kept_ids.add(m_nid)
                    resolved_items.append((idx, item, matched))

                if not pub_ids.issubset(kept_ids):
                    missing = sorted(pub_ids - kept_ids)
                    raise PermissionError(f"cannot_delete_published_node: {missing[0]}")

                # Shift seq_index temporarily to avoid UNIQUE(group_id, seq_index) collisions during edits
                self.conn.execute(
                    "UPDATE publish_nodes SET seq_index = seq_index + 10000 WHERE group_id=?",
                    (str(group_id),),
                )
                retained_ids: set[str] = set()
                for idx, item, matched in resolved_items:
                    if matched is not None and str(matched["status"]) == "published":
                        m_nid = str(matched["node_id"])
                        self.conn.execute(
                            "UPDATE publish_nodes SET seq_index=?, parent_node_id=?, updated_at=? WHERE node_id=?",
                            (idx, prev_nid if idx > 0 else None, now, m_nid),
                        )
                        retained_ids.add(m_nid)
                        prev_nid = m_nid
                        continue

                    c_text = str(item.get("content_text") or "")
                    media_list = item.get("media_paths") if "media_paths" in item else item.get("media")
                    media_list = self._sanitize_media_items(media_list)
                    fp = self._compute_node_fingerprint(c_text, media_list)
                    n_kind = str(item.get("node_kind") or ("root" if idx == 0 else "thread_part")).strip()
                    if n_kind == "self_reply":
                        n_kind = "delayed_self_reply"
                    r_anchor = str(item.get("reply_anchor") or ("none" if idx == 0 else "root")).strip()
                    delay_s = max(0, int(item.get("delay_s", 0 if idx == 0 else 60) or 0))
                    delay_j = max(0, int(item.get("delay_jitter_s", 15 if delay_s > 0 else 0) or 0))
                    if matched is not None:
                        m_nid = str(matched["node_id"])
                        new_n_st = str(item.get("status") or matched["status"] or "pending")
                        self.conn.execute(
                            "UPDATE publish_nodes SET seq_index=?, node_kind=?, reply_anchor=?, parent_node_id=?, "
                            "delay_s=?, delay_jitter_s=?, content_text=?, media_paths_json=?, content_fingerprint=?, "
                            "status=?, updated_at=? WHERE node_id=?",
                            (
                                idx, n_kind, r_anchor, prev_nid if idx > 0 else None,
                                delay_s, delay_j, c_text,
                                json.dumps(media_list, ensure_ascii=False),
                                fp, new_n_st, now, m_nid,
                            ),
                        )
                        retained_ids.add(m_nid)
                        prev_nid = m_nid
                    else:
                        new_nid = str(item.get("node_id") or f"pn_{secrets.token_hex(8)}").strip()
                        new_n_st = str(item.get("status") or ("pending" if idx == 0 else "waiting_parent"))
                        max_att = max(1, int(item.get("max_attempts", 3) or 3))
                        self.conn.execute(
                            "INSERT INTO publish_nodes("
                            "node_id, group_id, tenant_id, seq_index, node_kind, reply_anchor, parent_node_id, "
                            "delay_s, delay_jitter_s, content_text, media_paths_json, content_fingerprint, "
                            "status, not_before_ts, attempts, max_attempts, provider_pending_json, release_id, "
                            "release_url, error_kind, error_message, created_at, updated_at"
                            ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0,0,?,'{}','','','','',?,?)",
                            (
                                new_nid, str(group_id), tid, idx, n_kind, r_anchor, prev_nid if idx > 0 else None,
                                delay_s, delay_j, c_text,
                                json.dumps(media_list, ensure_ascii=False),
                                fp, new_n_st, max_att, now, now,
                            ),
                        )
                        retained_ids.add(new_nid)
                        prev_nid = new_nid

                for r in existing_rows:
                    r_nid = str(r["node_id"])
                    if r_nid not in retained_ids and str(r["status"]) != "published":
                        self.conn.execute("DELETE FROM publish_nodes WHERE node_id=?", (r_nid,))

            sets: list[str] = []
            vals: list[Any] = []
            if title is not None:
                sets.append("title=?")
                vals.append(str(title))
            if topics is not None:
                sets.append("topics_json=?")
                vals.append(json.dumps(list(topics), ensure_ascii=False))
            if platform_settings is not None:
                sets.append("platform_settings_json=?")
                vals.append(json.dumps(dict(platform_settings), ensure_ascii=False))
            if publisher_route is not None and publisher_route in ("auto", "direct_api", "browser"):
                sets.append("publisher_route=?")
                vals.append(publisher_route)
            if status is not None:
                sets.append("status=?")
                vals.append(str(status))
            if clear_schedule:
                sets.append("scheduled_at_ts=NULL")
                sets.append("slot_key=''")
            elif scheduled_at_ts is not None:
                sets.append("scheduled_at_ts=?")
                vals.append(float(scheduled_at_ts))
            if slot_key is not None and not clear_schedule:
                sets.append("slot_key=?")
                vals.append(str(slot_key).strip())
            if timezone_id is not None:
                sets.append("timezone_id=?")
                vals.append(str(timezone_id).strip() or "UTC")
            if repeat_interval_days is not None:
                sets.append("repeat_interval_days=?")
                vals.append(int(repeat_interval_days) if repeat_interval_days else None)
            if repeat_anchor_ts is not None:
                sets.append("repeat_anchor_ts=?")
                vals.append(float(repeat_anchor_ts))
            if evergreen_pool is not None:
                sets.append("evergreen_pool=?")
                vals.append(1 if evergreen_pool else 0)
            if auto_split_outlinks is not None:
                sets.append("auto_split_outlinks=?")
                vals.append(1 if auto_split_outlinks else 0)
            if preflight is not None:
                sets.append("preflight_json=?")
                vals.append(json.dumps(dict(preflight), ensure_ascii=False))
            if last_error is not None:
                sets.append("last_error=?")
                vals.append(str(last_error)[:500])
            if published_at_ts is not None:
                sets.append("published_at_ts=?")
                vals.append(float(published_at_ts))
            if use_count is not None:
                sets.append("use_count=?")
                vals.append(max(0, int(use_count)))
            if max_use_count is not None:
                sets.append("max_use_count=?")
                vals.append(int(max_use_count))
            sets.append("updated_at=?")
            vals.append(now)
            vals.append(str(group_id))
            try:
                self.conn.execute(
                    f"UPDATE publish_groups SET {', '.join(sets)} WHERE group_id=?",
                    vals,
                )
                self.conn.commit()
            except sqlite3.IntegrityError as exc:
                self.conn.rollback()
                if "slot_key" in str(exc) or "idx_pub_groups_slot_active" in str(exc):
                    raise ValueError(f"slot_key_already_occupied: {slot_key}") from exc
                raise
        return self.get_publish_group(str(group_id), tenant_id=tenant_id)

    def soft_delete_publish_group(
        self,
        group_id: str,
        *,
        tenant_id: str | None = None,
        reason: str = "cancelled",
    ) -> dict[str, Any] | None:
        now = _now()
        with self._lock:
            q = "SELECT * FROM publish_groups WHERE group_id=? AND deleted_at IS NULL"
            args: list[Any] = [str(group_id)]
            if tenant_id is not None:
                q += " AND tenant_id=?"
                args.append(str(tenant_id))
            row = self.conn.execute(q, args).fetchone()
            if not row:
                return None
            n_rows = self.conn.execute(
                "SELECT node_id, status, task_id FROM publish_nodes WHERE group_id=?",
                (str(group_id),),
            ).fetchall()
            for nr in n_rows:
                if str(nr["status"]) != "published":
                    self.conn.execute(
                        "UPDATE publish_nodes SET status='skipped', error_kind='cancelled', error_message=?, updated_at=? "
                        "WHERE node_id=?",
                        (str(reason)[:200], now, nr["node_id"]),
                    )
                    if nr["task_id"] is not None:
                        self.conn.execute(
                            "UPDATE tasks SET status='cancelled', report=?, updated_at=? "
                            "WHERE id=? AND status='queued'",
                            (str(reason)[:200], now, int(nr["task_id"])),
                        )
            self.conn.execute(
                "UPDATE publish_groups SET status='cancelled', last_error=?, deleted_at=?, updated_at=? "
                "WHERE group_id=?",
                (str(reason)[:200], now, now, str(group_id)),
            )
            self.conn.commit()
        return self.get_publish_group(str(group_id), tenant_id=tenant_id, include_deleted=True)

    def claim_publish_node_cas(
        self,
        node_id: str,
        *,
        expected_statuses: tuple[str, ...] = ("queued", "waiting_delay", "retry_wait"),
        expected_attempts: int | None = None,
        new_status: str = "armed",
        armed_at_ts: float | None = None,
        tenant_id: str | None = None,
        task_id: int | None = None,
    ) -> dict[str, Any] | None:
        if not expected_statuses:
            return None
        ph = ",".join("?" for _ in expected_statuses)
        clauses = ["node_id=?", f"status IN ({ph})"]
        where_args: list[Any] = [str(node_id), *expected_statuses]
        if expected_attempts is not None:
            clauses.append("attempts=?")
            where_args.append(int(expected_attempts))
        if tenant_id is not None:
            clauses.append("tenant_id=?")
            where_args.append(str(tenant_id))
        now = _now()
        arm_ts = time.time() if armed_at_ts is None else float(armed_at_ts)
        with self._lock:
            cur = self.conn.execute(
                f"UPDATE publish_nodes SET status=?, attempts=attempts+1, "
                f"armed_at_ts=COALESCE(?, armed_at_ts), task_id=COALESCE(?, task_id), updated_at=? "
                f"WHERE {' AND '.join(clauses)}",
                [str(new_status), arm_ts, int(task_id) if task_id is not None else None, now, *where_args],
            )
            self.conn.commit()
            if cur.rowcount != 1:
                return None
            row = self.conn.execute("SELECT * FROM publish_nodes WHERE node_id=?", (str(node_id),)).fetchone()
            return self._hydrate_publish_node(row) if row else None

    def mark_publish_node_armed(
        self,
        node_id: str,
        *,
        tenant_id: str | None = None,
        armed_at_ts: float | None = None,
        content_fingerprint: str | None = None,
        task_id: int | None = None,
        status: str | None = None,
        provider_pending: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = _now()
        arm_ts = time.time() if armed_at_ts is None else float(armed_at_ts)
        sets = ["armed_at_ts=?", "updated_at=?"]
        vals: list[Any] = [arm_ts, now]
        if content_fingerprint is not None:
            sets.append("content_fingerprint=?")
            vals.append(str(content_fingerprint))
        if task_id is not None:
            sets.append("task_id=?")
            vals.append(int(task_id))
        if status is not None:
            sets.append("status=?")
            vals.append(str(status))
        if provider_pending is not None:
            sets.append("provider_pending_json=?")
            vals.append(json.dumps(provider_pending, ensure_ascii=False))
        where = "node_id=?"
        vals.append(str(node_id))
        if tenant_id is not None:
            where += " AND tenant_id=?"
            vals.append(str(tenant_id))
        with self._lock:
            cur = self.conn.execute(f"UPDATE publish_nodes SET {', '.join(sets)} WHERE {where}", vals)
            self.conn.commit()
            if cur.rowcount == 0:
                return None
            row = self.conn.execute("SELECT * FROM publish_nodes WHERE node_id=?", (str(node_id),)).fetchone()
            return self._hydrate_publish_node(row) if row else None

    def complete_publish_node(
        self,
        node_id: str,
        *,
        tenant_id: str | None = None,
        release_id: str = "",
        release_url: str = "",
        interaction_id: int | None = None,
        published_at_ts: float | None = None,
        next_delay_jitter_s: float = 0.0,
        provider_pending: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = _now()
        pub_ts = time.time() if published_at_ts is None else float(published_at_ts)
        with self._lock:
            q = "SELECT * FROM publish_nodes WHERE node_id=?"
            args: list[Any] = [str(node_id)]
            if tenant_id is not None:
                q += " AND tenant_id=?"
                args.append(str(tenant_id))
            row = self.conn.execute(q, args).fetchone()
            if not row:
                return None
            gid = str(row["group_id"])
            seq_idx = int(row["seq_index"])
            pp_sql = ", provider_pending_json=?" if provider_pending is not None else ""
            params: list[Any] = [
                str(release_id or row["release_id"] or ""),
                str(release_url or row["release_url"] or ""),
                int(interaction_id) if interaction_id is not None else row["interaction_id"],
                pub_ts,
                now,
            ]
            if provider_pending is not None:
                params.append(json.dumps(provider_pending, ensure_ascii=False))
            params.append(str(node_id))
            self.conn.execute(
                "UPDATE publish_nodes SET status='published', release_id=?, release_url=?, "
                "interaction_id=?, error_kind='', error_message='', published_at_ts=?, updated_at=?"
                f"{pp_sql} WHERE node_id=?",
                params,
            )

            # Unlock immediate next child node (if still pending/waiting_parent)
            nxt = self.conn.execute(
                "SELECT * FROM publish_nodes WHERE group_id=? AND seq_index>? ORDER BY seq_index ASC LIMIT 1",
                (gid, seq_idx),
            ).fetchone()
            if nxt is not None and str(nxt["status"]) in ("pending", "waiting_parent"):
                delay_s = max(0, int(nxt["delay_s"] or 0))
                unlock_ts = pub_ts + max(0.0, float(delay_s) + float(next_delay_jitter_s))
                nxt_status = "waiting_delay" if delay_s > 0 else "queued"
                self.conn.execute(
                    "UPDATE publish_nodes SET status=?, not_before_ts=?, updated_at=? WHERE node_id=?",
                    (nxt_status, unlock_ts, now, nxt["node_id"]),
                )

            all_nodes = [
                dict(r)
                for r in self.conn.execute(
                    "SELECT status FROM publish_nodes WHERE group_id=? ORDER BY seq_index ASC", (gid,)
                ).fetchall()
            ]
            grp_row = self.conn.execute("SELECT status FROM publish_groups WHERE group_id=?", (gid,)).fetchone()
            new_grp_status = self._derive_group_status_from_nodes(all_nodes, str(grp_row["status"] if grp_row else "publishing"))
            if new_grp_status == "published":
                self.conn.execute(
                    "UPDATE publish_groups SET status=?, published_at_ts=COALESCE(published_at_ts, ?), "
                    "last_error='', updated_at=? WHERE group_id=?",
                    (new_grp_status, pub_ts, now, gid),
                )
            else:
                self.conn.execute(
                    "UPDATE publish_groups SET status=?, updated_at=? WHERE group_id=?",
                    (new_grp_status, now, gid),
                )
            self.conn.commit()
            updated = self.conn.execute("SELECT * FROM publish_nodes WHERE node_id=?", (str(node_id),)).fetchone()
            return self._hydrate_publish_node(updated) if updated else None

    def fail_publish_node(
        self,
        node_id: str,
        *,
        tenant_id: str | None = None,
        status: str = "failed",
        error_kind: str = "server_error",
        error_message: str = "",
        not_before_ts: float | None = None,
        task_id: int | None = None,
        provider_pending: dict[str, Any] | None = None,
        skip_descendants: bool = False,
    ) -> dict[str, Any] | None:
        now = _now()
        with self._lock:
            q = "SELECT * FROM publish_nodes WHERE node_id=?"
            args: list[Any] = [str(node_id)]
            if tenant_id is not None:
                q += " AND tenant_id=?"
                args.append(str(tenant_id))
            row = self.conn.execute(q, args).fetchone()
            if not row:
                return None
            # Protect already-published immutable nodes from accidental failure overwrite
            if str(row["status"]) == "published":
                return self._hydrate_publish_node(row)
            gid = str(row["group_id"])
            seq_idx = int(row["seq_index"])
            sets = ["status=?", "error_kind=?", "error_message=?", "updated_at=?"]
            vals: list[Any] = [str(status), str(error_kind or "")[:64], str(error_message or "")[:500], now]
            if not_before_ts is not None:
                sets.append("not_before_ts=?")
                vals.append(float(not_before_ts))
            if task_id is not None:
                sets.append("task_id=?")
                vals.append(int(task_id))
            if provider_pending is not None:
                sets.append("provider_pending_json=?")
                vals.append(json.dumps(provider_pending, ensure_ascii=False))
            vals.append(str(node_id))
            self.conn.execute(f"UPDATE publish_nodes SET {', '.join(sets)} WHERE node_id=?", vals)

            if skip_descendants and status in ("failed", "unconfirmed", "skipped"):
                self.conn.execute(
                    "UPDATE publish_nodes SET status='skipped', error_kind='parent_not_published', "
                    "error_message=?, updated_at=? "
                    "WHERE group_id=? AND seq_index>? AND status IN ('pending','waiting_parent','waiting_delay','queued')",
                    (f"parent node {node_id} ended in {status}", now, gid, seq_idx),
                )

            all_nodes = [
                dict(r)
                for r in self.conn.execute(
                    "SELECT status FROM publish_nodes WHERE group_id=? ORDER BY seq_index ASC", (gid,)
                ).fetchall()
            ]
            grp_row = self.conn.execute("SELECT status FROM publish_groups WHERE group_id=?", (gid,)).fetchone()
            new_grp_status = self._derive_group_status_from_nodes(all_nodes, str(grp_row["status"] if grp_row else "publishing"))
            self.conn.execute(
                "UPDATE publish_groups SET status=?, last_error=?, updated_at=? WHERE group_id=?",
                (new_grp_status, str(error_message or error_kind)[:500], now, gid),
            )
            self.conn.commit()
            updated = self.conn.execute("SELECT * FROM publish_nodes WHERE node_id=?", (str(node_id),)).fetchone()
            return self._hydrate_publish_node(updated) if updated else None

    def list_due_publish_groups(
        self,
        now_ts: float | None = None,
        *,
        tenant_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        ts = time.time() if now_ts is None else float(now_ts)
        clauses = ["deleted_at IS NULL", "status='scheduled'", "scheduled_at_ts IS NOT NULL", "scheduled_at_ts <= ?"]
        args: list[Any] = [ts]
        if tenant_id is not None:
            clauses.append("tenant_id=?")
            args.append(str(tenant_id))
        args.append(max(1, min(200, int(limit))))
        sql = f"SELECT * FROM publish_groups WHERE {' AND '.join(clauses)} ORDER BY scheduled_at_ts ASC LIMIT ?"
        with self._read_ctx() as rc:
            rows = rc.execute(sql, args).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                n_rows = rc.execute(
                    "SELECT * FROM publish_nodes WHERE group_id=? ORDER BY seq_index ASC",
                    (r["group_id"],),
                ).fetchall()
                out.append(self._hydrate_publish_group(r, [self._hydrate_publish_node(nr) for nr in n_rows]))
            return out

    def list_ready_publish_nodes(
        self,
        now_ts: float | None = None,
        *,
        tenant_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        ts = time.time() if now_ts is None else float(now_ts)
        clauses = [
            "n.status IN ('queued','waiting_delay','retry_wait')",
            "n.not_before_ts <= ?",
            "g.deleted_at IS NULL",
            "g.status NOT IN ('cancelled','draft','missed')",
        ]
        args: list[Any] = [ts]
        if tenant_id is not None:
            clauses.append("n.tenant_id=?")
            args.append(str(tenant_id))
        args.append(max(1, min(200, int(limit))))
        sql = (
            "SELECT n.* FROM publish_nodes n JOIN publish_groups g ON g.group_id = n.group_id "
            f"WHERE {' AND '.join(clauses)} ORDER BY n.not_before_ts ASC, n.seq_index ASC LIMIT ?"
        )
        with self._read_ctx() as rc:
            rows = rc.execute(sql, args).fetchall()
            return [self._hydrate_publish_node(r) for r in rows]

    def append_publish_attempt(
        self,
        *,
        tenant_id: str = "default",
        group_id: str,
        node_id: str,
        attempt_no: int,
        route: str = "browser",
        task_id: int | None = None,
        outcome: str = "",
        error_kind: str = "",
        error_message: str = "",
        started_at: str | None = None,
        finished_at: str | None = None,
    ) -> int:
        now = _now()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO publish_attempts_log("
                "tenant_id, group_id, node_id, attempt_no, route, task_id, outcome, "
                "error_kind, error_message, started_at, finished_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(tenant_id or "default"),
                    str(group_id),
                    str(node_id),
                    int(attempt_no),
                    str(route or "browser"),
                    int(task_id) if task_id is not None else None,
                    str(outcome or "")[:64],
                    str(error_kind or "")[:64],
                    str(error_message or "")[:500],
                    str(started_at or now),
                    str(finished_at or now),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def list_publish_attempts(
        self,
        node_id: str | None = None,
        *,
        group_id: str | None = None,
        tenant_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if node_id:
            clauses.append("node_id=?")
            args.append(str(node_id))
        if group_id:
            clauses.append("group_id=?")
            args.append(str(group_id))
        if tenant_id is not None:
            clauses.append("tenant_id=?")
            args.append(str(tenant_id))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        args.append(max(1, min(500, int(limit))))
        with self._read_ctx() as rc:
            rows = rc.execute(
                f"SELECT * FROM publish_attempts_log {where} ORDER BY id DESC LIMIT ?", args
            ).fetchall()
            return [dict(r) for r in rows]

    def check_or_reserve_idempotency_key(
        self,
        scope: str,
        idem_key: str,
        request_hash: str,
        *,
        lease_seconds: float = 600.0,
        ttl_seconds: float = 86400.0,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        sc = str(scope or "").strip()
        ik = str(idem_key or "").strip()
        rh = str(request_hash or "").strip()
        if not sc or not ik or not rh:
            raise ValueError("scope, idem_key, and request_hash are required")
        ts = time.time() if now_ts is None else float(now_ts)
        lease_exp = ts + max(5.0, float(lease_seconds))
        exp = ts + max(60.0, float(ttl_seconds))
        with self._lock:
            if self.conn.in_transaction:
                self.conn.commit()
            prev_iso = self.conn.isolation_level
            self.conn.isolation_level = None
            try:
                self.conn.execute("BEGIN IMMEDIATE")
                self.conn.execute(
                    "DELETE FROM publish_idempotency_keys WHERE expires_at <= ?", (ts,)
                )
                row = self.conn.execute(
                    "SELECT * FROM publish_idempotency_keys WHERE scope=? AND idem_key=?",
                    (sc, ik),
                ).fetchone()
                if row is None:
                    self.conn.execute(
                        "INSERT INTO publish_idempotency_keys("
                        "scope, idem_key, request_hash, state, response_status, response_json, lease_expires_at, expires_at"
                        ") VALUES (?,?,?,'in_flight',NULL,NULL,?,?)",
                        (sc, ik, rh, lease_exp, exp),
                    )
                    self.conn.execute("COMMIT")
                    return {"state": "reserved", "scope": sc, "idem_key": ik}
                if str(row["request_hash"]) != rh:
                    self.conn.execute("COMMIT")
                    return {
                        "state": "conflict",
                        "reason": "request_hash_mismatch",
                        "scope": sc,
                        "idem_key": ik,
                    }
                if str(row["state"]) == "completed":
                    raw_resp = row["response_json"]
                    try:
                        parsed = json.loads(raw_resp) if raw_resp else None
                    except (TypeError, ValueError):
                        parsed = raw_resp
                    self.conn.execute("COMMIT")
                    return {
                        "state": "replay",
                        "scope": sc,
                        "idem_key": ik,
                        "response_status": int(row["response_status"] or 200),
                        "response_json": raw_resp,
                        "response": parsed,
                    }
                # in_flight: reclaim stale lease after crash
                if float(row["lease_expires_at"] or 0.0) <= ts:
                    self.conn.execute(
                        "UPDATE publish_idempotency_keys SET lease_expires_at=?, expires_at=? "
                        "WHERE scope=? AND idem_key=?",
                        (lease_exp, exp, sc, ik),
                    )
                    self.conn.execute("COMMIT")
                    return {"state": "reserved", "reclaimed": True, "scope": sc, "idem_key": ik}
                self.conn.execute("COMMIT")
                return {
                    "state": "in_flight",
                    "scope": sc,
                    "idem_key": ik,
                    "lease_expires_at": float(row["lease_expires_at"]),
                }
            except Exception:
                try:
                    self.conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                self.conn.isolation_level = prev_iso

    def finalize_idempotency_key(
        self,
        scope: str,
        idem_key: str,
        *,
        response_status: int,
        response_body: Any,
        ttl_seconds: float = 86400.0,
        now_ts: float | None = None,
    ) -> None:
        ts = time.time() if now_ts is None else float(now_ts)
        exp = ts + max(60.0, float(ttl_seconds))
        body_str = response_body if isinstance(response_body, str) else json.dumps(response_body, ensure_ascii=False)
        with self._lock:
            self.conn.execute(
                "UPDATE publish_idempotency_keys SET state='completed', response_status=?, response_json=?, expires_at=? "
                "WHERE scope=? AND idem_key=?",
                (int(response_status), body_str, exp, str(scope).strip(), str(idem_key).strip()),
            )
            self.conn.commit()

    # -- v1.6 Media Assets --------------------------------------------------
    def create_media_asset(
        self,
        *,
        tenant_id: str = "default",
        filename: str,
        rel_path: str,
        mime_type: str = "application/octet-stream",
        size_bytes: int = 0,
        width: int = 0,
        height: int = 0,
        duration_s: float = 0.0,
        sha256: str = "",
        profile: str = "",
        max_use_count: int | None = None,
        media_id: str | None = None,
    ) -> dict[str, Any]:
        rp = str(rel_path or "").replace("\\", "/").strip()
        if not rp or rp.startswith("/") or re.match(r"^[A-Za-z]:", rp) or ".." in rp.split("/"):
            raise PermissionError(f"invalid media rel_path: {rel_path!r}")
        mid = (media_id or f"ma_{secrets.token_hex(8)}").strip()
        tid = (tenant_id or "default").strip()
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT INTO media_assets("
                "media_id, tenant_id, profile, filename, rel_path, mime_type, size_bytes, "
                "width, height, duration_s, sha256, use_count, max_use_count, created_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,0,?,?)",
                (
                    mid, tid, str(profile or "").strip(), str(filename or Path(rp).name)[:180],
                    rp, str(mime_type or "application/octet-stream")[:100],
                    max(0, int(size_bytes or 0)), max(0, int(width or 0)), max(0, int(height or 0)),
                    max(0.0, float(duration_s or 0.0)), str(sha256 or "").strip().lower(),
                    int(max_use_count) if max_use_count is not None else None, now,
                ),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM media_assets WHERE media_id=?", (mid,)).fetchone()
        return dict(row)

    def get_media_asset(self, media_id: str, *, tenant_id: str | None = None) -> dict[str, Any] | None:
        with self._read_ctx() as rc:
            if tenant_id is not None:
                row = rc.execute(
                    "SELECT * FROM media_assets WHERE media_id=? AND tenant_id=?",
                    (str(media_id), str(tenant_id)),
                ).fetchone()
            else:
                row = rc.execute("SELECT * FROM media_assets WHERE media_id=?", (str(media_id),)).fetchone()
            return dict(row) if row else None

    def list_media_assets(
        self,
        tenant_id: str = "default",
        *,
        profile: str | None = None,
        sha256: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        clauses = ["tenant_id=?"]
        args: list[Any] = [tid]
        if profile is not None:
            clauses.append("profile=?")
            args.append(str(profile).strip())
        if sha256:
            clauses.append("sha256=?")
            args.append(str(sha256).strip().lower())
        args.append(max(1, min(500, int(limit))))
        with self._read_ctx() as rc:
            rows = rc.execute(
                f"SELECT * FROM media_assets WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?",
                args,
            ).fetchall()
            return [dict(r) for r in rows]

    def increment_media_use_count(
        self,
        media_id: str,
        *,
        tenant_id: str | None = None,
        delta: int = 1,
    ) -> dict[str, Any] | None:
        where = "media_id=?"
        args: list[Any] = [int(delta), str(media_id)]
        if tenant_id is not None:
            where += " AND tenant_id=?"
            args.append(str(tenant_id))
        with self._lock:
            cur = self.conn.execute(
                f"UPDATE media_assets SET use_count=MAX(0, use_count+?) WHERE {where}", args
            )
            self.conn.commit()
            if cur.rowcount == 0:
                return None
            row = self.conn.execute("SELECT * FROM media_assets WHERE media_id=?", (str(media_id),)).fetchone()
            return dict(row) if row else None

    # -- v1.6 Pulse Runs (SitRep) -------------------------------------------
    @staticmethod
    def _hydrate_pulse_run(row: Any) -> dict[str, Any]:
        d = dict(row)
        try:
            sm = json.loads(d.get("summary_json") or "{}")
            d["summary"] = sm if isinstance(sm, dict) else {}
        except (TypeError, ValueError):
            d["summary"] = {}
        return d

    def create_pulse_run(
        self,
        *,
        tenant_id: str = "default",
        mission_id: int,
        task_id: int | None = None,
        profile: str = "",
        site: str = "",
        run_mode: str = "radar_scout",
    ) -> dict[str, Any]:
        now = _now()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO pulse_runs("
                "tenant_id, mission_id, task_id, profile, site, run_mode, status, started_at"
                ") VALUES (?,?,?,?,?,?,'running',?)",
                (
                    str(tenant_id or "default"),
                    int(mission_id),
                    int(task_id) if task_id is not None else None,
                    str(profile or "").strip(),
                    normalize_site_domain(site) or str(site or "").strip().lower(),
                    str(run_mode or "radar_scout").strip(),
                    now,
                ),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM pulse_runs WHERE id=?", (int(cur.lastrowid),)).fetchone()
        return self._hydrate_pulse_run(row)

    def finish_pulse_run(
        self,
        run_id: int,
        *,
        tenant_id: str | None = None,
        status: str = "done",
        steps: int = 0,
        reflex_steps: int = 0,
        posts_scanned: int = 0,
        leads_captured: int = 0,
        replies_drafted: int = 0,
        replies_sent: int = 0,
        metrics_updated: int = 0,
        failure_reason: str = "",
        summary: dict[str, Any] | None = None,
        desktop_seconds: float = 0.0,
        billed_tokens: int = 0,
    ) -> dict[str, Any] | None:
        now = _now()
        where = "id=?"
        args: list[Any] = [
            str(status or "done")[:32],
            max(0, int(steps or 0)),
            max(0, int(reflex_steps or 0)),
            max(0, int(posts_scanned or 0)),
            max(0, int(leads_captured or 0)),
            max(0, int(replies_drafted or 0)),
            max(0, int(replies_sent or 0)),
            max(0, int(metrics_updated or 0)),
            str(failure_reason or "")[:500],
            json.dumps(summary or {}, ensure_ascii=False),
            round(max(0.0, float(desktop_seconds or 0.0)), 2),
            max(0, int(billed_tokens or 0)),
            now,
            int(run_id),
        ]
        if tenant_id is not None:
            where += " AND tenant_id=?"
            args.append(str(tenant_id))
        with self._lock:
            cur = self.conn.execute(
                "UPDATE pulse_runs SET status=?, steps=?, reflex_steps=?, posts_scanned=?, "
                "leads_captured=?, replies_drafted=?, replies_sent=?, metrics_updated=?, "
                "failure_reason=?, summary_json=?, desktop_seconds=?, billed_tokens=?, finished_at=? "
                f"WHERE {where}",
                args,
            )
            self.conn.commit()
            if cur.rowcount == 0:
                return None
            row = self.conn.execute("SELECT * FROM pulse_runs WHERE id=?", (int(run_id),)).fetchone()
            return self._hydrate_pulse_run(row) if row else None

    def list_pulse_runs(
        self,
        tenant_id: str = "default",
        *,
        mission_id: int | None = None,
        profile: str = "",
        status: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        clauses = ["tenant_id=?"]
        args: list[Any] = [tid]
        if mission_id is not None:
            clauses.append("mission_id=?")
            args.append(int(mission_id))
        if profile:
            clauses.append("profile=?")
            args.append(str(profile).strip())
        if status:
            clauses.append("status=?")
            args.append(str(status).strip())
        args.append(max(1, min(500, int(limit))))
        with self._read_ctx() as rc:
            rows = rc.execute(
                f"SELECT * FROM pulse_runs WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT ?",
                args,
            ).fetchall()
            return [self._hydrate_pulse_run(r) for r in rows]

    # -- v1.6 Watchlists ----------------------------------------------------
    @staticmethod
    def _hydrate_watchlist(row: Any) -> dict[str, Any]:
        d = dict(row)
        for jcol, out_key in (
            ("handles_json", "handles"),
            ("keywords_json", "keywords"),
            ("negative_terms_json", "negative_terms"),
        ):
            try:
                val = json.loads(d.get(jcol) or "[]")
                d[out_key] = [str(x) for x in val if str(x).strip()] if isinstance(val, list) else []
            except (TypeError, ValueError):
                d[out_key] = []
        d["baseline_done"] = bool(d.get("baseline_done"))
        d["enabled"] = bool(d.get("enabled"))
        return d

    def create_watchlist(
        self,
        *,
        tenant_id: str = "default",
        site: str,
        tier: str = "tier2_peer",
        label: str = "",
        target_url: str = "",
        profile: str = "",
        handles: list[str] | None = None,
        keywords: list[str] | None = None,
        negative_terms: list[str] | None = None,
        max_age_min: int | None = None,
        author_cooldown_hours: int | None = None,
        auto_pilot_min_score: int = 88,
        baseline_done: bool = False,
        enabled: bool = True,
    ) -> dict[str, Any]:
        eff_tier = str(tier or "tier2_peer").strip()
        if eff_tier not in ("tier1_sniper", "tier2_peer", "tier3_keyword"):
            raise ValueError(f"invalid watchlist tier: {tier!r}")
        tier_defaults = {
            "tier1_sniper": (20, 24),
            "tier2_peer": (120, 48),
            "tier3_keyword": (1440, 336),
        }
        def_age, def_cd = tier_defaults[eff_tier]
        norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
        if not norm_site:
            raise ValueError("site must not be empty")
        now = _now()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO watchlists("
                "tenant_id, profile, site, tier, label, target_url, handles_json, keywords_json, "
                "negative_terms_json, max_age_min, author_cooldown_hours, auto_pilot_min_score, "
                "baseline_done, enabled, last_scanned_at, created_at, updated_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?)",
                (
                    str(tenant_id or "default"),
                    str(profile or "").strip(),
                    norm_site,
                    eff_tier,
                    str(label or "").strip()[:120],
                    str(target_url or "").strip()[:500],
                    json.dumps([str(x).strip() for x in (handles or []) if str(x).strip()], ensure_ascii=False),
                    json.dumps([str(x).strip() for x in (keywords or []) if str(x).strip()], ensure_ascii=False),
                    json.dumps([str(x).strip() for x in (negative_terms or []) if str(x).strip()], ensure_ascii=False),
                    max(1, int(def_age if max_age_min is None else max_age_min)),
                    max(1, int(def_cd if author_cooldown_hours is None else author_cooldown_hours)),
                    max(0, min(100, int(auto_pilot_min_score))),
                    1 if baseline_done else 0,
                    1 if enabled else 0,
                    now, now,
                ),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM watchlists WHERE id=?", (int(cur.lastrowid),)).fetchone()
        return self._hydrate_watchlist(row)

    def get_watchlist(self, watchlist_id: int, *, tenant_id: str | None = None) -> dict[str, Any] | None:
        with self._read_ctx() as rc:
            if tenant_id is not None:
                row = rc.execute(
                    "SELECT * FROM watchlists WHERE id=? AND tenant_id=?",
                    (int(watchlist_id), str(tenant_id)),
                ).fetchone()
            else:
                row = rc.execute("SELECT * FROM watchlists WHERE id=?", (int(watchlist_id),)).fetchone()
            return self._hydrate_watchlist(row) if row else None

    def list_watchlists(
        self,
        tenant_id: str = "default",
        *,
        site: str = "",
        profile: str | None = None,
        tier: str = "",
        enabled_only: bool = False,
    ) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        clauses = ["tenant_id=?"]
        args: list[Any] = [tid]
        if site:
            clauses.append("site=?")
            args.append(normalize_site_domain(site) or str(site).strip().lower())
        if profile is not None:
            clauses.append("(profile=? OR profile='')")
            args.append(str(profile).strip())
        if tier:
            clauses.append("tier=?")
            args.append(str(tier).strip())
        if enabled_only:
            clauses.append("enabled=1")
        with self._read_ctx() as rc:
            rows = rc.execute(
                f"SELECT * FROM watchlists WHERE {' AND '.join(clauses)} ORDER BY tier ASC, id ASC",
                args,
            ).fetchall()
            return [self._hydrate_watchlist(r) for r in rows]

    def update_watchlist(
        self,
        watchlist_id: int,
        *,
        tenant_id: str | None = None,
        **fields: Any,
    ) -> dict[str, Any] | None:
        sets: list[str] = []
        vals: list[Any] = []
        simple_map = {
            "profile": lambda v: str(v or "").strip(),
            "site": lambda v: normalize_site_domain(str(v)) or str(v or "").strip().lower(),
            "tier": lambda v: str(v).strip(),
            "label": lambda v: str(v or "").strip()[:120],
            "target_url": lambda v: str(v or "").strip()[:500],
            "max_age_min": lambda v: max(1, int(v)),
            "author_cooldown_hours": lambda v: max(1, int(v)),
            "auto_pilot_min_score": lambda v: max(0, min(100, int(v))),
            "baseline_done": lambda v: 1 if v else 0,
            "enabled": lambda v: 1 if v else 0,
            "last_scanned_at": lambda v: float(v),
        }
        for key, fn in simple_map.items():
            if key in fields and fields[key] is not None:
                sets.append(f"{key}=?")
                vals.append(fn(fields[key]))
        for jfield in ("handles", "keywords", "negative_terms"):
            if jfield in fields and fields[jfield] is not None:
                sets.append(f"{jfield}_json=?")
                vals.append(json.dumps([str(x).strip() for x in fields[jfield] if str(x).strip()], ensure_ascii=False))
        if not sets:
            return self.get_watchlist(watchlist_id, tenant_id=tenant_id)
        sets.append("updated_at=?")
        vals.append(_now())
        where = "id=?"
        vals.append(int(watchlist_id))
        if tenant_id is not None:
            where += " AND tenant_id=?"
            vals.append(str(tenant_id))
        with self._lock:
            cur = self.conn.execute(f"UPDATE watchlists SET {', '.join(sets)} WHERE {where}", vals)
            self.conn.commit()
            if cur.rowcount == 0:
                return None
            row = self.conn.execute("SELECT * FROM watchlists WHERE id=?", (int(watchlist_id),)).fetchone()
            return self._hydrate_watchlist(row) if row else None

    def delete_watchlist(self, watchlist_id: int, *, tenant_id: str | None = None) -> bool:
        where = "id=?"
        args: list[Any] = [int(watchlist_id)]
        if tenant_id is not None:
            where += " AND tenant_id=?"
            args.append(str(tenant_id))
        with self._lock:
            cur = self.conn.execute(f"DELETE FROM watchlists WHERE {where}", args)
            self.conn.commit()
            return cur.rowcount > 0

    # -- v1.6 Rolling Rate Events -------------------------------------------
    def record_rate_event(
        self,
        *,
        tenant_id: str = "default",
        profile: str,
        site: str = "",
        action_kind: str,
        target_key: str = "",
        author_handle: str = "",
        task_id: int | None = None,
        created_ts: float | None = None,
    ) -> int:
        ts = time.time() if created_ts is None else float(created_ts)
        now = _now()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO account_rate_events("
                "tenant_id, profile, site, action_kind, target_key, author_handle, task_id, created_ts, created_at"
                ") VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    str(tenant_id or "default"),
                    str(profile or "").strip(),
                    normalize_site_domain(site) or str(site or "").strip().lower(),
                    str(action_kind or "").strip().lower(),
                    str(target_key or "").strip()[:200],
                    str(author_handle or "").strip().lstrip("@").lower()[:120],
                    int(task_id) if task_id is not None else None,
                    ts, now,
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def count_rate_events_since(
        self,
        tenant_id: str,
        profile: str,
        action_kind: str,
        since_ts: float,
        *,
        site: str = "",
    ) -> int:
        clauses = ["tenant_id=?", "profile=?", "action_kind=?", "created_ts >= ?"]
        args: list[Any] = [
            str(tenant_id or "default"),
            str(profile or "").strip(),
            str(action_kind or "").strip().lower(),
            float(since_ts),
        ]
        if site:
            clauses.append("site=?")
            args.append(normalize_site_domain(site) or str(site).strip().lower())
        with self._read_ctx() as rc:
            return int(
                rc.execute(
                    f"SELECT COUNT(*) FROM account_rate_events WHERE {' AND '.join(clauses)}", args
                ).fetchone()[0]
            )

    def last_author_interaction_ts(
        self,
        tenant_id: str,
        profile: str,
        author_handle: str,
        *,
        site: str = "",
        action_kind: str = "",
    ) -> float | None:
        handle = str(author_handle or "").strip().lstrip("@").lower()
        if not handle:
            return None
        clauses = ["tenant_id=?", "profile=?", "LOWER(LTRIM(author_handle, '@'))=?"]
        args: list[Any] = [str(tenant_id or "default"), str(profile or "").strip(), handle]
        if site:
            clauses.append("site=?")
            args.append(normalize_site_domain(site) or str(site).strip().lower())
        if action_kind:
            clauses.append("action_kind=?")
            args.append(str(action_kind).strip().lower())
        with self._read_ctx() as rc:
            row = rc.execute(
                f"SELECT MAX(created_ts) FROM account_rate_events WHERE {' AND '.join(clauses)}", args
            ).fetchone()
            return float(row[0]) if (row and row[0] is not None) else None

    # -- v1.6 Verification Jobs ---------------------------------------------
    @staticmethod
    def _hydrate_verification_job(row: Any) -> dict[str, Any]:
        d = dict(row)
        try:
            res = json.loads(d.get("result_json") or "{}")
            d["result"] = res if isinstance(res, dict) else {}
        except (TypeError, ValueError):
            d["result"] = {}
        return d

    def enqueue_verification_job(
        self,
        *,
        tenant_id: str = "default",
        interaction_id: int,
        profile: str,
        site: str,
        stage: str,
        due_ts: float,
        mode: str = "creator_manage_ocr",
        target_url: str = "",
        publish_group_id: str = "",
        publish_node_id: str = "",
    ) -> dict[str, Any]:
        tid = str(tenant_id or "default")
        norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO verification_jobs("
                "tenant_id, interaction_id, publish_group_id, publish_node_id, profile, site, "
                "target_url, stage, mode, due_ts, status, attempts, last_error, result_json, "
                "created_at, updated_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,'pending',0,'','{}',?,?)",
                (
                    tid, int(interaction_id), str(publish_group_id or "").strip(),
                    str(publish_node_id or "").strip(), str(profile or "").strip(),
                    norm_site, str(target_url or "").strip()[:500],
                    str(stage).strip(), str(mode or "creator_manage_ocr").strip(),
                    float(due_ts), now, now,
                ),
            )
            self.conn.commit()
            row = self.conn.execute(
                "SELECT * FROM verification_jobs WHERE interaction_id=? AND stage=?",
                (int(interaction_id), str(stage).strip()),
            ).fetchone()
        return self._hydrate_verification_job(row)

    def list_due_verification_jobs(
        self,
        now_ts: float | None = None,
        *,
        tenant_id: str | None = None,
        profile: str = "",
        site: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        ts = time.time() if now_ts is None else float(now_ts)
        clauses = ["status='pending'", "due_ts <= ?"]
        args: list[Any] = [ts]
        if tenant_id is not None:
            clauses.append("tenant_id=?")
            args.append(str(tenant_id))
        if profile:
            clauses.append("profile=?")
            args.append(str(profile).strip())
        if site:
            clauses.append("site=?")
            args.append(normalize_site_domain(site) or str(site).strip().lower())
        args.append(max(1, min(200, int(limit))))
        with self._read_ctx() as rc:
            rows = rc.execute(
                f"SELECT * FROM verification_jobs WHERE {' AND '.join(clauses)} ORDER BY due_ts ASC, id ASC LIMIT ?",
                args,
            ).fetchall()
            return [self._hydrate_verification_job(r) for r in rows]

    def claim_verification_job(
        self,
        job_id: int,
        *,
        tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        now = _now()
        where = "id=? AND status='pending'"
        args: list[Any] = [now, int(job_id)]
        if tenant_id is not None:
            where += " AND tenant_id=?"
            args.append(str(tenant_id))
        with self._lock:
            cur = self.conn.execute(
                f"UPDATE verification_jobs SET status='running', attempts=attempts+1, updated_at=? WHERE {where}",
                args,
            )
            self.conn.commit()
            if cur.rowcount != 1:
                return None
            row = self.conn.execute("SELECT * FROM verification_jobs WHERE id=?", (int(job_id),)).fetchone()
            return self._hydrate_verification_job(row) if row else None

    def finish_verification_job(
        self,
        job_id: int,
        *,
        tenant_id: str | None = None,
        status: str = "done",
        result: dict[str, Any] | None = None,
        last_error: str = "",
    ) -> dict[str, Any] | None:
        now = _now()
        where = "id=?"
        args: list[Any] = [
            str(status or "done")[:32],
            json.dumps(result or {}, ensure_ascii=False),
            str(last_error or "")[:500],
            now,
            int(job_id),
        ]
        if tenant_id is not None:
            where += " AND tenant_id=?"
            args.append(str(tenant_id))
        with self._lock:
            cur = self.conn.execute(
                f"UPDATE verification_jobs SET status=?, result_json=?, last_error=?, updated_at=? WHERE {where}",
                args,
            )
            self.conn.commit()
            if cur.rowcount == 0:
                return None
            row = self.conn.execute("SELECT * FROM verification_jobs WHERE id=?", (int(job_id),)).fetchone()
            return self._hydrate_verification_job(row) if row else None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
        to_close: list[sqlite3.Connection] = []
        while True:
            try:
                rc = self._read_pool.get_nowait()
                to_close.append(rc)
            except queue.Empty:
                break
        with self._read_conns_lock:
            to_close.extend(self._read_conns)
            self._read_conns.clear()
            self._direct_ro_conn = None
        seen_ids: set[int] = set()
        for rc in to_close:
            if id(rc) in seen_ids:
                continue
            seen_ids.add(id(rc))
            try:
                rc.close()
            except sqlite3.Error:
                pass
