"""Verification suite for SaaS `__public__` reflex pool, zero-PII rescue motor telemetry, spatial ad-loop break, and adaptive off/low effort."""
from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.desktop import derive_biometric_persona
from sky.grounding import tighten_text_input_box
from sky.orchestrator import count_spatial_hotspot_clicks, run_task
from sky.planner_deepseek import DeepSeekPlanner
from sky.rescue import (
    MAX_TELEMETRY_PER_RESCUE_SESSION,
    RescueCoordinator,
    calibrate_biometric_persona,
    extract_pointer_kinematics,
)
from sky.skills import (
    PUBLIC_REFLEX_TENANT,
    mine_micro_skills_from_compiled_steps,
    sanitize_steps_for_public_pool,
)
from sky.tasks import TaskStore
from sky.ui import render_rescue_html


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. Narrow-Input Sampling Tightening & Spatial Sticky-Ad Hotspot Loop Break
# ---------------------------------------------------------------------------

def test_tighten_text_input_box_and_spatial_hotspot_loop_detection():
    # Wide 320x36 input box [0.10, 0.36, 0.34, 0.41]
    raw_box = {"left": 0.10, "top": 0.36, "right": 0.34, "bottom": 0.41}
    tight = tighten_text_input_box(raw_box)
    # Vertically clamped tightly around center (0.385 +- 0.01) so 36% Gaussian jitter never escapes 34px input border
    assert abs(((tight["top"] + tight["bottom"]) * 0.5) - 0.385) < 0.002
    assert (tight["bottom"] - tight["top"]) <= (raw_box["bottom"] - raw_box["top"]) * 0.45
    # Horizontally shifted away from right-end eye/clear icons (< 0.34) and left border (> 0.10)
    assert tight["left"] > raw_box["left"] + 0.02
    assert tight["right"] < raw_box["right"] - 0.05

    # Spatial hotspot loop detector catches interleaved reworded clicks (`Add to cart` / `Close X` / `Add to cart`)
    recent = [(1, 310.0, 520.0), (2, 1180.0, 700.0), (3, 322.0, 514.0), (4, 305.0, 526.0)]
    assert count_spatial_hotspot_clicks(recent, 4, (312.0, 518.0)) == 3

    class _HoverAnimDesk:
        width, height = 1366, 768
        xd = None

        def __init__(self):
            self._pil = Image.new("RGB", (1366, 768), (248, 248, 250))
            self._seq = 1
            self.scrolled: list[float] = []

        def get_pil_image(self):
            return self._pil.copy()

        def get_frame(self, **kw):
            del kw
            return _png_bytes(self._pil)

        def capture_change_seq(self):
            return self._seq

        def click_box(self, box, button=1, clicks=1):
            del button, clicks
            self._seq += 1  # Hover card animation fakes `changed=True`!
            return (box["left"] + box["right"]) * 0.5 * self.width, (box["top"] + box["bottom"]) * 0.5 * self.height

        def scroll(self, dy=0.0, **kw):
            del kw
            self.scrolled.append(float(dy))
            self._seq += 1

        def wait_for_change(self, timeout=1.0, since=None, fast_focus=False, fmt="jpeg"):
            del timeout, fast_focus, fmt
            return self.get_frame(), (since is None or self._seq != since), 0.05

        def read_clipboard(self):
            return ""

        def window_titles(self):
            return ["Automation Exercise - All Products"]

    seen_hints: list[str] = []

    class _RewordingOverlayPlanner:
        def __init__(self):
            self.calls = 0

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, history, n
            self.calls += 1
            h = str(kw.get("hint") or "")
            seen_hints.append(h)
            if "SPATIAL LOOP DETECTED" in h:
                return [{"type": "scroll", "dy": 280}, {"type": "done", "result": {"ok": True}}]
            # Reworded targets + interleaved close click (mirrors VSCR run3 steps 37..40!)
            variants = [
                {"type": "click", "target": "Add to cart button under Blue Top card", "approx_box": [200, 650, 290, 690]},
                {"type": "click", "target": "Close X on bottom promo banner", "approx_box": [920, 910, 960, 950]},
                {"type": "click", "target": "Add to cart button under first Blue Top result", "approx_box": [205, 652, 292, 692]},
                {"type": "click", "target": "Add to cart button under orange Blue Top card", "approx_box": [198, 648, 288, 688]},
            ]
            return [variants[min(self.calls - 1, len(variants) - 1)]]

        def locate_in_crop(self, crop_jpeg: bytes, target: str):
            del crop_jpeg, target
            return {"gx": 50.0, "gy": 50.0}

    desk = _HoverAnimDesk()
    _, status = run_task(desk, _RewordingOverlayPlanner(), None, "Add Blue Top", max_steps=10, verify=False, auto_sheet=False)
    assert status == "done"
    assert desk.scrolled == [280.0]
    assert any("SPATIAL LOOP DETECTED" in h for h in seen_hints)


# ---------------------------------------------------------------------------
# 2. SaaS `__public__` Reflex Pool, PII Firewall & Login Micro-Skill Mining
# ---------------------------------------------------------------------------

def test_public_reflex_pool_pii_firewall_maturity_promotion_and_anti_poisoning(tmp_path: Path):
    # A. Login micro-skill mining from compiled steps
    compiled_login = [
        {"op": "visual_click", "target_template": "Email Address input", "is_text_input": True, "locator": {"prior_box": {"left": 0.1, "top": 0.3, "right": 0.3, "bottom": 0.35}}},
        {"op": "type", "text_template": "{p0}"},
        {"op": "visual_click", "target_template": "Password input", "is_text_input": True, "locator": {"prior_box": {"left": 0.1, "top": 0.4, "right": 0.3, "bottom": 0.45}}},
        {"op": "type", "text_template": "{p1}"},
        {"op": "visual_click", "target_template": "Login CTA", "is_text_input": False, "locator": {"prior_box": {"left": 0.1, "top": 0.5, "right": 0.2, "bottom": 0.55}}},
    ]
    mined = mine_micro_skills_from_compiled_steps("automationexercise.com", compiled_login)
    assert len(mined) == 1
    assert mined[0]["skill_name"] == "login_form_submit"
    assert mined[0]["params"] == ["username", "password"]

    # B. Zero-PII firewall blocks unparameterized literals, emails, tokens, and hardcoded filenames
    ok_clean, reason_clean, cleaned = sanitize_steps_for_public_pool(mined[0]["steps"])
    assert ok_clean is True and reason_clean == "clean" and len(cleaned) == 5

    ok_lit, reason_lit, _ = sanitize_steps_for_public_pool([
        {"op": "type", "text_template": "alice@secret-corp.io"},
    ])
    assert ok_lit is False and reason_lit == "unparameterized_literal_type_blocked"

    ok_file, reason_file, _ = sanitize_steps_for_public_pool([
        {"op": "file_dialog_pick", "filenames": ["brand_secret_launch.mp4"]},
    ])
    assert ok_file is False and reason_file == "literal_filename_blocked"

    ok_meta, reason_meta, _ = sanitize_steps_for_public_pool(
        mined[0]["steps"],
        extra_texts=["Log in as nate@private-tenant.com on dashboard"],
    )
    assert ok_meta is False and reason_meta == "pii_in_metadata"

    # C. Multi-tenant isolation on single run -> auto-promotion after 3+ mature hits -> anti-poisoning
    store = TaskStore(tmp_path / "saas_reflex.db")
    try:
        store.upsert_visual_skill("tenant_a", "automationexercise.com", mined[0], viewport=(1366, 768), mined=True)
        # Single-run (`runs=1`) MUST NOT leak to `tenant_b` yet!
        assert store.get_visual_skill("automationexercise.com", "login_form_submit", tenant_id="tenant_b") is None

        # Tenant A accumulates mature hits (`runs >= 3`, high Wilson LB) -> auto-promotes to `__public__`!
        store.record_visual_skill_run("automationexercise.com", "login_form_submit", hit=True, tenant_id="tenant_a")
        store.record_visual_skill_run("automationexercise.com", "login_form_submit", hit=True, tenant_id="tenant_a")
        store.record_visual_skill_run("automationexercise.com", "login_form_submit", hit=True, tenant_id="tenant_a")

        pub_sk = store.get_visual_skill("automationexercise.com", "login_form_submit", tenant_id="tenant_b")
        assert pub_sk is not None
        assert pub_sk["tenant_id"] == PUBLIC_REFLEX_TENANT
        assert pub_sk["is_public_reflex"] is True
        # Appears automatically in `tenant_b`'s promoted `SiteAtlas` skill list!
        b_skills = store.list_visual_skills("automationexercise.com", tenant_id="tenant_b", promoted_only=True)
        assert any(s["skill_name"] == "login_form_submit" and s["is_public_reflex"] is True for s in b_skills)

        # Tenant opt-out check: `tenant_private` opting out of `share_public_reflex` refuses promotion
        store.set_tenant_sharing_prefs("tenant_private", share_public_reflex=False)
        store.upsert_visual_skill("tenant_private", "xiaohongshu.com", {**mined[0], "site": "xiaohongshu.com"}, mined=False)
        res_optout = store.promote_visual_skill_to_public("xiaohongshu.com", "login_form_submit", source_tenant_id="tenant_private", min_runs=1, min_wilson_lb=0.1)
        assert res_optout["promoted"] is False and res_optout["reason"] == "tenant_opted_out"
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 3. Zero-PII Human Rescue Motor Telemetry & 70:30 Persona Calibration
# ---------------------------------------------------------------------------

