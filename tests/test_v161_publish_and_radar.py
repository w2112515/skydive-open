"""v1.6.1 hardening tests for Publish Engine, Radar, and Egress (Worker C)."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.egress import EgressMeltdownError, preflight_egress_gate
from sky.publish_engine import (
    _extract_release_info,
    _has_submit_like_step,
    build_publish_node_task_goal,
    enqueue_node_verification_jobs,
    execute_due_publish_tick,
    run_publish_group_action,
)
from sky.radar import draft_sniper_reply_fallback, ingest_radar_candidates
from sky.site_packs import SitePackRegistry
from sky.tasks import TaskStore


class _FakeEngine:
    def __init__(self, store: TaskStore) -> None:
        self.store = store
        self.direct_publisher = None
        self.site_pack_registry = SitePackRegistry()


# ---------------------------------------------------------------------------
# 1. publish_now idempotency (zero double-post on concurrent/repeated clicks)
# ---------------------------------------------------------------------------

def test_publish_now_is_idempotent_while_inflight():
    store = TaskStore(":memory:")
    engine = _FakeEngine(store)
    t0 = 1_760_100_000.0
    try:
        grp = store.create_publish_group(
            tenant_id="t1",
            profile="x_idem",
            site="x.com",
            status="draft",
            nodes=[{"node_kind": "root", "content_text": "One shot only"}],
        )
        gid = grp["group_id"]
        nid = grp["nodes"][0]["node_id"]

        r1 = run_publish_group_action(engine, "t1", gid, "publish_now", now_ts=t0)
        assert r1["ok"] is True
        assert r1.get("already_inflight") is not True
        first_tid = r1["task_id"]
        assert first_tid is not None

        # Second click while `publishing` MUST NOT reset node to `queued` or enqueue a 2nd task
        r2 = run_publish_group_action(engine, "t1", gid, "publish_now", now_ts=t0 + 1)
        assert r2["ok"] is True
        assert r2["already_inflight"] is True
        assert r2["task_id"] == first_tid

        # Also check `armed` and `awaiting_rescue` states remain strictly idempotent
        for st in ("armed", "awaiting_rescue"):
            with store._lock:
                store.conn.execute("UPDATE publish_nodes SET status=? WHERE node_id=?", (st, nid))
                store.conn.commit()
            r_mid = run_publish_group_action(engine, "t1", gid, "publish_now", now_ts=t0 + 2)
            assert r_mid["ok"] is True
            assert r_mid["already_inflight"] is True
            assert r_mid["task_id"] == first_tid
            node_after = store.get_publish_group(gid, tenant_id="t1")["nodes"][0]
            assert node_after["status"] == st

        # Only ONE browser task ever enqueued
        with store._read_ctx() as rc:
            cnt = rc.execute("SELECT COUNT(*) FROM tasks WHERE tenant_id='t1'").fetchone()[0]
        assert cnt == 1
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 2. Empty parent release_url hard-blocks child reply (never falls back to home_url)
# ---------------------------------------------------------------------------

def test_child_node_blocked_when_parent_release_url_missing():
    store = TaskStore(":memory:")
    engine = _FakeEngine(store)
    t0 = 1_760_100_000.0
    try:
        grp = store.create_publish_group(
            tenant_id="t1",
            profile="x_parent",
            site="x.com",
            status="scheduled",
            scheduled_at_ts=t0,
            nodes=[
                {"node_kind": "root", "content_text": "Root post without URL capture"},
                {"node_kind": "delayed_self_reply", "reply_anchor": "root", "delay_s": 60, "delay_jitter_s": 0, "content_text": "Source link here"},
                {"node_kind": "thread_part", "reply_anchor": "previous", "delay_s": 60, "delay_jitter_s": 0, "content_text": "Follow-up part"},
            ],
        )
        gid = grp["group_id"]

        tick1 = execute_due_publish_tick(engine, now_ts=t0 + 5)
        assert len(tick1["dispatched"]) == 1
        root_tid = tick1["dispatched"][0]["task_id"]

        # Parent completes WITHOUT a verified release_url
        store.finish(root_tid, "done", "ok", result={"ok": True})
        tick2 = execute_due_publish_tick(engine, now_ts=t0 + 10)
        assert tick2["reconciled"][0]["status"] == "published"
        assert tick2["reconciled"][0]["release_url"] == ""

        # After delay elapses, child MUST fail with `parent_release_url_missing` and NOT enqueue any task
        tick3 = execute_due_publish_tick(engine, now_ts=t0 + 90)
        assert len(tick3["dispatched"]) == 1
        assert tick3["dispatched"][0]["status"] == "failed"
        assert tick3["dispatched"][0]["error_kind"] == "parent_release_url_missing"

        grp_after = store.get_publish_group(gid, tenant_id="t1")
        assert grp_after["status"] == "partial"
        assert grp_after["nodes"][0]["status"] == "published"
        assert grp_after["nodes"][1]["status"] == "failed"
        assert grp_after["nodes"][1]["error_kind"] == "parent_release_url_missing"
        assert grp_after["nodes"][1]["armed_at_ts"] is None
        assert grp_after["nodes"][2]["status"] == "skipped"

        # Confirm NO second browser task was ever created
        with store._read_ctx() as rc:
            cnt = rc.execute("SELECT COUNT(*) FROM tasks WHERE tenant_id='t1'").fetchone()[0]
        assert cnt == 1
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 3. Roster daily post quota hard gate on root dispatch
# ---------------------------------------------------------------------------

def test_root_post_deferred_when_roster_daily_quota_exhausted():
    store = TaskStore(":memory:")
    engine = _FakeEngine(store)
    t0 = 1_760_110_000.0
    try:
        store.update_roster_config(
            "t1",
            "x_cold_quota",
            site="x.com",
            warmup_tier="cold_start",  # daily_post_limit = 1
            timezone_id="America/New_York",
            create_if_missing=True,
        )
        # First post succeeds and consumes the daily limit via telemetry
        g1 = store.create_publish_group(
            tenant_id="t1",
            profile="x_cold_quota",
            site="x.com",
            status="scheduled",
            scheduled_at_ts=t0,
            timezone_id="America/New_York",
            nodes=[{"node_kind": "root", "content_text": "First post of the day"}],
        )
        d1 = execute_due_publish_tick(engine, now_ts=t0 + 5)["dispatched"]
        assert len(d1) == 1 and d1[0]["status"] == "publishing"
        # reserve=False check: rate event NOT yet recorded before completion
        assert store.count_rate_events_since("t1", "x_cold_quota", "post", t0 - 86400, site="x.com") == 0

        store.finish(d1[0]["task_id"], "done", "ok", result={"release_url": "https://x.com/u/status/101"})
        execute_due_publish_tick(engine, now_ts=t0 + 15)
        assert store.count_rate_events_since("t1", "x_cold_quota", "post", t0 - 86400, site="x.com") == 1

        # Second post on the same day MUST be quota_deferred (+3600s) and NOT armed or enqueued
        g2 = store.create_publish_group(
            tenant_id="t1",
            profile="x_cold_quota",
            site="x.com",
            status="scheduled",
            scheduled_at_ts=t0 + 30,
            timezone_id="America/New_York",
            nodes=[{"node_kind": "root", "content_text": "Second post exceeding quota"}],
        )
        tick_q = execute_due_publish_tick(engine, now_ts=t0 + 40)
        assert len(tick_q["dispatched"]) == 1
        assert tick_q["dispatched"][0]["status"] == "quota_deferred"
        assert "daily_post_limit_reached" in tick_q["dispatched"][0]["reason"]

        g2_after = store.get_publish_group(g2["group_id"], tenant_id="t1")
        assert g2_after["last_error"] == "daily_post_quota_reached"
        n2 = g2_after["nodes"][0]
        assert n2["status"] == "retry_wait"
        assert n2["armed_at_ts"] is None
        assert n2["task_id"] is None
        assert float(n2["not_before_ts"]) >= t0 + 40 + 3599.0

        # Only the first task was enqueued
        with store._read_ctx() as rc:
            cnt = rc.execute("SELECT COUNT(*) FROM tasks WHERE tenant_id='t1'").fetchone()[0]
        assert cnt == 1
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 4. Playbook intent sig, result_schema, _extract_release_info & T+0 inline
# ---------------------------------------------------------------------------

def test_playbook_intent_sig_result_schema_extract_and_t0_inline():
    store = TaskStore(":memory:")
    engine = _FakeEngine(store)
    t0 = 1_760_100_000.0
    try:
        grp = store.create_publish_group(
            tenant_id="t1",
            profile="x_sig",
            site="x.com",
            status="scheduled",
            scheduled_at_ts=t0,
            nodes=[
                {"node_kind": "root", "content_text": "Text only root"},
                {"node_kind": "delayed_self_reply", "delay_s": 60, "content_text": "Reply with media", "media_paths": [{"filename": "a.png"}]},
            ],
        )
        c0 = build_publish_node_task_goal(grp, grp["nodes"][0])
        c1 = build_publish_node_task_goal(grp, grp["nodes"][1], parent_release_url="https://x.com/u/status/1")
        assert c0["task_params"]["playbook_intent_sig"] == "pub:x.com:root:m0"
        assert c1["task_params"]["playbook_intent_sig"] == "pub:x.com:delayed_self_reply:m1"

        # Dispatched task carries result_schema with release_url and no hard required
        tick1 = execute_due_publish_tick(engine, now_ts=t0 + 5)
        tid = tick1["dispatched"][0]["task_id"]
        task = store.get(tid, tenant_id="t1")
        schema = json.loads(task["result_schema"])
        assert schema["type"] == "object"
        assert "release_url" in schema["properties"]
        assert "required" not in schema

        # Finish with t0_verified=True -> T+0_inline marked done immediately, T+24h remains pending
        store.finish(tid, "done", "ok", result={"target_url": "https://x.com/u/status/888", "t0_verified": True})
        tick2 = execute_due_publish_tick(engine, now_ts=t0 + 10)
        assert tick2["reconciled"][0]["release_url"] == "https://x.com/u/status/888"

        due_jobs = store.list_due_verification_jobs(now_ts=t0 + 100_000, tenant_id="t1")
        assert all(j["stage"] != "T+0_inline" for j in due_jobs)
        assert any(j["stage"] == "T+24h_piggyback_pulse" for j in due_jobs)

        # Direct enqueue_node_verification_jobs helper tests both default and inline_t0_completed=True
        iid = store.record_interaction(tenant_id="t1", profile="x_sig", site="x.com", action_kind="post")
        jobs_done = enqueue_node_verification_jobs(
            store, tenant_id="t1", interaction_id=iid, profile="x_sig", site="x.com",
            published_ts=t0, inline_t0_completed=True,
        )
        t0_job = next(j for j in jobs_done if j["stage"] == "T+0_inline")
        assert t0_job["status"] == "done"

        # _extract_release_info robustness
        assert _extract_release_info("Published at https://x.com/u/status/42!", "x.com") == ("", "https://x.com/u/status/42")
        assert _extract_release_info('{"target_url": "https://x.com/u/status/43"}', "x.com") == ("", "https://x.com/u/status/43")
        assert _extract_release_info({"clipboard_url": "https://x.com/u/status/44"}, "x.com") == ("", "https://x.com/u/status/44")
        assert _extract_release_info({"result": {"release_url": "https://x.com/u/status/45"}}, "x.com") == ("", "https://x.com/u/status/45")
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 5. Precise unconfirmed click detection (cookie click != submit; Post click == submit)
# ---------------------------------------------------------------------------

def test_precise_unconfirmed_detection_cookie_vs_submit():
    assert _has_submit_like_step([{"action": json.dumps({"type": "click", "target": "Accept all cookies"})}]) is False
    assert _has_submit_like_step([{"action": json.dumps({"type": "click", "target": "Post text editor placeholder", "is_text_input": True})}]) is False
    assert _has_submit_like_step([{"action": json.dumps({"type": "click", "target": "Post button"})}]) is True
    assert _has_submit_like_step([{"action": json.dumps({"type": "click", "target": "发布"})}]) is True
    assert _has_submit_like_step([{"action": json.dumps({"type": "press", "key": "ctrl+Return"})}]) is True
    assert _has_submit_like_step([{"action": json.dumps({"type": "run_code", "code": "submit_post()"})}]) is True
    # >=4 steps with body typing followed by generic click -> True
    assert _has_submit_like_step([
        {"action": json.dumps({"type": "click", "target": "Accept cookies"})},
        {"action": json.dumps({"type": "click", "target": "Composer box", "is_text_input": True})},
        {"action": json.dumps({"type": "type", "text": "Hello world"})},
        {"action": json.dumps({"type": "click", "target": "Blue bottom-right button"})},
    ]) is True

    store = TaskStore(":memory:")
    engine = _FakeEngine(store)
    t0 = 1_760_100_000.0
    try:
        # Case A: Cookie click then login wall failure -> `failed` (NOT unconfirmed!)
        g_cookie = store.create_publish_group(
            tenant_id="t1", profile="x_ck", site="x.com", status="scheduled", scheduled_at_ts=t0,
            nodes=[{"node_kind": "root", "content_text": "Cookie failure test"}],
        )
        d_ck = execute_due_publish_tick(engine, now_ts=t0 + 5)["dispatched"]
        ck_tid = d_ck[0]["task_id"]
        store.add_step(ck_tid, 1, {"type": "click", "target": "Accept all cookies"})
        store.finish(ck_tid, "failed", "login wall detected")
        rec_ck = execute_due_publish_tick(engine, now_ts=t0 + 10)["reconciled"]
        assert rec_ck[0]["status"] == "failed"
        assert store.get_publish_group(g_cookie["group_id"], tenant_id="t1")["status"] == "failed"

        # Case B: Post button click then failure -> `unconfirmed`!
        g_post = store.create_publish_group(
            tenant_id="t1", profile="x_post", site="x.com", status="scheduled", scheduled_at_ts=t0,
            nodes=[{"node_kind": "root", "content_text": "Post click failure test"}],
        )
        d_post = execute_due_publish_tick(engine, now_ts=t0 + 15)["dispatched"]
        post_tid = d_post[0]["task_id"]
        store.add_step(post_tid, 1, {"type": "click", "target": "Post button"})
        store.finish(post_tid, "failed", "element disappeared after click")
        rec_post = execute_due_publish_tick(engine, now_ts=t0 + 20)["reconciled"]
        assert rec_post[0]["status"] == "unconfirmed"
        assert store.get_publish_group(g_post["group_id"], tenant_id="t1")["status"] == "unconfirmed"
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 6. Radar: no-URL lead never auto-enqueues sniper_reply; playbook_intent_sig; no canned spam loop
# ---------------------------------------------------------------------------

def test_radar_blocks_url_less_autopilot_sets_playbook_sig_and_stops_template_spam():
    store = TaskStore(":memory:")
    try:
        store.update_roster_config(
            "t1", "x_trust", site="x.com", handle="@brand_me",
            warmup_tier="trusted", timezone_id="America/New_York", create_if_missing=True,
        )
        wl = store.create_watchlist(
            tenant_id="t1", site="x.com", tier="tier1_sniper", label="Buyers",
            handles=["@buyer_a", "@buyer_b"], keywords=["alternative to"], auto_pilot_min_score=80,
        )
        now_ts = time.time()

        # Candidate without http(s):// URL -> captured in leads with url_missing=True, NEVER enqueued!
        stats_no_url = ingest_radar_candidates(
            store,
            tenant_id="t1",
            profile="x_trust",
            site="x.com",
            watchlist=wl,
            result_out={
                "result": {
                    "candidates": [
                        {
                            "url": "",
                            "author_handle": "@buyer_a",
                            "text_snippet": "Frustrating manual billing nightmare and VendorX pricing hike — looking for a recommended alternative to migrate our SaaS team this week, budget approved.",
                            "age_min": 5,
                            "topic": "SaaS billing migration",
                        }
                    ]
                }
            },
            turbo_enabled=True,
            now_ts=now_ts,
        )
        assert stats_no_url["leads_captured"] == 1
        assert stats_no_url["replies_sent"] == 0
        assert stats_no_url["auto_task_ids"] == []
        leads = store.list_leads("t1", site="x.com")
        assert len(leads) == 1
        assert leads[0]["custom_fields"].get("url_missing") is True

        # Candidate WITH real https:// URL -> auto-enqueues with playbook_intent_sig
        stats_ok = ingest_radar_candidates(
            store,
            tenant_id="t1",
            profile="x_trust",
            site="x.com",
            watchlist=wl,
            result_out={
                "result": {
                    "candidates": [
                        {
                            "url": "https://x.com/buyer_b/status/9001",
                            "author_handle": "@buyer_b",
                            "text_snippet": "Frustrating manual billing nightmare and VendorX pricing hike — looking for a recommended alternative to migrate our SaaS team this week, budget approved.",
                            "age_min": 5,
                            "topic": "SaaS billing migration",
                        }
                    ]
                }
            },
            turbo_enabled=True,
            now_ts=now_ts,
        )
        assert stats_ok["replies_sent"] == 1
        assert len(stats_ok["auto_task_ids"]) == 1
        sniper_task = store.get(stats_ok["auto_task_ids"][0], tenant_id="t1")
        params = json.loads(sniper_task["params_json"])
        assert params["playbook_intent_sig"] == "sniper_reply:x.com"

        # Exhausting all fallback variants returns "" instead of spamming duplicate template
        cand = {"topic": "SaaS billing migration", "text_snippet": "Need better billing workflow for SaaS team."}
        seen: list[str] = []
        for _ in range(15):
            d = draft_sniper_reply_fallback(cand, promo_allowed=False, prior_replies=seen)
            if not d:
                break
            assert d not in seen
            seen.append(d)
        assert len(seen) >= 8
        assert draft_sniper_reply_fallback(cand, promo_allowed=False, prior_replies=seen) == ""

        # When fallback exhausted in ingest_radar_candidates, lead stays `captured` (no spam reply_draft)
        for idx, prev_txt in enumerate(seen):
            store.record_interaction(
                tenant_id="t1", profile="x_trust", site="x.com",
                action_kind="reply", target_key=f"prev:{idx}", reply_text=prev_txt,
            )
        stats_exhaust = ingest_radar_candidates(
            store,
            tenant_id="t1",
            profile="x_trust",
            site="x.com",
            watchlist=wl,
            result_out={
                "result": {
                    "candidates": [
                        {
                            "url": "https://x.com/buyer_c/status/9002",
                            "author_handle": "@buyer_c",
                            "text_snippet": "Frustrating manual billing nightmare and VendorX pricing hike — looking for a recommended alternative to migrate our SaaS team this week, budget approved.",
                            "age_min": 5,
                            "topic": "SaaS billing migration",
                        }
                    ]
                }
            },
            turbo_enabled=True,
            now_ts=now_ts,
        )
        assert stats_exhaust["leads_captured"] == 1
        assert stats_exhaust["replies_drafted"] == 0
        assert stats_exhaust["replies_sent"] == 0
        ld_c = next(ld for ld in store.list_leads("t1", site="x.com") if ld["author_handle"] == "@buyer_c")
        assert ld_c["stage"] == "captured"
        assert not ld_c["reply_draft"]
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 7. Egress: enforce_high_risk_proxy hard-blocks direct global & pool mismatch
# ---------------------------------------------------------------------------

def test_egress_enforce_high_risk_proxy_meltdown():
    # Default (enforce_high_risk_proxy=False) preserves backward-compatible non-raising direct report
    prof_direct_x = SimpleNamespace(
        proxy=None, timezone_id="America/New_York", locale="en-US", start_url="https://x.com/home"
    )
    res_compat = preflight_egress_gate(prof_direct_x)
    assert res_compat["mode"] == "direct"
    assert res_compat["aligned"] is False
    assert res_compat["risk_level"] == "high"

    # enforce_high_risk_proxy=True MUST raise EgressMeltdownError on direct high-risk global site
    with pytest.raises(EgressMeltdownError):
        preflight_egress_gate(prof_direct_x, enforce_high_risk_proxy=True)

    # Proxied x.com exiting in Asia/Shanghai -> region_pool_mismatch -> MUST raise when enforced
    prof_bad_pool = SimpleNamespace(
        proxy="http://user:pw@proxy.cn:8080",
        timezone_id="America/New_York",
        locale="en-US",
        start_url="https://x.com/home",
    )
    with pytest.raises(EgressMeltdownError):
        preflight_egress_gate(
            prof_bad_pool,
            site="x.com",
            enforce_high_risk_proxy=True,
            checker=lambda _p: {
                "status": "success",
                "query": "1.2.3.4",
                "country": "China",
                "countryCode": "CN",
                "timezone": "Asia/Shanghai",
            },
        )

    # Valid US proxy on x.com passes cleanly with enforce_high_risk_proxy=True
    prof_good_x = SimpleNamespace(
        proxy="http://user:pw@proxy.us:8080",
        timezone_id="America/New_York",
        locale="en-US",
        start_url="https://x.com/home",
    )
    res_ok = preflight_egress_gate(
        prof_good_x,
        site="x.com",
        enforce_high_risk_proxy=True,
        checker=lambda _p: {
            "status": "success",
            "query": "8.8.4.4",
            "country": "United States",
            "countryCode": "US",
            "timezone": "America/New_York",
        },
    )
    assert res_ok["aligned"] is True
    assert res_ok["risk_level"] == "ok"

    # Direct CN site with Asia/Shanghai timezone does NOT raise under enforce_high_risk_proxy=True
    prof_cn = SimpleNamespace(
        proxy=None, timezone_id="Asia/Shanghai", locale="zh-CN", start_url="https://www.xiaohongshu.com/explore"
    )
    res_cn = preflight_egress_gate(prof_cn, enforce_high_risk_proxy=True)
    assert res_cn["mode"] == "direct"
    assert res_cn["risk_level"] == "warn"
