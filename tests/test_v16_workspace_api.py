"""End-to-end tests for Skydive v1.6 Growth Operations OS Workspace API, SSE Bus, and Collapsed MCP tools."""
from __future__ import annotations

import base64
import io
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
import requests
from PIL import Image

from sky.gateway import create_gateway_server
from sky.mcp_server import MCP_TOOLS_SCHEMA
from sky.profiles import Profile


def _assert_no_tenant_id(obj: Any, path: str = "$") -> None:
    if isinstance(obj, dict):
        assert "tenant_id" not in obj, f"tenant_id leaked at {path}: {obj.keys()}"
        for k, v in obj.items():
            _assert_no_tenant_id(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            _assert_no_tenant_id(item, f"{path}[{i}]")


def _make_png_bytes(width: int = 80, height: int = 100) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=(24, 96, 180))
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def ws_env(tmp_path: Path):
    db_path = tmp_path / "v16_ws.db"
    tenants_dir = tmp_path / "tenants"
    srv, engine, store = create_gateway_server(
        db_path,
        tenants_dir,
        host="127.0.0.1",
        port=0,
        max_active_slots=2,
        require_auth=True,
        access_passcode="v16-secret-pass",
        backend="synthetic",
        admin_token="adm-v16-tok",
        egress_checker=lambda proxy: {
            "ip": "198.51.100.10" if proxy else "203.0.113.1",
            "timezone": "America/New_York" if proxy else "Europe/Amsterdam",
            "country": "US" if proxy else "NL",
        },
    )
    port = int(srv.server_address[1])
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        sess = requests.Session()
        r_login = sess.post(
            f"{base}/api/v1/workspace/auth/login",
            json={"secret": "v16-secret-pass"},
            timeout=5,
        )
        assert r_login.status_code == 200, r_login.text
        ws_headers = {"X-Sky-Workspace": "1"}
        yield {
            "base": base,
            "sess": sess,
            "headers": ws_headers,
            "srv": srv,
            "engine": engine,
            "store": store,
            "tenants_dir": tenants_dir,
            "ws": srv.workspace,  # type: ignore[attr-defined]
        }
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()


def _seed_account(env: dict[str, Any], profile: str, site: str, *, proxy: str = "", tz: str = "", device_label: str = "phone-a", stage: str = "active", cookie_exp: float | None = None) -> None:
    pstore = env["engine"].profile_store
    store = env["store"]
    pstore.save(
        Profile(
            name=profile,
            tenant_id="default",
            browser_engine="camoufox",
            os_fingerprint="macos",
            proxy=proxy or None,
            timezone_id=tz or "UTC",
            start_url="https://x.com/i/flow/login" if site == "x.com" else f"https://{site}/login",
        ),
        tenant_id="default",
    )
    store.upsert_roster_account(
        tenant_id="default",
        profile=profile,
        site=site,
        handle=f"@{profile}",
        stage=stage,
        device_label=device_label,
        cookie_expires_at=cookie_exp,
    )
    if tz or proxy:
        store.update_roster_config(
            "default",
            profile,
            timezone_id=tz or None,
            proxy_url=proxy or None,
        )


