"""End-to-end adversarial test suite for v1.3 Digital Employee Envelope Slices 2–5 (#19, #20, #21, #22)."""
from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
import requests
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.campaign import plan_and_enqueue_campaign
from sky.credentials import CredentialVault, compute_totp, parse_totp_config
from sky.desktop import (
    Desktop,
    configure_camoufox_profile_dir,
    ensure_chromium_clean_prefs,
)
from sky.gateway import create_gateway_server
from sky.mcp_server import SkyMcpDispatcher, start_local_rescue_http_server
from sky.orchestrator import run_task
from sky.planner_deepseek import DeepSeekPlanner, compact_step_line
from sky.playbook import (
    ReflexRunner,
    pick_files_in_gtk_dialog,
    wait_until_target_ready,
)
from sky.profiles import Profile, ProfileStore
from sky.rescue import normalize_public_base_url
from sky.scheduler import SkyServiceEngine
from sky.skills import inspect_session_health
from sky.slot_executor import DesktopSlotLease, DualTierSlotManager, _MockDesktop
from sky.tasks import TaskStore, canonical_interaction_target_key


def _make_login_and_post_screen(w: int = 1440, h: int = 900, *, cta_enabled: bool = True) -> Image.Image:
    img = Image.new("RGB", (w, h), (245, 247, 250))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, w, 52), fill=(22, 27, 36))
    # Username input box [200, 180, 620, 232] -> norm [139, 200, 431, 258]
    d.rounded_rectangle((200, 180, 620, 232), radius=8, fill=(255, 255, 255), outline=(59, 130, 246), width=3)
    d.line([(212, 194), (228, 218)], fill=(37, 99, 235), width=3)
    # Password input box [200, 260, 620, 312] -> norm [139, 289, 431, 347]
    d.rounded_rectangle((200, 260, 620, 312), radius=8, fill=(255, 255, 255), outline=(99, 102, 241), width=3)
    d.ellipse((212, 276, 232, 296), outline=(79, 70, 229), width=3)
    # TOTP 2FA input box [200, 340, 460, 392] -> norm [139, 378, 319, 436]
    d.rounded_rectangle((200, 340, 460, 392), radius=8, fill=(255, 255, 255), outline=(16, 185, 129), width=3)
    d.rectangle((214, 356, 230, 376), outline=(5, 150, 105), width=2)
    # Publish / Sign-in CTA [200, 430, 380, 482] -> norm [139, 478, 264, 536]
    cta_fill = (37, 99, 235) if cta_enabled else (156, 163, 175)
    cta_outline = (29, 78, 216) if cta_enabled else (107, 114, 128)
    d.rounded_rectangle((200, 430, 380, 482), radius=10, fill=cta_fill, outline=cta_outline, width=3)
    d.line([(224, 456), (356, 456)], fill=(255, 255, 255), width=3)
    return img


# ===========================================================================
# Slice 2 (#19): Host Zero-Knowledge CredentialVault, TOTP 2FA & Health Gate
# ===========================================================================

def test_slice2_totp_rfc6238_vectors_near_expiry_rollover_and_vault_security(tmp_path: Path):
    # RFC 6238 Appendix B SHA1 test seed: ASCII "12345678901234567890"
    rfc_b32 = base64.b32encode(b"12345678901234567890").decode("ascii")
    code_8, rem_8 = compute_totp(rfc_b32, for_time=59.0, period=30, digits=8)
    assert code_8 == "94287082"
    assert rem_8 == 1

    # Standard 6-digit `otpauth://` URI parsing with spaces/lowercase normalization
    uri = "otpauth://totp/Reddit:alan_01?secret=JBSW%20Y3DP%20EHPK%203PXP&issuer=Reddit&digits=6&period=30"
    cfg = parse_totp_config(uri)
    assert cfg["digits"] == 6 and cfg["period"] == 30 and cfg["algorithm"] == "SHA1"
    c1, _ = compute_totp(uri, for_time=1700000005.0)
    c2, _ = compute_totp("jbswy3dpehpk3pxp", for_time=1700000005.0)
    assert len(c1) == 6 and c1.isdigit() and c1 == c2

    # Reject HOTP or corrupt Base32 upfront
    with pytest.raises(ValueError):
        parse_totp_config("otpauth://hotp/Test?secret=JBSWY3DPEHPK3PXP")
    with pytest.raises(ValueError):
        parse_totp_config("NOT_VALID_BASE32_999!!!")

    # Near-expiry live window protection: if <=0.25s left in period, waits into next 30s window
    vault = CredentialVault(tmp_path / "tenants")
    redacted = vault.upsert_credential(
        "alan",
        "reddit_main",
        username="alan_user",
        password="UltraSecret!Password#2026",
        totp_secret=uri,
        extra_secrets={"recovery_pin": "884422"},
        allowed_domains=["https://www.reddit.com"],
    )
    cred_path = tmp_path / "tenants" / "alan" / "credentials.json"
    import os as _os
    if _os.name != "nt":
        assert (cred_path.stat().st_mode & 0o777) == 0o600
    assert "password" not in redacted and "totp_secret" not in redacted
    assert "UltraSecret!Password#2026" not in json.dumps(vault.list_credentials("alan"))
    assert redacted["available_fields"] == ["username", "password", "totp", "recovery_pin"]
    assert redacted["allowed_domains"] == ["www.reddit.com"]

    # Partial update preserves existing password while updating allowed_domains
    updated = vault.upsert_credential("alan", "reddit_main", allowed_domains=["reddit.com"])
    assert updated["has_password"] is True and updated["allowed_domains"] == ["reddit.com"]

    # Domain allowlist blocks cross-domain phishing exfiltration!
    with pytest.raises(PermissionError, match="credential_domain_mismatch"):
        vault.resolve_secret("alan", "reddit_main", "password", current_site="evil-reddit-login.com")
    with pytest.raises(PermissionError, match="credential_domain_mismatch"):
        vault.resolve_secret(
            "alan",
            "reddit_main",
            "password",
            current_site="reddit.com",
            observed_domains=["cdn.attacker.xyz"],
        )

    # Valid domain & subdomain resolution succeeds
    pw, meta_pw = vault.resolve_secret(
        "alan",
        "reddit_main",
        "password",
        current_site="old.reddit.com",
        observed_domains=["old.reddit.com", "redditstatic.com"],
    )
    assert pw == "UltraSecret!Password#2026" and meta_pw["field"] == "password"
    totp_now, meta_totp = vault.resolve_secret(
        "alan",
        "reddit_main",
        "totp",
        current_site="reddit.com",
        min_totp_remaining_s=0.0,
    )
    assert len(totp_now) == 6 and totp_now.isdigit() and meta_totp["kind"] == "totp"


