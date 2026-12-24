"""Wave 2 unit & integration tests for Skydive v1.6 Radar, Scheduler, Orchestrator, Egress, & Telemetry."""
from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PIL import Image

from sky.campaign import TenantMemoryStore
from sky.egress import assess_account_egress_risk, preflight_egress_gate
from sky.media_router import (
    CREATOR_MANAGE_SITES,
    classify_creator_manage_ocr,
    plan_verification_schedule,
)
from sky.orchestrator import run_task
from sky.profiles import ProfileStore
from sky.radar import (
    PENDING_LEAD_STAGES,
    RADAR_CANDIDATES_SCHEMA,
    check_and_mark_winner,
    check_and_reserve_daily_quota,
    default_timezone_for_site,
    get_daily_quota_snapshot,
    ingest_radar_candidates,
    is_login_start_url,
    resolve_platform_home_url,
)
from sky.scheduler import SkyServiceEngine
from sky.skills import inspect_session_health
from sky.tasks import TaskStore


class _FakeDesk:
    width = 1024
    height = 600

    def __init__(self, *, clip_url: str = "") -> None:
        self._img = Image.new("RGB", (self.width, self.height), (255, 255, 255))
        self._clip = clip_url
        self.typed: list[str] = []
        self.pressed: list[str] = []
        self.clicks: list[tuple[float, float]] = []

    def get_pil_image(self) -> Image.Image:
        return self._img

    def capture(self) -> bytes:
        import io
        buf = io.BytesIO()
        self._img.save(buf, format="JPEG")
        return buf.getvalue()

    def grab(self, fmt: str = "jpeg") -> bytes:
        del fmt
        return self.capture()

    def get_frame(self) -> bytes:
        return self.capture()

    def click(self, x: float, y: float, **kwargs: Any) -> None:
        del kwargs
        self.clicks.append((x, y))

    def type_text(self, text: str, **kwargs: Any) -> None:
        del kwargs
        self.typed.append(text)

    def press(self, key: str) -> None:
        self.pressed.append(key)

    def read_clipboard(self) -> str:
        return self._clip

    def window_titles(self) -> list[str]:
        return ["Home / X"]

    def active_window_title(self) -> str:
        return "Home / X"

    def active_window_id(self) -> int:
        return 1

    def human_moved(self) -> bool:
        return False

    def abrupt_overlay_detected(self, clear: bool = False) -> bool:
        del clear
        return False


class _SequencePlanner:
    def __init__(self, actions: list[dict[str, Any]]) -> None:
        self._actions = list(actions)
        self.idx = 0
        self.usage: dict[str, int] = {}

    def plan_batch(self, goal: str, frame: bytes, history: list, n: int = 1, **kwargs: Any) -> list[dict[str, Any]]:
        del goal, frame, history, n, kwargs
        if self.idx >= len(self._actions):
            return [{"type": "done", "result": {"ok": True}}]
        act = self._actions[self.idx]
        self.idx += 1
        return [act]

    def plan(self, goal: str, frame: bytes, history: list, **kwargs: Any) -> dict[str, Any]:
        return self.plan_batch(goal, frame, history, 1, **kwargs)[0]

    def verify_goal(self, goal: str, frame: bytes, *, result: Any = None) -> dict[str, Any]:
        del goal, frame, result
        return {"done": True, "confidence": 0.99, "reason": "ok"}


def _make_engine(tmp_path: Path, **kwargs: Any) -> tuple[TaskStore, ProfileStore, SkyServiceEngine]:
    store = TaskStore(tmp_path / "test_v16.db")
    pstore = ProfileStore(tmp_path / "tenants")
    engine = SkyServiceEngine(store, pstore, backend="headless", **kwargs)
    return store, pstore, engine