def test_auth_csrf_lockout_and_bootstrap_enrichment(ws_env: dict[str, Any]) -> None:
    base = ws_env["base"]
    sess = ws_env["sess"]
    hdrs = ws_env["headers"]

    # Unauthenticated access returns 401 on all new routes
    for path in (
        "/api/v1/workspace/platforms",
        "/api/v1/workspace/media",
        "/api/v1/workspace/publish/slots",
        "/api/v1/workspace/publish/groups",
        "/api/v1/workspace/leads",
        "/api/v1/workspace/watchlists",
        "/api/v1/workspace/pulses/runs",
        "/api/v1/workspace/telemetry",
        "/api/v1/workspace/checkin/batch",
        "/api/v1/workspace/events",
    ):
        r = requests.get(f"{base}{path}", timeout=5)
        assert r.status_code == 401, f"Expected 401 for GET {path}, got {r.status_code}"

    # Cookie session without CSRF header gets 403 on POST / PUT / PATCH / DELETE
    assert sess.post(f"{base}/api/v1/workspace/publish/preflight", json={"site": "x.com", "nodes": []}, timeout=5).status_code == 403
    assert sess.put(f"{base}/api/v1/workspace/publish/slots", json={"profile": "a", "rules": []}, timeout=5).status_code == 403
    assert sess.patch(f"{base}/api/v1/workspace/publish/groups/pg_missing", json={"title": "x"}, timeout=5).status_code == 403
    assert sess.delete(f"{base}/api/v1/workspace/publish/groups/pg_missing", timeout=5).status_code == 403

    _seed_account(ws_env, "x_alpha", "x.com", proxy="http://alice:supersecretpass@198.51.100.7:8080", tz="America/New_York")
    _seed_account(ws_env, "x_bare", "x.com", proxy="", tz="Asia/Shanghai")

    r_bs = sess.get(f"{base}/api/v1/workspace/bootstrap", timeout=5)
    assert r_bs.status_code == 200
    bs = r_bs.json()
    _assert_no_tenant_id(bs)
    assert bs["rules_max_chars"] == 16000
    assert {"queue_scheduled", "leads_pending", "pulses_failed", "accounts_risk"}.issubset(bs["ops_counts"].keys())
    assert bs["counts"]["queue_scheduled"] == bs["ops_counts"]["queue_scheduled"]
    raw_json = json.dumps(bs, ensure_ascii=False)
    assert "supersecretpass" not in raw_json

    accts = {a["id"]: a for a in bs["accounts"]}
    assert accts["x_alpha"]["has_proxy"] is True
    assert accts["x_alpha"]["proxy_masked"] == "http://***@198.51.100.7:8080"
    assert accts["x_alpha"]["egress_risk"]["level"] == "ok"
    assert "post_used" in accts["x_alpha"]["daily_quota"]
    assert "reply_limit" in accts["x_alpha"]["daily_quota"]
    assert accts["x_bare"]["has_proxy"] is False
    assert accts["x_bare"]["egress_risk"]["level"] in ("high", "warn")

    # rules_md & brand_voice expanded caps (16,000 / 4,000)
    long_rules = "Rule-" + ("R" * 15995) + "OVERFLOW"
    long_voice = "V" * 4200
    r_mem = sess.post(
        f"{base}/api/v1/workspace/memory",
        headers=hdrs,
        json={"rules_md": long_rules, "brand_voice": long_voice},
        timeout=5,
    )
    assert r_mem.status_code == 200
    mem = r_mem.json()
    _assert_no_tenant_id(mem)
    assert len(mem["rules_md"]) == 16000
    assert len(mem["brand_voice"]) == 4000
    assert "OVERFLOW" not in mem["rules_md"]


def test_platforms_and_media_upload_security(ws_env: dict[str, Any]) -> None:
    base = ws_env["base"]
    sess = ws_env["sess"]
    hdrs = ws_env["headers"]

    r_plats = sess.get(f"{base}/api/v1/workspace/platforms", timeout=5)
    assert r_plats.status_code == 200
    pdata = r_plats.json()
    _assert_no_tenant_id(pdata)
    sites = {p["site"] for p in pdata["platforms"]}
    assert "x.com" in sites and "xiaohongshu.com" in sites

    # Base64 PNG upload extracts real PIL dimensions
    png_raw = _make_png_bytes(120, 150)
    r_up = sess.post(
        f"{base}/api/v1/workspace/media",
        headers=hdrs,
        json={
            "filename": "chart_4x5.png",
            "mime_type": "image/png",
            "data_b64": base64.b64encode(png_raw).decode("ascii"),
            "profile": "x_demo",
        },
        timeout=5,
    )
    assert r_up.status_code == 200, r_up.text
    up = r_up.json()
    _assert_no_tenant_id(up)
    assert up["width"] == 120 and up["height"] == 150
    mid = up["media_id"]

    # Multipart binary upload
    r_mp = sess.post(
        f"{base}/api/v1/workspace/media",
        headers=hdrs,
        files={"file": ("thumb.png", png_raw, "image/png")},
        data={"profile": "x_demo"},
        timeout=5,
    )
    assert r_mp.status_code == 200, r_mp.text
    assert r_mp.json()["width"] == 120

    # List & read back bytes
    r_list = sess.get(f"{base}/api/v1/workspace/media", timeout=5)
    assert r_list.status_code == 200
    _assert_no_tenant_id(r_list.json())
    assert len(r_list.json()["media"]) >= 2

    r_get = sess.get(f"{base}/api/v1/workspace/media/{mid}", timeout=5)
    assert r_get.status_code == 200
    assert r_get.content == png_raw
    assert r_get.headers["Content-Type"].startswith("image/png")

    # Traversal & unsupported MIME rejected
    assert sess.get(f"{base}/api/v1/workspace/media/..%2F..%2Fetc%2Fpasswd", timeout=5).status_code in (400, 404)
    r_bad = sess.post(
        f"{base}/api/v1/workspace/media",
        headers=hdrs,
        json={"filename": "evil.exe", "mime_type": "application/octet-stream", "data_b64": base64.b64encode(b"MZ").decode()},
        timeout=5,
    )
    assert r_bad.status_code == 400