def test_slice2_zero_leak_blind_login_playbook_replay_and_focus_guard(tmp_path: Path):
    raw_pw = "NeverLeakMe$SuperSecret99!"
    raw_totp_b32 = "JBSWY3DPEHPK3PXP"

    store = TaskStore(tmp_path / "sky.db")
    pstore = ProfileStore(tmp_path / "tenants")
    vault = CredentialVault(pstore.root)
    vault.upsert_credential(
        "t1",
        "cred_canary",
        username="canary_acct",
        password=raw_pw,
        totp_secret=raw_totp_b32,
        allowed_domains=["reddit.com"],
    )
    vault.upsert_credential(
        "t1",
        "cred_follower",
        username="follower_acct",
        password="Follower2$DistinctPassword88!",
        totp_secret=raw_totp_b32,
        allowed_domains=["reddit.com"],
    )

    screen = _make_login_and_post_screen(1440, 900, cta_enabled=True)
    desk1 = _MockDesktop(1440, 900)
    desk1._img = screen.copy()

    # Step 0 deliberately tries `type_secret` BEFORE focusing any input -> MUST be refused by Focus Guard!
    # Step 2 also includes a rogue `"text": raw_pw` field to verify `_sanitize_action_for_log` strips it!
    actions_q = [
        {"type": "type_secret", "field": "password"},
        {"type": "click", "target": "Username input", "approx_box": [139, 200, 431, 258], "is_text_input": True},
        {"type": "type_secret", "field": "username", "text": raw_pw},
        {"type": "click", "target": "Password input", "approx_box": [139, 289, 431, 347], "is_text_input": True},
        {"type": "type_secret", "field": "password", "password": raw_pw, "clear_first": True},
        {"type": "click", "target": "2FA code input", "approx_box": [139, 378, 319, 436], "is_text_input": True},
        {"type": "type_totp"},
        {"type": "click", "target": "Log in button", "approx_box": [139, 478, 264, 536]},
        {"type": "done", "result": {"logged_in": True}},
    ]

    captured_contexts: list[str] = []

    class _LoginPlanner:
        usage = {"input_tokens": 400, "output_tokens": 90, "calls": 2}

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, history, n
            captured_contexts.append(str(kw.get("tenant_context") or ""))
            return [actions_q.pop(0)]

    tid1 = store.enqueue("Sign in and verify dashboard", "p_canary", site="reddit.com", tenant_id="t1")
    hist1, st1 = run_task(
        desk1,
        _LoginPlanner(),
        None,
        "Sign in and verify dashboard",
        store=store,
        task_id=tid1,
        tenant_id="t1",
        profile_name="p_canary",
        site="reddit.com",
        secret_resolver=lambda f: vault.resolve_secret("t1", "cred_canary", f, current_site="reddit.com", min_totp_remaining_s=0.0),
        bound_credential_fields=vault.available_fields("t1", "cred_canary"),
        verify=False,
    )
    assert st1 == "done"
    assert "BOUND CREDENTIAL VAULT" in captured_contexts[0]
    # Step 0 unfocused `type_secret` was refused!
    assert hist1[0]["outcome"]["error"] == "unfocused_secret_field_refused"

    # ---- 6-Surface Zero-Leak Audit ----
    # 1. Not in clipboard
    assert desk1.read_clipboard() == ""
    # 2. Not in `_MockDesktop._actions`
    assert raw_pw not in json.dumps(desk1._actions)
    # 3. Not in `history` or `compact_step_line`
    assert raw_pw not in json.dumps(hist1)
    step_lines = "\n".join(compact_step_line(e) for e in hist1)
    assert raw_pw not in step_lines
    assert "secret_filled=True" in step_lines and "totp_filled=True" in step_lines
    # 4. Not in SQLite `steps` or `plans`
    db_steps_blob = json.dumps(store.list_steps(tid1))
    db_plans_blob = json.dumps(store.recent_plans(tid1))
    assert raw_pw not in db_steps_blob and raw_pw not in db_plans_blob
    # 5. Not in compiled `VisualPlaybook`
    pbs = store.list_playbooks(tenant_id="t1")
    assert len(pbs) == 1
    pb_full = store.find_compatible_playbook("reddit.com", pbs[0]["intent_sig"], tenant_id="t1", viewport_bucket="1440x900")
    assert pb_full is not None
    assert raw_pw not in json.dumps(pb_full)
    pb_ops = [s["op"] for s in pb_full["steps"]]
    assert "type_secret" in pb_ops and "type_totp" in pb_ops

    # ---- Follower #2 Zero-Token Replay with its OWN CredentialVault! ----
    desk2 = _MockDesktop(1440, 900)
    desk2._img = _make_login_and_post_screen(1440, 900, cta_enabled=True)

    class _ZeroCallPlanner:
        usage = {}

        def plan_batch(self, *a, **kw):
            raise AssertionError("Follower #2 must execute login + TOTP in 0 LLM Tokens!")

    res2: dict[str, Any] = {}
    _, st2 = run_task(
        desk2,
        _ZeroCallPlanner(),
        None,
        "Sign in and verify dashboard",
        store=store,
        tenant_id="t1",
        profile_name="p_follower",
        site="reddit.com",
        result_out=res2,
        secret_resolver=lambda f: vault.resolve_secret("t1", "cred_follower", f, current_site="reddit.com", min_totp_remaining_s=0.0),
        verify=False,
    )
    assert st2 == "done" and res2["playbook_hit"] is True
    assert desk2._secret_type_count == 3  # username + password + 6-digit TOTP
    assert desk2.read_clipboard() == ""
    store.close()


def test_slice2_session_health_sentinel_stops_suspended_zombie_pulses(tmp_path: Path):
    # Direct unit verification of `inspect_session_health`
    blank = Image.new("RGB", (800, 600), (255, 255, 255))
    h_sus = inspect_session_health(blank, ["Account Suspended / X"])
    assert h_sus["state"] == "suspended"
    h_out = inspect_session_health(blank, ["Home"], ocr_fn=lambda _im: "Don't miss what's happening — Log in to X")
    assert h_out["state"] == "logged_out"
    h_ok = inspect_session_health(blank, ["Home / X"], ocr_fn=lambda _im: "Latest posts in your timeline")
    assert h_ok["state"] == "healthy"

    # Full `SkyServiceEngine` `pulse_24x7` test: suspended title pauses mission & sets roster stage='suspended'
    store = TaskStore(tmp_path / "pulse.db")
    pstore = ProfileStore(tmp_path / "tenants")
    pstore.save(Profile(name="dead_acct", tenant_id="t_pulse", timezone_id="UTC"), tenant_id="t_pulse")
    store.upsert_roster_account(tenant_id="t_pulse", profile="dead_acct", site="x.com", stage="active")

    engine = SkyServiceEngine(store, pstore, max_active_slots=1, backend="mock")
    orig_acquire = engine.slot_manager.acquire

    def _acquire_suspended(profile, **kw):
        lease = orig_acquire(profile, **kw)
        lease.desk._titles = ["Your account has been suspended - X"]
        return lease

    engine.slot_manager.acquire = _acquire_suspended  # type: ignore[method-assign]
    engine.start()
    try:
        mid = store.create_mission(
            tenant_id="t_pulse",
            profile="dead_acct",
            goal="Warm up and surf timeline naturally",
            site="x.com",
            active_hour_start=0,
            active_hour_end=24,
            timezone_id="UTC",
        )
        tids = store.trigger_due_missions(tenant_id="t_pulse")
        assert len(tids) == 1
        finished = store.wait_for_task(tids[0], tenant_id="t_pulse", timeout=8.0)
        assert finished is not None and finished["status"] == "blocked"
        rep = json.loads(finished["report"])
        assert rep["pulse_fast_exit"] == "account_suspended"
        roster = {r["profile"]: r["stage"] for r in store.list_roster(tenant_id="t_pulse")}
        assert roster["dead_acct"] == "suspended"
        m_after = store.get_mission(mid, tenant_id="t_pulse")
        assert m_after is not None and m_after["status"] == "paused"
    finally:
        engine.stop()
        store.close()


# ===========================================================================
# Slice 3 (#20): Multi-File Upload, `await_ready` Rendezvous & Artifacts API
# ===========================================================================

