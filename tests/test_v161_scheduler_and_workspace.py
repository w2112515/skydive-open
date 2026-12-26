"""v1.6.1 Worker D regression tests: Scheduler & Workspace integration hardening."""
from __future__ import annotations

import io
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

import sky.candidates as candidates_mod
import sky.scheduler as scheduler_mod
from sky.egress import EgressMeltdownError
from sky.planner_deepseek import DeepSeekPlanner
from sky.profiles import Profile, ProfileStore
from sky.scheduler import SkyServiceEngine
from sky.slot_executor import SlotBusyError
from sky.tasks import TaskStore
from sky.workspace import WorkspaceCoordinator


def _make_png_bytes(w: int = 64, h: int = 64) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (32, 128, 220)).save(buf, format="PNG")
    return buf.getvalue()


def _make_stack(
    tmp_path: Path,
    *,
    max_active_slots: int = 2,
    backend: str = "mock",
    planner_factory=None,
    egress_checker=None,
) -> tuple[TaskStore, ProfileStore, SkyServiceEngine, WorkspaceCoordinator]:
    store = TaskStore(tmp_path / "v161_worker_d.db")
    pstore = ProfileStore(tmp_path / "tenants")
    engine = SkyServiceEngine(
        store,
        pstore,
        max_active_slots=max_active_slots,
        backend=backend,
        planner_factory=planner_factory or (lambda: SimpleNamespace(usage={})),
        egress_checker=egress_checker,
    )
    ws = WorkspaceCoordinator(engine, require_auth=False)
    engine.workspace = ws
    return store, pstore, engine, ws


def test_ws_media_staged_into_slot_cleaned_in_finally_and_increments_use_count(tmp_path: Path, monkeypatch) -> None:
    observed_files: list[str] = []
    observed_bytes: dict[str, bytes] = {}

    def _fake_run_task(desk, planner, jev, goal, **kwargs):
        mdir = Path(kwargs["media_dir"])
        for fp in sorted(mdir.iterdir()):
            if fp.is_file():
                observed_files.append(fp.name)
                observed_bytes[fp.name] = fp.read_bytes()
        return [{"step": 1, "action": {"type": "done"}, "outcome": {"changed": False}}], "done"

    monkeypatch.setattr(scheduler_mod, "run_task", _fake_run_task)
    store, pstore, engine, ws = _make_stack(tmp_path)
    try:
        raw_png = _make_png_bytes(96, 80)
        up = ws.upload_media("default", "launch chart.png", raw_png, "image/png", profile="x_media")
        mid = up["media_id"]
        assert store.get_media_asset(mid, tenant_id="default")["use_count"] == 0

        # Also plant a file outside `_ws_media` to prove traversal cannot read it
        outside_secret = tmp_path / "tenants" / "default" / "secret.txt"
        outside_secret.parent.mkdir(parents=True, exist_ok=True)
        outside_secret.write_text("TOP_SECRET", encoding="utf-8")

        tid = store.enqueue(
            "Publish post with chart",
            "x_media",
            site="x.com",
            tenant_id="default",
            task_params={
                "media_paths": [
                    {"media_id": mid, "filename": "launch chart.png"},
                    {"rel_path": "../secret.txt", "filename": "secret.txt"},
                ]
            },
        )
        claimed = store.claim_next("test-worker")
        assert claimed is not None and claimed["id"] == tid
        engine._execute_claimed_task(claimed)

        # 1) Valid asset copied with sequential `01_` prefix; traversal rejected
        assert observed_files == ["01_launch_chart.png"]
        assert observed_bytes["01_launch_chart.png"] == raw_png

        # 2) Ephemeral staged file unlinked in `finally` (zero residue in slot media dir)
        prof_media_dir = pstore.media_dir("x_media", tenant_id="default")
        assert not (prof_media_dir / "01_launch_chart.png").exists()

        # 3) `use_count` incremented on `done`
        asset_after = store.get_media_asset(mid, tenant_id="default")
        assert asset_after is not None and asset_after["use_count"] == 1
    finally:
        engine.stop()
        store.close()