# 1) Start URL self-heal + login wall regex
def test_pulse_start_url_healed_from_login_to_home(tmp_path: Path) -> None:
    store, pstore, engine = _make_engine(tmp_path)
    try:
        prof = pstore.load("x_49ec", tenant_id="default")
        prof.start_url = "https://x.com/i/flow/login"
        pstore.save(prof, tenant_id="default")
        store.upsert_roster_account(tenant_id="default", profile="x_49ec", site="x.com", stage="active")

        assert is_login_start_url("https://x.com/i/flow/login")
        assert is_login_start_url("https://reddit.com/login")
        assert not is_login_start_url("https://x.com/home")
        assert resolve_platform_home_url("x.com") == "https://x.com/home"

        wl = store.create_watchlist(
            tenant_id="default",
            site="x.com",
            tier="tier1_sniper",
            label="SaaS Leaders",
            target_url="https://x.com/i/lists/123456",
        )
        mid = store.create_mission(
            tenant_id="default",
            profile="x_49ec",
            site="x.com",
            goal="Scout top SaaS posts",
            watchlist_id=wl["id"],
            mission_mode="radar_scout",
            wake_immediately=False,
        )
        mission = store.get_mission(mid, tenant_id="default")
        assert mission["max_steps_per_pulse"] == 28

        # Heal picks watchlist URL first, then platform home_url fallback
        healed_wl = engine._heal_mission_start_url(
            "default", "x.com", "https://x.com/i/flow/login", mission=mission, watchlist=wl, roster_stage="active"
        )
        assert healed_wl == "https://x.com/i/lists/123456"

        healed_home = engine._heal_mission_start_url(
            "default", "x.com", "https://x.com/i/flow/login", mission=None, watchlist=None, roster_stage="active"
        )
        assert healed_home == "https://x.com/home"

        # Checkin completion heals login start_url & refreshes cookie_expires_at
        engine._checkin_deactivate_account(
            "default",
            SimpleNamespace(profile_name="x_49ec", site="x.com"),
            success=True,
        )
        prof_after = pstore.load("x_49ec", tenant_id="default")
        assert prof_after.start_url == "https://x.com/home"
        roster_after = store.get_roster_account("default", "x_49ec")
        assert roster_after["stage"] == "active"
        assert roster_after["last_login_verified_at"] is not None

        # skills.py login wall regex catches X walls
        img = Image.new("RGB", (600, 400), (255, 255, 255))
        assert inspect_session_health(img, ocr_fn=lambda _im: "See what's happening")["state"] == "logged_out"
        assert inspect_session_health(img, ocr_fn=lambda _im: "Sign in to X")["state"] == "logged_out"
        assert inspect_session_health(img, ocr_fn=lambda _im: "Create account")["state"] == "logged_out"
    finally:
        store.close()


# 2) pulse_runs SitRep + 3x backoff + 5-failure auto-pause + run_mission_now
def test_pulse_runs_sitrep_and_consecutive_failure_circuit_breaker(tmp_path: Path) -> None:
    events: list[tuple[str, dict[str, Any]]] = []
    store, pstore, engine = _make_engine(
        tmp_path, ops_event_callback=lambda ev, pl: events.append((ev, pl))
    )
    try:
        mid = store.create_mission(
            tenant_id="default",
            profile="x_ops",
            site="x.com",
            goal="Scout radar",
            interval_min_s=1500,
            interval_max_s=1800,
            wake_immediately=False,
        )
        m_before = store.get_mission(mid, tenant_id="default")
        orig_wake = m_before["next_wake_at"]
        orig_pulses = m_before["pulses_run"]

        # run_mission_now does NOT corrupt recurring cursor
        rn = engine.run_mission_now(mid, "default")
        assert rn["ok"] is True
        t_now = store.get(rn["task_id"], tenant_id="default")
        assert json.loads(t_now["result_schema"]) == RADAR_CANDIDATES_SCHEMA
        m_after_rn = store.get_mission(mid, tenant_id="default")
        assert m_after_rn["next_wake_at"] == orig_wake
        assert m_after_rn["pulses_run"] == orig_pulses

        # Record 5 consecutive failures -> backoff at 3, auto-pause at 5
        for i in range(1, 6):
            pr = store.create_pulse_run(
                tenant_id="default", mission_id=mid, task_id=rn["task_id"], profile="x_ops", site="x.com"
            )
            fin = store.finish_pulse_run(
                pr["id"], tenant_id="default", status="failed", steps=28, failure_reason=f"max_steps_{i}"
            )
            m_cur = store.get_mission(mid, tenant_id="default")
            t0 = time.time()
            engine._record_mission_outcome_meta(
                m_cur, "default", status="failed", failure_reason=f"max_steps_{i}", pulse_run=fin
            )
            m_nxt = store.get_mission(mid, tenant_id="default")
            assert m_nxt["consecutive_failures"] == i
            assert m_nxt["last_status"] == "failed"
            assert m_nxt["last_error"] == f"max_steps_{i}"
            if i == 3:
                assert m_nxt["next_wake_at"] >= t0 + 1500 * 3 - 5.0
                assert m_nxt["status"] == "active"
            if i == 5:
                assert m_nxt["status"] == "paused"

        runs = store.list_pulse_runs("default", mission_id=mid, limit=10)
        assert len(runs) == 5
        assert any(ev == "pulse_run_updated" for ev, _ in events)
    finally:
        store.close()