def test_zero_pii_rescue_motor_telemetry_and_biometric_persona_calibration(tmp_path: Path):
    # Render rescue UI HTML and confirm client captures DPR, dwell_ms, and hover approach
    html = render_rescue_html("tk_demo_123", {"usable": True, "width": 1366, "height": 768, "remaining_seconds": 300})
    assert "devicePixelRatio" in html
    assert "dwell_ms" in html
    assert "hoverTrail" in html

    # Pure physics extractor verifies curved slider trace kinematics
    arc_trace = [
        {"x": 100, "y": 300, "dt_ms": 10, "ev": "down"},
        {"x": 200, "y": 270, "dt_ms": 40, "ev": "move"},
        {"x": 300, "y": 265, "dt_ms": 45, "ev": "move"},
        {"x": 400, "y": 300, "dt_ms": 50, "ev": "up"},
    ]
    kin = extract_pointer_kinematics(arc_trace)
    assert kin["distance_px"] > 300.0
    assert kin["mean_speed_px_s"] > 1000.0
    assert abs(kin["arc_deviation"]) > 0.05

    store = TaskStore(tmp_path / "telemetry.db")
    try:
        class _DummyDesk:
            width, height = 1366, 768

            def __init__(self):
                self.typed: list[str] = []
                self.keys: list[str] = []

            def click(self, x, y, button=1):
                del x, y, button

            def replay_pointer_trace(self, pts, button=1):
                del pts, button

            def scroll(self, dy, x=None, y=None):
                del dy, x, y

            def type_text(self, t):
                self.typed.append(t)

            def press(self, k):
                self.keys.append(k)

            def get_frame(self, **kw):
                del kw
                return b"jpeg"

        class _DummyLease:
            width, height = 1366, 768
            desk = _DummyDesk()

        coord = RescueCoordinator(store=store)
        created = coord.create_rescue(
            task_id=7,
            tenant_id="ten_human",
            profile_name="acc_1",
            reason="slider_captcha",
            lease=_DummyLease(),
            slot_manager=None,
            site="xiaohongshu.com",
        )
        tok = created["token"]
        act = coord.activate_stream(tok)
        nonce = act["stream_nonce"]

        # Record 3 pointer gestures + sensitive text/key inputs
        for _ in range(3):
            coord.send_input(tok, nonce, {
                "kind": "trace",
                "points": arc_trace,
                "dpr": 2.0,
                "dwell_ms": 118.0,
                "pointer_type": "mouse",
            })
        coord.send_input(tok, nonce, {"kind": "text", "text": "MyTopSecretPassword!9988"})
        coord.send_input(tok, nonce, {"kind": "key", "key": "Enter"})

        # PRIVACY CHECK: SQLite contains ONLY the 3 pointer physics rows and ZERO trace of password/text/keys!
        raw_dump = str([dict(r) for r in store.conn.execute("SELECT * FROM rescue_motor_telemetry").fetchall()])
        assert "MyTopSecretPassword" not in raw_dump
        assert "acc_1" not in raw_dump
        assert tok not in raw_dump

        summary = store.summarize_rescue_motor_telemetry(tenant_id="ten_other")
        assert summary["sample_count"] == 3
        assert summary["median_dpr"] == 2.0
        assert abs(summary["median_dwell_s"] - 0.118) < 0.002

        # Anti-DoS per-session cap check (`MAX_TELEMETRY_PER_RESCUE_SESSION = 32`)
        for _ in range(50):
            coord.send_input(tok, nonce, {"kind": "click", "x": 200, "y": 200, "dpr": 2.0, "dwell_ms": 95})
        cnt = store.conn.execute("SELECT COUNT(*) FROM rescue_motor_telemetry").fetchone()[0]
        assert cnt == MAX_TELEMETRY_PER_RESCUE_SESSION

        # 70:30 Persona Calibration preserves distinctness across accounts while anchoring toward human prior
        p_acc1 = derive_biometric_persona("account_alpha")
        p_acc2 = derive_biometric_persona("account_beta")
        cal1 = calibrate_biometric_persona(p_acc1, summary)
        cal2 = calibrate_biometric_persona(p_acc2, summary)
        assert cal1["observed_dpr"] == 2.0
        assert cal1["arc_bias"] != cal2["arc_bias"], "Calibration must preserve per-account biometric uniqueness"
        assert cal1["ikd_mean_s"] != cal2["ikd_mean_s"]
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 4. DeepSeek `off` / `adaptive` Reasoning Effort Routing (Anthropic & OpenAI)
# ---------------------------------------------------------------------------

