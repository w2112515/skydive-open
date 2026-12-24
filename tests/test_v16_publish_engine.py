"""Comprehensive v1.6 unit & integration tests for TaskStore migrations, site packs, and publish_engine."""
from __future__ import annotations

import random
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.publish_engine import (
    _resolve_tz,
    _wall_clock_to_utc_dt,
    build_publish_node_task_goal,
    compute_request_hash,
    default_slot_rules_for_site,
    execute_due_publish_tick,
    extract_hashtags,
    extract_urls,
    list_platform_capabilities,
    preflight_publish_group,
    resolve_next_open_slots,
    resolve_publisher_route,
    run_publish_group_action,
    split_outlinks_to_self_reply,
    split_topics_from_body,
    x_weighted_length,
)
from sky.site_packs import SitePackRegistry
from sky.tasks import TaskStore

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]


class _FakeDirectPublisher:
    def __init__(self, *, mode: str = "ok", token: str = "tok_123") -> None:
        self.mode = mode
        self.calls: list[dict[str, Any]] = []
        self.token_resolver = lambda tid, site, acc: token

    def publish(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(dict(kwargs))
        if self.mode == "timeout":
            raise TimeoutError("gateway timed out after socket send")
        if self.mode == "auth":
            raise PermissionError("oauth_token_expired")
        return {
            "ok": True,
            "mode": "direct_api",
            "response": {"data": {"id": f"190000000000{len(self.calls)}"}},
        }


class _FakeEngine:
    def __init__(self, store: TaskStore, direct_publisher: Any = None) -> None:
        self.store = store
        self.direct_publisher = direct_publisher
        self.site_pack_registry = SitePackRegistry()


# ---------------------------------------------------------------------------
# 1. Schema, Additive Columns, Backfill & Default Upgrades
# ---------------------------------------------------------------------------

def test_v16_schema_tables_columns_and_legacy_migration(tmp_path: Path):
    db_path = tmp_path / "legacy_v15.db"
    c = sqlite3.connect(str(db_path))
    c.executescript(
        """
        CREATE TABLE tenants (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, api_key_hash TEXT NOT NULL UNIQUE,
          last_claimed_at REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL
        );
        CREATE TABLE account_roster (
          tenant_id TEXT NOT NULL, profile TEXT NOT NULL, site TEXT NOT NULL DEFAULT '',
          handle TEXT NOT NULL DEFAULT '', mailbox_ref TEXT NOT NULL DEFAULT '',
          proxy_group TEXT NOT NULL DEFAULT 'direct', os_fingerprint TEXT NOT NULL DEFAULT 'macos',
          viewport_bucket TEXT NOT NULL DEFAULT '1366x768', stage TEXT NOT NULL DEFAULT 'provisioned',
          notes TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
          PRIMARY KEY(tenant_id, profile)
        );
        CREATE TABLE leads (
          id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id TEXT NOT NULL DEFAULT 'default',
          site TEXT NOT NULL, source_url TEXT NOT NULL DEFAULT '', target_key TEXT NOT NULL DEFAULT '',
          author_handle TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
          snippet TEXT NOT NULL DEFAULT '', intent_score INTEGER NOT NULL DEFAULT 0,
          promo_allowed INTEGER NOT NULL DEFAULT 0, stage TEXT NOT NULL DEFAULT 'new',
          actor_origin TEXT NOT NULL DEFAULT 'AGENT', assigned_profile TEXT NOT NULL DEFAULT '',
          custom_fields_json TEXT NOT NULL DEFAULT '{}', created_ts REAL NOT NULL,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          UNIQUE(tenant_id, site, target_key)
        );
        CREATE TABLE interaction_ledger (
          id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id TEXT NOT NULL DEFAULT 'default',
          profile TEXT NOT NULL, site TEXT NOT NULL DEFAULT '', task_id INTEGER,
          action_kind TEXT NOT NULL DEFAULT 'reply', target_key TEXT NOT NULL DEFAULT '',
          target_url TEXT NOT NULL DEFAULT '', reply_text TEXT NOT NULL DEFAULT '',
          post_group_id TEXT NOT NULL DEFAULT '', parent_id INTEGER, delay_s INTEGER NOT NULL DEFAULT 0,
          live_status TEXT NOT NULL DEFAULT 'submitted', metrics_json TEXT NOT NULL DEFAULT '{}',
          media_sha256 TEXT NOT NULL DEFAULT '', created_ts REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL
        );
        CREATE TABLE missions (
          id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id TEXT NOT NULL DEFAULT 'default',
          profile TEXT NOT NULL, site TEXT NOT NULL DEFAULT '', goal TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'active', interval_min_s INTEGER NOT NULL DEFAULT 1500,
          interval_max_s INTEGER NOT NULL DEFAULT 2700, active_hour_start INTEGER NOT NULL DEFAULT 8,
          active_hour_end INTEGER NOT NULL DEFAULT 23, timezone_id TEXT NOT NULL DEFAULT 'UTC',
          max_steps_per_pulse INTEGER NOT NULL DEFAULT 15, cursor_dhash TEXT, cursor_summary TEXT,
          pulses_run INTEGER NOT NULL DEFAULT 0, next_wake_at REAL NOT NULL,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO interaction_ledger(tenant_id, profile, site, post_group_id, created_ts, created_at)
        VALUES ('t1', 'p1', 'x.com', 'legacy_pg_01', 100.0, '2026-12-01T00:00:00+00:00');
        """
    )
    c.commit()
    c.close()

    store = TaskStore(db_path)
    store._migrate_schema()  # 100% idempotent

    tables = {r[0] for r in store.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for tbl in (
        "publish_slot_rules",
        "publish_groups",
        "publish_nodes",
        "publish_idempotency_keys",
        "publish_attempts_log",
        "media_assets",
        "pulse_runs",
        "watchlists",
        "account_rate_events",
        "verification_jobs",
        "account_groups",
    ):
        assert tbl in tables, f"missing table {tbl}"

    idxs = {r[0] for r in store.conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "idx_leads_author" in idxs
    assert "idx_pub_groups_slot_active" in idxs
    assert "idx_pub_groups_flow_target" in idxs

    # Backfill check: legacy post_group_id synced -> publish_group_id
    row = store.conn.execute("SELECT post_group_id, publish_group_id FROM interaction_ledger LIMIT 1").fetchone()
    assert row["post_group_id"] == "legacy_pg_01"
    assert row["publish_group_id"] == "legacy_pg_01"

    # New mission default max_steps_per_pulse == 28
    mid = store.create_mission(tenant_id="t1", profile="p1", goal="Scout", site="x.com")
    m = store.get_mission(mid, tenant_id="t1")
    assert m is not None and m["max_steps_per_pulse"] == 28
    assert m["mission_mode"] == "radar_scout"

    # Fresh DB schema default check
    mem = TaskStore(":memory:")
    schema_cols = {r[1]: r[4] for r in mem.conn.execute("PRAGMA table_info(missions)")}
    assert str(schema_cols["max_steps_per_pulse"]) == "28"
    mem.close()
    store.close()


# ---------------------------------------------------------------------------
# 2. X Weighted Length v3, URL/Hashtag Extraction & Outlink Split
# ---------------------------------------------------------------------------

def test_x_weighted_length_v3_and_topic_extraction():
    assert x_weighted_length("") == 0
    assert x_weighted_length("hello") == 5
    long_url = "https://www.sec.gov/Archives/edgar/data/0000320193/000032019325000079/aapl-20250927.htm"
    assert x_weighted_length(long_url) == 23
    assert x_weighted_length(f"Read {long_url}!") == 5 + 23 + 1
    assert x_weighted_length("你好") == 4
    assert x_weighted_length("🔥") == 2
    assert x_weighted_length("❤️") == 2
    assert x_weighted_length("🇺🇸") == 2
    assert x_weighted_length("👨‍👩‍👧‍👦") == 2
    # Email is NOT counted as a 23-char URL
    assert x_weighted_length("hi bob@example.com") == len("hi bob@example.com")
    # Bare domain counts as 23
    assert x_weighted_length("check sec.gov/edgar now") == 6 + 23 + 4

    tags = extract_hashtags("Launch #AI #Growth #ai https://example.com/a#frag #123 #效率工具")
    assert tags == ["AI", "Growth", "效率工具"]
    t_out, clean = split_topics_from_body("Hello world #AI #Growth\nKeep this.")
    assert t_out == ["AI", "Growth"]
    assert "#AI" not in clean and "Hello world" in clean and "Keep this." in clean
    assert extract_urls("See https://example.com/test, and https://foo.bar/x.") == [
        "https://example.com/test",
        "https://foo.bar/x",
    ]


def test_split_outlinks_to_self_reply_and_preflight_x():
    store = TaskStore(":memory:")
    nodes = [
        {"node_kind": "root", "content_text": "Apple filings show cash jump: https://www.sec.gov/edgar/123 #stocks #ai #fin #x #y"},
    ]
    report = preflight_publish_group(
        store,
        tenant_id="t1",
        profile="x_main",
        site="x.com",
        nodes=nodes,
        platform_settings={"block_main_post_outlink": True},
    )
    assert report["publishable"] is False
    codes = {b["code"] for b in report["hard_blockers"]}
    assert "main_post_outlink_blocked" in codes
    assert "x_hashtag_stuffing" in codes
    preview = report["auto_split_preview"]
    assert preview is not None and preview["changed"] is True
    assert "https://www.sec.gov/edgar/123" not in preview["nodes"][0]["content_text"]
    assert preview["nodes"][1]["node_kind"] == "delayed_self_reply"
    assert preview["nodes"][1]["delay_s"] == 60
    assert "https://www.sec.gov/edgar/123" in preview["nodes"][1]["content_text"]

    # Idempotent merge into existing delayed_self_reply
    merged = split_outlinks_to_self_reply(
        [
            {"node_kind": "root", "content_text": "Check https://a.com/1"},
            {"node_kind": "delayed_self_reply", "delay_s": 90, "content_text": "Thread ref: {{root.release_url}}"},
        ]
    )
    assert len(merged["nodes"]) == 2
    assert "https://a.com/1" in merged["nodes"][1]["content_text"]
    assert "{{root.release_url}}" in merged["nodes"][1]["content_text"]

    # Deferred placeholder allowed on child node, blocked on root node; secret leak blocked
    r_child_ok = preflight_publish_group(
        store,
        tenant_id="t1",
        profile="x_main",
        site="x.com",
        nodes=[
            {"node_kind": "root", "content_text": "Clean observation with zero links."},
            {"node_kind": "delayed_self_reply", "delay_s": 60, "content_text": "Link back: {{root.release_url}}"},
        ],
    )
    assert r_child_ok["publishable"] is True

    r_bad = preflight_publish_group(
        store,
        tenant_id="t1",
        profile="x_main",
        site="x.com",
        nodes=[
            {
                "node_kind": "root",
                "content_text": "Oops sk-1234567890abcdefghijklmnop {{bad}}",
                "media_paths": [
                    {"filename": "a.png", "mime_type": "image/png", "width": 1000, "height": 1000},
                    {"filename": "v.mp4", "mime_type": "video/mp4", "width": 1080, "height": 1920, "duration_s": 160},
                ],
            }
        ],
    )
    bad_codes = {b["code"] for b in r_bad["hard_blockers"]}
    assert {
        "secret_leak_detected",
        "unresolved_placeholder",
        "x_mixed_media_forbidden",
        "x_video_duration_exceeded",
    }.issubset(bad_codes)
    store.close()


# ---------------------------------------------------------------------------
# 3. All 8 Site Packs + Multi-Platform Preflight + YouTube Fallback
# ---------------------------------------------------------------------------

def test_preflight_all_site_packs_and_youtube_browser_fallback():
    reg = SitePackRegistry()
    sites = set(reg.list_sites())
    assert {
        "x.com",
        "xiaohongshu.com",
        "douyin.com",
        "channels.weixin.qq.com",
        "bilibili.com",
        "tiktok.com",
        "youtube.com",
        "kuaishou.com",
    }.issubset(sites)

    caps = {c["site"]: c for c in list_platform_capabilities(reg)}
    assert caps["x.com"]["unit"] == "x_weighted_v3"
    assert caps["youtube.com"]["unaudited_api_locks_private"] is True
    assert caps["youtube.com"]["recommended_publisher_mode"] == "browser"
    assert caps["xiaohongshu.com"]["max_title_len"] == 20
    assert "SITE-PACK x.com v2026.12.2" in reg.get_prompt_block("t1", "x.com")

    store = TaskStore(":memory:")
    store.upsert_roster_account(tenant_id="t1", profile="yt_1", site="youtube.com")

    # Unaudited YouTube MUST fall back to `browser` even if OAuth token is present
    assert resolve_publisher_route(
        store, tenant_id="t1", profile="yt_1", site="youtube.com",
        group_route="auto", has_oauth_token=True, youtube_audited=False,
    ) == "browser"
    assert resolve_publisher_route(
        store, tenant_id="t1", profile="yt_1", site="youtube.com",
        group_route="auto", has_oauth_token=True, youtube_audited=True,
    ) == "direct_api"
    # CN sites ALWAYS route to `browser`
    assert resolve_publisher_route(
        store, tenant_id="t1", profile="xhs_1", site="xiaohongshu.com",
        group_route="direct_api", has_oauth_token=True,
    ) == "browser"

    # Xiaohongshu hard constraints + SHA-256 same-platform duplicate lock
    store.record_interaction(
        tenant_id="t1", profile="xhs_other", site="xiaohongshu.com", media_sha256="aaa111bbb222"
    )
    r_xhs = preflight_publish_group(
        store,
        tenant_id="t1",
        profile="xhs_1",
        site="xiaohongshu.com",
        title="超长标题超过二十个字符上限了需要被拦截检查!",
        nodes=[{"node_kind": "root", "content_text": "加微信领取 https://evil.com", "media_paths": [{"filename": "v.mp4", "sha256": "aaa111bbb222"}]}],
    )
    xhs_codes = {b["code"] for b in r_xhs["hard_blockers"]}
    assert {"xhs_title_length", "cn_diversion_or_outlink_forbidden", "same_platform_video_duplicate"}.issubset(xhs_codes)

    # Weixin Channels short title punctuation & video required
    r_wx = preflight_publish_group(
        store,
        tenant_id="t1",
        profile="wx_1",
        site="channels.weixin.qq.com",
        title="短标题#坏符号!",
        nodes=[{"node_kind": "root", "content_text": "测试正文"}],
    )
    wx_codes = {b["code"] for b in r_wx["hard_blockers"]}
    assert {"weixin_short_title_chars", "weixin_video_required"}.issubset(wx_codes)

    # Bilibili tags limit + YouTube unaudited warning + LinkedIn reply media forbid
    r_bili = preflight_publish_group(
        store,
        tenant_id="t1",
        profile="bili_1",
        site="bilibili.com",
        title="x" * 85,
        platform_settings={"tags": [f"tag{i}" for i in range(11)]},
        nodes=[{"node_kind": "root", "content_text": "desc", "media_paths": [{"filename": "v.mp4"}]}],
    )
    assert {"bilibili_title_length", "bilibili_tags_count"}.issubset({b["code"] for b in r_bili["hard_blockers"]})

    r_yt = preflight_publish_group(
        store,
        tenant_id="t1",
        profile="yt_1",
        site="youtube.com",
        platform_settings={"tags": ["a" * 510]},
        nodes=[{"node_kind": "root", "content_text": "desc", "media_paths": [{"filename": "v.mp4"}]}],
    )
    assert "youtube_tags_length" in {b["code"] for b in r_yt["hard_blockers"]}
    assert "youtube_unaudited_api_private_lock" in {w["code"] for w in r_yt["warnings"]}

    r_li = preflight_publish_group(
        store,
        tenant_id="t1",
        profile="li_1",
        site="linkedin.com",
        nodes=[
            {"node_kind": "root", "content_text": "Insightful post."},
            {"node_kind": "delayed_self_reply", "delay_s": 60, "content_text": "Ref", "media_paths": [{"filename": "a.png"}]},
        ],
    )
    assert "linkedin_reply_media_forbidden" in {b["code"] for b in r_li["hard_blockers"]}

    # Media asset max_use_count enforcement
    asset = store.create_media_asset(tenant_id="t1", filename="c.png", rel_path="assets/c.png", max_use_count=1)
    store.increment_media_use_count(asset["media_id"], tenant_id="t1")
    r_reuse = preflight_publish_group(
        store,
        tenant_id="t1",
        profile="x_1",
        site="x.com",
        nodes=[{"node_kind": "root", "content_text": "hi", "media_paths": [{"media_id": asset["media_id"], "filename": "c.png"}]}],
    )
    assert "media_max_use_exceeded" in {b["code"] for b in r_reuse["hard_blockers"]}
    store.close()


# ---------------------------------------------------------------------------
# 4. DST-Safe Golden Slots, Collision Lock & Anti-Volley Staggering
# ---------------------------------------------------------------------------

def test_dst_safe_golden_slots_and_anti_volley():
    assert default_slot_rules_for_site("x.com")["template"] == "x_us_east_growth"
    assert default_slot_rules_for_site("xiaohongshu.com")["template"] == "cn_evening_prime"

    ny, ny_name = _resolve_tz("America/New_York")
    assert ny_name == "America/New_York"
    # Spring-forward nonexistent hour 2026-03-08 02:30 -> pushed to 03:30 EDT (-04:00)
    gap_dt = _wall_clock_to_utc_dt(datetime(2026, 3, 8).date(), 2, 30, ny)
    assert gap_dt.hour == 3 and gap_dt.minute == 30 and gap_dt.utcoffset().total_seconds() == -4 * 3600
    # Autumn fall-back overlap hour 2026-11-01 01:30 -> fold=0 picks EDT (-04:00)
    fold_dt = _wall_clock_to_utc_dt(datetime(2026, 11, 1).date(), 1, 30, ny)
    assert fold_dt.fold == 0 and fold_dt.utcoffset().total_seconds() == -4 * 3600

    store = TaskStore(":memory:")
    rules = default_slot_rules_for_site("x.com", tz_id="America/New_York")["rules"]
    store.replace_publish_slot_rules("t1", "x_a", rules, site="x.com", timezone_id="America/New_York")
    store.replace_publish_slot_rules("t1", "x_b", rules, site="x.com", timezone_id="America/New_York")

    # Saturday before US spring-forward DST (2026-03-07 15:00 UTC)
    now_ts = datetime(2026, 3, 7, 15, 0, tzinfo=timezone.utc).timestamp()
    slots_a = resolve_next_open_slots(
        store, tenant_id="t1", profile="x_a", site="x.com", count=4,
        min_lead_s=120, min_site_gap_s=240, now_ts=now_ts, rng=random.Random(7),
    )
    assert len(slots_a) == 4
    assert all(s["timezone_id"] == "America/New_York" for s in slots_a)
    # Book slot 0 (even with jitter!) and verify next resolve skips that exact slot_key
    store.create_publish_group(
        tenant_id="t1",
        profile="x_a",
        site="x.com",
        status="scheduled",
        scheduled_at_ts=slots_a[0]["scheduled_at_ts"],
        slot_key=slots_a[0]["slot_key"],
        nodes=[{"node_kind": "root", "content_text": "booked post"}],
    )
    with pytest.raises(ValueError, match="slot_key_already_occupied"):
        store.create_publish_group(
            tenant_id="t1",
            profile="x_a",
            site="x.com",
            status="scheduled",
            scheduled_at_ts=slots_a[0]["scheduled_at_ts"] + 30,
            slot_key=slots_a[0]["slot_key"],
            nodes=[{"node_kind": "root", "content_text": "collision post"}],
        )

    slots_a2 = resolve_next_open_slots(
        store, tenant_id="t1", profile="x_a", site="x.com", count=2,
        min_lead_s=120, min_site_gap_s=240, now_ts=now_ts, rng=random.Random(7),
    )
    assert slots_a2[0]["slot_key"] != slots_a[0]["slot_key"]

    # Anti-volley: account x_b on same tenant+site MUST stay >=240s apart from x_a's booked slot!
    slots_b = resolve_next_open_slots(
        store, tenant_id="t1", profile="x_b", site="x.com", count=1,
        min_lead_s=120, min_site_gap_s=240, now_ts=now_ts, rng=random.Random(7),
    )
    assert abs(slots_b[0]["scheduled_at_ts"] - slots_a[0]["scheduled_at_ts"]) >= 240.0
    store.close()


# ---------------------------------------------------------------------------
# 5. Partial Resume, Immutable Published Root, Unconfirmed & Warm/Cold Delay
# ---------------------------------------------------------------------------

def test_partial_resume_skips_published_root_and_protects_immutable_nodes():
    store = TaskStore(":memory:")
    engine = _FakeEngine(store)
    t0 = 1_760_000_000.0
    grp = store.create_publish_group(
        tenant_id="t1",
        profile="x_1",
        site="x.com",
        status="scheduled",
        scheduled_at_ts=t0,
        nodes=[
            {"node_kind": "root", "content_text": "Root observation"},
            {"node_kind": "delayed_self_reply", "reply_anchor": "root", "delay_s": 60, "delay_jitter_s": 0, "content_text": "Source for {{root.release_url}}"},
        ],
    )
    gid = grp["group_id"]
    root_nid = grp["nodes"][0]["node_id"]
    child_nid = grp["nodes"][1]["node_id"]

    # Tick 1 dispatches root browser task (max_attempts=1)
    tick1 = execute_due_publish_tick(engine, now_ts=t0 + 10)
    assert len(tick1["dispatched"]) == 1
    root_tid = tick1["dispatched"][0]["task_id"]
    root_task = store.get(root_tid, tenant_id="t1")
    assert root_task is not None and '"max_attempts": 1' in str(root_task["params_json"])

    # Finish root task successfully -> releases delayed child (`waiting_delay`, `not_before_ts = +60s`)
    store.finish(root_tid, "done", "ok", result={"release_id": "111", "release_url": "https://x.com/u/status/111"})
    tick2 = execute_due_publish_tick(engine, now_ts=t0 + 20)
    assert tick2["reconciled"][0]["status"] == "published"

    grp_mid = store.get_publish_group(gid, tenant_id="t1")
    assert grp_mid is not None and grp_mid["status"] == "waiting_child"
    assert grp_mid["nodes"][0]["status"] == "published"
    assert grp_mid["nodes"][1]["status"] == "waiting_delay"
    # Root created interaction_ledger (synced post_group_id/publish_group_id) + verification_jobs
    tel = store.list_interactions_telemetry("t1", site="x.com")
    assert len(tel) == 1 and tel[0]["publish_group_id"] == gid and tel[0]["post_group_id"] == gid
    vjobs = store.list_due_verification_jobs(now_ts=t0 + 100_000, tenant_id="t1")
    assert len(vjobs) >= 2

    # Immutable root protection
    with pytest.raises(PermissionError, match="cannot_modify_published_node"):
        store.update_publish_group(
            gid, tenant_id="t1",
            nodes=[{"node_id": root_nid, "content_text": "MUTATED"}],
        )
    with pytest.raises(PermissionError, match="cannot_delete_published_node"):
        store.update_publish_group(gid, tenant_id="t1", nodes=[{"node_id": child_nid, "content_text": "Only child"}])

    # Before +60s elapses, child must NOT dispatch
    tick_early = execute_due_publish_tick(engine, now_ts=t0 + 50)
    assert tick_early["dispatched"] == []

    # After +60s elapses, child cold-wakes straight to parent.release_url with placeholder rendered!
    tick3 = execute_due_publish_tick(engine, now_ts=t0 + 90)
    assert len(tick3["dispatched"]) == 1
    assert tick3["dispatched"][0]["delay_mode"] == "cold_wake"
    assert tick3["dispatched"][0]["start_url"] == "https://x.com/u/status/111"
    child_tid = tick3["dispatched"][0]["task_id"]
    child_task = store.get(child_tid, tenant_id="t1")
    assert "Source for https://x.com/u/status/111" in str(child_task["goal"])

    # Simulate pre-submit failure (no click step!) -> group becomes `partial`, root stays `published`
    store.finish(child_tid, "failed", "login wall detected")
    tick4 = execute_due_publish_tick(engine, now_ts=t0 + 100)
    assert tick4["reconciled"][0]["status"] == "failed"
    grp_partial = store.get_publish_group(gid, tenant_id="t1")
    assert grp_partial["status"] == "partial"
    assert grp_partial["nodes"][0]["status"] == "published"

    # `resume_failed` strictly skips published root and retries ONLY failed child!
    res = run_publish_group_action(engine, "t1", gid, "resume_failed", now_ts=t0 + 110)
    assert res["ok"] is True
    assert res["resumed_node_id"] == child_nid
    assert root_nid in res["skipped_published_nodes"]
    retry_tid = res["task_id"]
    assert retry_tid != root_tid
    store.finish(retry_tid, "done", "ok", result={"release_id": "222", "release_url": "https://x.com/u/status/222"})
    execute_due_publish_tick(engine, now_ts=t0 + 120)

    grp_done = store.get_publish_group(gid, tenant_id="t1")
    assert grp_done["status"] == "published"
    assert all(n["status"] == "published" for n in grp_done["nodes"])
    store.close()


def test_zero_double_post_unconfirmed_warm_delay_and_missed_reanchor():
    store = TaskStore(":memory:")
    t0 = 1_760_000_000.0

    # 1. Direct API timeout after arming -> `unconfirmed` (NO auto-retry!)
    dp_timeout = _FakeDirectPublisher(mode="timeout")
    eng_api = _FakeEngine(store, direct_publisher=dp_timeout)
    g1 = store.create_publish_group(
        tenant_id="t1", profile="x_api", site="x.com", status="scheduled", scheduled_at_ts=t0,
        nodes=[{"node_kind": "root", "content_text": "Direct API timeout test"}],
    )
    execute_due_publish_tick(eng_api, now_ts=t0 + 5)
    assert len(dp_timeout.calls) == 1
    g1_after = store.get_publish_group(g1["group_id"], tenant_id="t1")
    assert g1_after["status"] == "unconfirmed"
    assert g1_after["nodes"][0]["status"] == "unconfirmed"
    assert g1_after["nodes"][0]["armed_at_ts"] is not None

    # Subsequent tick MUST NOT re-fire `unconfirmed`
    execute_due_publish_tick(eng_api, now_ts=t0 + 60)
    assert len(dp_timeout.calls) == 1

    # `resume_failed` refuses `unconfirmed`
    blocked_res = run_publish_group_action(eng_api, "t1", g1["group_id"], "resume_failed", now_ts=t0 + 65)
    assert blocked_res["ok"] is False and blocked_res["error"] == "unconfirmed_requires_explicit_check"

    # Explicit operator confirmation marks published without double posting
    conf_res = run_publish_group_action(
        eng_api, "t1", g1["group_id"], "mark_confirmed_published",
        release_url="https://x.com/u/status/999", release_id="999", now_ts=t0 + 70,
    )
    assert conf_res["ok"] is True and conf_res["group"]["status"] == "published"
    assert len(dp_timeout.calls) == 1

    # 2. Browser crash AFTER click step -> `unconfirmed`
    eng_br = _FakeEngine(store)
    g_br = store.create_publish_group(
        tenant_id="t1", profile="x_br", site="x.com", status="scheduled", scheduled_at_ts=t0,
        nodes=[
            {"node_kind": "root", "content_text": "Browser click crash test"},
            {"node_kind": "delayed_self_reply", "delay_s": 30, "content_text": "Warm reply"},
        ],
    )
    d_br = execute_due_publish_tick(eng_br, now_ts=t0 + 5)["dispatched"]
    br_tid = next(x["task_id"] for x in d_br if x["group_id"] == g_br["group_id"])
    store.add_step(br_tid, 1, {"type": "click", "target": "Post button"})
    store.finish(br_tid, "failed", "socket disconnected")
    execute_due_publish_tick(eng_br, now_ts=t0 + 10)
    assert store.get_publish_group(g_br["group_id"], tenant_id="t1")["status"] == "unconfirmed"

    # Check warm_reuse goal tag for delay_s <= 45
    compiled_warm = build_publish_node_task_goal(g_br, g_br["nodes"][1], parent_release_url="https://x.com/u/status/5")
    assert compiled_warm["delay_mode"] == "warm_reuse"

    # 3. Missed one-shot (>7200s) vs repeating evergreen reanchor
    g_miss = store.create_publish_group(
        tenant_id="t1", profile="x_m", site="x.com", status="scheduled", scheduled_at_ts=t0 - 10_000,
        nodes=[{"node_kind": "root", "content_text": "Stale one-shot"}],
    )
    g_rep = store.create_publish_group(
        tenant_id="t1", profile="x_r", site="x.com", status="scheduled", scheduled_at_ts=t0 - 10 * 86400,
        repeat_interval_days=3, repeat_anchor_ts=t0 - 10 * 86400, evergreen_pool=True,
        nodes=[{"node_kind": "root", "content_text": "Evergreen repeating"}],
    )
    t_res = execute_due_publish_tick(eng_br, now_ts=t0)
    assert g_miss["group_id"] in t_res["missed_groups"]
    assert g_rep["group_id"] in t_res["reanchored_groups"]
    assert store.get_publish_group(g_rep["group_id"], tenant_id="t1")["scheduled_at_ts"] > t0
    store.close()


# ---------------------------------------------------------------------------
# 6. Idempotency Keys & flow_id Fan-Out Deduplication
# ---------------------------------------------------------------------------

def test_idempotency_keys_24h_replay_conflict_and_stale_lease():
    store = TaskStore(":memory:")
    h1 = compute_request_hash({"title": "A", "nodes": ["hi"]})
    h2 = compute_request_hash({"title": "B", "nodes": ["hi"]})

    r1 = store.check_or_reserve_idempotency_key("t1:publish", "k1", h1, now_ts=1000.0)
    assert r1["state"] == "reserved"
    # Concurrent identical call while lease active -> in_flight
    r_inflight = store.check_or_reserve_idempotency_key("t1:publish", "k1", h1, now_ts=1010.0)
    assert r_inflight["state"] == "in_flight"
    # Different payload -> 409 conflict
    r_conf = store.check_or_reserve_idempotency_key("t1:publish", "k1", h2, now_ts=1010.0)
    assert r_conf["state"] == "conflict"
    # Stale lease reclaimed after 600s crash
    r_reclaim = store.check_or_reserve_idempotency_key("t1:publish", "k1", h1, now_ts=1700.0)
    assert r_reclaim["state"] == "reserved" and r_reclaim.get("reclaimed") is True

    store.finalize_idempotency_key("t1:publish", "k1", response_status=201, response_body={"group_id": "pg_x"}, now_ts=1701.0)
    r_replay = store.check_or_reserve_idempotency_key("t1:publish", "k1", h1, now_ts=1800.0)
    assert r_replay["state"] == "replay"
    assert r_replay["response_status"] == 201
    assert r_replay["response"] == {"group_id": "pg_x"}

    # Flow fan-out idempotency
    g_a = store.create_publish_group(
        tenant_id="t1", flow_id="fl_1", profile="p1", site="x.com",
        nodes=[{"node_kind": "root", "content_text": "Hello"}],
    )
    g_b = store.create_publish_group(
        tenant_id="t1", flow_id="fl_1", profile="p1", site="x.com",
        nodes=[{"node_kind": "root", "content_text": "Hello duplicate"}],
    )
    assert g_a["group_id"] == g_b["group_id"] and g_b.get("idempotent_replay") is True
    store.close()


# ---------------------------------------------------------------------------
# 7. Remaining v1.6 TaskStore Methods (Media, Pulses, Watchlists, Rate, Leads, Roster)
# ---------------------------------------------------------------------------

def test_taskstore_v16_crud_watchlists_pulse_runs_leads_rate_events_and_verif():
    store = TaskStore(":memory:")

    # Media asset path traversal guard
    with pytest.raises(PermissionError):
        store.create_media_asset(tenant_id="t1", filename="evil.png", rel_path="../secret.png")

    # Account groups & roster config update
    ag = store.upsert_account_group("t1", "US Growth", is_default=True, timezone_id="America/New_York")
    assert ag["is_default"] is True and len(store.list_account_groups("t1")) == 1
    store.upsert_roster_account(tenant_id="t1", profile="p_x", site="x.com")
    upd_r = store.update_roster_config(
        "t1", "p_x",
        proxy_url="http://user:pass@1.2.3.4:8080",
        timezone_id="America/New_York",
        warmup_tier="warming",
        daily_post_limit=2,
        daily_reply_limit=12,
        egress_risk={"risk_level": "low", "aligned": True},
        publisher_mode="browser",
        handle="@tester",
        group_id=ag["id"],
    )
    assert upd_r is not None and upd_r["warmup_tier"] == "warming"
    assert upd_r["daily_reply_limit"] == 12 and upd_r["egress_risk"]["aligned"] is True

    # Watchlists tier defaults & CRUD
    w1 = store.create_watchlist(tenant_id="t1", site="x.com", tier="tier1_sniper", label="Tier 1", target_url="https://x.com/i/lists/1")
    w3 = store.create_watchlist(tenant_id="t1", site="x.com", tier="tier3_keyword", label="Tier 3", keywords=["sec edgar"])
    assert w1["max_age_min"] == 20 and w1["author_cooldown_hours"] == 24
    assert w3["max_age_min"] == 1440 and w3["author_cooldown_hours"] == 336
    assert store.update_watchlist(w1["id"], tenant_id="t1", baseline_done=True)["baseline_done"] is True
    assert store.delete_watchlist(w3["id"], tenant_id="t1") is True

    # Pulse runs & mission config/meta updates
    mid = store.create_mission(tenant_id="t1", profile="p_x", goal="Radar", site="x.com", watchlist_id=w1["id"])
    assert store.update_mission_config(mid, tenant_id="t1", max_steps_per_pulse=32)["max_steps_per_pulse"] == 32
    pr = store.create_pulse_run(tenant_id="t1", mission_id=mid, profile="p_x", site="x.com")
    pr_done = store.finish_pulse_run(pr["id"], tenant_id="t1", status="done", steps=14, leads_captured=2, billed_tokens=18000)
    assert pr_done["status"] == "done" and len(store.list_pulse_runs("t1", mission_id=mid)) == 1
    assert store.update_mission_status_meta(mid, tenant_id="t1", last_status="done", consecutive_failures=0)["last_status"] == "done"

    # Rate events & author cooldown
    now = time.time()
    store.record_rate_event(tenant_id="t1", profile="p_x", site="x.com", action_kind="reply", author_handle="@Alice", created_ts=now - 600)
    assert store.count_rate_events_since("t1", "p_x", "reply", now - 3600, site="x.com") == 1
    assert store.last_author_interaction_ts("t1", "p_x", "alice", site="x.com") is not None

    # Leads CRM + stage_history cap at 10
    lead = store.upsert_lead(
        tenant_id="t1", site="x.com", author_handle="@alice", title="Need SEC tool",
        intent_score=86, stage="reply_drafted", reply_draft="Check edgar", source_mission_id=mid,
        score_reasons=["R1_persona_match", "R3_seeking_solution"],
    )
    assert lead["reply_draft"] == "Check edgar" and len(lead["score_reasons"]) == 2
    for i in range(12):
        lead = store.update_lead_stage(lead["id"], "snoozed" if i % 2 == 0 else "reply_drafted", tenant_id="t1", note=f"n{i}")
    assert len(lead["stage_history"]) == 10
    assert store.get_lead(lead["id"], tenant_id="t1")["id"] == lead["id"]
    assert len(store.list_leads("t1", stage="reply_drafted", site="x.com")) == 1

    # Verification jobs CAS & interaction telemetry sync
    iid = store.record_interaction(tenant_id="t1", profile="p_x", site="x.com", action_kind="post", target_url="https://x.com/p/status/1")
    vj1 = store.enqueue_verification_job(tenant_id="t1", interaction_id=iid, profile="p_x", site="x.com", stage="T+2h_early_screen", due_ts=now - 5)
    vj_dup = store.enqueue_verification_job(tenant_id="t1", interaction_id=iid, profile="p_x", site="x.com", stage="T+2h_early_screen", due_ts=now - 5)
    assert vj1["id"] == vj_dup["id"]
    assert store.claim_verification_job(vj1["id"], tenant_id="t1")["status"] == "running"
    assert store.claim_verification_job(vj1["id"], tenant_id="t1") is None
    assert store.finish_verification_job(vj1["id"], tenant_id="t1", status="done", result={"views": 500})["status"] == "done"

    assert store.update_interaction_verification(
        iid, tenant_id="t1", live_status="verified_live", verify_stage="T+2h",
        metrics={"views": 500, "likes": 12, "bookmarks": 9, "replies": 4, "reposts": 3},
    )
    assert store.mark_interaction_winner(iid, True, tenant_id="t1")["winner_flag"] is True
    tel = store.list_interactions_telemetry("t1", winner_only=True)
    assert len(tel) == 1 and tel[0]["views_count"] == 500 and tel[0]["bookmarks_count"] == 9 and tel[0]["reposts_count"] == 3

    # Round 2 regression #1: `self_reply` normalizes to `delayed_self_reply` on create/update AND build_publish_node_task_goal
    grp_sr = store.create_publish_group(
        tenant_id="t1", profile="p_x", site="x.com",
        nodes=[
            {"node_kind": "root", "content_text": "Root post"},
            {"node_kind": "self_reply", "delay_s": 60, "content_text": "Self reply body"},
        ],
    )
    assert grp_sr["nodes"][1]["node_kind"] == "delayed_self_reply"
    grp_sr2 = store.update_publish_group(
        grp_sr["group_id"], tenant_id="t1",
        nodes=[
            {"node_id": grp_sr["nodes"][0]["node_id"], "node_kind": "root", "content_text": "Root post"},
            {"node_id": grp_sr["nodes"][1]["node_id"], "node_kind": "self_reply", "delay_s": 60, "content_text": "Edited self reply"},
        ],
    )
    assert grp_sr2 is not None and grp_sr2["nodes"][1]["node_kind"] == "delayed_self_reply"
    # Even a legacy raw `self_reply` dict MUST compile as a reply goal, never root post!
    compiled_legacy = build_publish_node_task_goal(
        grp_sr2,
        {"node_id": "pn_legacy", "seq_index": 1, "node_kind": "self_reply", "delay_s": 60, "content_text": "Legacy reply"},
        parent_release_url="https://x.com/u/status/123",
    )
    assert "Reply directly to that post" in compiled_legacy["goal"]
    assert compiled_legacy["task_params"]["node_kind"] == "delayed_self_reply"
    merged_sr = split_outlinks_to_self_reply([
        {"node_kind": "root", "content_text": "Read https://a.com/2"},
        {"node_kind": "self_reply", "delay_s": 60, "content_text": "Existing"},
    ])
    assert len(merged_sr["nodes"]) == 2 and merged_sr["nodes"][1]["node_kind"] == "delayed_self_reply"

    # Round 2 regression #2: canonical pending lead stages include new/captured/reply_drafted/drafted
    store.upsert_lead(tenant_id="t1", site="x.com", target_key="k_new", intent_score=80, stage="new")
    store.upsert_lead(tenant_id="t1", site="x.com", target_key="k_cap", intent_score=81, stage="captured")
    store.upsert_lead(tenant_id="t1", site="x.com", target_key="k_drf", intent_score=82, stage="drafted")
    cnts = store.count_leads_by_stage("t1")
    assert cnts["pending"] == 4  # reply_drafted (existing) + new + captured + drafted
    assert cnts["reply_drafted"] == 2
    assert len(store.list_leads("t1", stage="pending")) == 4
    assert len(store.list_leads("t1", stage="reply_drafted")) == 2

    # Round 2 regression #3: non-social chat browsing excluded from list_interactions_telemetry
    store.record_interaction(tenant_id="t1", profile="ws-default", site="httpbin.org", action_kind="share_link", target_url="https://httpbin.org/html")
    store.record_interaction(tenant_id="t1", profile="p_x", site="example.com", action_kind="share_link", target_url="https://example.com/")
    store.record_interaction(tenant_id="t1", profile="p_x", site="127.0.0.1", action_kind="share_link", target_url="http://127.0.0.1:8776/")
    tel_all = store.list_interactions_telemetry("t1")
    assert [t["id"] for t in tel_all] == [iid]
    assert len(store.list_interactions_telemetry("t1", include_internal=True)) == 4

    # Round 3 P0 #1 regression: strip `local_preview`, `data:` URIs, and >4096-char blobs from `media_paths_json`
    fat_media = [{
        "media_id": "ma_clean1",
        "url": "/api/v1/workspace/media/ma_clean1",
        "filename": "chart.png",
        "mime_type": "image/png",
        "width": 800,
        "height": 450,
        "size_bytes": 16235,
        "local_preview": "data:image/png;base64," + ("A" * 20000),
        "rel_path": "DATA:image/jpeg;base64," + ("B" * 500),
        "sha256": "c" * 4097,
        "unknown_extra": "drop_me",
    }]
    grp_clean = store.create_publish_group(
        tenant_id="t1", profile="p_x", site="x.com",
        nodes=[{"node_kind": "root", "content_text": "With chart", "media_paths": fat_media}],
    )
    raw_row = store.conn.execute(
        "SELECT media_paths_json FROM publish_nodes WHERE node_id=?",
        (grp_clean["nodes"][0]["node_id"],),
    ).fetchone()
    raw_json = str(raw_row["media_paths_json"])
    assert len(raw_json.encode("utf-8")) < 512
    assert "data:" not in raw_json.lower() and "local_preview" not in raw_json and "unknown_extra" not in raw_json
    kept = grp_clean["nodes"][0]["media_paths"][0]
    assert kept["media_id"] == "ma_clean1" and kept["url"] == "/api/v1/workspace/media/ma_clean1"
    assert kept["width"] == 800 and kept["height"] == 450 and "rel_path" not in kept and "sha256" not in kept

    # Also sanitized on update_publish_group
    grp_upd = store.update_publish_group(
        grp_clean["group_id"], tenant_id="t1",
        nodes=[{"node_id": grp_clean["nodes"][0]["node_id"], "node_kind": "root", "content_text": "Updated", "media_paths": fat_media}],
    )
    raw_upd = store.conn.execute(
        "SELECT media_paths_json FROM publish_nodes WHERE node_id=?",
        (grp_upd["nodes"][0]["node_id"],),
    ).fetchone()
    assert len(str(raw_upd["media_paths_json"]).encode("utf-8")) < 512
    assert "data:" not in str(raw_upd["media_paths_json"]).lower()
    store.close()