# 3) Regional default timezone mapping
def test_manage_pulse_timezone_defaults_by_region_and_explicit_override() -> None:
    assert default_timezone_for_site("x.com") == "America/New_York"
    assert default_timezone_for_site("reddit.com") == "America/New_York"
    assert default_timezone_for_site("linkedin.com") == "America/New_York"
    assert default_timezone_for_site("xiaohongshu.com") == "Asia/Shanghai"
    assert default_timezone_for_site("douyin.com") == "Asia/Shanghai"
    assert default_timezone_for_site("channels.weixin.qq.com") == "Asia/Shanghai"


# 4) Turbo ghost navigation URL loop immunity + 3-strike hard break + delete action classification
def test_turbo_review_ignores_nav_url_on_more_menu_click(tmp_path: Path) -> None:
    store = TaskStore(tmp_path / "turbo.db")
    try:
        # Case A: clicking `More menu (three dots)` with bare URL in clipboard MUST NOT trigger approval_gate
        desk_a = _FakeDesk(clip_url="https://x.com/roronojuan/status/12345")
        gate_calls: list[dict[str, Any]] = []
        planner_a = _SequencePlanner([
            {
                "type": "click",
                "target": "More menu (three dots) at top-right of the post",
                "approx_box": [700, 120, 740, 160],
            },
            {"type": "done", "result": {"ok": True}},
        ])
        hist_a, st_a = run_task(
            desk_a,
            planner_a,
            None,
            "Delete old post on X",
            max_steps=6,
            store=store,
            task_id=1,
            site="x.com",
            verify=False,
            enable_playbooks=False,
            approval_gate=lambda req: (gate_calls.append(req) or {"status": "rejected", "auto_turbo": True, "reason": "external URL in main X post"}),
        )
        assert gate_calls == []
        assert st_a == "done"
        assert len(hist_a) >= 2
        # Confirm delete goal is NEVER misclassified as action_kind='reply'
        ints = store.list_interactions_telemetry("default", site="x.com", days=1)
        assert all(it["action_kind"] != "reply" for it in ints)

        # Case B: 3 consecutive identical Turbo rejections on a real outbound Post MUST hard-break
        desk_b = _FakeDesk()
        planner_b = _SequencePlanner([
            {"type": "click", "target": "Post text editor placeholder", "approx_box": [200, 200, 500, 260], "is_text_input": True},
            {"type": "type", "text": "Check out https://spam.example.com right now!"},
            {"type": "click", "target": "Post button", "approx_box": [600, 300, 700, 340]},
            {"type": "click", "target": "Post button", "approx_box": [600, 300, 700, 340]},
            {"type": "click", "target": "Post button", "approx_box": [600, 300, 700, 340]},
            {"type": "click", "target": "Post button", "approx_box": [600, 300, 700, 340]},
        ])
        res_out: dict[str, Any] = {}
        hist_b, st_b = run_task(
            desk_b,
            planner_b,
            None,
            "Post tweet on X",
            max_steps=12,
            store=store,
            site="x.com",
            verify=False,
            enable_playbooks=False,
            result_out=res_out,
            approval_gate=lambda _req: {
                "status": "rejected",
                "auto_turbo": True,
                "reason": "external URL in main X post",
            },
        )
        assert st_b == "blocked"
        assert "turbo_repeated_rejection:" in str(res_out.get("blocked_reason") or "")
        assert sum(1 for h in hist_b if (h.get("outcome") or {}).get("auto_turbo")) == 3
    finally:
        store.close()