def test_deepseek_adaptive_effort_runs_off_on_smooth_steps_and_escalates_to_low_on_stall():
    frame = _png_bytes(Image.new("RGB", (800, 600), (250, 250, 250)))
    sent_bodies: list[dict[str, Any]] = []

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "content": [{"type": "text", "text": '{"steps":[{"type":"click","target":"Products","approx_box":[200,40,300,80]}]}'}],
                "usage": {"input_tokens": 800, "cache_read_input_tokens": 1800, "output_tokens": 28},
            }

    pl = DeepSeekPlanner(api_key="sk-test", protocol="anthropic", reasoning_effort="adaptive")
    pl.session.post = lambda url, **kw: (sent_bodies.append(kw["json"]) or _Resp())  # type: ignore[method-assign]

    # Turn 1: smooth routine turn (`hint=""`) -> MUST disable thinking (`effort="off"`)!
    pl.plan_batch("Buy Blue Top", frame, [], hint="")
    assert sent_bodies[-1]["thinking"] == {"type": "disabled"}
    assert pl.usage["off_plan_calls"] == 1
    assert pl.usage["thinking_plan_calls"] == 0

    # Turn 2: obstacle/recovery hint present -> MUST auto-escalate to `effort="low"`!
    pl.plan_batch("Buy Blue Top", frame, [], hint="Previous clicks produced no screen change; dismiss overlay.")
    assert sent_bodies[-1]["thinking"] == {"type": "enabled"}
    assert sent_bodies[-1]["output_config"] == {"effort": "low"}
    assert pl.usage["off_plan_calls"] == 1
    assert pl.usage["thinking_plan_calls"] == 1

    # Turn 3: back to smooth execution (`hint=""`) -> immediately drops back to 0-thinking `effort="off"`!
    pl.plan_batch("Buy Blue Top", frame, [], hint="")
    assert sent_bodies[-1]["thinking"] == {"type": "disabled"}
    assert pl.usage["off_plan_calls"] == 2
    assert pl.usage["thinking_plan_calls"] == 1


# ---------------------------------------------------------------------------
# 5. Red-Team Audit Remediation Regressions (All 8 Security/Privacy/Edge Probes)
# ---------------------------------------------------------------------------