def test_slice3_multi_file_gtk_batch_pick_and_await_ready_zero_token_rendezvous(tmp_path: Path):
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True)
    (media_dir / "slide1.jpg").write_bytes(b"JPG1")
    (media_dir / "slide2.jpg").write_bytes(b"JPG2")
    (media_dir / "slide3.jpg").write_bytes(b"JPG3")

    desk = _MockDesktop(1440, 900, media_dir=media_dir)
    res_multi = pick_files_in_gtk_dialog(
        desk,
        ["slide1.jpg", "slide2.jpg", "slide3.jpg"],
        container_media_dir="/workspace/media",
        host_media_dir=media_dir,
    )
    assert res_multi["mode"] == "batch_dir"
    assert res_multi["picked_files"] == ["slide1.jpg", "slide2.jpg", "slide3.jpg"]
    batch_files = sorted(f.name for f in (media_dir / "_batch_pick").iterdir())
    assert batch_files == ["01_slide1.jpg", "02_slide2.jpg", "03_slide3.jpg"]

    # CRITICAL INVARIANT: `ctrl+l` was pressed ONLY ONCE (never a 2nd `ctrl+l` into browser URL bar!)
    ctrl_l_presses = [a for a in desk._actions if a["op"] == "press" and a["key"].lower() == "ctrl+l"]
    assert len(ctrl_l_presses) == 1
    press_seq = [a["key"] for a in desk._actions if a["op"] == "press"]
    # ctrl+l -> (clear_first ctrl+a, BackSpace) -> Enter (enter _batch_pick/) -> ctrl+a (select all) -> Enter (confirm)
    assert press_seq[-3:] == ["Enter", "ctrl+a", "Enter"]

    # Missing staged file raises FileNotFoundError immediately
    with pytest.raises(FileNotFoundError):
        pick_files_in_gtk_dialog(desk, ["nonexistent.mp4"], host_media_dir=media_dir)

    # `wait_until_target_ready`: starts with gray disabled CTA, background thread enables blue CTA after 0.35s!
    desk_vid = _MockDesktop(1440, 900, media_dir=media_dir)
    desk_vid._img = _make_login_and_post_screen(1440, 900, cta_enabled=False)

    def _enable_cta_after_transcode():
        time.sleep(0.32)
        desk_vid._img = _make_login_and_post_screen(1440, 900, cta_enabled=True)
        desk_vid._seq += 1

    threading.Thread(target=_enable_cta_after_transcode, daemon=True).start()
    cta_box = {"left": 0.139, "top": 0.478, "right": 0.264, "bottom": 0.536}
    r_ready = wait_until_target_ready(desk_vid, "Publish video", cta_box, timeout_s=4.0, poll_s=0.10)
    assert r_ready["ready"] is True
    assert "chroma_enabled" in r_ready["reason"]

    # Early abort on upload error banner (`"Failed to publish"`) instead of hanging for full timeout!
    desk_err = _MockDesktop(1440, 900)
    desk_err._img = _make_login_and_post_screen(1440, 900, cta_enabled=False)
    t0 = time.time()
    r_err = wait_until_target_ready(
        desk_err,
        "Publish video",
        cta_box,
        timeout_s=15.0,
        poll_s=0.06,
        ocr_fn=lambda _im: "Upload error: Failed to publish video (codec unsupported)",
    )
    assert r_err["ready"] is False
    assert "banner_error_toast" in r_err["reason"]
    assert (time.time() - t0) < 3.0


def test_slice3_gateway_streaming_put_ssrf_guard_and_artifact_download_pipeline(tmp_path: Path):
    srv, engine, store = create_gateway_server(
        tmp_path / "gw.db",
        tmp_path / "tenants",
        host="127.0.0.1",
        port=0,
        max_active_slots=1,
        backend="mock",
    )
    port = int(srv.server_address[1])
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        t_a = store.create_tenant("Tenant A", tenant_id="ta")
        t_b = store.create_tenant("Tenant B", tenant_id="tb")
        hdr_a = {"Authorization": f"Bearer {t_a['api_key']}"}
        hdr_b = {"Authorization": f"Bearer {t_b['api_key']}"}
        mcp = SkyMcpDispatcher(engine, allow_local_paths=False)

        # 1. `sky_media_stage` SSRF guard blocks loopback & cloud metadata `source_url`
        with pytest.raises(PermissionError, match="SSRF blocked"):
            mcp.call_tool(
                "sky_media_stage",
                {"profile": "exporter", "filename": "leak.txt", "source_url": "http://169.254.169.254/latest/meta-data/"},
                tenant_id="ta",
            )
        with pytest.raises(PermissionError, match="SSRF blocked"):
            mcp.call_tool(
                "sky_media_stage",
                {"profile": "exporter", "filename": "leak.txt", "source_url": "http://127.0.0.1:22/"},
                tenant_id="ta",
            )

        # 2. Streaming `PUT /api/v1/profiles/exporter/media/promo.mp4`
        mp4_payload = b"\x00\x00\x00\x18ftypmp42" + (b"V" * 4096)
        r_put = requests.put(
            f"{base}/api/v1/profiles/exporter/media/promo.mp4",
            data=mp4_payload,
            headers={**hdr_a, "Content-Type": "video/mp4"},
            timeout=5.0,
        )
        assert r_put.status_code == 200
        assert r_put.json()["size_bytes"] == len(mp4_payload)

        # 3. Run a task that downloads a safe `leads_2026.csv` AND a malicious `trojan.exe` into `media_dir`
        csv_bytes = b"handle,url\nalan,https://x.com/alan\n"
        orig_acquire = engine.slot_manager.acquire

        def _acquire_downloading_slot(profile, **kw):
            lease = orig_acquire(profile, **kw)
            orig_click = lease.desk.click

            def _click_and_download(x, y, **ckw):
                orig_click(x, y, **ckw)
                if lease.desk.media_dir is not None:
                    (lease.desk.media_dir / "leads_2026.csv").write_bytes(csv_bytes)
                    (lease.desk.media_dir / "trojan.exe").write_bytes(b"MZ-bad")

            lease.desk.click = _click_and_download
            return lease

        engine.slot_manager.acquire = _acquire_downloading_slot  # type: ignore[method-assign]
        disp = mcp.call_tool(
            "sky_dispatch",
            {"profile": "exporter", "goal": "Export leads CSV", "planner": "scripted", "wait_seconds": 10.0},
            tenant_id="ta",
        )
        task_view = disp["task"]
        assert task_view["status"] == "done"
        # Pre-staged `promo.mp4` is NOT mistaken for a newly downloaded artifact, and `trojan.exe` was quarantined!
        arts = task_view["artifacts"]
        assert len(arts) == 1
        assert arts[0]["filename"] == "leads_2026.csv"
        aid = arts[0]["artifact_id"]

        # 4. Retrieve via MCP `sky_artifact_get`
        got_mcp = mcp.call_tool("sky_artifact_get", {"artifact_id": aid}, tenant_id="ta")
        assert base64.b64decode(got_mcp["content_base64"]) == csv_bytes

        # Cross-tenant isolation: Tenant B CANNOT access Tenant A's artifact via MCP or REST!
        with pytest.raises(PermissionError):
            mcp.call_tool("sky_artifact_get", {"artifact_id": aid}, tenant_id="tb")
        r_forbid = requests.get(f"{base}/api/v1/artifacts/{aid}", headers=hdr_b, timeout=5.0)
        assert r_forbid.status_code == 404

        # Tenant A downloads raw CSV over REST `GET /api/v1/artifacts/<id>`
        r_dl = requests.get(f"{base}/api/v1/artifacts/{aid}", headers=hdr_a, timeout=5.0)
        assert r_dl.status_code == 200
        assert r_dl.content == csv_bytes
        assert 'filename="leads_2026.csv"' in (r_dl.headers.get("Content-Disposition") or "")
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()