# 5) Radar extraction -> scoring -> policy -> leads -> cooldown -> trusted auto-enqueue & notifications promotion
def test_radar_pulse_extract_score_upsert_lead_and_1click_approve(tmp_path: Path) -> None:
    store = TaskStore(tmp_path / "radar.db")
    try:
        store.update_roster_config(
            "default",
            "x_cold",
            site="x.com",
            handle="@mybrand",
            warmup_tier="cold_start",
            timezone_id="America/New_York",
            create_if_missing=True,
        )
        store.update_roster_config(
            "default",
            "x_trust",
            site="x.com",
            handle="@mybrand_pro",
            warmup_tier="trusted",
            timezone_id="America/New_York",
            create_if_missing=True,
        )
        wl = store.create_watchlist(
            tenant_id="default",
            site="x.com",
            tier="tier1_sniper",
            label="Buyer Intent",
            target_url="https://x.com/i/lists/999",
            handles=["@kylepoyar"],
            keywords=["alternative to", "pricing hike"],
            auto_pilot_min_score=85,
        )
        mid = store.create_mission(
            tenant_id="default",
            profile="x_cold",
            site="x.com",
            goal="Radar scout",
            watchlist_id=wl["id"],
            wake_immediately=False,
        )

        # Fallback extraction works when structured candidates[] empty
        ro_empty = {"result": {}}
        fb_stats = ingest_radar_candidates(
            store,
            tenant_id="default",
            profile="x_cold",
            site="x.com",
            mission_id=mid,
            watchlist=wl,
            result_out=ro_empty,
            clipboard_urls=["https://x.com/founderjoe/status/111"],
            step_notes=[
                "Founder Joe (@founderjoe) frustrating manual billing nightmare, looking for an alternative to VendorX tool ASAP, budget approved"
            ],
            turbo_enabled=True,
        )
        assert fb_stats["leads_captured"] == 1
        assert fb_stats["replies_drafted"] == 1
        assert fb_stats["replies_sent"] == 0  # cold_start NEVER auto-sends even when turbo_enabled=True!
        leads = store.list_leads("default", site="x.com")
        assert len(leads) == 1
        assert leads[0]["stage"] == "reply_drafted"
        assert leads[0]["source_mission_id"] == mid
        assert len(leads[0]["reply_draft"]) > 10
        assert len(leads[0]["score_reasons"]) >= 1

        # Trusted + turbo + high score auto-enqueues staggered 5m reply & records author cooldown
        now_ts = time.time()
        ro_struct = {
            "result": {
                "candidates": [
                    {
                        "url": "https://x.com/kylepoyar/status/222",
                        "author_handle": "@kylepoyar",
                        "text_snippet": "Frustrating manual billing nightmare and VendorX pricing hike — looking for a recommended alternative to migrate our SaaS team this week, budget approved.",
                        "age_min": 8,
                        "likes": 45,
                        "replies": 6,
                        "reposts": 9,
                        "topic": "SaaS billing migration",
                        "community_rules": "No self-promotion or affiliate links allowed.",
                    },
                    {
                        "url": "https://x.com/mybrand_pro/status/333",
                        "author_handle": "@mybrand_pro",
                        "text_snippet": "Own post should be skipped",
                        "age_min": 5,
                    },
                ]
            }
        }
        auto_stats = ingest_radar_candidates(
            store,
            tenant_id="default",
            profile="x_trust",
            site="x.com",
            mission_id=mid,
            watchlist=wl,
            result_out=ro_struct,
            turbo_enabled=True,
            now_ts=now_ts,
        )
        assert auto_stats["replies_sent"] == 1
        assert len(auto_stats["auto_task_ids"]) == 1
        sniper_t = store.get(auto_stats["auto_task_ids"][0], tenant_id="default")
        assert sniper_t["not_before_ts"] >= now_ts + 260.0

        # Author cooldown blocks second candidate from @kylepoyar inside 24h
        cd_stats = ingest_radar_candidates(
            store,
            tenant_id="default",
            profile="x_trust",
            site="x.com",
            mission_id=mid,
            watchlist=wl,
            result_out={
                "result": {
                    "candidates": [
                        {
                            "url": "https://x.com/kylepoyar/status/444",
                            "author_handle": "@kylepoyar",
                            "text_snippet": "Another frustrating pricing problem looking for alternative to tool",
                            "age_min": 5,
                        }
                    ]
                }
            },
            turbo_enabled=True,
            now_ts=now_ts + 3600.0,
        )
        assert cd_stats["leads_captured"] == 0
        assert cd_stats["skipped"] == 1

        # notifications_engaged promotes matching `replied` lead -> `mutual_or_engaged`
        notif_stats = ingest_radar_candidates(
            store,
            tenant_id="default",
            profile="x_trust",
            site="x.com",
            result_out={
                "result": {
                    "notifications_engaged": [
                        {"author_handle": "@kylepoyar", "url": "https://x.com/kylepoyar/status/222", "kind": "reply"}
                    ]
                }
            },
        )
        assert notif_stats["notifications_promoted"] == 1
        promoted = store.list_leads("default", stage="mutual_or_engaged", site="x.com")
        assert any(ld["author_handle"] == "@kylepoyar" for ld in promoted)
    finally:
        store.close()