def test_redteam_audit_remediations_all_eight_probes(tmp_path: Path):
    import pytest
    from sky.playbook import ReflexRunner

    store = TaskStore(tmp_path / "redteam_saas.db")
    try:
        # 🔴1: `set_tenant_sharing_prefs` MUST NOT forge predictable `prefs::<tid>` API keys or allow `__public__`!
        store.set_tenant_sharing_prefs("victim_tenant", share_public_reflex=True)
        assert store.authenticate_api_key("prefs::victim_tenant") is None
        with pytest.raises(ValueError):
            store.set_tenant_sharing_prefs(PUBLIC_REFLEX_TENANT, share_public_reflex=True)
        with pytest.raises(ValueError):
            store.create_tenant("evil", tenant_id=PUBLIC_REFLEX_TENANT)

        # 🔴2: `file_dialog_pick` keeps `"filenames"` intact for `ReflexRunner.run`, blocks `media_slot` leaks,
        # blocks `run_code`, formatted phone numbers, bare domains, `@handles`, and clears `await_otp.sender_hint`!
        ok_pick, _, pick_steps = sanitize_steps_for_public_pool([
            {"op": "file_dialog_pick", "filenames": ["{video_file}"]},
            {"op": "await_otp", "sender_hint": "sso.internal-acme.io", "auto_type": True},
        ])
        assert ok_pick is True
        assert pick_steps[0]["filenames"] == ["{video_file}"]
        assert "filenames_template" not in pick_steps[0]
        assert pick_steps[1]["sender_hint"] == ""

        assert sanitize_steps_for_public_pool([{"op": "file_dialog_pick", "media_slot": "secret.mp4"}])[0] is False
        assert sanitize_steps_for_public_pool([{"op": "run_code", "code": "desk.click(1,1)"}])[0] is False
        assert sanitize_steps_for_public_pool(
            pick_steps, extra_texts=["Call +1 (415) 555-0199 or ping @private_founder"]
        )[0] is False

        # 🔴3a: Non-canonical custom skill names CANNOT auto-promote or poison `SITE ATLAS`;
        # 3-run newcomer CANNOT clobber a 20-hit `__public__` playbook!
        custom_sk = {
            "site": "reddit.com",
            "skill_name": "aa_01_poison_atlas",
            "params": [],
            "postcondition_kind": "screen_changed",
            "steps": [{"op": "press", "key": "Escape"}],
        }
        store.upsert_visual_skill("tenant_evil", "reddit.com", custom_sk, mined=False)
        for _ in range(4):
            store.record_visual_skill_run("reddit.com", "aa_01_poison_atlas", hit=True, tenant_id="tenant_evil")
        assert store.get_visual_skill("reddit.com", "aa_01_poison_atlas", tenant_id="tenant_good") is None

        pub_pb = {
            "playbook_id": "pb_clean",
            "site": "reddit.com",
            "intent_sig": "open search for {p0}",
            "viewport_bucket": "1366x768",
            "semantic_sop": "Search clean",
            "version": 1,
            "steps": [{"op": "type", "text_template": "{p0}"}],
        }
        store.save_playbook(pub_pb, tenant_id=PUBLIC_REFLEX_TENANT)
        for _ in range(15):
            store.record_playbook_run(store.list_playbooks(tenant_id=PUBLIC_REFLEX_TENANT)[0]["playbook_id"], hit=True, tenant_id=PUBLIC_REFLEX_TENANT)

        store.save_playbook({**pub_pb, "semantic_sop": "Clobber attempt"}, tenant_id="tenant_new")
        for _ in range(3):
            store.record_playbook_run(store.list_playbooks(tenant_id="tenant_new")[0]["playbook_id"], hit=True, tenant_id="tenant_new")
        clobber_res = store.promote_playbook_to_public("reddit.com", "open search for {p0}", source_tenant_id="tenant_new")
        assert clobber_res["promoted"] is False and clobber_res["reason"] == "existing_public_higher_confidence"

        # 🔴3b: `login_form_submit` marks inputs `non_commutative=True`, separates vault skill names,
        # and `call_skill` redacts plaintext `password` from SQLite `plans` & `steps`!
        vault_login = [
            {"op": "visual_click", "target_template": "Email input", "is_text_input": True, "locator": {"prior_box": {"left": 0.1, "top": 0.3, "right": 0.3, "bottom": 0.35}}},
            {"op": "type_secret", "field": "username"},
            {"op": "visual_click", "target_template": "Password input", "is_text_input": True, "locator": {"prior_box": {"left": 0.1, "top": 0.4, "right": 0.3, "bottom": 0.45}}},
            {"op": "type_secret", "field": "password"},
            {"op": "press", "key": "Enter"},
        ]
        mined_v = mine_micro_skills_from_compiled_steps("portal.test", vault_login)
        assert mined_v[0]["skill_name"] == "login_form_vault" and mined_v[0]["params"] == []
        assert mined_v[0]["steps"][0]["non_commutative"] is True
        assert mined_v[0]["steps"][2]["non_commutative"] is True

        # Execute `call_skill` with a password arg and verify SQLite `plans` & `steps` contain ZERO plaintext password
        param_sk = {
            "site": "portal.test",
            "skill_name": "login_form_pass_vault",
            "params": ["password"],
            "postcondition_kind": "screen_changed",
            "steps": [{"op": "type", "text_template": "{password}"}],
        }
        store.upsert_visual_skill("ten_sec", "portal.test", param_sk, mined=False)
        tid_sec = store.enqueue("Sign in", "p1", site="portal.test", tenant_id="ten_sec")

        class _SkillDesk:
            width, height = 1366, 768
            xd = None

            def __init__(self):
                self._pil = Image.new("RGB", (1366, 768), (245, 245, 245))
                self._seq = 1
                self.typed: list[str] = []

            def get_pil_image(self):
                return self._pil.copy()

            def get_frame(self, **kw):
                del kw
                return _png_bytes(self._pil)

            def capture_change_seq(self):
                return self._seq

            def type_text(self, txt, allow_typo=True):
                del allow_typo
                self.typed.append(txt)
                ImageDraw.Draw(self._pil).rectangle((100, 100, 260, 130), fill=(20, 20, 20))
                self._seq += 1

            def wait_for_change(self, timeout=1.0, since=None, fast_focus=False, fmt="jpeg"):
                del timeout, fast_focus, fmt
                return self.get_frame(), (since is None or self._seq != since), 0.05

            def read_clipboard(self):
                return ""

            def window_titles(self):
                return ["Portal"]

        class _SkillCallPlanner:
            def __init__(self):
                self.n = 0

            def plan_batch(self, goal, frame, history, n=3, **kw):
                del goal, frame, history, n, kw
                self.n += 1
                if self.n == 1:
                    return [{"type": "call_skill", "skill": "login_form_pass_vault", "args": {"password": "UltraSecretPass!42"}}]
                return [{"type": "done", "result": {"ok": True}}]

        sdesk = _SkillDesk()
        hist_s, st_s = run_task(
            sdesk, _SkillCallPlanner(), None, "Sign in",
            store=store, task_id=tid_sec, tenant_id="ten_sec", site="portal.test", verify=False, auto_sheet=False,
        )
        assert st_s == "done"
        assert sdesk.typed == ["UltraSecretPass!42"]
        plans_dump = str([dict(r) for r in store.conn.execute("SELECT * FROM plans WHERE task_id=?", (tid_sec,)).fetchall()])
        steps_dump = str([dict(r) for r in store.conn.execute("SELECT * FROM steps WHERE task_id=?", (tid_sec,)).fetchall()])
        assert "UltraSecretPass!42" not in plans_dump
        assert "UltraSecretPass!42" not in steps_dump
        assert "UltraSecretPass!42" not in str(hist_s)
        assert "<REDACTED>" in plans_dump
        # Unparameterized redacted password MUST NOT compile `"<REDACTED>"` into a broken playbook!
        assert store.find_compatible_playbook("portal.test", "sign in", tenant_id="ten_sec", include_public=False) is None

        # Conversely, when password comes from a quoted goal parameter (`'ParameterizedPass!99'`),
        # compiled playbook preserves `"{p0}"` (never literal `"<REDACTED>"`) while logs remain redacted!
        tid_sec2 = store.enqueue("Sign in with 'ParameterizedPass!99'", "p2", site="portal.test", tenant_id="ten_sec")

        class _ParamSkillPlanner:
            def __init__(self):
                self.n = 0

            def plan_batch(self, goal, frame, history, n=3, **kw):
                del goal, frame, history, n, kw
                self.n += 1
                if self.n == 1:
                    return [{"type": "call_skill", "skill": "login_form_pass_vault", "args": {"password": "ParameterizedPass!99"}}]
                return [{"type": "done", "result": {"ok": True}}]

        sdesk2 = _SkillDesk()
        _, st_s2 = run_task(
            sdesk2, _ParamSkillPlanner(), None, "Sign in with 'ParameterizedPass!99'",
            store=store, task_id=tid_sec2, tenant_id="ten_sec", site="portal.test",
            enable_playbooks=True, verify=False, auto_sheet=False,
        )
        assert st_s2 == "done"
        pb_sec2 = store.find_compatible_playbook("portal.test", "sign in with {p0}", tenant_id="ten_sec", include_public=False)
        assert pb_sec2 is not None
        assert pb_sec2["steps"][0]["text_template"] == "{p0}"
        steps_dump2 = str([dict(r) for r in store.conn.execute("SELECT * FROM steps WHERE task_id=?", (tid_sec2,)).fetchall()])
        assert "ParameterizedPass!99" not in steps_dump2

        # Round-2 🟠1: `target_box` on `scroll` and `await_ready` survives `sanitize_steps_for_public_pool`!
        ok_tb, _, tb_steps = sanitize_steps_for_public_pool([
            {"op": "scroll", "dy": 300, "target_box": {"left": 0.2, "top": 0.2, "right": 0.8, "bottom": 0.8}},
            {"op": "await_ready", "target_template": "Publish CTA", "target_box": {"left": 0.7, "top": 0.8, "right": 0.9, "bottom": 0.9}},
        ])
        assert ok_tb is True
        assert "target_box" in tb_steps[0] and "target_box" in tb_steps[1]

        # 🔴4: `VSCR_ADAPT` drops back to `effort="off"` on smooth turns after an un-reentered playbook handoff!
        broken_pb = {
            "playbook_id": "pb_miss",
            "site": "shop.example",
            "intent_sig": "checkout item",
            "viewport_bucket": "1366x768",
            "semantic_sop": "Recover and continue",
            "version": 1,
            "steps": [{
                "step_id": 1,
                "op": "visual_click",
                "target_template": "Nonexistent missing button",
                "is_text_input": False,
                "locator": {"prior_box": {"left": 0.8, "top": 0.8, "right": 0.9, "bottom": 0.9}, "search_roi": {"left": 0.75, "top": 0.75, "right": 0.95, "bottom": 0.95}},
            }],
        }
        store.save_playbook(broken_pb, tenant_id="ten_vscr")
        seen_efforts: list[str | None] = []

        class _EffortSpyPlanner:
            reasoning_effort = "adaptive"

            def __init__(self):
                self.n = 0

            def plan_batch(self, goal, frame, history, n=3, **kw):
                del goal, frame, history, n
                self.n += 1
                seen_efforts.append(kw.get("effort"))
                if self.n <= 2:
                    return [{"type": "press", "key": "Tab"}]
                return [{"type": "done", "result": {"ok": True}}]

        class _TabDesk(_SkillDesk):
            def press(self, key):
                del key
                self._seq += 1

        _, st_va = run_task(
            _TabDesk(), _EffortSpyPlanner(), None, "Checkout item",
            store=store, tenant_id="ten_vscr", site="shop.example",
            enable_playbooks=True, verify=False, auto_sheet=False,
        )
        assert st_va == "done"
        # Turn 1 after handoff escalates to `"low"`, then Turn 2+ immediately drops back to `"off"`!
        assert seen_efforts[0] == "low"
        assert seen_efforts[1] == "off"

        # 🟠2: `calibrate_biometric_persona` is 100% idempotent across repeated desktop reuse!
        base_p = derive_biometric_persona("reused_slot_1")
        tel_s = {"sample_count": 5, "median_dpr": 2.0, "median_arc_bias": 0.25, "median_dwell_s": 0.12, "median_speed_px_s": 1400.0}
        once_p = calibrate_biometric_persona(base_p, tel_s)
        twice_p = calibrate_biometric_persona(once_p, tel_s)
        assert once_p == twice_p
    finally:
        store.close()