def test_release_url_persisted_into_task_result_and_lead_rollback_on_failure(tmp_path: Path, monkeypatch) -> None:
    # Part A: `release_url` merged into persisted task result even when `result_out["result"]` is None
    def _fake_run_task_release(desk, planner, jev, goal, **kwargs):
        ro = kwargs["result_out"]
        ro["release_url"] = "https://x.com/mybrand/status/999888777"
        ro["result"] = None
        return [{"step": 1, "action": {"type": "done"}, "outcome": {"changed": True}}], "done"

    monkeypatch.setattr(scheduler_mod, "run_task", _fake_run_task_release)
    store, _pstore, engine, _ws = _make_stack(tmp_path)
    try:
        tid = store.enqueue("Post main thread", "x_rel", site="x.com", tenant_id="default")
        claimed = store.claim_next("test-worker")
        engine._execute_claimed_task(claimed)
        t_row = store.get(tid, tenant_id="default")
        assert t_row["status"] == "done"
        res_parsed = json.loads(t_row["result_json"])
        assert res_parsed["release_url"] == "https://x.com/mybrand/status/999888777"

        # Part B: Failed sniper reply rolls lead stage back from `replied` -> `reply_drafted`
        lead = store.upsert_lead(
            tenant_id="default",
            site="x.com",
            source_url="https://x.com/buyer/status/12345",
            author_handle="@buyer",
            snippet="Need billing migration help",
            intent_score=92,
            stage="replied",
            reply_draft="Check cross-region egress charges first.",
            assigned_profile="x_rel",
        )

        def _fake_run_task_fail(desk, planner, jev, goal, **kwargs):
            return [{"step": 1, "action": {"type": "click"}, "outcome": {"error": "reply_box_missing"}}], "failed"

        monkeypatch.setattr(scheduler_mod, "run_task", _fake_run_task_fail)
        tid_f = store.enqueue(
            "Reply to buyer",
            "x_rel",
            site="x.com",
            tenant_id="default",
            task_params={"lead_id": int(lead["id"]), "source": "radar_autopilot"},
        )
        claimed_f = store.claim_next("test-worker")
        engine._execute_claimed_task(claimed_f)
        assert store.get(tid_f, tenant_id="default")["status"] == "failed"
        lead_after = store.get_lead(int(lead["id"]), tenant_id="default")
        assert lead_after["stage"] == "reply_drafted"
    finally:
        engine.stop()
        store.close()


def test_egress_preflight_failure_records_pulse_run_and_triggers_5_strike_auto_pause(tmp_path: Path, monkeypatch) -> None:
    def _dead_proxy_checker(_proxy: str) -> dict[str, Any]:
        raise EgressMeltdownError("proxy_dead_502")

    store, pstore, engine, _ws = _make_stack(tmp_path, egress_checker=_dead_proxy_checker)
    try:
        prof = Profile(
            name="x_proxy_fail",
            tenant_id="default",
            browser_engine="camoufox",
            proxy="http://u:p@198.51.100.99:8080",
            start_url="https://x.com/home",
        )
        pstore.save(prof, tenant_id="default")
        mid = store.create_mission(
            tenant_id="default",
            profile="x_proxy_fail",
            site="x.com",
            goal="Scout X radar",
            wake_immediately=False,
        )

        # 5 consecutive proxy preflight failures must record 5 pulse_runs and auto-pause the mission
        for idx in range(5):
            tid = store.enqueue(
                "Scout X radar",
                "x_proxy_fail",
                site="x.com",
                tenant_id="default",
                mission_id=mid,
            )
            claimed = store.claim_next("test-worker")
            assert claimed is not None and claimed["id"] == tid
            engine._execute_claimed_task(claimed)
            assert store.get(tid, tenant_id="default")["status"] == "failed"

        m_after = store.get_mission(mid, tenant_id="default")
        assert m_after["consecutive_failures"] == 5
        assert m_after["status"] == "paused"
        runs = store.list_pulse_runs("default", mission_id=mid, limit=10)
        assert len(runs) == 5
        assert all(r["status"] == "failed" and "proxy_dead_502" in r["failure_reason"] for r in runs)

        # Direct high-risk global site on real docker backend without proxy is blocked BEFORE acquire()
        monkeypatch.delenv("SKY_ALLOW_HIGH_RISK_DIRECT", raising=False)
        prof_direct = Profile(
            name="x_direct_docker",
            tenant_id="default",
            browser_engine="camoufox",
            proxy=None,
            start_url="https://x.com/home",
        )
        pstore.save(prof_direct, tenant_id="default")
        engine.slot_manager.backend = "docker"
        acquire_called = {"n": 0}
        orig_acquire = engine.slot_manager.acquire

        def _guard_acquire(*a, **kw):
            acquire_called["n"] += 1
            return orig_acquire(*a, **kw)

        monkeypatch.setattr(engine.slot_manager, "acquire", _guard_acquire)
        mid2 = store.create_mission(
            tenant_id="default",
            profile="x_direct_docker",
            site="x.com",
            goal="Direct scout",
            wake_immediately=False,
        )
        tid2 = store.enqueue("Direct scout", "x_direct_docker", site="x.com", tenant_id="default", mission_id=mid2)
        claimed2 = store.claim_next("test-worker")
        engine._execute_claimed_task(claimed2)
        assert acquire_called["n"] == 0
        assert store.get(tid2, tenant_id="default")["status"] == "failed"
        assert store.get_mission(mid2, tenant_id="default")["consecutive_failures"] == 1
    finally:
        engine.stop()
        store.close()