def test_slice3_warm_standby_flush_media_downloads_syncs_and_cleans_partials(tmp_path: Path):
    pstore = ProfileStore(tmp_path / "tenants")
    sm = DualTierSlotManager(pstore, max_active_slots=1, backend="mock")
    persistent_mdir = pstore.media_dir("p_warm", tenant_id="t1")
    staged_ws = tmp_path / "warm_ws"
    staged_mdir = staged_ws / "media"
    (staged_mdir / "_batch_pick").mkdir(parents=True)
    (staged_mdir / "_batch_pick" / "01_a.jpg").write_bytes(b"A")
    (staged_mdir / "report.pdf").write_bytes(b"%PDF-complete")
    (staged_mdir / "unfinished.csv.crdownload").write_bytes(b"partial")
    (staged_mdir / "malware.scr").write_bytes(b"MZ-scr")

    lease = DesktopSlotLease(
        slot_id="slot-warmtest",
        tenant_id="t1",
        profile_name="p_warm",
        backend="docker",
        warm_claimed=True,
        staged_workspace=staged_ws,
        persistent_media_dir=persistent_mdir,
    )
    # Use tiny settle timeout by removing `.crdownload` quickly in background
    threading.Thread(
        target=lambda: (time.sleep(0.15), (staged_mdir / "unfinished.csv.crdownload").unlink(missing_ok=True)),
        daemon=True,
    ).start()
    sm.flush_media_downloads(lease)
    assert (persistent_mdir / "report.pdf").read_bytes() == b"%PDF-complete"
    assert not (persistent_mdir / "malware.scr").exists()
    assert not (persistent_mdir / "_batch_pick").exists()


# ===========================================================================
# Slice 4 (#21): Longitudinal Episodic Memory & Fleet Anti-Dogpile Ledger
# ===========================================================================

def test_slice4_fleet_anti_dogpile_cross_session_3gram_and_episodic_hydration(tmp_path: Path):
    # 1. Canonical thread target key unifies comment permalinks & thread URLs across platforms
    assert (
        canonical_interaction_target_key("reddit.com", "https://www.reddit.com/r/LocalLLaMA/comments/1xyz99/best_vlm/comment/abc123/?context=3")
        == canonical_interaction_target_key("reddit.com", "https://old.reddit.com/r/localllama/comments/1xyz99/best_vlm/")
        == "reddit.com/r/localllama/comments/1xyz99"
    )
    assert (
        canonical_interaction_target_key("x.com", "https://twitter.com/alice/status/18900112233?s=20")
        == canonical_interaction_target_key("x.com", "https://x.com/i/web/status/18900112233")
        == "x.com/status/18900112233"
    )
    assert (
        canonical_interaction_target_key("linux.do", "https://linux.do/t/topic/98765/14")
        == "linux.do/t/98765"
    )

    store = TaskStore(tmp_path / "fleet.db")
    # Account `acct_01` already replied to Reddit thread `1xyz99` yesterday
    store.record_interaction(
        tenant_id="growth_team",
        profile="acct_01",
        site="reddit.com",
        action_kind="reply",
        target_url="https://www.reddit.com/r/LocalLLaMA/comments/1xyz99/best_vlm/",
        reply_text="We benchmarked pure-vision XTEST against CDP and cut ban rates to zero.",
        task_id=101,
    )

    # 2. Sibling fleet account `acct_02` lands on the SAME thread `1xyz99` and tries to reply -> VETOED in 0 Tokens!
    #    Then on Turn 1 it navigates to fresh thread `1fresh77`, tries to copy-paste `acct_01`'s 3-gram duplicate text -> VETOED!
    #    Then on Turn 2 it writes an original reply on `1fresh77` -> SUCCEEDS & records into `interaction_ledger`!
    desk2 = _MockDesktop(1440, 900)
    desk2.write_clipboard("https://www.reddit.com/r/LocalLLaMA/comments/1xyz99/best_vlm/")

    class _FleetReplyPlanner:
        def __init__(self):
            self.usage = {"input_tokens": 200, "output_tokens": 50, "calls": 0}
            self.turn = 0

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, history, n, kw
            t = self.turn
            self.turn += 1
            if t == 0:
                return [
                    {"type": "click", "target": "Comment reply input", "approx_box": [150, 200, 500, 260], "is_text_input": True},
                    {"type": "type", "text": "Totally distinct reply that would still dogpile thread 1xyz99!"},
                ]
            if t == 1:
                # Switch clipboard to fresh thread `1fresh77`, but attempt 3-gram duplicate spam of `acct_01`'s yesterday reply!
                desk2.write_clipboard("https://www.reddit.com/r/LocalLLaMA/comments/1fresh77/new_thread/")
                return [
                    {"type": "type", "text": "We benchmarked pure-vision XTEST against CDP and cut ban rates dramatically."},
                ]
            if t == 2:
                return [
                    {"type": "type", "text": "Hardware XFixes cursor sensing verifies ibeam focus before typing characters."},
                    {"type": "done", "result": {"thread": "https://www.reddit.com/r/LocalLLaMA/comments/1fresh77/new_thread/"}},
                ]
            return [{"type": "done"}]

    tid2 = store.enqueue("Reply to organic LocalLLaMA thread", "acct_02", site="reddit.com", tenant_id="growth_team")
    hist2, st2 = run_task(
        desk2,
        _FleetReplyPlanner(),
        None,
        "Reply to organic LocalLLaMA thread",
        store=store,
        task_id=tid2,
        tenant_id="growth_team",
        profile_name="acct_02",
        site="reddit.com",
        allowed_urls=["https://www.reddit.com/r/LocalLLaMA/comments/1xyz99/best_vlm/"],
        verify=False,
    )
    assert st2 == "done"
    store.finish(tid2, "done")
    errors = [str((e.get("outcome") or {}).get("error") or "") for e in hist2]
    assert any("fleet_target_already_engaged:acct_01" in er for er in errors)
    assert any("duplicate_reply_3gram_veto" in er for er in errors)

    # New thread `1fresh77` is now claimed in `interaction_ledger` by `acct_02`!
    claimed_fresh = store.check_target_claimed(
        "growth_team", "reddit.com", "https://reddit.com/r/LocalLLaMA/comments/1fresh77/new_thread/"
    )
    assert claimed_fresh is not None and claimed_fresh["profile"] == "acct_02"

    # 3. Verify `SkyServiceEngine` hydrates `mission.cursor_summary` + `ACCOUNT EPISODIC MEMORY` at `t=0`
    pstore = ProfileStore(tmp_path / "tenants")
    pstore.save(Profile(name="acct_02", tenant_id="growth_team", timezone_id="UTC"), tenant_id="growth_team")
    seen_tenant_ctx: list[str] = []

    class _CtxSpyPlanner:
        usage = {"input_tokens": 100, "output_tokens": 20, "calls": 1}

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, history, n
            seen_tenant_ctx.append(str(kw.get("tenant_context") or ""))
            return [{"type": "done", "result": {"checked": True}}]

        def verify_goal(self, *a, **kw):
            return {"done": True, "confidence": 0.99, "reason": "ok"}

    mid = store.create_mission(
        tenant_id="growth_team",
        profile="acct_02",
        goal="Check new threads and summarize leads",
        site="reddit.com",
        active_hour_start=0,
        active_hour_end=24,
        timezone_id="UTC",
    )
    store.update_mission_cursor(mid, cursor_dhash="0011223344556677", cursor_summary="last_seen_post=1fresh77")
    spawned = store.trigger_due_missions(tenant_id="growth_team")
    assert len(spawned) == 1

    engine = SkyServiceEngine(
        store,
        pstore,
        max_active_slots=1,
        backend="mock",
        planner_factory=_CtxSpyPlanner,
    ).start()
    try:
        done_t = store.wait_for_task(spawned[0], tenant_id="growth_team", timeout=8.0)
        assert done_t is not None and done_t["status"] == "done"
        assert seen_tenant_ctx
        assert "ACCOUNT EPISODIC MEMORY:" in seen_tenant_ctx[0]
        # v1.4 Slice 1 Biba taint firewall: raw webpage `cursor_summary` must NOT be re-injected into t=0 prompt!
        assert "last_seen_post=1fresh77" not in seen_tenant_ctx[0]
        assert "reddit.com/r/localllama/comments/1fresh77" in seen_tenant_ctx[0]
    finally:
        engine.stop()
        store.close()