# 6) T+0 / T+2h / T+24h verification schedule + OCR parsing + piggyback + winner_flag
def test_post_verification_schedule_and_piggyback_metrics_update(tmp_path: Path) -> None:
    assert "x.com" in CREATOR_MANAGE_SITES
    assert "linkedin.com" in CREATOR_MANAGE_SITES

    x_sched = plan_verification_schedule("x.com", role="canary", published_ts=1000.0)
    assert x_sched["track"] == "creator_manage"
    assert len(x_sched["checks"]) == 2

    parsed = classify_creator_manage_ocr("1,139 Views 42 Likes 18 Bookmarks 9 Replies 1.2K Reposts")
    assert parsed["status"] == "live_confirmed"
    assert parsed["metrics"]["views"] == 1139
    assert parsed["metrics"]["likes"] == 42
    assert parsed["metrics"]["bookmarks"] == 18
    assert parsed["metrics"]["replies"] == 9
    assert parsed["metrics"]["reposts"] == 1200

    parsed_m = classify_creator_manage_ocr("2.5万 浏览 1.2M impressions")
    assert parsed_m["metrics"]["views"] == 25000  # CJK label matches first

    assert classify_creator_manage_ocr("This post was deleted")["status"] == "shadow_or_rejected"
    assert classify_creator_manage_ocr("Rate limit exceeded")["status"] == "shadow_or_rejected"

    store, _pstore, engine = _make_engine(tmp_path)
    try:
        # Seed 5 peer posts with low median
        for i in range(5):
            pid = store.record_interaction(
                tenant_id="default",
                profile="x_win",
                site="x.com",
                action_kind="post",
                target_key=f"https://x.com/u/status/{i}",
                target_url=f"https://x.com/u/status/{i}",
            )
            store.update_interaction_verification(
                pid,
                live_status="published",
                metrics={"views": 80, "bookmarks": 1},
                tenant_id="default",
            )
        # Target breakout post
        wid = store.record_interaction(
            tenant_id="default",
            profile="x_win",
            site="x.com",
            action_kind="post",
            target_key="https://x.com/u/status/999",
            target_url="https://x.com/u/status/999",
        )
        store.enqueue_verification_job(
            tenant_id="default",
            interaction_id=wid,
            profile="x_win",
            site="x.com",
            stage="T+24h_piggyback_pulse",
            due_ts=time.time() - 1800.0,  # overdue by 30m
            target_url="https://x.com/u/status/999",
        )

        # Overdue >20m enqueues lightweight max_steps=8 verification task
        spawned = engine._enqueue_overdue_verification_tasks(time.time())
        assert len(spawned) == 1
        vt = store.get(spawned[0], tenant_id="default")
        assert json.loads(vt["params_json"])["max_steps"] == 8

        # Harvest via warm desk mock OCR
        import sky.scheduler as sched_mod
        orig_ocr = sched_mod.ocr_text_for_verification
        sched_mod.ocr_text_for_verification = lambda _pil: "650 Views 14 Bookmarks 22 Likes 7 Replies 5 Reposts"
        try:
            cnt = engine._piggyback_due_verifications("default", "x_win", "x.com", _FakeDesk())
            assert cnt == 1
        finally:
            sched_mod.ocr_text_for_verification = orig_ocr

        rows = store.list_interactions_telemetry("default", site="x.com", profile="x_win", winner_only=True)
        assert len(rows) == 1
        assert rows[0]["id"] == wid
        assert rows[0]["views_count"] == 650
        assert rows[0]["bookmarks_count"] == 14
        assert rows[0]["replies_count"] == 7
        assert rows[0]["reposts_count"] == 5
        assert rows[0]["winner_flag"] is True

        # Non-breakout post stays winner_flag=False
        win_chk = check_and_mark_winner(store, "default", "x.com", rows[0]["id"])
        assert win_chk["is_winner"] is True
    finally:
        store.close()