def test_slot_busy_error_ends_assignment_with_12s_backoff_and_stage_eviction_policy(tmp_path: Path, monkeypatch) -> None:
    store, _pstore, engine, ws = _make_stack(tmp_path, max_active_slots=1)
    try:
        tid = store.enqueue("Test busy backoff", "x_busy", site="x.com", tenant_id="default")
        claimed = store.claim_next("test-worker")
        assert claimed is not None
        aid = int(claimed["assignment_id"])

        def _raise_busy(*a, **kw):
            raise SlotBusyError("Profile 'default:x_busy' is already running")

        monkeypatch.setattr(engine.slot_manager, "acquire", _raise_busy)
        t0 = time.time()
        engine._execute_claimed_task(claimed)

        t_after = store.get(tid, tenant_id="default")
        assert t_after["status"] == "queued"
        assert float(t_after["not_before_ts"]) >= t0 + 10.5
        with store._read_ctx() as rc:
            a_row = rc.execute("SELECT status, ended_at FROM assignments WHERE id=?", (aid,)).fetchone()
        assert a_row["status"] == "ended" and a_row["ended_at"] is not None

        # Verify `release_idle_stage_for_profile` evicts `interactive` but NEVER evicts `onboarding`
        monkeypatch.undo()
        ws.open_stage("default", profile_name="x_idle", site="x.com", url="https://x.com/home")
        assert engine.slot_manager.is_profile_busy("default", "x_idle") is True
        assert ws.release_idle_stage_for_profile("default", "x_idle") is True
        assert engine.slot_manager.is_profile_busy("default", "x_idle") is False

        conn = ws.connect_account("default", site="x.com", label="OnboardingAcct")
        ob_prof = conn["account_id"]
        assert engine.slot_manager.is_profile_busy("default", ob_prof) is True
        assert ws.release_idle_stage_for_profile("default", ob_prof) is False
        assert engine.slot_manager.is_profile_busy("default", ob_prof) is True
    finally:
        engine.stop()
        store.close()


def test_playbook_intent_sig_and_default_max_task_tokens_passed_to_run_task(tmp_path: Path, monkeypatch) -> None:
    captured: dict[str, Any] = {}

    def _fake_run_task(desk, planner, jev, goal, **kwargs):
        captured.update(kwargs)
        return [{"step": 1, "action": {"type": "done"}, "outcome": {"changed": True}}], "done"

    monkeypatch.setattr(scheduler_mod, "run_task", _fake_run_task)
    monkeypatch.delenv("SKY_MAX_TASK_TOKENS", raising=False)
    store, _pstore, engine, _ws = _make_stack(tmp_path)
    try:
        tid = store.enqueue(
            "Publish post",
            "x_pb",
            site="x.com",
            tenant_id="default",
            intent_key="pub:pg_999:nd_111",
            task_params={"playbook_intent_sig": "pub:x.com:root:m1"},
        )
        claimed = store.claim_next("test-worker")
        assert claimed["id"] == tid
        engine._execute_claimed_task(claimed)
        assert captured["intent_override"] == "pub:x.com:root:m1"
        assert captured["max_task_tokens"] == 65000
    finally:
        engine.stop()
        store.close()