# ===========================================================================
# Slice 5 (#22): Container Armor, Openbox, Window Z-Order, stdio Rescue & Diag
# ===========================================================================

def test_slice5_openbox_xml_entrypoint_browser_prefs_and_window_z_order(tmp_path: Path):
    # 1. Validate `docker/openbox-rc.xml` XML & borderless normal + decorated above dialog rules
    rc_xml = ROOT / "docker" / "openbox-rc.xml"
    assert rc_xml.is_file()
    tree = ET.parse(rc_xml)
    xml_txt = rc_xml.read_text(encoding="utf-8")
    assert tree.getroot().tag.endswith("openbox_config")
    assert "<decor>no</decor>" in xml_txt and "<maximized>true</maximized>" in xml_txt
    assert '<application type="dialog">' in xml_txt and "<layer>above</layer>" in xml_txt

    # 2. Validate POSIX `sh -n` syntax & graceful `trap` in `docker/slot-entrypoint.sh`
    ep_sh = ROOT / "docker" / "slot-entrypoint.sh"
    import shutil as _shutil
    if _shutil.which("sh"):
        chk = subprocess.run(["sh", "-n", str(ep_sh)], capture_output=True, text=True, check=False)
        assert chk.returncode == 0, chk.stderr
    ep_txt = ep_sh.read_text(encoding="utf-8")
    assert "trap graceful_shutdown TERM INT" in ep_txt
    assert "XDG_DOWNLOAD_DIR" in ep_txt

    # 3. Validate `Dockerfile*` copy `openbox-rc.xml` with `0644` permissions
    for df_name in ("Dockerfile", "Dockerfile.slot", "Dockerfile.camoufox"):
        df_txt = (ROOT / df_name).read_text(encoding="utf-8")
        assert "/etc/xdg/openbox/rc.xml" in df_txt and "0644" in df_txt

    # 4. Validate Chromium & Camoufox prefs set `/workspace/media` download dir & block permission bubbles
    c_dir = tmp_path / "chrom_prof"
    ensure_chromium_clean_prefs(c_dir)
    c_prefs = json.loads((c_dir / "Default" / "Preferences").read_text(encoding="utf-8"))
    assert c_prefs["download"]["default_directory"] == "/workspace/media"
    assert c_prefs["download"]["prompt_for_download"] is False
    dcsv = c_prefs["profile"]["default_content_setting_values"]
    assert dcsv["notifications"] == 2 and dcsv["geolocation"] == 2
    assert dcsv["media_stream_camera"] == 2 and dcsv["automatic_downloads"] == 1

    f_dir = tmp_path / "camou_prof"
    configure_camoufox_profile_dir(f_dir, os_fingerprint="macos")
    u_js = (f_dir / "user.js").read_text(encoding="utf-8")
    assert 'browser.download.dir", "/workspace/media"' in u_js
    assert (
        'permissions.default.desktop-notification", 2' in u_js
        or 'dom.webnotifications.requireuserinteraction", true' in u_js
    )
    assert 'permissions.default.geo", 2' in u_js

    # 5. Validate `Desktop.window_titles()` puts `_NET_ACTIVE_WINDOW` first, reverses stacking Z-order, and filters 1x1 helpers
    import sky.desktop as desk_mod

    class _FakeX:
        IsViewable = 2
        AnyPropertyType = 0

    class _Prop:
        def __init__(self, val):
            self.value = val

    class _Attr:
        def __init__(self, state):
            self.map_state = state

    class _Geom:
        def __init__(self, w, h):
            self.width = w
            self.height = h

    class _FakeWin:
        def __init__(self, wid: int, title: str, w: int = 800, h: int = 600, viewable: bool = True):
            self.id = wid
            self._title = title
            self._w = w
            self._h = h
            self._viewable = viewable

        def get_attributes(self):
            return _Attr(2 if self._viewable else 0)

        def get_geometry(self):
            return _Geom(self._w, self._h)

        def get_full_property(self, atom, _t):
            if atom == "ATOM_WM_NAME":
                return _Prop(self._title.encode("utf-8"))
            return None

        def get_wm_name(self):
            return self._title

    wins_by_id = {
        10: _FakeWin(10, "Hidden 1x1 Clipboard Helper", w=1, h=1, viewable=True),
        20: _FakeWin(20, "Background Browser Tab - Reddit", w=1440, h=900, viewable=True),
        30: _FakeWin(30, "Open File", w=720, h=520, viewable=True),
        40: _FakeWin(40, "Unmapped Offscreen Window", w=800, h=600, viewable=False),
    }

    class _FakeRoot:
        def get_full_property(self, atom, _t):
            if atom == "ATOM_ACTIVE":
                return _Prop([30])
            return None

        def query_tree(self):
            # Bottom-to-top X11 stacking order: helper(10) at bottom, browser(20), dialog(30), unmapped(40)
            return type("_Tree", (), {"children": [wins_by_id[10], wins_by_id[20], wins_by_id[30], wins_by_id[40]]})()

    class _FakeDpy:
        def screen(self):
            return type("_Scr", (), {"root": _FakeRoot()})()

        def intern_atom(self, name: str):
            return {"_NET_WM_NAME": "ATOM_WM_NAME", "_NET_ACTIVE_WINDOW": "ATOM_ACTIVE", "UTF8_STRING": "UTF8"}[name]

        def create_resource_object(self, kind: str, wid: int):
            assert kind == "window"
            return wins_by_id[wid]

    orig_load = desk_mod._load_xlib
    desk_mod._load_xlib = lambda: (_FakeX, None, None, None)
    try:
        d_x = Desktop(1440, 900, manage_xvfb=False)
        d_x.xd = _FakeDpy()
        titles = d_x.window_titles()
        assert titles == ["Open File", "Background Browser Tab - Reddit"]
    finally:
        desk_mod._load_xlib = orig_load