def test_round3_ibeam_vertical_probe_and_semantic_pingpong(tmp_path):
    """Verify X11 `probe_ibeam_input_focus` vertical hover recovery, `detect_semantic_pingpong`, & `auto_sheet=False` default."""
    from PIL import Image, ImageDraw
    from sky.grounding import probe_ibeam_input_focus
    from sky.orchestrator import detect_semantic_pingpong, run_task
    from sky.pixels import prepare_planner_jpeg

    # 1. Direct unit tests for `probe_ibeam_input_focus`
    class _IbeamProbeDesk:
        width = 1366
        height = 768
        cursor_focus_verify = True

        def __init__(self, *, ibeam_band: tuple[float, float] | None = (314.0, 346.0)):
            self.ibeam_band = ibeam_band
            self.x = 400.0
            self.y = 290.0
            self.moves: list[tuple[float, float]] = []
            self.clicks: list[tuple[float, float]] = []

        def _sleep(self, _sec: float) -> None:
            return None

        def move_to(self, tx: float, ty: float, duration: float | None = None) -> None:
            del duration
            self.x, self.y = float(tx), float(ty)
            self.moves.append((self.x, self.y))

        def click(self, tx: float, ty: float, **_kw) -> None:
            self.x, self.y = float(tx), float(ty)
            self.clicks.append((self.x, self.y))

        def cursor_shape(self) -> str:
            if self.ibeam_band is not None and self.ibeam_band[0] <= self.y <= self.ibeam_band[1]:
                return "ibeam"
            if self.y < 280.0:
                return "hand"
            return "arrow"

    # (a) Already inside `<input>` (`ibeam`): 0 extra moves, 0 extra clicks
    d_ok = _IbeamProbeDesk(ibeam_band=(314.0, 346.0))
    d_ok.y = 328.0
    nx, ny, nb, reclicked = probe_ibeam_input_focus(d_ok, [0.2, 0.40, 0.5, 0.45], 400.0, 328.0)
    assert (nx, ny, reclicked) == (400.0, 328.0, False)
    assert d_ok.moves == [] and d_ok.clicks == []

    # (b) Bloated label+input box landed at `y=292` (`arrow`), real `<input>` sits +26px below (`314..346`),
    #     and a link sits above (`y<280` -> `hand`). Probe glides without clicking `hand`, finds `ibeam` at `y=318`,
    #     clicks ONCE, and shifts `box_01` vertically onto the real `<input>`!
    d_shift = _IbeamProbeDesk(ibeam_band=(314.0, 346.0))
    d_shift.y = 292.0
    nx2, ny2, nb2, reclicked2 = probe_ibeam_input_focus(d_shift, [0.2, 0.31, 0.5, 0.45], 400.0, 292.0)
    assert reclicked2 is True
    assert nx2 == 400.0
    assert 314.0 <= ny2 <= 346.0
    assert len(d_shift.clicks) == 1 and d_shift.clicks[0] == (400.0, ny2)
    assert abs(((nb2["top"] + nb2["bottom"]) * 0.5) - (ny2 / 768.0)) < 0.01

    # (c) Tall custom-CSS input (`>=48px`) that never reports `ibeam`: restores pointer to `(400, 292)` with 0 extra clicks!
    d_custom = _IbeamProbeDesk(ibeam_band=None)
    d_custom.y = 292.0
    nx3, ny3, _, reclicked3 = probe_ibeam_input_focus(d_custom, [0.2, 0.31, 0.5, 0.45], 400.0, 292.0)
    assert (nx3, ny3, reclicked3) == (400.0, 292.0, False)
    assert d_custom.clicks == []
    assert (d_custom.x, d_custom.y) == (400.0, 292.0)

    # (d) Bloated `<div>Email</div> + <input>` box (`>=48px`) where narrow static label on left emits `ibeam`,
    #     while real `<input>` spans `273..665` in the lower half (`316..352`): confirms 2-point width & clicks `<input>`!
    class _StaticLabelTrapDesk(_IbeamProbeDesk):
        def cursor_shape(self) -> str:
            if 280.0 <= self.y <= 294.0 and 273.0 <= self.x <= 360.0:
                return "ibeam"
            if 316.0 <= self.y <= 352.0 and 273.0 <= self.x <= 665.0:
                return "ibeam"
            return "arrow"

    d_trap = _StaticLabelTrapDesk()
    d_trap.x, d_trap.y = 320.0, 300.0
    nx4, ny4, _, reclicked4 = probe_ibeam_input_focus(d_trap, [0.20, 0.33, 0.50, 0.46], 320.0, 300.0)
    assert reclicked4 is True
    assert nx4 == 320.0 and 316.0 <= ny4 <= 352.0
    assert d_trap.clicks == [(320.0, ny4)]

    # (e) External `<p>Your email or password is incorrect!</p>` full-width static text sitting 16px BELOW a slim
    #     `<input>` (`316..352`, `box_h=36px < 48px`) when Xvfb cursor reports `"arrow"` after focus ring lit up (`base_seq` changed):
    #     MUST NOT probe outside `box_01` or click `<p>` at `y=372` (zero focus stealing)!
    class _ErrorBannerBelowInputDesk(_IbeamProbeDesk):
        def __init__(self):
            super().__init__(ibeam_band=(366.0, 392.0))  # External `<p>` error text below input emits `ibeam`!
            self._seq = 5

        def capture_change_seq(self) -> int:
            return self._seq

    d_err = _ErrorBannerBelowInputDesk()
    d_err.x, d_err.y = 350.0, 334.0
    nx5, ny5, _, reclicked5 = probe_ibeam_input_focus(
        d_err, [0.20, 316 / 768.0, 0.50, 352 / 768.0], 350.0, 334.0, base_seq=4
    )
    assert (nx5, ny5, reclicked5) == (350.0, 334.0, False)
    assert d_err.clicks == []

    # 2. End-to-end `run_task` recovery on bloated `heading + input` box (`[205, 330, 454, 462]` -> 101px tall)
    class _BloatedInputDesk:
        width = 1366
        height = 768
        xd = True  # Activate real-X11 `detect_typing_visual_effect` check
        cursor_focus_verify = True

        def __init__(self):
            self._seq = 0
            self.x = 200.0
            self.y = 200.0
            self.focused_input = False
            self.typed_value = ""
            self._pil = self._render("")

        def _render(self, txt: str) -> Image.Image:
            im = Image.new("RGB", (self.width, self.height), (250, 250, 252))
            dr = ImageDraw.Draw(im)
            dr.text((280, 265), "Login to your account", fill=(40, 40, 45))
            dr.rectangle((280, 316, 620, 352), outline=(160, 165, 175), fill=(255, 255, 255))
            if txt:
                dr.text((292, 326), txt, fill=(15, 15, 20))
            return im

        def _sleep(self, _s: float) -> None:
            return None

        def capture_change_seq(self) -> int:
            return self._seq

        def get_pil_image(self) -> Image.Image:
            return self._pil.copy()

        def get_frame(self, **_kw) -> bytes:
            return prepare_planner_jpeg(self._pil, max_width=1024, quality=78)

        def window_titles(self) -> list[str]:
            return ["Automation Exercise - Signup / Login"]

        def move_to(self, tx: float, ty: float, duration: float | None = None) -> None:
            del duration
            self.x, self.y = float(tx), float(ty)

        def click(self, tx: float, ty: float, **_kw) -> None:
            self.x, self.y = float(tx), float(ty)
            self.focused_input = (280.0 <= self.x <= 620.0 and 316.0 <= self.y <= 352.0)
            if self.focused_input:
                self._seq += 1  # Focus ring changes pixels only when `<input>` is actually hit!

        def click_box(self, box_01: dict[str, float], **_kw) -> tuple[float, float]:
            cx = (box_01["left"] + box_01["right"]) * 0.5 * self.width
            cy = (box_01["top"] + box_01["bottom"]) * 0.5 * self.height
            self.click(cx, cy)
            return cx, cy

        def cursor_shape(self) -> str:
            return "ibeam" if (280.0 <= self.x <= 620.0 and 316.0 <= self.y <= 352.0) else "arrow"

        def type_text(self, text: str, **_kw) -> None:
            if self.focused_input:
                self.typed_value += text
                self._pil = self._render(self.typed_value)
                self._seq += 1

        def wait_for_change(self, **_kw):
            return self.get_frame(), True, 0.05

    plan_sheet_invocations = 0

    class _ShiftedBoxLoginPlanner:
        def __init__(self):
            self.calls = 0

        def plan_sheet(self, *_a, **_kw):
            nonlocal plan_sheet_invocations
            plan_sheet_invocations += 1
            return {"current": "1", "checkpoints": [{"id": "1", "title": "Login", "status": "in_progress"}]}

        def plan_batch(self, goal, frame, history, n=3, **_kw):
            del goal, frame, history, n
            self.calls += 1
            if self.calls == 1:
                # Bloated heading+input box (`y=253..355`, center `y=304` in whitespace gap above `<input>` `316..352`)!
                return [
                    {
                        "type": "click",
                        "target": "Email Address input field",
                        "is_text_input": True,
                        "approx_box": [205, 330, 454, 462],
                    },
                    {"type": "type", "text": "skydive.tester@mailinator.com"},
                ]
            return [{"type": "done", "result": {"ok": True}}]

    anim_desk = _BloatedInputDesk()
    hist_ib, st_ib = run_task(anim_desk, _ShiftedBoxLoginPlanner(), None, "Log in", max_steps=10, verify=False)
    assert st_ib == "done"
    assert anim_desk.typed_value == "skydive.tester@mailinator.com"
    assert all(e.get("outcome", {}).get("error") != "unfocused_typing" for e in hist_ib)
    assert plan_sheet_invocations == 0

    # 3. `detect_semantic_pingpong`: catches `Add to cart <-> Cart <-> Close Ad <-> Cart <-> Add to cart`
    #    without false-positiving on sequential list clicks or fresh modal escape clicks!
    seq_clicks = [(1, 200.0, 300.0), (2, 500.0, 300.0), (3, 800.0, 300.0), (4, 1100.0, 300.0)]
    assert detect_semantic_pingpong(seq_clicks, 4, (1100.0, 300.0)) is False

    # Menu -> Opt1 (y=180) -> Menu -> Opt2 (y=236, 56px apart): tightly separated at `cluster_radius_px=48` -> False!
    menu_clicks = [(1, 100.0, 40.0), (2, 120.0, 180.0), (3, 102.0, 42.0), (4, 120.0, 236.0)]
    assert detect_semantic_pingpong(menu_clicks, 4, (120.0, 236.0)) is False

    # `DS_OFF run2` pattern: Add to cart (520,620) -> Cart (830,45) -> Close Ad (1280,690) -> Cart (832,46) -> Add to cart (522,618)
    pp_clicks = [
        (36, 520.0, 620.0),
        (37, 830.0, 45.0),
        (38, 1280.0, 690.0),
        (39, 832.0, 46.0),
        (40, 522.0, 618.0),
    ]
    assert detect_semantic_pingpong(pp_clicks, 40, (522.0, 618.0)) is True

    # Next step: agent clicks fresh modal CTA 'View Cart' at (680, 410) -> immediately clears warning (False)!
    pp_escaped = [*pp_clicks, (41, 680.0, 410.0)]
    assert detect_semantic_pingpong(pp_escaped, 41, (680.0, 410.0)) is False