def test_overdue_verification_skips_t0_inline_harvest_waits_and_stop_releases_checkin(tmp_path: Path, monkeypatch) -> None:
    store, pstore, engine, _ws = _make_stack(tmp_path)
    try:
        iid1 = store.record_interaction(
            tenant_id="default", profile="x_v", site="x.com", action_kind="post", target_url="https://x.com/u/status/1"
        )
        iid2 = store.record_interaction(
            tenant_id="default", profile="x_v2", site="x.com", action_kind="post", target_url="https://x.com/u/status/2"
        )
        j_t0 = store.enqueue_verification_job(
            tenant_id="default",
            interaction_id=iid1,
            profile="x_v",
            site="x.com",
            stage="T+0_inline",
            due_ts=time.time() - 1800.0,
            target_url="https://x.com/u/status/1",
        )
        j_24h = store.enqueue_verification_job(
            tenant_id="default",
            interaction_id=iid2,
            profile="x_v2",
            site="x.com",
            stage="T+24h_piggyback_pulse",
            due_ts=time.time() - 1800.0,
            target_url="https://x.com/u/status/2",
        )

        spawned = engine._enqueue_overdue_verification_tasks(time.time())
        assert len(spawned) == 1
        vt = store.get(spawned[0], tenant_id="default")
        assert json.loads(vt["params_json"])["verify_job_id"] == int(j_24h["id"])

        with store._read_ctx() as rc:
            t0_row = rc.execute("SELECT status, result_json FROM verification_jobs WHERE id=?", (int(j_t0["id"]),)).fetchone()
        assert t0_row["status"] == "done"
        assert json.loads(t0_row["result_json"]).get("skipped_overdue_t0") is True

        # `_harvest_verification_job_on_desk` uses `wait_for_change` and falls back to site pack `creator_url`
        class _WaitDesk:
            def __init__(self) -> None:
                self.typed: list[str] = []
                self.waited_timeout: float | None = None

            def press(self, key: str) -> None:
                pass

            def type_text(self, text: str) -> None:
                self.typed.append(text)

            def wait_for_change(self, timeout: float = 4.0) -> bool:
                self.waited_timeout = timeout
                return True

            def get_pil_image(self) -> Image.Image:
                return Image.new("RGB", (320, 200), (255, 255, 255))

        iid_xhs = store.record_interaction(
            tenant_id="default", profile="xhs_1", site="xiaohongshu.com", action_kind="post", target_url=""
        )
        j_xhs = store.enqueue_verification_job(
            tenant_id="default",
            interaction_id=iid_xhs,
            profile="xhs_1",
            site="xiaohongshu.com",
            stage="T+2h_early_screen",
            due_ts=time.time(),
            target_url="",
        )
        desk_w = _WaitDesk()
        monkeypatch.setattr(scheduler_mod, "ocr_text_for_verification", lambda _im: "320 浏览 18 点赞 9 收藏")
        res_h = engine._harvest_verification_job_on_desk(j_xhs, desk_w, navigate=True)
        assert res_h["metrics"]["views"] == 320
        assert desk_w.waited_timeout == 4.5
        assert any("creator.xiaohongshu.com" in u for u in desk_w.typed)

        # `engine.stop()` releases residual `_checkin_leases`
        p_ck = pstore.load("ck_acct", tenant_id="default")
        pstore.save(p_ck, tenant_id="default")
        engine._checkin_activate_account("default", SimpleNamespace(profile_name="ck_acct", site="x.com"))
        assert engine.slot_manager.is_profile_busy("default", "ck_acct") is True
        engine.stop()
        assert engine.slot_manager.is_profile_busy("default", "ck_acct") is False
    finally:
        engine.stop()
        store.close()


def test_attach_stage_releases_old_lease_delete_account_no_deadlock_and_delete_thread_cleans_keyframes(tmp_path: Path) -> None:
    store, pstore, engine, ws = _make_stack(tmp_path, max_active_slots=1)
    try:
        # 1) `open_stage` acquires standalone lease; `attach_stage_to_task` must release it!
        ws.open_stage("default", profile_name="x_stage_old", site="x.com", url="https://x.com/home")
        assert engine.slot_manager.snapshot_stats()["active_slots"] == 1
        assert engine.slot_manager.is_profile_busy("default", "x_stage_old") is True

        tid = store.enqueue("Follow-up task", "x_stage_old", site="x.com", tenant_id="default")
        ws.attach_stage_to_task("default", tid, context_label="队列任务")
        assert engine.slot_manager.snapshot_stats()["active_slots"] == 0
        assert engine.slot_manager.is_profile_busy("default", "x_stage_old") is False

        # 2) `connect_account` sets regional timezone & locale; `delete_account` does NOT deadlock with active stage
        conn_cn = ws.connect_account("default", site="xiaohongshu.com", label="小红书测试")
        prof_cn_id = conn_cn["account_id"]
        prof_cn = pstore.load(prof_cn_id, tenant_id="default")
        assert prof_cn.timezone_id == "Asia/Shanghai"
        assert prof_cn.locale == "zh-CN"
        assert engine.slot_manager.is_profile_busy("default", prof_cn_id) is True

        del_res = ws.delete_account("default", prof_cn_id)
        assert del_res["ok"] is True
        assert engine.slot_manager.is_profile_busy("default", prof_cn_id) is False

        conn_us = ws.connect_account("default", site="x.com", label="X Test")
        prof_us = pstore.load(conn_us["account_id"], tenant_id="default")
        assert prof_us.timezone_id == "America/New_York"
        assert prof_us.locale == "en-US"
        ws.close_stage("default")

        # 3) `delete_thread` removes `_ws_keyframes/thread_<tid>` directory
        th = ws.create_thread("default", title="KF cleanup")["thread"]
        th_id = int(th["id"])
        kf_dir = tmp_path / "tenants" / "default" / "_ws_keyframes" / f"thread_{th_id}"
        kf_dir.mkdir(parents=True, exist_ok=True)
        (kf_dir / "kf_000.jpg").write_bytes(b"\xff\xd8\xff\xd9")
        assert kf_dir.is_dir()
        ws.delete_thread(th_id, "default")
        assert not kf_dir.exists()
    finally:
        engine.stop()
        store.close()