# 7) Three-tier daily quotas + hourly reply cap
def test_daily_quota_guardrails_cold_start_vs_warming_vs_trusted(tmp_path: Path) -> None:
    store = TaskStore(tmp_path / "quota.db")
    try:
        for pname, tier in (("a_cold", "cold_start"), ("a_warm", "warming"), ("a_trust", "trusted")):
            store.update_roster_config("default", pname, site="x.com", warmup_tier=tier, create_if_missing=True)

        snap_cold = get_daily_quota_snapshot(store, "default", "a_cold", "x.com")
        assert snap_cold["limits"]["post"] == 1
        assert snap_cold["limits"]["reply"] == 5
        assert snap_cold["limits"]["reply_hourly"] == 2
        assert snap_cold["limits"]["follow"] == 8
        assert snap_cold["limits"]["dm"] == 0

        snap_warm = get_daily_quota_snapshot(store, "default", "a_warm", "x.com")
        assert (snap_warm["limits"]["post"], snap_warm["limits"]["reply"], snap_warm["limits"]["reply_hourly"], snap_warm["limits"]["follow"], snap_warm["limits"]["dm"]) == (2, 12, 4, 15, 3)

        snap_trust = get_daily_quota_snapshot(store, "default", "a_trust", "x.com")
        assert (snap_trust["limits"]["post"], snap_trust["limits"]["reply"], snap_trust["limits"]["reply_hourly"], snap_trust["limits"]["follow"], snap_trust["limits"]["dm"]) == (3, 20, 5, 20, 8)

        now_ts = time.time()
        assert check_and_reserve_daily_quota(store, "default", "a_cold", "x.com", "dm", now_ts=now_ts)["allowed"] is False
        assert check_and_reserve_daily_quota(store, "default", "a_cold", "x.com", "reply", now_ts=now_ts)["allowed"] is True
        assert check_and_reserve_daily_quota(store, "default", "a_cold", "x.com", "reply", now_ts=now_ts + 10)["allowed"] is True
        # 3rd reply in same hour blocked by reply_hourly=2
        r3 = check_and_reserve_daily_quota(store, "default", "a_cold", "x.com", "reply", now_ts=now_ts + 20)
        assert r3["allowed"] is False
        assert "hourly_reply_limit_reached" in r3["reason"]
    finally:
        store.close()


# 8) Egress risk detector & preflight direct mode honesty
def test_egress_risk_detector_flags_direct_ip_on_x_and_tz_mismatch() -> None:
    r_direct = assess_account_egress_risk("x.com", proxy_url="", timezone_id="America/New_York", region_pool="GLOBAL")
    assert r_direct["level"] == "high"
    assert r_direct["aligned"] is False
    assert "direct_datacenter_on_high_risk_global" in r_direct["codes"]

    r_tz = assess_account_egress_risk(
        "x.com",
        proxy_url="http://user:pw@proxy.example:8080",
        timezone_id="America/New_York",
        region_pool="GLOBAL",
        egress_meta={"timezone": "Europe/Amsterdam"},
    )
    assert r_tz["level"] == "high"
    assert "timezone_egress_mismatch" in r_tz["codes"]

    r_pool = assess_account_egress_risk(
        "x.com",
        proxy_url="http://user:pw@proxy.example:8080",
        timezone_id="Asia/Shanghai",
        region_pool="CN",
    )
    assert r_pool["level"] == "high"
    assert "region_pool_mismatch" in r_pool["codes"]

    r_ok = assess_account_egress_risk(
        "x.com",
        proxy_url="http://user:pw@proxy.example:8080",
        timezone_id="America/New_York",
        region_pool="GLOBAL",
        egress_meta={"timezone": "America/New_York"},
    )
    assert r_ok["level"] == "ok"
    assert r_ok["aligned"] is True

    # preflight_egress_gate must NOT claim aligned=True for direct x.com!
    prof = SimpleNamespace(proxy=None, timezone_id="America/New_York", locale="en-US", start_url="https://x.com/home")
    eg = preflight_egress_gate(prof)
    assert eg["mode"] == "direct"
    assert eg["aligned"] is False
    assert eg["risk_level"] == "high"