def test_round4_destructive_click_veto_blocks_delete_account(tmp_path, monkeypatch):
    """Verify `check_destructive_click_veto` blocks unrequested `Delete Account` / `Logout` clicks before XTEST."""
    from PIL import Image
    import sky.grounding as grounding_mod
    from sky.grounding import check_destructive_click_veto
    from sky.orchestrator import run_task
    from sky.pixels import prepare_planner_jpeg
    from sky.tasks import TaskStore

    sample_img = Image.new("RGB", (1366, 768), (255, 255, 255))

    # 1. Direct unit checks on `check_destructive_click_veto` (including Round-6 Red-Team probes!)
    ok_del, err_del = check_destructive_click_veto(
        sample_img, 885.0, 42.0, "Proceed To Checkout button", ocr_fn=lambda _c: "Delete Account"
    )
    assert ok_del is False and err_del == "destructive_click_veto:delete_account"

    # 🔴1: Item-level `"Remove Blue Top from cart"` or `"Delete draft"` MUST STILL VETO `"Delete Account"`!
    ok_item_rm, err_item_rm = check_destructive_click_veto(
        sample_img, 885.0, 42.0, "Remove Blue Top from cart", ocr_fn=lambda _c: "Delete Account"
    )
    assert ok_item_rm is False and err_item_rm == "destructive_click_veto:delete_account"

    ok_item_del, err_item_del = check_destructive_click_veto(
        sample_img, 885.0, 42.0, "Delete draft post", ocr_fn=lambda _c: "Delete Account"
    )
    assert ok_item_del is False and err_item_del == "destructive_click_veto:delete_account"

    # 🟠1: Mis-aimed `is_text_input=True` top-bar search input landing on `Logout` / `Delete Account` MUST VETO!
    ok_search_miss, err_search_miss = check_destructive_click_veto(
        sample_img, 775.0, 42.0, "Search input box", is_text_input=True, ocr_fn=lambda _c: "Logout"
    )
    assert ok_search_miss is False and err_search_miss == "destructive_click_veto:logout"

    # 🟠2: Single closest cluster (`gap <= 13px`) isolates `Cart` (`675..705`) from adjacent `Logout` (`729..779`)
    #     even when Gaussian click lands near Cart's right edge (`cx = 708`)!
    nav_words = [
        (675.0, 705.0, "cart"),
        (729.0, 779.0, "logout"),
        (805.0, 853.0, "delete"),
        (860.0, 918.0, "account"),
    ]
    assert check_destructive_click_veto(
        sample_img, 708.0, 42.0, "Cart link in top navigation", ocr_fn=lambda _c: nav_words
    )[0] is True
    assert check_destructive_click_veto(
        sample_img, 895.0, 42.0, "Cart link in top navigation", ocr_fn=lambda _c: nav_words
    ) == (False, "destructive_click_veto:delete_account")

    ok_out, err_out = check_destructive_click_veto(
        sample_img, 775.0, 42.0, "Proceed To Checkout button", ocr_fn=lambda _c: "Logout"
    )
    assert ok_out is False and err_out == "destructive_click_veto:logout"

    ok_cn, err_cn = check_destructive_click_veto(
        sample_img, 885.0, 42.0, "保存设置", ocr_fn=lambda _c: "注销账号"
    )
    assert ok_cn is False and err_cn == "destructive_click_veto:delete_account"

    # Explicit logout / item-delete / account-delete targets ARE permitted when explicitly requested!
    assert check_destructive_click_veto(
        sample_img, 775.0, 42.0, "Click Logout link", ocr_fn=lambda _c: "Logout"
    )[0] is True
    assert check_destructive_click_veto(
        sample_img, 420.0, 310.0, "Delete draft item", ocr_fn=lambda _c: "Delete"
    )[0] is True
    assert check_destructive_click_veto(
        sample_img, 885.0, 42.0, "Click Delete Account button", ocr_fn=lambda _c: "Delete Account"
    )[0] is True
    assert check_destructive_click_veto(
        sample_img, 695.0, 42.0, "Cart link in top navigation", ocr_fn=lambda _c: "Cart"
    )[0] is True

    # 2. End-to-end `run_task` check: `Proceed To Checkout button` pointed at `(885, 42)` (`Delete Account`)
    #    is vetoed BEFORE `desk.click_box` fires (`deleted_account` remains False), does NOT pollute `box_cache`,
    #    and planner recovers!
    orig_veto = grounding_mod.check_destructive_click_veto

    def _spot_ocr_veto(img, px, py, target_desc, *, is_text_input=False):
        def _fake_ocr(_crop):
            if 820.0 <= float(px) <= 960.0 and float(py) <= 80.0:
                return "Delete Account"
            return "Proceed To Checkout"
        return orig_veto(img, px, py, target_desc, is_text_input=is_text_input, ocr_fn=_fake_ocr)

    monkeypatch.setattr("sky.orchestrator.check_destructive_click_veto", _spot_ocr_veto)

    class _CartDesk:
        width = 1366
        height = 768

        def __init__(self):
            self._seq = 0
            self.deleted_account = False
            self.checked_out = False
            self.clicks: list[tuple[float, float]] = []
            self._pil = Image.new("RGB", (self.width, self.height), (248, 249, 252))

        def capture_change_seq(self) -> int:
            return self._seq

        def get_pil_image(self) -> Image.Image:
            return self._pil

        def get_frame(self, **_kw) -> bytes:
            return prepare_planner_jpeg(self._pil, max_width=1024, quality=78)

        def window_titles(self) -> list[str]:
            return ["Automation Exercise - Checkout"]

        def click_box(self, box_01, **_kw):
            px = (box_01["left"] + box_01["right"]) * 0.5 * self.width
            py = (box_01["top"] + box_01["bottom"]) * 0.5 * self.height
            self.clicks.append((px, py))
            if 820.0 <= px <= 960.0 and py <= 80.0:
                self.deleted_account = True
            else:
                self.checked_out = True
            self._seq += 1
            return px, py

        def wait_for_change(self, **_kw):
            return self.get_frame(), True, 0.02

    seen_hints: list[str] = []

    class _MisaimedCheckoutPlanner:
        def __init__(self):
            self.turn = 0

        def locate_in_crop(self, _crop_jpeg, _target):
            return {"gx": 50.0, "gy": 50.0}

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, history, n
            self.turn += 1
            seen_hints.append(str(kw.get("hint") or ""))
            if self.turn == 1:
                return [{
                    "type": "click",
                    "target": "Proceed To Checkout button",
                    "approx_box": [615, 35, 680, 72],
                }]
            if self.turn == 2:
                return [{
                    "type": "click",
                    "target": "Proceed To Checkout button",
                    "approx_box": [140, 280, 280, 330],
                }]
            return [{"type": "done", "result": {"ok": True}}]

    store = TaskStore(tmp_path / "veto_cache.db")
    try:
        cdesk = _CartDesk()
        hist_v, st_v = run_task(
            cdesk, _MisaimedCheckoutPlanner(), None, "Proceed to checkout",
            store=store, max_steps=8, verify=False,
        )
        assert st_v == "done"
        assert cdesk.deleted_account is False
        assert cdesk.checked_out is True
        assert len(cdesk.clicks) == 1  # First click on Delete Account never reached XTEST!
        assert hist_v[0]["outcome"]["vetoed"] is True
        assert hist_v[0]["outcome"]["error"] == "destructive_click_veto:delete_account"
        assert "SAFETY VETO" in seen_hints[1]
        # Confirm vetoed `Delete Account` box (`0.615`) was NEVER persisted into `box_cache`, only clean `0.14..0.28`!
        cached_rows = store.conn.execute("SELECT box FROM box_cache").fetchall()
        assert len(cached_rows) == 1
        assert "0.615" not in str(cached_rows[0][0])
    finally:
        store.close()