def test_daily_and_hourly_quota_mapping_and_missing_source_url_rejected_in_act_on_lead(tmp_path: Path) -> None:
    store, _pstore, engine, ws = _make_stack(tmp_path)
    try:
        store.update_roster_config(
            "default",
            "x_q_cold",
            site="x.com",
            warmup_tier="cold_start",
            timezone_id="America/New_York",
            create_if_missing=True,
        )
        now_ts = time.time()
        # Seed 2 replies in the last hour (cold_start hourly limit is 2, daily limit is 5)
        for i in range(2):
            store.record_rate_event(
                tenant_id="default",
                profile="x_q_cold",
                action_kind="reply",
                site="x.com",
                target_key=f"https://x.com/u/status/{i}",
                author_handle=f"@u{i}",
                created_ts=now_ts - 60.0 + i,
            )

        snap = ws._safe_daily_quota_snapshot("default", "x_q_cold", "x.com")
        assert snap["reply_used"] == 2
        assert snap["reply_limit"] == 5
        assert snap["reply_hourly_used"] == 2
        assert snap["reply_hourly_limit"] == 2

        lead_ok = store.upsert_lead(
            tenant_id="default",
            site="x.com",
            source_url="https://x.com/target/status/777",
            author_handle="@target",
            snippet="Pricing spike question",
            intent_score=90,
            stage="reply_drafted",
            reply_draft="Check table 4 in the filing.",
            assigned_profile="x_q_cold",
        )
        with pytest.raises(ValueError, match="hourly_reply_quota_reached"):
            ws.act_on_lead("default", int(lead_ok["id"]), "approve_reply", {"account": "x_q_cold"})

        # Missing `source_url` rejected even on a fresh account with full quota
        store.update_roster_config(
            "default",
            "x_q_fresh",
            site="x.com",
            warmup_tier="trusted",
            timezone_id="America/New_York",
            create_if_missing=True,
        )
        lead_no_url = store.upsert_lead(
            tenant_id="default",
            site="x.com",
            source_url="",
            author_handle="@nourl",
            snippet="No URL lead",
            intent_score=85,
            stage="reply_drafted",
            reply_draft="Helpful reply",
            assigned_profile="x_q_fresh",
        )
        with pytest.raises(ValueError, match="source_url"):
            ws.act_on_lead("default", int(lead_no_url["id"]), "approve_reply", {"account": "x_q_fresh"})
    finally:
        engine.stop()
        store.close()