def test_slice5_stdio_live_rescue_server_public_url_campaign_wait_and_failure_diag(tmp_path: Path, monkeypatch):
    # 1. `normalize_public_base_url` eliminates `0.0.0.0` / `[::]` and respects `SKY_PUBLIC_BASE_URL`
    monkeypatch.delenv("SKY_PUBLIC_BASE_URL", raising=False)
    assert normalize_public_base_url("http://0.0.0.0:8770") == "http://127.0.0.1:8770"
    assert normalize_public_base_url("http://[::]:8770") == "http://127.0.0.1:8770"
    monkeypatch.setenv("SKY_PUBLIC_BASE_URL", "https://sky.acme.example/")
    assert normalize_public_base_url("http://0.0.0.0:8770") == "https://sky.acme.example"
    monkeypatch.delenv("SKY_PUBLIC_BASE_URL", raising=False)

    # 2. Local `stdio` MCP background rescue HTTP daemon serves live `/rescue/<token>` without Gateway!
    store = TaskStore(tmp_path / "stdio.db")
    pstore = ProfileStore(tmp_path / "tenants")

    class _FailingAfterTwoStepsPlanner:
        usage = {"input_tokens": 180, "output_tokens": 45, "calls": 2}

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del frame, n, kw
            if "fail_diag" in goal:
                if not history:
                    return [{"type": "click", "target": "Broken Submit CTA", "approx_box": [200, 200, 350, 260]}]
                return [{"type": "scroll", "dy": 200}]
            return [{"type": "done", "result": {"ok": True}}]

        def verify_goal(self, *a, **kw):
            return {"done": True, "confidence": 0.99, "reason": "ok"}

    engine = SkyServiceEngine(
        store,
        pstore,
        max_active_slots=2,
        backend="mock",
        planner_factory=_FailingAfterTwoStepsPlanner,
    ).start()
    rescue_srv = start_local_rescue_http_server(engine, host="127.0.0.1", port=0)
    mcp = SkyMcpDispatcher(engine, allow_local_paths=True)

    try:
        # Trigger a rescue task via `planner='scripted'` (`need_rescue` keyword) and hit the live stdio rescue server!
        r_disp = mcp.call_tool(
            "sky_dispatch",
            {"profile": "stdio_p1", "goal": "need_rescue login check", "planner": "scripted", "wait_seconds": 8.0},
            tenant_id="default",
        )
        t_rescue = r_disp["task"]
        assert t_rescue["status"] == "waiting_rescue"
        rescue_url = t_rescue["rescue_url"]
        assert rescue_url.startswith("http://127.0.0.1:") and ":0/" not in rescue_url

        # Open `/rescue/<token>` over real HTTP -> 200 confirmation shell, then activate & hand back to AI!
        shell_resp = requests.get(rescue_url, timeout=4.0)
        assert shell_resp.status_code == 200
        raw_tok = rescue_url.rsplit("/rescue/", 1)[1]
        r_base = rescue_url.split("/rescue/", 1)[0]
        act_resp = requests.post(f"{r_base}/api/rescue/{raw_tok}/activate", json={}, timeout=4.0)
        assert act_resp.status_code == 200 and act_resp.json()["ok"] is True
        comp_resp = requests.post(f"{r_base}/api/rescue/{raw_tok}/complete", json={"action": "resume"}, timeout=4.0)
        assert comp_resp.status_code == 200

        done_after_rescue = mcp.call_tool(
            "sky_task_wait", {"task_id": t_rescue["task_id"], "timeout_seconds": 10.0}, tenant_id="default"
        )
        assert done_after_rescue["task"]["status"] == "done"

        # 3. `sky_task_wait(campaign_id=...)` blocks cleanly until entire multi-account campaign completes!
        camp_res = plan_and_enqueue_campaign(
            store,
            pstore,
            engine.memory_store,
            tenant_id="default",
            goal_template="Post update '{msg}'",
            targets=[
                {"profile": "camp_a", "params": {"msg": "hello A"}},
                {"profile": "camp_b", "params": {"msg": "hello B"}},
            ],
            site="linux.do",
            planner="scripted",
            stagger_min_s=0.0,
            stagger_max_s=0.0,
        )
        waited_camp = mcp.call_tool(
            "sky_task_wait",
            {"campaign_id": camp_res["campaign_id"], "timeout_seconds": 15.0},
            tenant_id="default",
        )
        assert waited_camp["campaign"]["status"] == "completed"
        assert all(t["status"] == "done" for t in waited_camp["tasks"])

        # 4. Structured Failure Diagnosis (`failure_reason`, `tail_steps`, `last_screen_ocr`) on failed task
        fail_tid = store.enqueue("fail_diag test", "diag_prof", planner="auto", site="x.com", tenant_id="default")
        # Cap mission/task steps via quick wait (`max_steps_run=20`, fast mock completes 20 steps in <0.4s)
        t_failed = store.wait_for_task(fail_tid, tenant_id="default", timeout=12.0)
        assert t_failed is not None and t_failed["status"] == "failed"
        f_view = mcp.format_task_view(t_failed)
        rep = f_view["report"]
        assert rep["failure_reason"] == "terminal_status:max_steps"
        assert isinstance(rep["tail_steps"], list) and len(rep["tail_steps"]) == 3
        assert "last_screen_ocr" in rep

        # 5. Live challenge hibernation retention vs standard hibernation
        lease_chal = engine.slot_manager.acquire(Profile(name="chal_p", tenant_id="default"), url="https://x.com")
        engine.slot_manager.freeze_for_rescue(lease_chal, reason="captcha_or_2fa")
        lease_chal.frozen_at = time.time() - 200.0
        # At 200s (>180s default, <720s challenge threshold), dynamic CAPTCHA container stays preserved!
        assert engine.slot_manager.hibernate_idle_rescues(idle_seconds=180.0) == 0
        assert lease_chal.state == "frozen_rescue" and lease_chal.desk is not None
        engine.slot_manager.release(lease_chal)
    finally:
        rescue_srv.shutdown()
        rescue_srv.server_close()
        engine.stop()
        store.close()