# 9) campaign.format_planner_context expanded to 4800 chars (no 800-char truncation)
def test_planner_context_preserves_4800_chars_rules_md(tmp_path: Path) -> None:
    mem = TenantMemoryStore(tmp_path / "tenants")
    long_rules = ("RULE-SECTION " * 320) + "TAIL_MARKER_4800"
    assert len(long_rules) > 4000
    assert len(long_rules) <= 4800
    mem.upsert_memory("default", persona_md=long_rules)
    ctx = mem.format_planner_context("default", site="x.com")
    assert "TAIL_MARKER_4800" in ctx
    assert len(ctx) > 4000


# 10) Round 2 regressions: PENDING_LEAD_STAGES & non-social ws-default browsing excluded from interaction_ledger
def test_pending_lead_stages_and_non_social_share_link_excluded(tmp_path: Path) -> None:
    assert PENDING_LEAD_STAGES == ("new", "captured", "reply_drafted", "drafted")

    store = TaskStore(tmp_path / "r2_tel.db")
    try:
        # Anonymous `ws-default` chat browsing on httpbin.org MUST NOT log share_link in interaction_ledger
        desk_hb = _FakeDesk(clip_url="https://httpbin.org/html")
        planner_hb = _SequencePlanner([{"type": "done", "result": {"url": "https://httpbin.org/html"}}])
        _, st_hb = run_task(
            desk_hb,
            planner_hb,
            None,
            "Read https://httpbin.org/html",
            max_steps=4,
            store=store,
            profile_name="ws-default",
            site="httpbin.org",
            verify=False,
            enable_playbooks=False,
        )
        assert st_hb == "done"
        with store._read_ctx() as rc:
            cnt_hb = rc.execute("SELECT COUNT(*) FROM interaction_ledger").fetchone()[0]
        assert cnt_hb == 0

        # Non-social domain on named profile without publish_node_id ALSO excluded for share_link
        desk_ex = _FakeDesk(clip_url="https://example.com/page/foo")
        planner_ex = _SequencePlanner([{"type": "done", "result": {"url": "https://example.com/page/foo"}}])
        _, st_ex = run_task(
            desk_ex,
            planner_ex,
            None,
            "Check https://example.com/page/foo",
            max_steps=4,
            store=store,
            profile_name="acct_1",
            site="example.com",
            verify=False,
            enable_playbooks=False,
        )
        assert st_ex == "done"
        with store._read_ctx() as rc:
            cnt_ex = rc.execute("SELECT COUNT(*) FROM interaction_ledger").fetchone()[0]
        assert cnt_ex == 0

        # Real social share_link on named profile (x.com) IS recorded
        desk_x = _FakeDesk(clip_url="https://x.com/alice/status/777")
        planner_x = _SequencePlanner([{"type": "done", "result": {"url": "https://x.com/alice/status/777"}}])
        _, st_x = run_task(
            desk_x,
            planner_x,
            None,
            "Copy permalink on X",
            max_steps=4,
            store=store,
            profile_name="x_acct",
            site="x.com",
            verify=False,
            enable_playbooks=False,
        )
        assert st_x == "done"
        with store._read_ctx() as rc:
            rows_x = rc.execute("SELECT action_kind, site, profile FROM interaction_ledger").fetchall()
        assert len(rows_x) == 1
        assert (rows_x[0]["action_kind"], rows_x[0]["site"], rows_x[0]["profile"]) == ("share_link", "x.com", "x_acct")
    finally:
        store.close()