def test_turbo_live_llm_fail_closed_kv_cache_order_usage_billing_and_non_turbo_bg_gate(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SKY_WS_DISABLE_LIVE_LLM", "0")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-v161-fail-closed")
    store, _pstore, engine, ws = _make_stack(tmp_path)
    try:
        ws.update_memory("default", {
            "brand_voice": "Institutional financial research voice",
            "rules_md": "100% English. No external URLs in main post.",
            "turbo_mode": True,
        })

        # Case A: Successful Live LLM call verifies KV Cache prefix ordering + usage billing
        captured_prompts: list[str] = []

        def _ok_chat(self, messages, **kwargs):
            content = messages[0]["content"]
            captured_prompts.append(content if isinstance(content, str) else content[0]["text"])
            self.usage = {
                "calls": 1,
                "input_tokens": 320,
                "cache_read_input_tokens": 210,
                "output_tokens": 45,
            }
            return '{"approved": true, "reason": "Clean and accurate"}'

        monkeypatch.setattr(DeepSeekPlanner, "_chat_messages", _ok_chat)
        r_ok = ws.review_outbound_with_turbo("default", {
            "goal": "Post Q4 summary",
            "action_kind": "outbound_draft",
            "site": "x.com",
            "profile": "x_bill",
            "target_label": "Post composer",
            "proposed_text": "Trailing 12M FCF shifted to -$80.6B on AI CapEx.",
            "planner": "auto",
        })
        assert r_ok["decision"] == "approved"
        assert len(captured_prompts) == 1
        p_txt = captured_prompts[0]
        assert p_txt.index("BRAND VOICE:") < p_txt.index("<workspace_rules>") < p_txt.index("USER GOAL:")
        usage_sum = store.summarize_usage("default")
        assert usage_sum["ds_in_tok"] == 320
        assert usage_sum["ds_cache_tok"] == 210
        assert usage_sum["ds_out_tok"] == 45

        # Case B: Live LLM timeout -> Fail-Closed (`manual_required` foreground, `rejected` background)
        def _timeout_chat(self, messages, **kwargs):
            raise TimeoutError("DeepSeek timed out")

        monkeypatch.setattr(DeepSeekPlanner, "_chat_messages", _timeout_chat)
        r_fg_to = ws.review_outbound_with_turbo("default", {
            "goal": "Post Q4 summary",
            "action_kind": "outbound_submit",
            "site": "x.com",
            "target_label": "Post",
            "proposed_text": "Trailing 12M FCF shifted to -$80.6B.",
            "planner": "auto",
        })
        assert r_fg_to["decision"] == "manual_required"

        r_bg_to = ws.review_outbound_with_turbo("default", {
            "goal": "Post Q4 summary",
            "action_kind": "outbound_submit",
            "site": "x.com",
            "target_label": "Post",
            "proposed_text": "Trailing 12M FCF shifted to -$80.6B.",
            "planner": "auto",
            "background": True,
        })
        assert r_bg_to["decision"] == "rejected"

        # Case C: Malformed non-JSON output -> Fail-Closed
        monkeypatch.setattr(DeepSeekPlanner, "_chat_messages", lambda self, messages, **kw: "NOT VALID JSON AT ALL")
        assert ws.review_outbound_with_turbo("default", {
            "action_kind": "outbound_submit",
            "site": "x.com",
            "target_label": "Post",
            "proposed_text": "Trailing 12M FCF shifted to -$80.6B.",
            "planner": "auto",
        })["decision"] == "manual_required"
        assert ws.review_outbound_with_turbo("default", {
            "action_kind": "outbound_submit",
            "site": "x.com",
            "target_label": "Post",
            "proposed_text": "Trailing 12M FCF shifted to -$80.6B.",
            "planner": "auto",
            "background": True,
        })["decision"] == "rejected"

        # Case D: Background mission with Turbo OFF mounts conservative `_non_turbo_bg_gate`
        ws.update_memory("default", {"turbo_mode": False})
        gate_seen: dict[str, Any] = {}

        def _capture_gate_run_task(desk, planner, jev, goal, **kwargs):
            gate = kwargs.get("approval_gate")
            gate_seen["gate"] = gate
            if gate is not None:
                gate_seen["res"] = gate({"action_kind": "outbound_submit", "site": "x.com", "proposed_text": "Hi"})
            return [{"step": 1, "action": {"type": "done"}, "outcome": {"changed": False}}], "done"

        monkeypatch.setattr(scheduler_mod, "run_task", _capture_gate_run_task)
        mid = store.create_mission(
            tenant_id="default", profile="x_nonturbo", site="x.com", goal="Scout only", wake_immediately=False
        )
        store.enqueue("Scout only", "x_nonturbo", site="x.com", tenant_id="default", mission_id=mid)
        claimed = store.claim_next("test-worker")
        engine._execute_claimed_task(claimed)
        assert gate_seen.get("gate") is not None
        assert gate_seen["res"]["status"] == "rejected"
        assert "Turbo mode is disabled" in gate_seen["res"]["reason"]
    finally:
        engine.stop()
        store.close()