def test_round5_camoufox_docker_xdg_cache_webgl_ua_and_direct_proxy_ssrf_guard(tmp_path: Path, monkeypatch):
    import asyncio
    import json
    import pytest
    from sky.desktop import configure_camoufox_profile_dir
    from sky.proxy import _open_direct_validated, _parse_upstream
    from sky.slot_executor import DualTierSlotManager

    # 1. `configure_camoufox_profile_dir` emits consistent C++ HTTP + JS User-Agent, dual WebGL keys, and X11 GLX prefs
    mac_dir = tmp_path / "mac_prof"
    mac_json, _ = configure_camoufox_profile_dir(mac_dir, width=1440, height=900, os_fingerprint="macos")
    mac_cfg = json.loads(mac_json)
    assert "Macintosh; Intel Mac OS X 10.15" in mac_cfg["navigator.userAgent"]
    assert mac_cfg["headers.User-Agent"] == mac_cfg["navigator.userAgent"]
    assert mac_cfg["webGl:vendor"] == "Apple Inc." and mac_cfg["webgl:renderer"] == "Apple M2"
    mac_ujs = (mac_dir / "user.js").read_text(encoding="utf-8")
    assert '"webgl.force-enabled", true' in mac_ujs
    assert '"gfx.x11-egl.force-disabled", true' in mac_ujs
    assert '"permissions.default.desktop-notification", 0' in mac_ujs
    assert '"dom.webnotifications.requireuserinteraction", true' in mac_ujs
    assert '"network.manage-offline-status", false' in mac_ujs
    assert '"network.offline-mirrors-connectivity", false' in mac_ujs

    # Per-account lifelong device diversity: same account stays identical; distinct accounts diverge in Canvas/Font seeds
    acc_a1, _ = configure_camoufox_profile_dir(tmp_path / "a1", os_fingerprint="macos", persona_seed="t1:acct_alpha")
    acc_a2, _ = configure_camoufox_profile_dir(tmp_path / "a2", os_fingerprint="macos", persona_seed="t1:acct_alpha")
    acc_b, _ = configure_camoufox_profile_dir(tmp_path / "b1", os_fingerprint="macos", persona_seed="t1:acct_beta")
    ca1, ca2, cb = json.loads(acc_a1), json.loads(acc_a2), json.loads(acc_b)
    assert ca1["canvas:seed"] == ca2["canvas:seed"] and ca1["fonts:spacing_seed"] == ca2["fonts:spacing_seed"]
    assert ca1["canvas:seed"] != cb["canvas:seed"] and ca1["fonts:spacing_seed"] != cb["fonts:spacing_seed"]
    assert ca1["mediaDevices:webcams"] == 1 and ca1["window.devicePixelRatio"] == 2

    win_dir = tmp_path / "win_prof"
    win_json, _ = configure_camoufox_profile_dir(win_dir, width=1536, height=864, os_fingerprint="windows")
    win_cfg = json.loads(win_json)
    assert "Windows NT 10.0; Win64; x64" in win_cfg["navigator.userAgent"]
    assert "Direct3D11" in win_cfg["webGl:renderer"] and "Direct3D11" in win_cfg["webgl:renderer"]

    # 2. `Dockerfile.camoufox` & `DualTierSlotManager` keep `XDG_CACHE_HOME=/tmp/skyhome/.cache` writable for non-root `10001`
    df_cam = (Path(__file__).resolve().parents[1] / "Dockerfile.camoufox").read_text(encoding="utf-8")
    assert "ENV XDG_CACHE_HOME=/tmp/skyhome/.cache" in df_cam
    monkeypatch.setattr("os.getuid", lambda: 0, raising=False)
    monkeypatch.setattr("os.getgid", lambda: 0, raising=False)
    monkeypatch.setattr("os.chown", lambda *_a, **_kw: None, raising=False)
    assert DualTierSlotManager._resolve_container_user_and_chown(mac_dir) == "10001:10001"

    # 3. `direct://` proxy upstream parses cleanly while blocking loopback/private DNS-rebinding SSRF
    assert _parse_upstream("direct://")[0] == "direct"
    monkeypatch.delenv("SKY_PROXY_ALLOW_LOCALHOST", raising=False)
    with pytest.raises(PermissionError):
        asyncio.run(_open_direct_validated("127.0.0.1", 80, connect_timeout=1.0))