def test_publish_preflight_slots_groups_idempotency_and_run(ws_env: dict[str, Any]) -> None:
    base = ws_env["base"]
    sess = ws_env["sess"]
    hdrs = ws_env["headers"]
    _seed_account(ws_env, "x_pub1", "x.com", proxy="http://u:p@198.51.100.10:8080", tz="America/New_York")
    _seed_account(ws_env, "x_pub2", "x.com", proxy="http://u:p@198.51.100.11:8080", tz="America/New_York")

    # Preflight detects X main-post outlink warning
    r_pf = sess.post(
        f"{base}/api/v1/workspace/publish/preflight",
        headers=hdrs,
        json={
            "profile": "x_pub1",
            "site": "x.com",
            "nodes": [{"seq_index": 0, "node_kind": "root", "content_text": "Read https://example.com/report"}],
        },
        timeout=5,
    )
    assert r_pf.status_code == 200, r_pf.text
    pf = r_pf.json()
    _assert_no_tenant_id(pf)
    assert any(w.get("auto_fix_action") == "move_url_to_delayed_self_reply" for w in pf["warnings"])

    # Golden slots PUT + GET
    r_put_sl = sess.put(
        f"{base}/api/v1/workspace/publish/slots",
        headers=hdrs,
        json={
            "profile": "x_pub1",
            "site": "x.com",
            "timezone_id": "America/New_York",
            "rules": [
                {"weekday": 1, "hour": 8, "minute": 45, "jitter_minutes": 10},
                {"weekday": 3, "hour": 12, "minute": 30, "jitter_minutes": 10},
            ],
        },
        timeout=5,
    )
    assert r_put_sl.status_code == 200, r_put_sl.text
    sl_data = r_put_sl.json()
    _assert_no_tenant_id(sl_data)
    assert len(sl_data["open_slots"]) == 10
    assert sl_data["next_slot"] is not None

    # Create multi-profile fanout group with Idempotency-Key & auto_split_outlinks
    payload = {
        "profiles": ["x_pub1", "x_pub2"],
        "site": "x.com",
        "mode": "next_slot",
        "auto_split_outlinks": True,
        "nodes": [
            {"seq_index": 0, "node_kind": "root", "content_text": "Q4 margin swing details https://example.com/10q"},
        ],
    }
    r_cr1 = sess.post(
        f"{base}/api/v1/workspace/publish/groups",
        headers={**hdrs, "Idempotency-Key": "idem-pub-001"},
        json=payload,
        timeout=5,
    )
    assert r_cr1.status_code == 200, r_cr1.text
    cr1 = r_cr1.json()
    _assert_no_tenant_id(cr1)
    assert cr1["flow_id"].startswith("fl_")
    assert len(cr1["groups"]) == 2
    g0 = cr1["groups"][0]
    assert len(g0["nodes"]) == 2
    assert g0["nodes"][1]["node_kind"] == "delayed_self_reply"
    assert "https://example.com/10q" in g0["nodes"][1]["content_text"]
    assert "https://example.com/10q" not in g0["nodes"][0]["content_text"]

    # Replay same Idempotency-Key + same body returns cached response
    r_cr2 = sess.post(
        f"{base}/api/v1/workspace/publish/groups",
        headers={**hdrs, "Idempotency-Key": "idem-pub-001"},
        json=payload,
        timeout=5,
    )
    assert r_cr2.status_code == 200
    assert r_cr2.json()["idempotent_replay"] is True
    assert r_cr2.json()["group"]["group_id"] == g0["group_id"]

    # Same Idempotency-Key + different body returns 409 Conflict
    r_conf = sess.post(
        f"{base}/api/v1/workspace/publish/groups",
        headers={**hdrs, "Idempotency-Key": "idem-pub-001"},
        json={**payload, "title": "CONFLICTING"},
        timeout=5,
    )
    assert r_conf.status_code == 409

    # PATCH update + list + DELETE cancel
    gid = g0["group_id"]
    r_patch = sess.patch(
        f"{base}/api/v1/workspace/publish/groups/{gid}",
        headers=hdrs,
        json={"title": "Updated Title"},
        timeout=5,
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["group"]["title"] == "Updated Title"

    r_run = sess.post(
        f"{base}/api/v1/workspace/publish/groups/{gid}/run",
        headers=hdrs,
        json={"action": "publish_now"},
        timeout=5,
    )
    assert r_run.status_code == 200, r_run.text
    rd = r_run.json()
    _assert_no_tenant_id(rd)
    assert rd["task_id"] is not None
    assert rd["stage"]["task_id"] == rd["task_id"]

    gid2 = cr1["groups"][1]["group_id"]
    r_del = sess.delete(f"{base}/api/v1/workspace/publish/groups/{gid2}", headers=hdrs, timeout=5)
    assert r_del.status_code == 200

    r_ls = sess.get(f"{base}/api/v1/workspace/publish/groups", timeout=5)
    assert r_ls.status_code == 200
    _assert_no_tenant_id(r_ls.json())


def test_leads_watchlists_pulses_telemetry_accounts_checkin_and_stage(ws_env: dict[str, Any]) -> None:
    base = ws_env["base"]
    sess = ws_env["sess"]
    hdrs = ws_env["headers"]
    store = env_store = ws_env["store"]
    _seed_account(ws_env, "x_ops", "x.com", proxy="", tz="Asia/Shanghai", device_label="iphone-1", stage="needs_checkin")

    # Account config update fixes proxy + tz and masks raw password
    r_cfg = sess.post(
        f"{base}/api/v1/workspace/accounts/x_ops/config",
        headers=hdrs,
        json={
            "proxy": "http://bob:topsecret99@203.0.113.55:8080",
            "timezone_id": "America/New_York",
            "warmup_tier": "warming",
            "daily_post_limit": 2,
            "daily_reply_limit": 12,
            "device_label": "iphone-1",
            "publisher_mode": "browser",
            "label": "@x_ops_live",
        },
        timeout=5,
    )
    assert r_cfg.status_code == 200, r_cfg.text
    cfg_d = r_cfg.json()
    _assert_no_tenant_id(cfg_d)
    assert "topsecret99" not in json.dumps(cfg_d)
    assert cfg_d["egress_risk"]["level"] == "ok"
    assert cfg_d["account"]["proxy_masked"] == "http://***@203.0.113.55:8080"
    assert cfg_d["daily_quota"]["reply_limit"] == 12

    # Checkin batch summary + issue URL
    r_ck_get = sess.get(f"{base}/api/v1/workspace/checkin/batch", timeout=5)
    assert r_ck_get.status_code == 200
    ck_sum = r_ck_get.json()
    _assert_no_tenant_id(ck_sum)
    assert "iphone-1" in ck_sum["groups"]

    r_ck_post = sess.post(
        f"{base}/api/v1/workspace/checkin/batch",
        headers=hdrs,
        json={"device_label": "iphone-1"},
        timeout=5,
    )
    assert r_ck_post.status_code == 200, r_ck_post.text
    ck_new = r_ck_post.json()
    _assert_no_tenant_id(ck_new)
    assert ck_new["batch_token"] and "/checkin/" in ck_new["checkin_url"]

    # Complete account login heals `/i/flow/login` -> `https://x.com/home`
    res_login = ws_env["ws"].complete_account_login("default", "x_ops")
    assert res_login["ok"] is True
    prof_after = ws_env["engine"].profile_store.load("x_ops", tenant_id="default")
    assert prof_after.start_url == "https://x.com/home"

    # Watchlists CRUD
    r_wl = sess.post(
        f"{base}/api/v1/workspace/watchlists",
        headers=hdrs,
        json={"action": "create", "site": "x.com", "tier": "tier1_sniper", "label": "Big Accounts", "target_url": "https://x.com/i/lists/123"},
        timeout=5,
    )
    assert r_wl.status_code == 200, r_wl.text
    wid = r_wl.json()["watchlist"]["id"]
    _assert_no_tenant_id(r_wl.json())
    assert sess.get(f"{base}/api/v1/workspace/watchlists", timeout=5).json()["watchlists"][0]["id"] == wid

    # Pulse regional timezone default (NEVER Asia/Shanghai for x.com!) + max_steps=28 + update + run-now
    r_pm = sess.post(
        f"{base}/api/v1/workspace/pulses",
        headers=hdrs,
        json={"action": "create", "site": "x.com", "account": "x_ops", "goal": "Scout X leads", "watchlist_id": wid},
        timeout=5,
    )
    assert r_pm.status_code == 200, r_pm.text
    pulse = r_pm.json()["pulses"][0]
    assert pulse["timezone_id"] == "America/New_York"
    assert pulse["max_steps_per_pulse"] == 28

    r_pu = sess.post(
        f"{base}/api/v1/workspace/pulses",
        headers=hdrs,
        json={"action": "update", "id": pulse["id"], "max_steps_per_pulse": 32, "mission_mode": "radar_scout"},
        timeout=5,
    )
    assert r_pu.status_code == 200
    assert r_pu.json()["pulses"][0]["max_steps_per_pulse"] == 32

    r_prun = sess.post(f"{base}/api/v1/workspace/pulses/{pulse['id']}/run", headers=hdrs, json={}, timeout=5)
    assert r_prun.status_code == 200, r_prun.text
    pr_d = r_prun.json()
    _assert_no_tenant_id(pr_d)
    assert pr_d["task_id"] is not None
    assert pr_d["stage"]["task_id"] == pr_d["task_id"]

    r_runs = sess.get(f"{base}/api/v1/workspace/pulses/runs", timeout=5)
    assert r_runs.status_code == 200
    assert len(r_runs.json()["runs"]) >= 1
    _assert_no_tenant_id(r_runs.json())

    # Leads inbox + regenerate / snooze / dismiss / restore / approve_reply
    lead = store.upsert_lead(
        tenant_id="default",
        site="x.com",
        source_url="https://x.com/sarah/status/12345",
        author_handle="@sarah",
        snippet="AWS NAT bill spiked 3x after moving workers",
        intent_score=91,
        stage="reply_drafted",
        reply_draft="Check cross-AZ traffic in Q3.",
        assigned_profile="x_ops",
    )
    r_ld = sess.get(f"{base}/api/v1/workspace/leads?stage=all", timeout=5)
    assert r_ld.status_code == 200
    _assert_no_tenant_id(r_ld.json())
    assert r_ld.json()["counts"]["pending"] >= 1

    r_snooze = sess.post(f"{base}/api/v1/workspace/leads/{lead['id']}/action", headers=hdrs, json={"action": "snooze", "snooze_hours": 4}, timeout=5)
    assert r_snooze.status_code == 200 and r_snooze.json()["lead"]["stage"] == "snoozed"
    r_dis = sess.post(f"{base}/api/v1/workspace/leads/{lead['id']}/action", headers=hdrs, json={"action": "dismiss"}, timeout=5)
    assert r_dis.status_code == 200 and r_dis.json()["lead"]["stage"] == "dismissed"
    r_res = sess.post(f"{base}/api/v1/workspace/leads/{lead['id']}/action", headers=hdrs, json={"action": "restore", "stage": "reply_drafted"}, timeout=5)
    assert r_res.status_code == 200 and r_res.json()["lead"]["stage"] == "reply_drafted"
    r_reg = sess.post(f"{base}/api/v1/workspace/leads/{lead['id']}/action", headers=hdrs, json={"action": "regenerate_draft"}, timeout=5)
    assert r_reg.status_code == 200 and len(r_reg.json()["lead"]["reply_draft"]) > 10
    r_app = sess.post(
        f"{base}/api/v1/workspace/leads/{lead['id']}/action",
        headers=hdrs,
        json={"action": "approve_reply", "reply_text": "Check footnote 7 for egress split.", "account": "x_ops", "mode": "now"},
        timeout=5,
    )
    assert r_app.status_code == 200, r_app.text
    app_d = r_app.json()
    _assert_no_tenant_id(app_d)
    assert app_d["lead"]["stage"] == "replied"
    assert app_d["task_id"] is not None

    # Second approve_reply on same author within 24h is blocked by cooldown
    lead2 = store.upsert_lead(
        tenant_id="default",
        site="x.com",
        source_url="https://x.com/sarah/status/99999",
        author_handle="@sarah",
        snippet="Another question",
        intent_score=82,
        stage="reply_drafted",
        reply_draft="Hi again",
        assigned_profile="x_ops",
    )
    r_cd = sess.post(
        f"{base}/api/v1/workspace/leads/{lead2['id']}/action",
        headers=hdrs,
        json={"action": "approve_reply", "account": "x_ops"},
        timeout=5,
    )
    assert r_cd.status_code == 400 and "冷却" in r_cd.json()["error"]

    # Telemetry + verify + winner remake draft
    iid = env_store.record_interaction(
        tenant_id="default",
        profile="x_ops",
        site="x.com",
        action_kind="post",
        target_url="https://x.com/x_ops/status/777",
        reply_text="Amazon FCF swung -$80.6B in seven quarters.",
        live_status="verified_live",
        views_count=4200,
        likes_count=98,
        bookmarks_count=44,
        replies_count=12,
        winner_flag=True,
    )
    r_tel = sess.get(f"{base}/api/v1/workspace/telemetry?days=7", timeout=5)
    assert r_tel.status_code == 200
    tel_d = r_tel.json()
    _assert_no_tenant_id(tel_d)
    assert tel_d["kpis"]["winner_count"] == 1 and tel_d["kpis"]["total_views"] == 4200

    r_ver = sess.post(f"{base}/api/v1/workspace/telemetry/{iid}/verify", headers=hdrs, json={}, timeout=5)
    assert r_ver.status_code == 200 and r_ver.json()["task_id"] is not None

    r_rem = sess.post(f"{base}/api/v1/workspace/telemetry/{iid}/remake", headers=hdrs, json={}, timeout=5)
    assert r_rem.status_code == 200
    rem_d = r_rem.json()
    _assert_no_tenant_id(rem_d)
    assert rem_d["group"]["status"] == "draft" and rem_d["group"]["source"] == "remake"

    # Stage attach & background task keyframes
    tid_kf = env_store.enqueue("Test KF", "x_ops", site="x.com", tenant_id="default")
    kf_dir = ws_env["tenants_dir"] / "default" / "_ws_keyframes" / f"task_{tid_kf}"
    kf_dir.mkdir(parents=True, exist_ok=True)
    jpg_buf = io.BytesIO()
    Image.new("RGB", (64, 48), color=(50, 80, 120)).save(jpg_buf, format="JPEG")
    (kf_dir / "kf_000.jpg").write_bytes(jpg_buf.getvalue())

    r_att = sess.post(f"{base}/api/v1/workspace/stage/attach", headers=hdrs, json={"task_id": tid_kf, "context_label": "队列 #99"}, timeout=5)
    assert r_att.status_code == 200
    assert r_att.json()["stage"]["context_label"] == "队列 #99"
    assert len(r_att.json()["keyframes"]) == 1

    r_kfs = sess.get(f"{base}/api/v1/workspace/tasks/{tid_kf}/keyframes", timeout=5)
    assert r_kfs.status_code == 200 and len(r_kfs.json()["keyframes"]) == 1
    r_kf0 = sess.get(f"{base}/api/v1/workspace/tasks/{tid_kf}/keyframes/0", timeout=5)
    assert r_kf0.status_code == 200 and r_kf0.headers["Content-Type"].startswith("image/jpeg")


def test_global_sse_events_stream(ws_env: dict[str, Any]) -> None:
    base = ws_env["base"]
    sess = ws_env["sess"]
    ws = ws_env["ws"]
    received: list[tuple[str, str]] = []

    def _reader():
        with sess.get(f"{base}/api/v1/workspace/events", stream=True, timeout=5) as r:
            assert r.status_code == 200
            assert r.headers.get("Cache-Control") == "no-store"
            cur_ev = ""
            for raw in r.iter_lines(chunk_size=1, decode_unicode=True):
                if raw is None:
                    continue
                if raw.startswith("event: "):
                    cur_ev = raw[7:].strip()
                elif raw.startswith("data: "):
                    data_str = raw[6:].strip()
                    received.append((cur_ev, data_str))
                    if len(received) >= 4:
                        return

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    time.sleep(0.25)
    ws.publish_ops_event("default", "publish_updated", {"tenant_id": "default", "group": {"id": "pg_1"}, "counts": {"queue_scheduled": 1}})
    ws.publish_ops_event("default", "leads_updated", {"tenant_id": "default", "lead": {"id": 1}, "counts": {"leads_pending": 1}})
    ws.publish_ops_event("default", "pulse_run_updated", {"tenant_id": "default", "run": {"id": 2}, "counts": {"pulses_failed": 0}})
    ws.publish_ops_event("default", "telemetry_updated", {"tenant_id": "default", "post": {"id": 3}})
    t.join(timeout=4.0)

    ev_names = [e for e, _ in received]
    assert ev_names == ["publish_updated", "leads_updated", "pulse_run_updated", "telemetry_updated"]
    for _ev, d_str in received:
        parsed = json.loads(d_str)
        _assert_no_tenant_id(parsed)


def test_mcp_collapsed_publish_tools(ws_env: dict[str, Any]) -> None:
    base = ws_env["base"]
    sess = ws_env["sess"]
    hdrs = ws_env["headers"]
    _seed_account(ws_env, "x_mcp", "x.com", proxy="http://u:p@198.51.100.30:8080", tz="America/New_York")

    # Ensure exactly 15 legacy + 2 new = 17 tools
    tool_names = [t["name"] for t in MCP_TOOLS_SCHEMA]
    assert len(tool_names) == 17
    assert "sky_publish_studio" in tool_names
    assert "sky_publish_ledger" in tool_names

    def _rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
        r = requests.post(
            f"{base}/mcp",
            headers={"Authorization": "Bearer adm-v16-tok"},
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            timeout=5,
        )
        assert r.status_code == 200, r.text
        return r.json()

    listed = _rpc("tools/list", {})
    assert len(listed["result"]["tools"]) == 17

    # When Turbo is OFF, publish_now requires confirm=true
    r_guard = _rpc("tools/call", {
        "name": "sky_publish_studio",
        "arguments": {
            "action": "compose_and_schedule",
            "profile": "x_mcp",
            "site": "x.com",
            "mode": "publish_now",
            "nodes": [{"seq_index": 0, "node_kind": "root", "content_text": "Live test"}],
        },
    })
    assert r_guard["result"]["structuredContent"]["requires_confirmation"] is True

    # Compose draft with YAML output + topic decoupling + idempotency key
    r_yaml = _rpc("tools/call", {
        "name": "sky_publish_studio",
        "arguments": {
            "action": "compose_and_schedule",
            "idempotency_key": "mcp-idem-01",
            "profile": "x_mcp",
            "site": "x.com",
            "mode": "next_slot",
            "format": "yaml",
            "auto_split_outlinks": True,
            "nodes": [{"seq_index": 0, "node_kind": "root", "content_text": "Clean breakdown #fintech https://example.com/data"}],
        },
    })
    res_obj = r_yaml["result"]["structuredContent"]
    _assert_no_tenant_id(res_obj)
    assert res_obj["ok"] is True
    assert "fintech" in res_obj["extracted_topics"]
    assert "ok: true" in r_yaml["result"]["content"][0]["text"]
    assert "tenant_id" not in r_yaml["result"]["content"][0]["text"]
    gid = res_obj["group"]["group_id"]

    # Replay same idempotency_key + matching payload
    r_rep = _rpc("tools/call", {
        "name": "sky_publish_studio",
        "arguments": {
            "action": "compose_and_schedule",
            "idempotency_key": "mcp-idem-01",
            "profile": "x_mcp",
            "site": "x.com",
            "mode": "next_slot",
            "auto_split_outlinks": True,
            "nodes": [{"seq_index": 0, "node_kind": "root", "content_text": "Clean breakdown #fintech https://example.com/data"}],
        },
    })
    assert r_rep["result"]["structuredContent"]["idempotent_replay"] is True

    # Conflicting payload with same idempotency_key returns isError
    r_mcp_conf = _rpc("tools/call", {
        "name": "sky_publish_studio",
        "arguments": {
            "action": "compose_and_schedule",
            "idempotency_key": "mcp-idem-01",
            "profile": "x_mcp",
            "site": "x.com",
            "mode": "next_slot",
            "auto_split_outlinks": True,
            "nodes": [{"seq_index": 0, "node_kind": "root", "content_text": "DIFFERENT PAYLOAD"}],
        },
    })
    assert r_mcp_conf["result"]["isError"] is True

    # Delete guard when Turbo OFF
    r_del_guard = _rpc("tools/call", {
        "name": "sky_publish_studio",
        "arguments": {"action": "mutate", "group_id": gid, "mutate_action": "delete"},
    })
    assert r_del_guard["result"]["structuredContent"]["requires_confirmation"] is True

    # Read-only ledger tool (calendar, detail, performance) in YAML
    r_cal = _rpc("tools/call", {"name": "sky_publish_ledger", "arguments": {"action": "calendar", "format": "yaml"}})
    _assert_no_tenant_id(r_cal["result"]["structuredContent"])
    assert r_cal["result"]["structuredContent"]["count"] >= 1
    assert "tenant_id" not in r_cal["result"]["content"][0]["text"]

    r_det = _rpc("tools/call", {"name": "sky_publish_ledger", "arguments": {"action": "detail", "group_id": gid}})
    _assert_no_tenant_id(r_det["result"]["structuredContent"])
    assert r_det["result"]["structuredContent"]["group"]["group_id"] == gid

    r_perf = _rpc("tools/call", {"name": "sky_publish_ledger", "arguments": {"action": "performance", "days": 7}})
    _assert_no_tenant_id(r_perf["result"]["structuredContent"])
    assert "kpis" in r_perf["result"]["structuredContent"]

    # Confirmed delete succeeds
    r_del_ok = _rpc("tools/call", {
        "name": "sky_publish_studio",
        "arguments": {"action": "mutate", "group_id": gid, "mutate_action": "delete", "confirm": True},
    })
    assert r_del_ok["result"]["structuredContent"]["ok"] is True


def test_round2_survival_rate_pending_stages_word_trunc_and_risk_split(ws_env: dict[str, Any]) -> None:
    """Regression suite for Round 1 Inquisitor P0/P1 fixes (#2, #3, #12, #14)."""
    base = ws_env["base"]
    sess = ws_env["sess"]
    hdrs = ws_env["headers"]
    store = ws_env["store"]

    _seed_account(ws_env, "x_r2", "x.com", proxy="http://u:p@198.51.100.40:8080", tz="America/New_York", cookie_exp=time.time() + 10 * 3600)
    _seed_account(ws_env, "x_r2_bare", "x.com", proxy="", tz="Asia/Shanghai")

    # Separate accounts_risk (egress high/warn) from accounts_attention (also includes expiring cookie)
    bs = sess.get(f"{base}/api/v1/workspace/bootstrap", timeout=5).json()
    assert bs["ops_counts"]["accounts_risk"] == 1
    assert bs["ops_counts"]["accounts_attention"] == 2
    accts_map = {a["id"]: a for a in bs["accounts"]}
    assert accts_map["x_r2"]["cookie_expiring_soon"] is True
    assert accts_map["x_r2"]["egress_risk"]["level"] == "ok"
    assert accts_map["x_r2_bare"]["egress_risk"]["level"] in ("high", "warn")
    assert accts_map["x_r2_bare"]["egress_risk"]["summary"] == accts_map["x_r2_bare"]["egress_risk"]["message"]

    # P0 #3: ALL four pending stages ('new', 'captured', 'reply_drafted', 'drafted') counted once and returned by stage=pending
    for i, st in enumerate(("new", "captured", "reply_drafted", "drafted")):
        store.upsert_lead(
            tenant_id="default",
            site="x.com",
            source_url=f"https://x.com/u{i}/status/{100 + i}",
            author_handle=f"@u{i}",
            snippet=f"Lead {st}",
            intent_score=80 + i,
            stage=st,
            assigned_profile="x_r2",
        )
    store.upsert_lead(
        tenant_id="default",
        site="x.com",
        source_url="https://x.com/done/status/999",
        author_handle="@done",
        snippet="Already replied",
        intent_score=90,
        stage="replied",
        assigned_profile="x_r2",
    )
    bs2 = sess.get(f"{base}/api/v1/workspace/bootstrap", timeout=5).json()
    assert bs2["ops_counts"]["leads_pending"] == 4
    ld_pend = sess.get(f"{base}/api/v1/workspace/leads?stage=pending", timeout=5).json()
    assert ld_pend["counts"]["pending"] == 4
    assert len(ld_pend["leads"]) == 4

    # P0 #2: survival_rate excludes unverified 'submitted' and counts 'live'/'verified_live'/'published'
    # 2 'live' + 1 'submitted' => checked=2, alive=2 => survival_rate=100.0 (NOT 33%!)
    store.record_interaction(
        tenant_id="default", profile="x_r2", site="x.com", action_kind="post",
        target_url="https://x.com/x_r2/status/1", reply_text="Post A", live_status="live", views_count=500,
    )
    wid_int = store.record_interaction(
        tenant_id="default", profile="x_r2", site="x.com", action_kind="post",
        target_url="https://x.com/x_r2/status/2",
        reply_text="Inline live proof and clean margin breakdown showing exact quarterly shifts",
        live_status="live", views_count=2000, winner_flag=True,
    )
    store.record_interaction(
        tenant_id="default", profile="x_r2", site="x.com", action_kind="post",
        target_url="https://x.com/x_r2/status/3", reply_text="Post C", live_status="submitted",
    )
    tel = sess.get(f"{base}/api/v1/workspace/telemetry?days=7", timeout=5).json()
    assert tel["kpis"]["checked_count"] == 2
    assert tel["kpis"]["alive_count"] == 2
    assert tel["kpis"]["survival_rate"] == 100.0

    # P0 #2 edge case: 1 deleted + 1 live => checked=2, alive=1 => 50.0%
    store.record_interaction(
        tenant_id="default", profile="x_r2", site="x.com", action_kind="post",
        target_url="https://x.com/x_r2/status/4", reply_text="Deleted post", live_status="deleted",
    )
    tel2 = sess.get(f"{base}/api/v1/workspace/telemetry?days=7", timeout=5).json()
    assert tel2["kpis"]["checked_count"] == 3
    assert tel2["kpis"]["alive_count"] == 2
    assert tel2["kpis"]["survival_rate"] == 66.7

    # P1 #12: remake_from_winner truncates on word boundary (no mid-word chop) + canonical delayed_self_reply
    rem = sess.post(f"{base}/api/v1/workspace/telemetry/{wid_int}/remake", headers=hdrs, json={}, timeout=5).json()
    title_txt = rem["group"]["title"]
    assert title_txt == "裂变：Inline live proof and clean margin…"
    assert rem["group"]["nodes"][1]["node_kind"] == "delayed_self_reply"

    # Also verify pulse object explicitly carries max_steps_per_pulse for legacy 15-step missions
    mid_legacy = store.create_mission(
        tenant_id="default", profile="x_r2", site="x.com", goal="Legacy 15-step mission",
        max_steps_per_pulse=15, wake_immediately=False,
    )
    bs3 = sess.get(f"{base}/api/v1/workspace/bootstrap", timeout=5).json()
    p_leg = next(p for p in bs3["pulses"] if p["id"] == mid_legacy)
    assert p_leg["max_steps_per_pulse"] == 15

    # Round 3 P0 #1: strip local_preview & data: URIs on create/update/preflight
    huge_b64 = "data:image/png;base64," + ("A" * 25000)
    r_san = sess.post(
        f"{base}/api/v1/workspace/publish/groups",
        headers=hdrs,
        json={
            "profile": "x_r2",
            "site": "x.com",
            "mode": "draft",
            "nodes": [{
                "seq_index": 0,
                "node_kind": "root",
                "content_text": "Clean media ref",
                "media_paths": [{
                    "media_id": "ma_test1234",
                    "url": "/api/v1/workspace/media/ma_test1234",
                    "filename": "chart.png",
                    "width": 800,
                    "height": 450,
                    "local_preview": huge_b64,
                    "extra_bogus": "drop_me",
                }],
            }],
        },
        timeout=5,
    )
    assert r_san.status_code == 200, r_san.text
    san_media = r_san.json()["group"]["nodes"][0]["media_paths"]
    assert len(san_media) == 1
    assert san_media[0]["media_id"] == "ma_test1234"
    assert san_media[0]["width"] == 800
    assert "local_preview" not in san_media[0]
    assert "extra_bogus" not in san_media[0]
    assert len(json.dumps(san_media)) < 512

    # Round 3 P1 #8: warmup_tier='growing' normalizes to canonical 'warming' (never 'cold_start')
    r_grow = sess.post(
        f"{base}/api/v1/workspace/accounts/x_r2/config",
        headers=hdrs,
        json={"warmup_tier": "growing"},
        timeout=5,
    )
    assert r_grow.status_code == 200, r_grow.text
    assert r_grow.json()["account"]["warmup_tier"] == "warming"