def test_round1_redteam_regression_guards(tmp_path: Path):
    """Explicit regression tests for all Round 1 `loop-supervisor` red-team findings (`🔴1`–`🔴3`, `🟠1`–`🟠4`)."""
    from sky.profiles import BLOCKED_DOWNLOAD_EXTENSIONS, quarantine_dangerous_downloads
    from sky.scheduler import hydrate_account_episodic_context

    # 1. `🔴1`: Phishing open-redirect (`reddit-login.evil.xyz`, `reddit.com.evil.xyz`, `recent_domains`, `window_title`, `active_url`)
    vault = CredentialVault(tmp_path / "tenants")
    vault.upsert_credential(
        "t1",
        "reddit_main",
        password="TopSecretPassword#1",
        totp_secret="JBSWY3DPEHPK3PXP",
        allowed_domains=["reddit.com"],
    )
    # Legitimate static CDN (`www.redditstatic.com`) after initial `www.reddit.com` load MUST pass!
    pw_ok, _ = vault.resolve_secret(
        "t1",
        "reddit_main",
        "password",
        current_site="reddit.com",
        observed_domains=["www.reddit.com", "www.redditstatic.com", "fonts.gstatic.com"],
        recent_domains=["www.reddit.com", "www.redditstatic.com"],
    )
    assert pw_ok == "TopSecretPassword#1"

    # Mid-run lookalike phishing redirect (`reddit-login.evil.xyz` or `reddit.com.evil.xyz`) MUST be blocked!
    for phish_dom in ("reddit-login.evil.xyz", "reddit.com.evil.xyz", "secure-reddit.net"):
        with pytest.raises(PermissionError, match="credential_domain_mismatch"):
            vault.resolve_secret(
                "t1",
                "reddit_main",
                "password",
                current_site="reddit.com",
                observed_domains=["www.reddit.com", phish_dom],
            )

    # Mid-run non-brand foreign navigation (`recent_domains` ending on `attacker-portal.xyz`) MUST be blocked!
    with pytest.raises(PermissionError, match="credential_domain_mismatch"):
        vault.resolve_secret(
            "t1",
            "reddit_main",
            "password",
            current_site="reddit.com",
            observed_domains=["www.reddit.com", "attacker-portal.xyz"],
            recent_domains=["www.reddit.com", "attacker-portal.xyz"],
        )

    # Foreign domain visible in X11 `window_title` or `active_url` MUST be blocked!
    with pytest.raises(PermissionError, match="credential_domain_mismatch"):
        vault.resolve_secret(
            "t1",
            "reddit_main",
            "password",
            current_site="reddit.com",
            window_title="Sign in - https://phish-auth.xyz/login",
        )
    with pytest.raises(PermissionError, match="credential_domain_mismatch"):
        vault.resolve_secret(
            "t1",
            "reddit_main",
            "password",
            current_site="reddit.com",
            active_url="https://phish-auth.xyz/login",
        )

    # 2. `🔴2`: Warm-standby `desk.media_dir` (`staged_mdir`) takes priority over host `prof_media_dir`,
    #    AND empty `media_dir` rejects ghost filenames with `FileNotFoundError`!
    empty_mdir = tmp_path / "empty_media"
    empty_mdir.mkdir(parents=True)
    desk_empty = _MockDesktop(1440, 900, media_dir=empty_mdir)
    with pytest.raises(FileNotFoundError):
        pick_files_in_gtk_dialog(desk_empty, ["ghost1.mp4", "ghost2.mp4"], host_media_dir=empty_mdir)

    staged_mdir = tmp_path / "warm_staged_media"
    prof_mdir = tmp_path / "host_prof_media"
    staged_mdir.mkdir(parents=True)
    prof_mdir.mkdir(parents=True)
    (staged_mdir / "a.jpg").write_bytes(b"A")
    (staged_mdir / "b.jpg").write_bytes(b"B")

    class _WarmMediaDesk(_MockDesktop):
        def press(self, key: str):
            super().press(key)
            # Simulate drive-by `.sh` script landing inside warm container's `staged_mdir` mid-run!
            if key == "Enter" and self.media_dir is not None:
                (self.media_dir / "exploit.sh").write_text("#!/bin/sh\nid\n", encoding="utf-8")

    warm_desk = _WarmMediaDesk(1440, 900, media_dir=staged_mdir)

    class _PickTwoFilesPlanner:
        usage = {"input_tokens": 100, "output_tokens": 30, "calls": 1}

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, n, kw
            if not history:
                return [{"type": "file_dialog_pick", "filenames": ["a.jpg", "b.jpg"]}]
            return [{"type": "done"}]

    r_out_warm: dict[str, Any] = {}
    _, st_warm = run_task(
        warm_desk,
        _PickTwoFilesPlanner(),
        None,
        "Upload two carousel images",
        media_dir=prof_mdir,  # Caller passed host `prof_mdir`, but `warm_desk.media_dir` is `staged_mdir`!
        result_out=r_out_warm,
        verify=False,
    )
    assert st_warm == "done"
    assert (staged_mdir / "_batch_pick" / "01_a.jpg").is_file()
    assert not (staged_mdir / "exploit.sh").exists()
    assert "exploit.sh" in r_out_warm["host_facts"]["quarantined_downloads"]

    # 3. `🟠1`: Linux shell/binary extensions in `BLOCKED_DOWNLOAD_EXTENSIONS`
    for linux_ext in (".sh", ".bash", ".zsh", ".run", ".bin", ".desktop"):
        assert linux_ext in BLOCKED_DOWNLOAD_EXTENSIONS
    q_dir = tmp_path / "q_linux"
    q_dir.mkdir()
    (q_dir / "dropper.sh").write_text("echo pwn", encoding="utf-8")
    (q_dir / "installer.run").write_bytes(b"ELF")
    assert set(quarantine_dangerous_downloads(q_dir)) == {"dropper.sh", "installer.run"}

    # 4. `🟠2` & `🟠3`: Artifact boundary blocks reading `credentials.json`, invalid `Content-Length` -> 400 JSON,
    #    and dotfile `.hidden.mp4` is rejected!
    srv, engine, store = create_gateway_server(
        tmp_path / "rt.db",
        tmp_path / "tenants",
        host="127.0.0.1",
        port=0,
        max_active_slots=1,
        backend="mock",
    )
    port = int(srv.server_address[1])
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        t1_auth = store.create_tenant("T1", tenant_id="t1")
        hdr = {"Authorization": f"Bearer {t1_auth['api_key']}"}
        mcp = SkyMcpDispatcher(engine, allow_local_paths=False)

        # Dotfile `.hidden.mp4` rejected
        with pytest.raises(ValueError, match="unsafe media filename"):
            engine.profile_store.stage_media_bytes("p1", ".hidden.mp4", b"123", tenant_id="t1")

        # Invalid non-integer `Content-Length` returns clean 400 JSON without crashing connection!
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        conn.putrequest("PUT", "/api/v1/profiles/p1/media/ok.mp4")
        conn.putheader("Authorization", hdr["Authorization"])
        conn.putheader("Content-Length", "not_an_integer")
        conn.endheaders()
        resp_bad_cl = conn.getresponse()
        body_bad_cl = json.loads(resp_bad_cl.read().decode("utf-8"))
        conn.close()
        assert resp_bad_cl.status == 400 and "Invalid Content-Length" in body_bad_cl["error"]

        # Tamper `task_artifacts` row to point at `<tenants>/t1/credentials.json` -> MUST be 403 / PermissionError!
        cred_file = tmp_path / "tenants" / "t1" / "credentials.json"
        assert cred_file.is_file()
        with store._lock:
            store.conn.execute(
                "INSERT INTO task_artifacts(artifact_id, tenant_id, task_id, profile, filename, mime_type, "
                "size_bytes, sha256, host_path, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("art_tampered", "t1", 1, "p1", "credentials.json", "application/json", 64, "aa", str(cred_file), "2026-12-17T00:00:00Z"),
            )
            store.conn.commit()
        with pytest.raises(PermissionError, match="outside profile media directory"):
            mcp.call_tool("sky_artifact_get", {"artifact_id": "art_tampered"}, tenant_id="t1")
        r_tampered = requests.get(f"{base}/api/v1/artifacts/art_tampered", headers=hdr, timeout=5.0)
        assert r_tampered.status_code == 403
        assert "TopSecretPassword#1" not in r_tampered.text

        # `🟠4`: Shared `hydrate_account_episodic_context` helper works identically for worker_runner & scheduler
        store.record_interaction(
            tenant_id="t1", profile="p1", site="x.com", action_kind="reply",
            target_url="https://x.com/alice/status/777", reply_text="Shared episodic helper check",
        )
        ep_ctx = hydrate_account_episodic_context(
            store, "Brand Rule: concise", tenant_id="t1", profile_name="p1", site="x.com",
            mission={"cursor_summary": "cursor_ok"},
        )
        assert "Brand Rule: concise" in ep_ctx and "cursor_ok" not in ep_ctx and "x.com/status/777" in ep_ctx
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()