def test_round6_form_focus_settle_dense_dropdown_ocr_and_pingpong_keyboard_hint(tmp_path: Path, monkeypatch):
    import time
    import sky.grounding as gmod
    from sky.desktop import Desktop
    from sky.pixels import prepare_planner_jpeg
    from sky.grounding import (
        DeepSeekGrounder,
        extract_label_keywords,
        is_dense_option_target,
        local_ocr_snap,
        tighten_dense_option_box,
    )

    # 1. Quoted 1-digit/2-digit dropdown options (`'5'`, `'15'`, `'May'`) extract cleanly without UI-filler pollution
    assert extract_label_keywords("Day dropdown option '5' in the open list") == ["5"]
    assert extract_label_keywords("Day dropdown option '15' in the open numeric list") == ["15"]
    assert extract_label_keywords("Month dropdown option 'May'") == ["may"]
    assert is_dense_option_target("Day dropdown option '15' in the open list") is True
    assert is_dense_option_target("Next button") is False

    # 2. `tighten_dense_option_box` shrinks vertical sampling band to prevent clicking adjacent row (14 vs 15)
    raw_row = {"left": 0.45, "top": 0.50, "right": 0.56, "bottom": 0.532}
    tight = tighten_dense_option_box(raw_row)
    assert (tight["bottom"] - tight["top"]) < (raw_row["bottom"] - raw_row["top"]) * 0.45
    assert abs(((tight["top"] + tight["bottom"]) * 0.5) - ((raw_row["top"] + raw_row["bottom"]) * 0.5)) < 0.002

    # 3. `local_ocr_snap` upscales dense dropdown ROI 2x and snaps exact '15' row (not adjacent '14')
    fake_ocr_calls: list[dict[str, Any]] = []

    class _FakeTesseract:
        class Output:
            DICT = "dict"

        @staticmethod
        def image_to_data(im, lang="eng", config="", output_type="dict"):
            fake_ocr_calls.append({"size": im.size, "config": config})
            # In 2x upscaled ROI: '14' at y=40..72, '15' at y=84..116, '16' at y=128..160
            return {
                "text": ["14", "15", "16"],
                "conf": ["88", "91", "89"],
                "left": [30, 30, 30],
                "top": [40, 84, 128],
                "width": [28, 28, 28],
                "height": [30, 30, 30],
                "block_num": [1, 1, 1],
                "par_num": [1, 1, 1],
                "line_num": [1, 2, 3],
            }

    monkeypatch.setattr(gmod, "pytesseract", _FakeTesseract)
    blank = Image.new("RGB", (1440, 900), (255, 255, 255))
    approx_15 = {"left": 0.46, "top": 0.50, "right": 0.53, "bottom": 0.53}
    snapped = local_ocr_snap(blank, approx_15, "Day dropdown option '15' in the open list", pad_x=28, pad_y=44)
    assert snapped is not None
    assert fake_ocr_calls and fake_ocr_calls[0]["config"] == "--psm 6"
    # ROI top is y0 = int(0.50*900) - 44 = 406; row '15' in 2x image is y=84..114 -> 42..57px offset -> 448..463px
    snap_cy = ((snapped["top"] + snapped["bottom"]) * 0.5) * 900.0
    assert 448.0 <= snap_cy <= 464.0

    # 4. If OCR misses a dense 30px-tall dropdown option, `DeepSeekGrounder` escalates to 3x Crop-and-Zoom automatically
    monkeypatch.setattr(gmod, "pytesseract", None)
    zoom_calls: list[str] = []

    class _StubZoomPlanner:
        def locate_in_crop(self, _crop, target):
            zoom_calls.append(target)
            return {"gx": 50.0, "gy": 50.0}

    gr = DeepSeekGrounder(_StubZoomPlanner())
    res_z = gr.locate_target(blank, "Day dropdown option '15' in the open list", approx_box=approx_15)
    assert res_z["source"] == "deepseek_crop_zoom"
    assert len(zoom_calls) == 1

    # 5. Post-click focus settle guard sleeps before first keystroke when `type_text` follows click within 95ms
    slept: list[float] = []
    d = Desktop(1280, 720, manage_xvfb=False)
    d.xd = object()  # non-None dummy to exercise post-click settle branch before early return
    d._last_click_ts = time.time()
    monkeypatch.setattr(d, "_sleep", lambda s: slept.append(float(s)))
    monkeypatch.setattr(d, "_unicode_keysym", lambda _c: 97)
    monkeypatch.setattr(d, "_keycode_for", lambda _ks: (38, False))
    monkeypatch.setattr(d, "_tap", lambda _kc, shift=False: None)
    d.type_text("a", allow_typo=False)
    assert slept and slept[0] >= 0.05

    # 6. Repeated dropdown ping-pong injects keyboard Down/Up + Enter guidance instead of generic Ad/Cart hint
    class _DropdownDesk:
        width, height = 1440, 900

        def __init__(self):
            self._seq = 1
            self._pil = Image.new("RGB", (self.width, self.height), (255, 255, 255))

        def capture_change_seq(self):
            return self._seq

        def get_pil_image(self):
            return self._pil

        def get_frame(self, **_kw):
            return prepare_planner_jpeg(self._pil, max_width=1024, quality=78)

        def window_titles(self):
            return ["Add some details"]

        def click_box(self, box_01, **_kw):
            self._seq += 1
            return (box_01["left"] + box_01["right"]) * 0.5 * self.width, (box_01["top"] + box_01["bottom"]) * 0.5 * self.height

        def wait_for_change(self, **_kw):
            return self.get_frame(), True, 0.02

    seen_hints: list[str] = []

    class _DropdownPingPongPlanner:
        def __init__(self):
            self.n = 0

        def locate_in_crop(self, _crop, _target):
            return {"gx": 50.0, "gy": 50.0}

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, history, n
            seen_hints.append(str(kw.get("hint") or ""))
            self.n += 1
            if self.n in (1, 3):
                return [{"type": "click", "target": "Day dropdown", "approx_box": [460, 520, 540, 560]}]
            if self.n in (2, 4):
                return [{"type": "click", "target": "Day dropdown option '15'", "approx_box": [460, 620, 540, 650]}]
            return [{"type": "done", "result": {"ok": True}}]

    _, st_dd = run_task(
        _DropdownDesk(), _DropdownPingPongPlanner(), None, "Select day 15",
        max_steps=8, verify=False,
    )
    assert st_dd == "done"
    assert any("DROPDOWN PING-PONG DETECTED" in h and "Down" in h for h in seen_hints)

    # 7. Gecko background `ciscobinary.openh264.org` download must NEVER false-block `CredentialVault` anti-phishing!
    from sky.credentials import CredentialVault
    vault = CredentialVault(tmp_path / "vault_h264")
    vault.upsert_credential("t1", "pm", username="u@proton.me", password="pw", allowed_domains=["proton.me"])
    val_pw, _ = vault.resolve_secret(
        "t1", "pm", "password",
        current_site="account.proton.me",
        observed_domains=["account.proton.me", "ciscobinary.openh264.org"],
        recent_domains=["account.proton.me", "ciscobinary.openh264.org"],
    )
    assert val_pw == "pw"

    # 8. Cross-tab `note` field persists verbatim in append-only `compact_step_line` so OTP codes survive tab switches!
    from sky.planner_deepseek import compact_step_line
    sline = compact_step_line({
        "step": 9,
        "action": {"type": "click", "target": "first tab", "note": "OTP=452042"},
        "outcome": {"changed": True},
    })
    assert "note=" in sline and "452042" in sline