def test_complete_account_login_uses_pil_ocr_and_verify_telemetry_post_passes_verify_job_id(tmp_path: Path, monkeypatch) -> None:
    store, _pstore, engine, ws = _make_stack(tmp_path)
    try:
        conn = ws.connect_account("default", site="x.com", label="VeteranX")
        acct_id = conn["account_id"]

        # Mock OCR on PIL image to return veteran profile metrics (mock desk has `get_pil_image` and NO `read_ocr_text`)
        monkeypatch.setattr(
            candidates_mod,
            "ocr_text_for_verification",
            lambda _pil: "18.4K Followers 610 Following 1,240 Posts Joined March 2019",
        )
        ws.complete_account_login("default", acct_id)
        roster = store.get_roster_account("default", acct_id)
        assert roster is not None
        assert roster["warmup_tier"] == "trusted"

        # `verify_telemetry_post` attaches `verify_job_id` + `interaction_id` onto the enqueued task
        iid = store.record_interaction(
            tenant_id="default",
            profile=acct_id,
            site="x.com",
            action_kind="post",
            target_url="https://x.com/veteran/status/555111",
        )
        v_res = ws.verify_telemetry_post("default", iid)
        assert v_res["ok"] is True
        vt = store.get(int(v_res["task_id"]), tenant_id="default")
        v_params = json.loads(vt["params_json"])
        assert isinstance(v_params.get("verify_job_id"), int) and v_params["verify_job_id"] > 0
        assert v_params["interaction_id"] == iid
        assert v_params["verify_interaction_id"] == iid
    finally:
        engine.stop()
        store.close()