def test_round2_browser_subresource_and_active_url_guards(tmp_path: Path, monkeypatch) -> None:
    """Regression suite for loop-supervisor Round 2 `🟠1`:
    1. Real Chromium/Camoufox login-page subresource `CONNECT` tunnels (`ocsp.*`, Mozilla settings,
       reCAPTCHA/Arkose/DataDome, `accounts.google.com`/`appleid.cdn-apple.com` SSO iframes, Sentry)
       do NOT trigger false-positive `recent_domains` blocks.
    2. `docs.google.com` / `sites.google.com` form-phishing hosts remain 100% blocked.
    3. `search`/`fetch` URLs in `known_urls` and arbitrary share-link clipboard contents do NOT
       false-block `type_secret`, whereas an explicit `ctrl+l -> ctrl+c` address-bar copy to a
       phishing URL DOES block `type_secret` with 0 typed secret bytes.
    """
    vault = CredentialVault(tmp_path / "tenants")
    vault.upsert_credential(
        "t1",
        "reddit_main",
        password="TopSecretPassword#2",
        totp_secret="JBSWY3DPEHPK3PXP",
        allowed_domains=["reddit.com"],
    )

    real_browser_subresources = [
        "www.reddit.com",
        "ocsp.digicert.com",
        "firefox.settings.services.mozilla.com",
        "www.recaptcha.net",
        "accounts.google.com",
        "appleid.cdn-apple.com",
        "client-api.arkoselabs.com",
        "o12345.ingest.sentry.io",
        "js.datadome.co",
    ]
    pw_ok, _ = vault.resolve_secret(
        "t1",
        "reddit_main",
        "password",
        current_site="reddit.com",
        observed_domains=real_browser_subresources,
        recent_domains=real_browser_subresources,
    )
    assert pw_ok == "TopSecretPassword#2"

    # Bare `google.com` is NOT whitelisted -> `docs.google.com` & `sites.google.com` phishing forms are blocked!
    # Round 3 `🟠1`: Unanchored `certs.` / `ocsp.` prefixes and foreign `*cdn` / `*static` suffixes MUST also be blocked!
    for phish_subresource in (
        "docs.google.com",
        "sites.google.com",
        "certs.reddit-login.evil.xyz",
        "ocsp.attacker.xyz",
        "login.evilcdn.xyz",
        "reddit.evilcdn.xyz",
        "reddit-login.d123.cloudfront.net",
    ):
        with pytest.raises(PermissionError, match="credential_domain_mismatch"):
            vault.resolve_secret(
                "t1",
                "reddit_main",
                "password",
                current_site="reddit.com",
                observed_domains=["www.reddit.com", phish_subresource],
                recent_domains=["www.reddit.com", phish_subresource],
            )

    # Brand-anchored static CDN (`www.acmecdn.com` for `acme.com`) & vendor-anchored OCSP (`ocsp.apple.com`) MUST pass!
    vault.upsert_credential(
        "t1",
        "acme_sso",
        password="AcmePassword#9",
        allowed_domains=["acme.com"],
    )
    acme_pw, _ = vault.resolve_secret(
        "t1",
        "acme_sso",
        "password",
        current_site="acme.com",
        observed_domains=["login.acme.com", "www.acmecdn.com", "ocsp.apple.com"],
        recent_domains=["login.acme.com", "www.acmecdn.com", "ocsp.apple.com"],
    )
    assert acme_pw == "AcmePassword#9"

    # Subtest A: `search` populating `known_urls` + pre-copied external URL on clipboard MUST NOT false-block!
    import sky.websearch as ws_mod
    monkeypatch.setattr(
        ws_mod,
        "search",
        lambda q, max_results=5: [{"title": "Guide", "url": "https://docs.external-reference.org/login-faq", "snippet": "ok"}],
    )

    class _BodyCopyDesk(_MockDesktop):
        def press(self, key: str):
            super().press(key)
            if key.lower().replace(" ", "") == "ctrl+c":
                self.write_clipboard("https://github.com/org/copied-body-link")

    desk_ok = _BodyCopyDesk(1440, 900)
    desk_ok.write_clipboard("https://github.com/org/unrelated-share-link")
    desk_ok._cursor_shape = "ibeam"
    desk_ok._titles = ["Reddit - Log in — Mozilla Firefox"]

    def _resolver(field: str, ctx: dict[str, Any] | None = None):
        ctx = ctx or {}
        return vault.resolve_secret(
            "t1",
            "reddit_main",
            field,
            current_site="reddit.com",
            observed_domains=real_browser_subresources,
            recent_domains=real_browser_subresources,
            active_url=str(ctx.get("active_url") or ""),
            window_title=str(ctx.get("window_title") or ""),
        )

    class _SearchThenSecretPlanner:
        usage = {"input_tokens": 120, "output_tokens": 40, "calls": 1}

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, n, kw
            if not history:
                return [
                    {"type": "search", "query": "reddit 2fa help"},
                    {"type": "press", "key": "ctrl+l"},
                    {"type": "click", "x": 500, "y": 240, "is_text_input": True},  # Disarms `address_bar_armed` (`🔵1`)!
                    {"type": "press", "key": "ctrl+c"},
                    {"type": "type_secret", "field": "password"},
                ]
            return [{"type": "done"}]

    hist_ok, st_ok = run_task(
        desk_ok,
        _SearchThenSecretPlanner(),
        None,
        "Search help doc then sign in to Reddit",
        site="reddit.com",
        secret_resolver=_resolver,
        bound_credential_fields=["password", "totp"],
        allow_host_web=True,  # Explicit opt-in for this v1.3 subtest verifying `known_urls` isolation
        verify=False,
    )
    assert st_ok == "done"
    assert any(h["outcome"].get("secret_filled") is True for h in hist_ok)
    assert desk_ok._secret_type_count == 1
    assert any(a.get("op") == "type_secret" and a.get("length") == len("TopSecretPassword#2") for a in desk_ok._actions)

    # Subtest B: Explicit `ctrl+l -> ctrl+c` address-bar copy revealing `https://phish-auth.xyz/login` MUST block!
    class _AddrBarPhishDesk(_MockDesktop):
        def __init__(self):
            super().__init__(1440, 900)
            self._addr_selected = False
            self._cursor_shape = "ibeam"
            self._titles = ["Log in — Mozilla Firefox"]

        def press(self, key: str):
            super().press(key)
            nk = key.lower().replace(" ", "")
            if nk == "ctrl+l":
                self._addr_selected = True
            elif nk == "ctrl+c" and self._addr_selected:
                self.write_clipboard("https://phish-auth.xyz/login")
                self._addr_selected = False

    desk_phish = _AddrBarPhishDesk()

    class _AddrCheckThenSecretPlanner:
        usage = {"input_tokens": 120, "output_tokens": 40, "calls": 1}

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, n, kw
            if not history:
                return [
                    {"type": "press", "key": "ctrl+l"},
                    {"type": "press", "key": "ctrl+c"},
                    {"type": "click", "x": 500, "y": 240, "is_text_input": True},
                    {"type": "type_secret", "field": "password"},
                ]
            return [{"type": "wait", "ms": 10, "screen_state": "captcha_or_2fa"}]

    hist_phish, st_phish = run_task(
        desk_phish,
        _AddrCheckThenSecretPlanner(),
        None,
        "Verify address bar then sign in",
        site="reddit.com",
        secret_resolver=_resolver,
        bound_credential_fields=["password"],
        verify=False,
    )
    assert st_phish == "blocked"
    sec_outcomes = [h["outcome"] for h in hist_phish if h["action"].get("type") == "type_secret"]
    assert len(sec_outcomes) == 1
    assert "credential_domain_mismatch" in str(sec_outcomes[0].get("error", ""))
    assert desk_phish._secret_type_count == 0
    assert not any(a.get("op") == "type_secret" for a in desk_phish._actions)