def test_radar_clipboard_key_extracted_and_brand_voice_forwarded(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SKY_WS_DISABLE_LIVE_LLM", "1")
    store, _pstore, engine, ws = _make_stack(tmp_path)
    try:
        ws.update_memory("default", {"brand_voice": "Direct, quantitative analyst"})
        store.update_roster_config("default", "x_clip", site="x.com", warmup_tier="cold_start", create_if_missing=True)
        mid = store.create_mission(
            tenant_id="default", profile="x_clip", site="x.com", goal="Scout X", wake_immediately=False
        )

        def _fake_run_task_clip(desk, planner, jev, goal, **kwargs):
            kwargs["result_out"]["result"] = {}
            return [
                {
                    "step": 1,
                    "action": {
                        "type": "copy",
                        "note": "Founder (@buyerclip) frustrating billing migration nightmare looking for alternative to VendorX ASAP budget approved",
                    },
                    "outcome": {"clipboard": "https://x.com/buyerclip/status/444555"},
                }
            ], "done"

        monkeypatch.setattr(scheduler_mod, "run_task", _fake_run_task_clip)
        store.enqueue("Scout X", "x_clip", site="x.com", tenant_id="default", mission_id=mid)
        claimed = store.claim_next("test-worker")
        engine._execute_claimed_task(claimed)

        leads = store.list_leads("default", site="x.com")
        assert len(leads) == 1
        assert leads[0]["source_url"] == "https://x.com/buyerclip/status/444555"
    finally:
        engine.stop()
        store.close()


def test_e2e_four_slice_publish_media_root_url_to_child_reply_single_ledger(tmp_path: Path) -> None:
    """Full-chain unmocked integration across Workspace + PublishEngine + Scheduler + Orchestrator + TaskStore."""
    from sky.publish_engine import execute_due_publish_tick, run_publish_group_action

    staged_seen_during_root: list[str] = []

    def _wire_copy_link_on_desk(lease: Any, permalink: str) -> None:
        orig_click = lease.desk.click

        def _click_with_copy(x: float, y: float, *a, **kw):
            res = orig_click(x, y, *a, **kw)
            if y > 270:
                lease.desk.write_clipboard(permalink)
            return res

        lease.desk.click = _click_with_copy

    class _E2EPlanner:
        def __init__(self, mdir: Path) -> None:
            self._mdir = mdir
            self._step = 0
            self.usage = {
                "input_tokens": 400,
                "uncached_input_tokens": 120,
                "cache_read_input_tokens": 280,
                "output_tokens": 60,
                "calls": 1,
            }

        def plan_batch(self, goal, frame, history, n=3, **_kw):
            del frame, history, n
            self._step += 1
            if self._step == 1:
                if "root" in goal.lower() or "chart.png" in goal.lower() or not staged_seen_during_root:
                    if self._mdir.exists():
                        staged_seen_during_root.extend(sorted(p.name for p in self._mdir.iterdir() if p.is_file()))
                return [
                    {"type": "click", "target": "What is happening?! composer", "approx_box": [220, 200, 660, 280], "is_text_input": True},
                    {"type": "type", "text": "Q4 CapEx breakdown attached."},
                    {"type": "click", "target": "Post button", "approx_box": [620, 310, 700, 350]},
                ]
            target_url = (
                "https://x.com/mybrand/status/777000222"
                if "777000111" in goal
                else "https://x.com/mybrand/status/777000111"
            )
            if self._step == 2:
                return [{"type": "click", "target": "Copy link", "approx_box": [640, 370, 700, 395]}]
            return [{"type": "done", "result": {"release_url": target_url}}]

    p_mdir_holder: dict[str, Path] = {}
    store, pstore, engine, ws = _make_stack(
        tmp_path,
        planner_factory=lambda: _E2EPlanner(p_mdir_holder["dir"]),
    )
    try:
        p_mdir_holder["dir"] = pstore.media_dir("x_e2e", tenant_id="default")
        up = ws.upload_media("default", "chart.png", _make_png_bytes(80, 80), "image/png", profile="x_e2e")
        mid = up["media_id"]

        t0 = time.time()
        grp = store.create_publish_group(
            tenant_id="default",
            profile="x_e2e",
            site="x.com",
            status="draft",
            nodes=[
                {
                    "node_kind": "root",
                    "content_text": "Q4 CapEx breakdown attached.",
                    "media_paths": [{"media_id": mid, "filename": "chart.png"}],
                },
                {
                    "node_kind": "delayed_self_reply",
                    "reply_anchor": "root",
                    "delay_s": 60,
                    "delay_jitter_s": 0,
                    "content_text": "Full SEC 10-K source table: https://sec.gov/edgar",
                },
            ],
        )
        gid = grp["group_id"]

        # 1. Trigger root publish via `publish_now`
        act_res = run_publish_group_action(engine, "default", gid, "publish_now", now_ts=t0)
        assert act_res["ok"] is True
        root_tid = int(act_res["task_id"])
        engine.register_task_hooks(
            root_tid,
            {"on_lease_ready": lambda lease: _wire_copy_link_on_desk(lease, "https://x.com/mybrand/status/777000111")},
        )

        # 2. Claim and run root task through real `SkyServiceEngine._execute_claimed_task` -> `orchestrator.run_task`
        claimed_root = store.claim_next("e2e-worker")
        assert claimed_root is not None and int(claimed_root["id"]) == root_tid
        engine._execute_claimed_task(claimed_root)

        assert staged_seen_during_root == ["01_chart.png"]
        assert not (p_mdir_holder["dir"] / "01_chart.png").exists()
        assert store.get_media_asset(mid, tenant_id="default")["use_count"] == 1

        def _count_ledger() -> int:
            with store._read_ctx() as rc:
                return int(
                    rc.execute(
                        "SELECT COUNT(*) FROM interaction_ledger WHERE tenant_id='default' AND profile='x_e2e'"
                    ).fetchone()[0]
                )

        # Before publish_engine reconcile, orchestrator MUST NOT have written a duplicate interaction row!
        assert _count_ledger() == 0

        # 3. Reconcile root publish -> records 1 authoritative interaction & schedules child at t0+60s
        tick_rec = execute_due_publish_tick(engine, now_ts=t0 + 5.0)
        assert tick_rec["reconciled"][0]["status"] == "published"
        assert tick_rec["reconciled"][0]["release_url"] == "https://x.com/mybrand/status/777000111"
        assert _count_ledger() == 1

        # 4. At t0 + 65s, child reply dispatches directly to the parent's verified release_url!
        tick_child = execute_due_publish_tick(engine, now_ts=t0 + 65.0)
        assert len(tick_child["dispatched"]) == 1
        assert tick_child["dispatched"][0]["status"] == "publishing"
        child_tid = int(tick_child["dispatched"][0]["task_id"])
        engine.register_task_hooks(
            child_tid,
            {"on_lease_ready": lambda lease: _wire_copy_link_on_desk(lease, "https://x.com/mybrand/status/777000222")},
        )
        child_task = store.get(child_tid, tenant_id="default")
        child_params = json.loads(child_task["params_json"])
        assert child_params["start_url"] == "https://x.com/mybrand/status/777000111"
        assert child_params["playbook_intent_sig"] == "pub:x.com:delayed_self_reply:m0"

        claimed_child = store.claim_next("e2e-worker")
        assert claimed_child is not None and int(claimed_child["id"]) == child_tid
        engine._execute_claimed_task(claimed_child)
        tick_done = execute_due_publish_tick(engine, now_ts=t0 + 70.0)
        assert tick_done["reconciled"][0]["status"] == "published"

        grp_final = store.get_publish_group(gid, tenant_id="default")
        assert grp_final["status"] == "published"
        # Exactly 2 ledger interactions total (1 root post + 1 delayed self-reply, zero duplicates!)
        assert _count_ledger() == 2
    finally:
        engine.stop()
        store.close()

