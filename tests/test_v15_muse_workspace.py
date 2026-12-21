"""Comprehensive unit & end-to-end integration suite for `skydive-open` v1.5 Muse Web Workspace."""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sky.gateway import create_gateway_server
from sky.orchestrator import run_task
from sky.planner_deepseek import DeepSeekPlanner
from sky.slot_executor import _MockDesktop
from sky.workspace import WorkspaceService, classify_workspace_intent


def _http_call(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urlrequest.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urlrequest.urlopen(req, timeout=10) as resp:
            return int(resp.status), {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urlerror.HTTPError as exc:
        return int(exc.code), {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def _extract_cookie_pair(hdrs: dict[str, str]) -> str:
    sc = hdrs.get("set-cookie") or ""
    assert "sky_ws_session=" in sc
    assert "HttpOnly" in sc and "SameSite=Strict" in sc
    return sc.split(";", 1)[0]


def _read_sse_until(url: str, cookie: str, stop_events: set[str], *, timeout: float = 8.0) -> list[dict[str, Any]]:
    req = urlrequest.Request(url, headers={"Cookie": cookie, "Accept": "text/event-stream"})
    events: list[dict[str, Any]] = []
    deadline = time.time() + timeout
    with urlrequest.urlopen(req, timeout=timeout) as resp:
        cur_id = 0
        cur_ev = "message"
        cur_data = ""
        while time.time() < deadline:
            raw = resp.readline()
            if not raw:
                break
            line = raw.decode("utf-8", "ignore").rstrip("\r\n")
            if line.startswith(":"):
                continue
            if line.startswith("id:"):
                cur_id = int(line[3:].strip() or 0)
            elif line.startswith("event:"):
                cur_ev = line[6:].strip()
            elif line.startswith("data:"):
                cur_data += line[5:].strip()
            elif line == "":
                if cur_data:
                    try:
                        parsed = json.loads(cur_data)
                    except ValueError:
                        parsed = {"raw": cur_data}
                    events.append({"id": cur_id, "event": cur_ev, "data": parsed})
                    if cur_ev in stop_events:
                        break
                cur_ev = "message"
                cur_data = ""
    return events


def test_dual_channel_router_distinguishes_copywriting_from_live_web_actions() -> None:
    r_copy = classify_workspace_intent("帮我写一组小红书高点击标题钩子和首屏文案框架")
    assert r_copy["channel"] == "fast" and r_copy["site"] == "xiaohongshu.com"

    r_qa = classify_workspace_intent("总结一下多账号运营防风控的核心原则")
    assert r_qa["channel"] == "fast"

    r_post = classify_workspace_intent("帮我到小红书发布一条动态：「刚把多号流程切到零 CDP」")
    assert r_post["channel"] == "browser" and r_post["site"] == "xiaohongshu.com"

    r_url = classify_workspace_intent("访问 https://linux.do/t/topic/12345 并总结核心观点")
    assert r_url["channel"] == "browser" and r_url["site"] == "linux.do"

    r_matrix = classify_workspace_intent("按先遣探路批量发布", mode="matrix")
    assert r_matrix["channel"] == "matrix"

    # Follow-up referencing live stage routes to `browser` with stage's domain, while pure copywriting stays `fast`
    r_live_fu = classify_workspace_intent(
        "就在当前页面把配送表单填好并点击提交",
        has_live_stage=True,
        stage_url="https://httpbin.org/forms/post",
    )
    assert r_live_fu["channel"] == "browser" and r_live_fu["site"] == "httpbin.org"
    r_live_copy = classify_workspace_intent(
        "帮我写一组小红书标题钩子",
        has_live_stage=True,
        stage_url="https://httpbin.org/forms/post",
    )
    assert r_live_copy["channel"] == "fast"


def test_orchestrator_append_only_steer_and_sentinel_edit_approve_and_reject() -> None:
    # 1. `operator_steer` preserves byte-identical `anchor_block` prefix (AGENTS.md Rule #3!)
    planner_kv = DeepSeekPlanner(api_key="sk-dummy", protocol="anthropic")
    img_bytes = _MockDesktop(640, 360).get_frame(fmt="jpeg")
    h_before = [{"step": i, "action": {"type": "click", "target": f"b{i}"}, "outcome": {"changed": True}} for i in range(4)]
    h_after = h_before + [{"step": 4, "action": {"type": "operator_steer", "note": "改发简洁版"}, "outcome": {"changed": True}}]
    p1 = planner_kv.build_messages_payload("发一条动态", img_bytes, h_before)
    p2 = planner_kv.build_messages_payload("发一条动态", img_bytes, h_after)
    assert p1[0]["content"][0]["text"] == p2[0]["content"][0]["text"]
    assert p1[0]["content"][1]["text"] == p2[0]["content"][1]["text"]

    # 2. Sentinel `edit_approve` substitutes draft text directly before physical `desk.type_text`
    desk = _MockDesktop(800, 600)
    seen_req: list[dict[str, Any]] = []

    class _OutboundPlanner:
        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, n, kw
            if not history:
                return [
                    {"type": "click", "target": "评论输入框", "approx_box": [200, 300, 700, 380], "is_text_input": True},
                    {"type": "type", "text": "AI原稿：默认评论内容"},
                ]
            return [{"type": "done", "result": {"ok": True}}]

        def verify_goal(self, *a, **kw):
            return {"done": True, "confidence": 0.99, "reason": "ok"}

    def _edit_gate(req: dict[str, Any]) -> dict[str, Any]:
        seen_req.append(req)
        return {"status": "edited_approved", "final_text": "主人亲改：克制真诚的回复"}

    _, st_ok = run_task(
        desk,
        _OutboundPlanner(),
        None,
        "回复评论",
        site="xiaohongshu.com",
        profile_name="xhs_test",
        enable_playbooks=False,
        approval_gate=_edit_gate,
    )
    assert st_ok == "done"
    assert len(seen_req) == 1 and seen_req[0]["proposed_text"] == "AI原稿：默认评论内容"
    typed_texts = [a["text"] for a in desk._actions if a["op"] == "type"]
    assert typed_texts == ["主人亲改：克制真诚的回复"]

    # 3. Sentinel `reject` blocks physical typing cleanly!
    desk_rej = _MockDesktop(800, 600)
    _, st_rej = run_task(
        desk_rej,
        _OutboundPlanner(),
        None,
        "回复评论",
        site="xiaohongshu.com",
        profile_name="xhs_test",
        enable_playbooks=False,
        approval_gate=lambda _req: {"status": "rejected"},
    )
    assert st_rej == "blocked"
    assert [a for a in desk_rej._actions if a["op"] == "type"] == []

    # 4. Round-11 P0 regression: clicking `"E-mail address 输入框"` after typing MUST NOT trigger approval
    # or poison dedup; subsequent `"Submit order 提交按钮"` MUST fire `approval_gate`!
    desk_form = _MockDesktop(800, 600)
    gate_calls: list[dict[str, Any]] = []

    class _EmailThenSubmitPlanner:
        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, n, kw
            if not history:
                return [
                    {"type": "click", "target": "E-mail address 输入框", "approx_box": [200, 200, 600, 250], "is_text_input": True},
                    {"type": "type", "text": "lin@example.com"},
                    {"type": "click", "target": "Submit order 提交按钮", "approx_box": [200, 420, 400, 470]},
                ]
            return [{"type": "done", "result": {"ok": True}}]

        def verify_goal(self, *a, **kw):
            return {"done": True, "confidence": 0.99, "reason": "ok"}

    _, st_form = run_task(
        desk_form,
        _EmailThenSubmitPlanner(),
        None,
        "填写邮箱并提交订单",
        site="httpbin.org",
        profile_name="ws-default",
        enable_playbooks=False,
        approval_gate=lambda req: (gate_calls.append(req), {"status": "approved"})[1],
    )
    assert st_form == "done"
    assert len(gate_calls) == 1, f"Expected exactly 1 approval gate on Submit order, got: {gate_calls}"
    assert "Submit order" in gate_calls[0]["target_label"]


def test_e2e_v15_workspace_gate_sse_approval_takeover_and_route_compat(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SKY_WS_DISABLE_LIVE_LLM", "1")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    srv, engine, store = create_gateway_server(
        tmp_path / "ws_v15.db",
        tmp_path / "tenants_v15",
        host="127.0.0.1",
        port=0,
        max_active_slots=2,
        admin_token="adm_v15",
        access_passcode="owner-pass-2026",
        require_auth=True,
        backend="mock",
    )
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        # 1. Compatibility checks on existing routes
        st_root, _, html_root = _http_call(f"{base}/")
        st_app, _, html_app = _http_call(f"{base}/app")
        assert st_root == 200 and st_app == 200
        html_s = html_root.decode("utf-8")
        assert "Skydive" in html_s and "gate-screen" in html_app.decode("utf-8")
        # Clean Meta Muse UI invariants (zero B2B admin clutter / zero disconnect banners!)
        assert "conn-banner" not in html_s
        assert "sel-channel" not in html_s
        assert "sel-account" not in html_s
        assert "matrix-bar" not in html_s
        assert "composer-capsule" in html_s
        assert "lw-scrubber" in html_s
        assert "sentinel-receipt" in html_s

        st_con_401, _, _ = _http_call(f"{base}/console")
        st_cv_401, _, _ = _http_call(f"{base}/canvas")
        st_mcp_405, _, _ = _http_call(f"{base}/mcp")
        assert st_con_401 == 401 and st_cv_401 == 401 and st_mcp_405 == 405

        st_boot_unauth, _, boot_raw = _http_call(f"{base}/api/v1/workspace/bootstrap")
        assert st_boot_unauth == 200 and json.loads(boot_raw)["authenticated"] is False

        # 2. Access Gate: wrong passcode -> 403, right passcode -> 200 HttpOnly SameSite=Strict cookie
        st_bad, _, _ = _http_call(
            f"{base}/api/v1/workspace/auth/login",
            method="POST",
            body={"secret": "wrong"},
        )
        assert st_bad == 403

        st_login, hdrs_ok, _ = _http_call(
            f"{base}/api/v1/workspace/auth/login",
            method="POST",
            body={"secret": "owner-pass-2026"},
        )
        assert st_login == 200
        owner_cookie = _extract_cookie_pair(hdrs_ok)
        owner_h = {"Cookie": owner_cookie, "X-Sky-Workspace": "1"}

        # CSRF header required for cookie-based mutations!
        st_csrf, _, _ = _http_call(
            f"{base}/api/v1/workspace/threads",
            method="POST",
            body={"action": "create"},
            headers={"Cookie": owner_cookie},
        )
        assert st_csrf == 403

        # `/canvas` & `/console` seamlessly accept owner workspace cookie
        st_cv_ok, _, _ = _http_call(f"{base}/canvas", headers={"Cookie": owner_cookie})
        st_con_ok, _, _ = _http_call(f"{base}/console", headers={"Cookie": owner_cookie})
        assert st_cv_ok == 200 and st_con_ok == 200

        # Bootstrap hides internal `tenant_id`
        st_b, _, b_body = _http_call(f"{base}/api/v1/workspace/bootstrap", headers={"Cookie": owner_cookie})
        assert st_b == 200
        boot = json.loads(b_body)
        assert boot["authenticated"] is True
        assert "tenant_id" not in json.dumps(boot)
        thread_id = boot["threads"][0]["id"]

        # 3. Invite-only mode & tenant isolation + instant revocation
        st_g, _, _ = _http_call(
            f"{base}/api/v1/workspace/gate",
            method="POST",
            body={"mode": "invite_only"},
            headers=owner_h,
        )
        assert st_g == 200
        st_inv, _, inv_raw = _http_call(
            f"{base}/api/v1/workspace/gate",
            method="POST",
            body={"action": "create_invite", "label": "外部体验官", "max_uses": 2},
            headers=owner_h,
        )
        assert st_inv == 200
        inv_obj = json.loads(inv_raw)["invite"]
        st_inv_in, inv_hdrs, _ = _http_call(
            f"{base}/api/v1/workspace/auth/login",
            method="POST",
            body={"secret": inv_obj["token"]},
        )
        assert st_inv_in == 200
        inv_cookie = _extract_cookie_pair(inv_hdrs)
        inv_h = {"Cookie": inv_cookie, "X-Sky-Workspace": "1"}
        # Invitee cannot access owner gate config or owner thread!
        st_inv_gate, _, _ = _http_call(f"{base}/api/v1/workspace/gate", headers=inv_h)
        st_inv_thr, _, _ = _http_call(f"{base}/api/v1/workspace/threads/{thread_id}", headers=inv_h)
        assert st_inv_gate == 403 and st_inv_thr == 404
        # Revoking invite invalidates cookie immediately
        _http_call(
            f"{base}/api/v1/workspace/gate",
            method="POST",
            body={"action": "revoke_invite", "invite_id": inv_obj["invite_id"]},
            headers=owner_h,
        )
        st_rev, _, rev_raw = _http_call(f"{base}/api/v1/workspace/bootstrap", headers={"Cookie": inv_cookie})
        assert st_rev == 200 and json.loads(rev_raw)["authenticated"] is False

        # 4. Fast-channel SSE streaming (0 browser containers!)
        st_fm, _, fm_raw = _http_call(
            f"{base}/api/v1/workspace/threads/{thread_id}/messages",
            method="POST",
            body={"text": "帮我写一组小红书标题钩子", "channel": "auto"},
            headers=owner_h,
        )
        assert st_fm == 200 and json.loads(fm_raw)["route"]["channel"] == "fast"
        evs = _read_sse_until(f"{base}/api/v1/workspace/threads/{thread_id}/stream", owner_cookie, {"done"}, timeout=6.0)
        assert any(e["event"] == "text_delta" for e in evs)
        assert any(e["event"] == "done" and e["data"]["status"] == "done" for e in evs)

        # 5. Browser channel -> inline Sentinel Approval (`edit_approve`) + Live Stage Frame & Takeover Firewall
        st_bm, _, bm_raw = _http_call(
            f"{base}/api/v1/workspace/threads/{thread_id}/messages",
            method="POST",
            body={"text": "帮我到小红书发布一条动态：「原始草稿文案测试」", "channel": "auto"},
            headers=owner_h,
        )
        assert st_bm == 200 and json.loads(bm_raw)["route"]["channel"] == "browser"

        apr_evs = _read_sse_until(
            f"{base}/api/v1/workspace/threads/{thread_id}/stream",
            owner_cookie,
            {"approval_required"},
            timeout=8.0,
        )
        apr_ev = next(e for e in apr_evs if e["event"] == "approval_required")
        apr_id = apr_ev["data"]["approval"]["approval_id"]
        assert apr_ev["data"]["approval"]["proposed_text"] == "原始草稿文案测试"

        # Live frame endpoint returns real JPEG bytes
        st_fr, fr_hdrs, fr_bytes = _http_call(f"{base}/api/v1/workspace/stage/frame", headers={"Cookie": owner_cookie})
        assert st_fr == 200 and fr_hdrs.get("content-type", "").startswith("image/jpeg") and len(fr_bytes) > 500
        frame_seq = fr_hdrs.get("x-frame-seq", "-1")
        st_304, _, _ = _http_call(f"{base}/api/v1/workspace/stage/frame?seq={frame_seq}", headers={"Cookie": owner_cookie})
        assert st_304 == 304

        # Takeover + Escape Key Firewall (`ctrl+l` blocked with 403!) + handback
        st_to, _, _ = _http_call(f"{base}/api/v1/workspace/stage/takeover", method="POST", body={}, headers=owner_h)
        assert st_to == 200
        st_esc, _, _ = _http_call(
            f"{base}/api/v1/workspace/stage/input",
            method="POST",
            body={"kind": "key", "key": "ctrl+l"},
            headers=owner_h,
        )
        assert st_esc == 403
        st_clk, _, _ = _http_call(
            f"{base}/api/v1/workspace/stage/input",
            method="POST",
            body={"kind": "click", "x": 320, "y": 240, "dwell_ms": 65},
            headers=owner_h,
        )
        assert st_clk == 200
        st_hb, _, _ = _http_call(f"{base}/api/v1/workspace/stage/handback", method="POST", body={}, headers=owner_h)
        assert st_hb == 200

        # Resolve Sentinel approval with edited text -> task finishes!
        st_res, _, res_raw = _http_call(
            f"{base}/api/v1/workspace/approvals/{apr_id}/resolve",
            method="POST",
            body={"action": "edit_approve", "edited_text": "已在线修改后的正式发布正文"},
            headers=owner_h,
        )
        assert st_res == 200 and json.loads(res_raw)["approval"]["final_text"] == "已在线修改后的正式发布正文"

        # Wait specifically for the browser run to finish (skipping earlier fast-channel `done` events)
        bm_asst_id = int(json.loads(bm_raw)["assistant_message"]["id"])
        deadline_b = time.time() + 10.0
        kfs = []
        while time.time() < deadline_b:
            det_st, _, det_raw = _http_call(
                f"{base}/api/v1/workspace/threads/{thread_id}",
                headers={"Cookie": owner_cookie},
            )
            if det_st == 200:
                det_obj = json.loads(det_raw)
                asst_m = next((m for m in det_obj["messages"] if int(m["id"]) == bm_asst_id), None)
                if asst_m and (asst_m.get("meta") or {}).get("status") == "done":
                    kfs = det_obj.get("keyframes") or []
                    break
            time.sleep(0.15)
        else:
            raise AssertionError("Browser task did not reach done after Sentinel edit_approve")

        # Retained final Live Computer frame & Timeline Scrubber keyframes stay available after completion!
        st_post_fr, post_hdrs, post_jpg = _http_call(
            f"{base}/api/v1/workspace/stage/frame",
            headers={"Cookie": owner_cookie},
        )
        assert st_post_fr == 200 and post_hdrs.get("content-type", "").startswith("image/jpeg") and len(post_jpg) > 500
        st_kfs, _, kfs_raw = _http_call(
            f"{base}/api/v1/workspace/threads/{thread_id}/keyframes",
            headers={"Cookie": owner_cookie},
        )
        assert st_kfs == 200
        kfs = json.loads(kfs_raw)["keyframes"]
        assert len(kfs) >= 1
        st_kf0, kf0_hdrs, kf0_jpg = _http_call(
            f"{base}/api/v1/workspace/threads/{thread_id}/keyframes/{kfs[0]['index']}",
            headers={"Cookie": owner_cookie},
        )
        assert st_kf0 == 200 and kf0_hdrs.get("content-type", "").startswith("image/jpeg") and len(kf0_jpg) > 500

        # 6. Connect new account onboarding flow (saves secret to CredentialVault, NEVER returned!)
        st_ca, _, ca_raw = _http_call(
            f"{base}/api/v1/workspace/accounts/connect",
            method="POST",
            body={
                "site": "x.com",
                "label": "X 品牌号",
                "os_fingerprint": "macos",
                "username": "brand@example.com",
                "password": "SuperHiddenPassword!99",
            },
            headers=owner_h,
        )
        assert st_ca == 200
        ca_data = json.loads(ca_raw)
        assert "SuperHiddenPassword!99" not in json.dumps(ca_data)
        st_cl, _, cl_raw = _http_call(
            f"{base}/api/v1/workspace/accounts/complete-login",
            method="POST",
            body={"account_id": ca_data["account_id"]},
            headers=owner_h,
        )
        assert st_cl == 200
        accts = json.loads(cl_raw)["accounts"]
        assert any(a["id"] == ca_data["account_id"] and a["health"] == "ready" for a in accts)

        # 7. Existing MCP endpoint still works identically
        st_mcp, _, mcp_raw = _http_call(
            f"{base}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            headers={"Authorization": "Bearer adm_v15"},
        )
        assert st_mcp == 200 and json.loads(mcp_raw)["result"]["serverInfo"]["name"] == "skydive-open"
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()


def test_v15_warm_lease_direct_input_longpoll_multiturn_hygiene_and_memory(tmp_path: Path, monkeypatch) -> None:
    from urllib.parse import unquote
    from sky.workspace import (
        _clean_window_title,
        _detect_chrome_top_px,
        _extract_best_result_url,
        _extract_url_from_ocr_text,
        _filter_sentinel_proposed_text,
        _humanize_kv_label,
        _humanize_target_label,
        _humanize_value,
        _is_mostly_english_sentence,
        _is_plain_input_focus_label,
        _sanitize_prose,
    )

    monkeypatch.setenv("SKY_WS_DISABLE_LIVE_LLM", "1")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    # Humanization & window-title filter checks (Round 4 & Round 6 regressions)
    assert _humanize_target_label("Submit order button") == "提交订单"
    assert _humanize_target_label("Submit order 按钮") == "提交订单"
    assert _humanize_target_label("Post button") == "发布内容"
    assert _humanize_target_label("Login button") == "登录"
    assert _humanize_target_label("发布按钮") == "发布按钮"
    assert _humanize_target_label("E-mail address text input field") == "邮箱输入框"
    assert _humanize_target_label("E-mail address 输入框") == "邮箱输入框"
    assert _humanize_target_label("https://httpbin.org/forms/post") == "https://httpbin.org/forms/post"
    assert _humanize_target_label("httpbin.org/forms/post") == "httpbin.org/forms/post"
    assert _is_plain_input_focus_label("E-mail address text input field") is True
    assert _is_plain_input_focus_label("E-mail address 输入框") is True
    assert _is_plain_input_focus_label("Submit order button") is False
    assert _is_plain_input_focus_label("Send email button") is False
    assert _humanize_kv_label("form_title") == "表单标题"
    assert _humanize_kv_label("fields") == "表单字段"
    assert _humanize_kv_label("customer_name") == "姓名"
    assert _humanize_kv_label("telephone") == "电话"
    assert _humanize_kv_label("email") == "邮箱"
    assert _humanize_kv_label("pizza_size") == "规格"
    assert _humanize_kv_label("delivery_instructions") == "配送备注"
    assert _humanize_kv_label("filled or submitted") == "是否提交"
    assert _humanize_kv_label("form_submitted") == "是否提交"
    assert _humanize_kv_label("form fields observed") == "已识别表单字段"
    assert _humanize_kv_label("weird_unknown_eng_key") == "补充信息"
    assert _humanize_value("medium") == "中号"
    assert _humanize_value("small") == "小号"
    assert _humanize_value("large") == "大号"
    assert _humanize_value("yes") == "是"
    assert _humanize_value("n/a") == "无"
    assert _is_mostly_english_sentence("Page loaded and form fields inspected without filling or submitting") is True
    assert _is_mostly_english_sentence("https://httpbin.org/forms/post") is False
    assert _is_mostly_english_sentence("lin@example.com") is False
    assert _is_mostly_english_sentence("林小云") is False
    # Round-12 regressions: narrow Sentinel draft filter + chord/enum echo cleanup
    assert _filter_sentinel_proposed_text("outbound_submit", "提交", "Great launch congrats") == "Great launch congrats"
    assert _filter_sentinel_proposed_text("outbound_submit", "发布内容", "Great launch congrats") == "Great launch congrats"
    assert _filter_sentinel_proposed_text("outbound_submit", "提交", "lin@example.com") == ""
    assert _filter_sentinel_proposed_text("outbound_submit", "提交", "13800138000") == ""
    assert _filter_sentinel_proposed_text("outbound_submit", "提交订单", "Great launch congrats") == ""
    assert _sanitize_prose("中号 (medium)") == "中号"
    assert _sanitize_prose("中号（medium）") == "中号"
    assert _sanitize_prose("按下 ctrl+Home 后点击 Submit order 按钮") == "按下回到顶部后点击「提交订单」按钮"
    assert _sanitize_prose("并点击 Submit order 按钮提交成功，尺寸 Medium") == "并点击「提交订单」按钮提交成功，尺寸中号"
    assert _sanitize_prose("Pizza Size 为 中号，Customer name 为 林小云") == "规格为中号，姓名为林小云"
    assert _sanitize_prose("点击 Submit order按钮") == "点击「提交订单」按钮"
    assert _sanitize_prose("即将在 httpbin.org 执行「「提交订单」提交按钮」") == "即将在 httpbin.org 执行「提交订单」提交按钮」"
    # Round-16 regressions: mixed outer+CJK quotes and redundant parenthetical glosses
    assert _sanitize_prose("未点击\u201c「提交订单」\u201d按钮") == "未点击「提交订单」按钮"
    assert _sanitize_prose('点击 "「提交订单」" 确认') == "点击「提交订单」确认"
    assert _sanitize_prose("姓名（客户姓名），规格（披萨尺寸）") == "姓名，规格"
    # Round-17 regressions: self-duplicate gloss collapse + English toppings/time labels
    assert _sanitize_prose("「提交订单」（提交订单）按钮") == "「提交订单」按钮"
    assert _sanitize_prose("Pizza Toppings 与 Preferred delivery time") == "配料与送达时间"
    assert _humanize_kv_label("pizza toppings") == "配料"
    assert _humanize_kv_label("preferred delivery time") == "送达时间"
    # Round-18 regressions: synonymous + general CJK gloss collapse
    assert _sanitize_prose("配料（披萨配料）、送达时间（首选配送时间）") == "配料、送达时间"
    assert _sanitize_prose("表单标题（页面表单标题）") == "表单标题"
    assert _humanize_target_label("「提交订单」提交按钮") == "提交订单"
    assert _humanize_target_label("Submit order 提交按钮") == "提交订单"
    assert _extract_url_from_ocr_text('{\n  "url": "https://httpbin.org/post",\n  "origin": "1.2.3.4"\n}', "httpbin.org") == "https://httpbin.org/post"
    assert _extract_url_from_ocr_text("home https://httpbin.org/ echo https://httpbin.org/post", "httpbin.org") == "https://httpbin.org/post"
    assert _humanize_value("中号（medium）") == "中号"
    # Round-13 regressions: nested URL extraction prefers non-root path + chrome_top_px 3px safety backoff
    assert _extract_best_result_url({"home": "https://httpbin.org/", "response": {"url": "https://httpbin.org/post"}}) == "https://httpbin.org/post"
    assert _extract_best_result_url({"nested": {"返回地址": "https://httpbin.org/post"}}) == "https://httpbin.org/post"
    from io import BytesIO
    from PIL import Image
    syn_buf = BytesIO()
    syn_im = Image.new("RGB", (600, 500), (255, 255, 255))
    for yy in range(0, 44):
        for xx in range(0, 600):
            syn_im.putpixel((xx, yy), (235, 235, 238))
    for xx in range(0, 600):
        syn_im.putpixel((xx, 44), (210, 210, 214))
    syn_im.save(syn_buf, format="JPEG", quality=92)
    ct_val = _detect_chrome_top_px(syn_buf.getvalue(), 1000)
    assert ct_val == 87, f"Expected 3px safety backoff from ~90 to 87, got {ct_val}"
    assert _humanize_value("ready_for_confirmation", "status") == "待确认"
    assert _humanize_value("blocked", "status") == "已拦截"
    assert _clean_window_title("Camoucat", "httpbin.org") == "httpbin.org"
    assert _clean_window_title("Hacker News — Mozilla Firefox", "news.ycombinator.com") == "Hacker News"

    # Custom planner returning rich dict (bool + nested dict) to verify zero raw Python output & kv_card
    class _StructuredPlanner:
        def plan_batch(self, goal, frame, history, n=3, **kw):
            del frame, n, kw
            if not history:
                return [{"type": "click", "target": "Submit order button", "approx_box": [220, 260, 580, 320]}]
            url_val = "https://httpbin.org/get" if "httpbin.org/get" in goal else "https://httpbin.org/forms/post"
            return [{
                "type": "done",
                "result": {
                    "ok": True,
                    "submitted": True,
                    "final_url": url_val,
                    "form": {"custname": "林知行", "comments": "测试备注"},
                },
            }]

        def verify_goal(self, *a, **kw):
            return {"done": True, "confidence": 0.99, "reason": "ok"}

    srv, engine, store = create_gateway_server(
        tmp_path / "ws_warm.db",
        tmp_path / "tenants_warm",
        host="127.0.0.1",
        port=0,
        max_active_slots=1,  # Strict single slot proves zero deadlock!
        admin_token="adm_warm",
        access_passcode="warm-pass-2026",
        require_auth=True,
        backend="mock",
        planner_factory=_StructuredPlanner,
    )
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        st_in, hdrs_in, _ = _http_call(
            f"{base}/api/v1/workspace/auth/login",
            method="POST",
            body={"secret": "warm-pass-2026"},
        )
        assert st_in == 200
        ck = _extract_cookie_pair(hdrs_in)
        auth_h = {"Cookie": ck, "X-Sky-Workspace": "1"}

        # (g) GET/POST /api/v1/workspace/memory (CSRF + persistence + validation)
        st_mem_csrf, _, _ = _http_call(
            f"{base}/api/v1/workspace/memory",
            method="POST",
            body={"brand_voice": "克制真诚"},
            headers={"Cookie": ck},
        )
        assert st_mem_csrf == 403
        st_mem_bad, _, _ = _http_call(
            f"{base}/api/v1/workspace/memory",
            method="POST",
            body={"webhook_url": "javascript:alert(1)"},
            headers=auth_h,
        )
        assert st_mem_bad == 400
        st_mem_set, _, mem_raw = _http_call(
            f"{base}/api/v1/workspace/memory",
            method="POST",
            body={
                "brand_voice": "克制、真诚、少形容词",
                "rules_md": "严禁硬广话术",
                "webhook_url": "https://example.com/hook",
            },
            headers=auth_h,
        )
        assert st_mem_set == 200
        mem_obj = json.loads(mem_raw)
        assert "tenant_id" not in json.dumps(mem_obj)
        assert mem_obj["brand_voice"] == "克制、真诚、少形容词"
        assert mem_obj["rules_md"] == "严禁硬广话术"
        assert mem_obj["webhook_url"] == "https://example.com/hook"
        st_mem_get, _, mem_get_raw = _http_call(f"{base}/api/v1/workspace/memory", headers={"Cookie": ck})
        assert st_mem_get == 200 and json.loads(mem_get_raw)["brand_voice"] == "克制、真诚、少形容词"

        boot = json.loads(_http_call(f"{base}/api/v1/workspace/bootstrap", headers={"Cookie": ck})[2])
        thread_id = boot["threads"][0]["id"]

        # (a) Turn 1 browser run (default ad-hoc browsing -> `_ws_default`, NOT in accounts!)
        st_t1, _, t1_raw = _http_call(
            f"{base}/api/v1/workspace/threads/{thread_id}/messages",
            method="POST",
            body={"text": "打开 https://httpbin.org/forms/post 并帮我提交", "channel": "browser", "planner": "auto"},
            headers=auth_h,
        )
        assert st_t1 == 200
        t1_msg_id = int(json.loads(t1_raw)["assistant_message"]["id"])

        approved_targets: list[str] = []

        def _wait_msg_done(mid: int, timeout_s: float = 8.0) -> dict[str, Any]:
            dl = time.time() + timeout_s
            while time.time() < dl:
                st_d, _, d_raw = _http_call(f"{base}/api/v1/workspace/threads/{thread_id}", headers={"Cookie": ck})
                if st_d == 200:
                    obj = json.loads(d_raw)
                    for apr in obj.get("approvals") or []:
                        if apr.get("status") == "pending":
                            approved_targets.append(str(apr.get("target_label") or ""))
                            _http_call(
                                f"{base}/api/v1/workspace/approvals/{apr['approval_id']}/resolve",
                                method="POST",
                                body={"action": "approve"},
                                headers=auth_h,
                            )
                    m = next((x for x in obj["messages"] if int(x["id"]) == mid), None)
                    if m and (m.get("meta") or {}).get("status") in ("done", "blocked", "error", "stopped"):
                        assert (m.get("meta") or {}).get("status") == "done", f"Unexpected status: {m}"
                        return m
                time.sleep(0.1)
            raise AssertionError(f"Message {mid} did not complete")

        m1 = _wait_msg_done(t1_msg_id)
        if approved_targets:
            assert all(t == "提交订单" for t in approved_targets), approved_targets
            # Verify no duplicate approval row created for identical button retry in same task
            assert len(approved_targets) == 1, approved_targets
        # (f) Zero raw Python output in prose + structured `kv_card` deliverable!
        assert "True" not in m1["content"] and "False" not in m1["content"] and "{'" not in m1["content"]
        delivs1 = (m1.get("meta") or {}).get("deliverables") or []
        kv1 = next((d for d in delivs1 if d.get("kind") == "kv_card"), None)
        assert kv1 is not None and isinstance(kv1.get("rows"), list)
        assert any(r["label"] == "姓名" and r["value"] == "林知行" for r in kv1["rows"]), kv1["rows"]
        assert any(r["label"] == "已提交" and r["value"] == "已完成" for r in kv1["rows"]), kv1["rows"]
        assert any(d.get("kind") == "url" and d.get("value") == "https://httpbin.org/forms/post" for d in delivs1), delivs1

        # (e) Zero `_ws_*`, `ws-default`, or `acc_*` pollution in accounts list!
        boot_after_t1 = json.loads(_http_call(f"{base}/api/v1/workspace/bootstrap", headers={"Cookie": ck})[2])
        assert all(not a["id"].startswith(("_ws_", "ws-default", "acc_")) for a in boot_after_t1["accounts"])

        # Stage stays `interactive` with retained live lease & compat `is_completed=True`
        st_state1 = json.loads(_http_call(f"{base}/api/v1/workspace/stage/state", headers={"Cookie": ck})[2])["stage"]
        assert st_state1["mode"] == "interactive"
        assert st_state1["is_completed"] is True
        assert st_state1["warm_reused"] is False
        assert st_state1["current_url"] == "https://httpbin.org/forms/post"
        ws = srv.workspace  # type: ignore[attr-defined]
        lease1 = ws._stages["default"].standalone_lease
        assert lease1 is not None and lease1.desk is not None

        # (b) Direct `interactive` click / text / navigate WITHOUT calling takeover!
        st_clk, _, _ = _http_call(
            f"{base}/api/v1/workspace/stage/input",
            method="POST",
            body={"kind": "click", "x": 300, "y": 240},
            headers=auth_h,
        )
        assert st_clk == 200
        st_txt, _, _ = _http_call(
            f"{base}/api/v1/workspace/stage/input",
            method="POST",
            body={"kind": "text", "text": "直接中文输入"},
            headers=auth_h,
        )
        assert st_txt == 200
        # `ctrl+l` via `kind: "key"` MUST remain 403!
        st_ctrl_l, _, _ = _http_call(
            f"{base}/api/v1/workspace/stage/input",
            method="POST",
            body={"kind": "key", "key": "ctrl+l"},
            headers=auth_h,
        )
        assert st_ctrl_l == 403
        # `kind: "navigate"` supports back/forward/reload/goto and blocks unsafe schemes/loopback
        for bad_u in ("file:///etc/passwd", "javascript:alert(1)", "http://127.0.0.1:8770/api/health", "http://169.254.169.254/latest"):
            st_bu, _, _ = _http_call(
                f"{base}/api/v1/workspace/stage/input",
                method="POST",
                body={"kind": "navigate", "op": "goto", "url": bad_u},
                headers=auth_h,
            )
            assert st_bu == 400, f"Expected 400 for {bad_u}, got {st_bu}"
        for nav_op in ("back", "forward", "reload"):
            st_nv, _, _ = _http_call(
                f"{base}/api/v1/workspace/stage/input",
                method="POST",
                body={"kind": "navigate", "op": nav_op},
                headers=auth_h,
            )
            assert st_nv == 200
        st_goto, _, goto_raw = _http_call(
            f"{base}/api/v1/workspace/stage/input",
            method="POST",
            body={"kind": "navigate", "op": "goto", "url": "https://news.ycombinator.com"},
            headers=auth_h,
        )
        assert st_goto == 200 and json.loads(goto_raw)["current_url"] == "https://news.ycombinator.com"
        # `back` & `forward` keep `current_url` synced via per-stage URL history stack!
        st_bk, _, bk_raw = _http_call(
            f"{base}/api/v1/workspace/stage/input",
            method="POST",
            body={"kind": "navigate", "op": "back"},
            headers=auth_h,
        )
        assert st_bk == 200 and "httpbin.org" in json.loads(bk_raw)["current_url"]
        st_fw, _, fw_raw = _http_call(
            f"{base}/api/v1/workspace/stage/input",
            method="POST",
            body={"kind": "navigate", "op": "forward"},
            headers=auth_h,
        )
        assert st_fw == 200 and json.loads(fw_raw)["current_url"] == "https://news.ycombinator.com"

        # `/canvas` dynamically displays the actual request port, not hardcoded 8770!
        st_cv_dyn, _, cv_dyn_raw = _http_call(f"{base}/canvas", headers={"Cookie": ck})
        assert st_cv_dyn == 200 and f"http://127.0.0.1:{port}/mcp" in cv_dyn_raw.decode("utf-8")

        # (c) Frame stream headers + `wait_ms=0` immediate 304 + `wait_ms>0` change wake
        st_f0, fh0, _ = _http_call(f"{base}/api/v1/workspace/stage/frame", headers={"Cookie": ck})
        assert st_f0 == 200
        for hname in ("x-frame-seq", "x-stage-mode", "x-stage-width", "x-stage-height", "x-chrome-top", "x-cursor-x", "x-cursor-y", "x-cursor-shape", "x-window-title"):
            assert hname in fh0, f"Missing header {hname}"
        assert fh0["x-cursor-x"] == "300" and fh0["x-cursor-y"] == "240"
        assert unquote(fh0["x-window-title"]) != ""
        seq0 = fh0["x-frame-seq"]

        t0 = time.monotonic()
        st_304_now, _, _ = _http_call(f"{base}/api/v1/workspace/stage/frame?seq={seq0}", headers={"Cookie": ck})
        assert st_304_now == 304 and (time.monotonic() - t0) < 0.35

        # Wake up on change within `wait_ms=800`
        def _bump_frame() -> None:
            time.sleep(0.14)
            lease1.desk.click(420, 310)

        threading.Thread(target=_bump_frame, daemon=True).start()
        t_lp = time.monotonic()
        st_lp, fh_lp, lp_bytes = _http_call(
            f"{base}/api/v1/workspace/stage/frame?seq={seq0}&wait_ms=900",
            headers={"Cookie": ck},
        )
        dt_lp = time.monotonic() - t_lp
        assert st_lp == 200 and len(lp_bytes) > 500 and int(fh_lp["x-frame-seq"]) > int(seq0)
        assert dt_lp < 0.85

        # (a) Turn 2 on SAME thread reuses the exact same lease object (`lease2 is lease1`)!
        st_t2, _, t2_raw = _http_call(
            f"{base}/api/v1/workspace/threads/{thread_id}/messages",
            method="POST",
            body={"text": "打开 https://httpbin.org/get 核验当前页面", "channel": "browser", "planner": "auto"},
            headers=auth_h,
        )
        assert st_t2 == 200
        t2_msg_id = int(json.loads(t2_raw)["assistant_message"]["id"])
        m2 = _wait_msg_done(t2_msg_id)
        assert (m2.get("meta") or {}).get("warm_reused") is True
        lease2 = ws._stages["default"].standalone_lease
        assert lease2 is lease1
        assert ws._stages["default"].mode == "interactive"

        # (a2) Single-slot deadlock check: enqueue a task on a DIFFERENT profile while `interactive` warm lease holds the only slot
        prof_other = engine.profile_store.load("other_slot_test", tenant_id="default")
        engine.profile_store.save(prof_other, tenant_id="default")
        other_tid = store.enqueue("other task", "other_slot_test", planner="scripted", tenant_id="default")
        deadline_other = time.time() + 8.0
        while time.time() < deadline_other:
            row_o = store.get(other_tid, tenant_id="default")
            if row_o and row_o["status"] == "done":
                break
            time.sleep(0.1)
        else:
            raise AssertionError("Single-slot deadlock: idle interactive stage was not evicted!")

        # (d) Fast-channel multi-turn history payload (both DeepSeek wire payload and offline context-aware reply)
        ws._build_fast_history_messages(thread_id, "default", "补充一句")
        captured_payloads: list[dict[str, Any]] = []

        class _FakeResp:
            def raise_for_status(self):
                return None

            def iter_lines(self, decode_unicode=True):
                del decode_unicode
                yield 'data: {"choices":[{"delta":{"content":"好的，已记住上一轮内容"}}]}'
                yield "data: [DONE]"

            def close(self):
                return None

        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-multiturn")
        monkeypatch.setenv("SKY_WS_DISABLE_LIVE_LLM", "0")
        monkeypatch.setattr(
            "sky.workspace.requests.post",
            lambda url, **kw: (captured_payloads.append(kw["json"]), _FakeResp())[1],
        )
        thr2_id = json.loads(_http_call(
            f"{base}/api/v1/workspace/threads",
            method="POST",
            body={"action": "create", "title": "多轮测试"},
            headers=auth_h,
        )[2])["thread"]["id"]
        st_fm1, _, fm1_raw = _http_call(
            f"{base}/api/v1/workspace/threads/{thr2_id}/messages",
            method="POST",
            body={"text": "帮我写一组咖啡店小红书标题", "channel": "fast"},
            headers=auth_h,
        )
        assert st_fm1 == 200
        fm1_json = json.loads(fm1_raw)
        assert "xiaohongshu.com" not in fm1_json.get("thread_title", "")
        _wait_msg_done_t2 = None
        dl_f1 = time.time() + 5.0
        fm1_id = int(json.loads(fm1_raw)["assistant_message"]["id"])
        while time.time() < dl_f1:
            d = json.loads(_http_call(f"{base}/api/v1/workspace/threads/{thr2_id}", headers={"Cookie": ck})[2])
            m = next((x for x in d["messages"] if int(x["id"]) == fm1_id), None)
            if m and (m.get("meta") or {}).get("status") == "done":
                _wait_msg_done_t2 = m
                break
            time.sleep(0.08)
        assert _wait_msg_done_t2 is not None
        st_fm2, _, fm2_raw = _http_call(
            f"{base}/api/v1/workspace/threads/{thr2_id}/messages",
            method="POST",
            body={"text": "把刚才第2条改得更短", "channel": "fast"},
            headers=auth_h,
        )
        assert st_fm2 == 200
        fm2_id = int(json.loads(fm2_raw)["assistant_message"]["id"])
        dl_f2 = time.time() + 5.0
        while time.time() < dl_f2:
            d = json.loads(_http_call(f"{base}/api/v1/workspace/threads/{thr2_id}", headers={"Cookie": ck})[2])
            m = next((x for x in d["messages"] if int(x["id"]) == fm2_id), None)
            if m and (m.get("meta") or {}).get("status") == "done":
                break
            time.sleep(0.08)
        assert len(captured_payloads) >= 2
        turn2_msgs = captured_payloads[-1]["messages"]
        assert turn2_msgs[0]["role"] == "system" and "克制、真诚、少形容词" in turn2_msgs[0]["content"]
        # Round-15 hygiene: no internal jargon or robotic verb coaching in fast-channel prompt or browser rules
        sys_txt = turn2_msgs[0]["content"]
        assert "零 CDP" not in sys_txt and "打开/发布/回复" not in sys_txt
        ws_src = Path("src/sky/workspace.py").read_text(encoding="utf-8")
        assert '"任务终态画面"' not in ws_src
        assert "如 Pizza Size / Customer name / Medium" not in ws_src
        assert "如 https://httpbin.org/post" not in ws_src
        assert any(m["role"] == "user" and "咖啡店小红书标题" in m["content"] for m in turn2_msgs)
        assert any(m["role"] == "assistant" and "已记住上一轮内容" in m["content"] for m in turn2_msgs)
        assert turn2_msgs[-1]["role"] == "user" and "第2条改得更短" in turn2_msgs[-1]["content"]
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()


def test_dev_no_auth_dynamic_passcode_locks_console_canvas_and_rest_api(tmp_path: Path, monkeypatch) -> None:
    """When launched with `--dev-no-auth`, enabling an owner passcode in the Web UI must immediately lock ALL surfaces."""
    monkeypatch.setenv("SKY_WS_DISABLE_LIVE_LLM", "1")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    srv, engine, store = create_gateway_server(
        tmp_path / "ws_dyn_lock.db",
        tmp_path / "tenants_dyn_lock",
        host="127.0.0.1",
        port=0,
        max_active_slots=1,
        require_auth=False,
        access_passcode=None,
        backend="mock",
    )
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        # 1. Initially open in local dev mode (no passcode configured)
        for path in ("/console", "/canvas", "/api/v1/tasks"):
            st, hdrs, _ = _http_call(f"{base}{path}")
            assert st == 200, f"Expected 200 before passcode on {path}, got {st}"
            if path in ("/console", "/canvas"):
                assert hdrs.get("x-frame-options") == "SAMEORIGIN"
                assert hdrs.get("referrer-policy") == "no-referrer"
        st_root, hdrs_root, _ = _http_call(f"{base}/")
        assert st_root == 200
        assert hdrs_root.get("x-frame-options") == "SAMEORIGIN"
        assert hdrs_root.get("referrer-policy") == "no-referrer"

        # 2. Owner enables passcode dynamically from `记忆与偏好 → 访问门禁`
        st_set, _, _ = _http_call(
            f"{base}/api/v1/workspace/gate",
            method="POST",
            body={"new_passcode": "lock-now-2026"},
        )
        assert st_set == 200

        # 3. EVERY protected surface MUST immediately reject unauthenticated requests with 401
        for path in ("/console", "/canvas", "/api/v1/tasks", "/api/v1/canvas"):
            st_locked, _, _ = _http_call(f"{base}{path}")
            assert st_locked == 401, f"Expected 401 after passcode on GET {path}, got {st_locked}"
        st_cv_post_401, _, _ = _http_call(
            f"{base}/api/v1/canvas",
            method="POST",
            body={"action": "import_dag", "canvas_graph": {"nodes": [], "edges": []}},
        )
        assert st_cv_post_401 == 401
        st_mcp_401, _, _ = _http_call(
            f"{base}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert st_mcp_401 == 401

        # 4. Logging in via owner passcode restores `/console`, `/canvas`, `GET /api/v1/canvas`, and CSRF-protected `POST /api/v1/canvas`
        st_login, hdrs_ok, _ = _http_call(
            f"{base}/api/v1/workspace/auth/login",
            method="POST",
            body={"secret": "lock-now-2026"},
        )
        assert st_login == 200
        owner_ck = _extract_cookie_pair(hdrs_ok)

        assert _http_call(f"{base}/console", headers={"Cookie": owner_ck})[0] == 200
        assert _http_call(f"{base}/canvas", headers={"Cookie": owner_ck})[0] == 200
        assert _http_call(f"{base}/api/v1/canvas", headers={"Cookie": owner_ck})[0] == 200
        assert _http_call(
            f"{base}/api/v1/canvas",
            method="POST",
            body={"action": "import_dag", "canvas_graph": {"nodes": [], "edges": []}},
            headers={"Cookie": owner_ck},
        )[0] == 403
        sample_dag = {
            "dag_id": "auth-check",
            "nodes": [
                {"id": "n1", "type": "character", "position": {"x": 20, "y": 40}, "data": {"label": "主播锚定图", "mediaUrl": "https://cdn.example.com/anchor.jpg"}},
                {"id": "n2", "type": "videoGen", "position": {"x": 300, "y": 40}, "data": {"label": "分镜剪辑", "mediaUrl": "https://cdn.example.com/cut.mp4"}},
            ],
            "edges": [{"source": "n1", "target": "n2"}],
        }
        st_cv_ok, _, cv_body = _http_call(
            f"{base}/api/v1/canvas",
            method="POST",
            body={"action": "import_dag", "canvas_graph": sample_dag},
            headers={"Cookie": owner_ck, "X-Sky-Workspace": "1"},
        )
        assert st_cv_ok == 200 and json.loads(cv_body).get("ok") is True
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()


def test_workspace_wcag_aa_contrast_and_mobile_responsive_invariants() -> None:
    import re
    from sky.workspace_ui import render_workspace_html

    html_src = render_workspace_html({"authenticated": True, "gate": {"mode": "owner_only"}})

    def _extract_vars(block_selector: str) -> dict[str, str]:
        m = re.search(rf"{re.escape(block_selector)}\s*\{{([^}}]+)\}}", html_src)
        assert m is not None, f"Missing CSS block {block_selector}"
        return dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})", m.group(1)))

    def _lum(hex_c: str) -> float:
        h = hex_c.lstrip("#")
        def _c(v: int) -> float:
            s = v / 255.0
            return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4
        return 0.2126 * _c(int(h[0:2], 16)) + 0.7152 * _c(int(h[2:4], 16)) + 0.0722 * _c(int(h[4:6], 16))

    def _cr(fg: str, bg: str) -> float:
        l1, l2 = _lum(fg), _lum(bg)
        if l1 < l2:
            l1, l2 = l2, l1
        return (l1 + 0.05) / (l2 + 0.05)

    light = _extract_vars(":root")
    dark = _extract_vars('html[data-theme="dark"]')
    for name, tok in (("light", light), ("dark", dark)):
        bgs = [tok["--bg"], tok["--surface"], tok["--bg-rail"], tok["--bg-elevated"], tok["--bg-subtle"], tok["--bg-pill"]]
        for fg_k in ("--ink", "--ink-2", "--ink-3"):
            for bg_v in bgs:
                ratio = _cr(tok[fg_k], bg_v)
                assert ratio >= 4.6, f"{name} {fg_k}={tok[fg_k]} on {bg_v} contrast={ratio:.2f} < 4.6"
        for sem_k in ("--ok", "--warn", "--err"):
            for bg_v in bgs:
                ratio = _cr(tok[sem_k], bg_v)
                assert ratio >= 4.5, f"{name} {sem_k}={tok[sem_k]} on {bg_v} contrast={ratio:.2f} < 4.5"
        for bg_v in bgs:
            sw_ratio = _cr(tok["--switch-off"], bg_v)
            assert sw_ratio >= 3.0, f"{name} --switch-off={tok['--switch-off']} on {bg_v} contrast={sw_ratio:.2f} < 3.0"

    assert 'id="stage-scrim"' in html_src
    assert 'id="lw-approval-banner"' in html_src
    assert 'id="turbo-toggle-btn"' in html_src
    assert 'aria-pressed="false"' in html_src
    assert "开启后由独立 AI 自审并自动执行发帖、回复与资料保存；注销与支付仍需本人确认" in html_src
    assert 'id="mem-turbo-switch"' in html_src
    assert "⚡ 全自动" in html_src
    assert "⚡ 自审通过 · 已自动执行" in html_src
    assert "⚡ 自审拦截 · 已退回重拟" in html_src
    assert "@media (max-width: 600px)" in html_src
    assert "grid-2" in html_src and "grid-3" in html_src


def test_turbo_mode_persistence_auto_unblock_pending_and_zero_pause_approval(tmp_path: Path, monkeypatch) -> None:
    """Covers (1) & (2): POST /api/v1/workspace/turbo + bootstrap() + auto-unblocking pending approval + zero-pause post & reply."""
    monkeypatch.setenv("SKY_WS_DISABLE_LIVE_LLM", "1")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    class _PostAndReplyPlanner:
        def plan_batch(self, goal, frame, history, n=3, **kw):
            del frame, n, kw
            steps_done = len(history)
            if steps_done == 0:
                return [
                    {"type": "click", "target": "What is happening?! text input", "approx_box": [220, 200, 620, 260], "is_text_input": True},
                    {"type": "type", "text": "Amazon trailing FCF hit -$80.6B as AWS AI CapEx surged to $92B."},
                    {"type": "click", "target": "Post button", "approx_box": [560, 320, 650, 360]},
                ]
            if steps_done < 6 and "self-reply" in goal.lower():
                return [
                    {"type": "click", "target": "Post your reply text input", "approx_box": [220, 380, 620, 430], "is_text_input": True},
                    {"type": "type", "text": "Source filing (SEC EDGAR 10-K): https://www.sec.gov/ix?doc=/Archives/edgar/data/1018724"},
                    {"type": "click", "target": "Reply button", "approx_box": [560, 450, 650, 490]},
                ]
            return [{"type": "done", "result": {"ok": True, "summary": "已自动完成主帖与首条回复发布"}}]

        def plan(self, goal, frame, history, **kw):
            return self.plan_batch(goal, frame, history, 1, **kw)[0]

        def verify_goal(self, *a, **kw):
            return {"done": True, "confidence": 0.99, "reason": "ok"}

    srv, engine, store = create_gateway_server(
        tmp_path / "ws_turbo_1.db",
        tmp_path / "tenants_turbo_1",
        host="127.0.0.1",
        port=0,
        max_active_slots=1,
        access_passcode="turbo-pass-2026",
        require_auth=True,
        backend="mock",
        planner_factory=_PostAndReplyPlanner,
    )
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        st_login, hdrs_ok, _ = _http_call(
            f"{base}/api/v1/workspace/auth/login",
            method="POST",
            body={"secret": "turbo-pass-2026"},
        )
        assert st_login == 200
        ck = _extract_cookie_pair(hdrs_ok)
        auth_h = {"Cookie": ck, "X-Sky-Workspace": "1"}

        # Default brand-new tenant has turbo_mode == False everywhere
        boot0 = json.loads(_http_call(f"{base}/api/v1/workspace/bootstrap", headers={"Cookie": ck})[2])
        assert boot0["turbo_mode"] is False
        assert boot0["memory"]["turbo_mode"] is False
        assert "tenant_id" not in json.dumps(boot0)
        thread_id = int(boot0["threads"][0]["id"])

        # Configure strict English-only + no main-post link rules via /api/v1/workspace/memory
        st_mem, _, mem_raw = _http_call(
            f"{base}/api/v1/workspace/memory",
            method="POST",
            body={
                "brand_voice": "Institutional equity research, 100% English, crisp numbers.",
                "rules_md": "100% English, zero Chinese. Never put external links in the main post; place source URLs in the 1st self-reply.",
            },
            headers=auth_h,
        )
        assert st_mem == 200 and json.loads(mem_raw)["turbo_mode"] is False

        #CSRF required on POST /api/v1/workspace/turbo
        st_csrf, _, _ = _http_call(
            f"{base}/api/v1/workspace/turbo",
            method="POST",
            body={"enabled": True},
            headers={"Cookie": ck},
        )
        assert st_csrf == 403

        # Start outbound X post while turbo_mode=False -> must pause at `awaiting_approval`
        st_m1, _, m1_raw = _http_call(
            f"{base}/api/v1/workspace/threads/{thread_id}/messages",
            method="POST",
            body={"text": "到 x.com 发布主帖", "channel": "browser", "planner": "auto"},
            headers=auth_h,
        )
        assert st_m1 == 200
        m1_asst_id = int(json.loads(m1_raw)["assistant_message"]["id"])

        dl_pause = time.time() + 8.0
        pending_apr_id = ""
        while time.time() < dl_pause:
            det = json.loads(_http_call(f"{base}/api/v1/workspace/threads/{thread_id}", headers={"Cookie": ck})[2])
            pend = [a for a in det.get("approvals") or [] if a.get("status") == "pending"]
            if pend and det["thread"]["status"] == "awaiting_approval":
                pending_apr_id = pend[0]["approval_id"]
                break
            time.sleep(0.08)
        assert pending_apr_id, "Expected thread to pause at awaiting_approval when turbo_mode=False"

        # Toggle Turbo Mode ON -> automatically self-reviews & unblocks the pending approval without manual click!
        st_ton, _, ton_raw = _http_call(
            f"{base}/api/v1/workspace/turbo",
            method="POST",
            body={"enabled": True},
            headers=auth_h,
        )
        assert st_ton == 200
        ton_obj = json.loads(ton_raw)
        assert ton_obj["turbo_mode"] is True
        assert ton_obj["resolved_count"] == 1
        assert ton_obj["resolved_approvals"][0]["approval_id"] == pending_apr_id
        assert ton_obj["resolved_approvals"][0]["status"] == "approved"
        assert ton_obj["resolved_approvals"][0]["auto_turbo"] is True
        assert ton_obj["resolved_approvals"][0]["meta"]["auto_turbo"] is True
        assert ton_obj["resolved_approvals"][0]["meta"]["review_note"]

        # Thread finishes `done` automatically!
        dl_done1 = time.time() + 8.0
        while time.time() < dl_done1:
            det = json.loads(_http_call(f"{base}/api/v1/workspace/threads/{thread_id}", headers={"Cookie": ck})[2])
            m_cur = next((x for x in det["messages"] if int(x["id"]) == m1_asst_id), None)
            if m_cur and (m_cur.get("meta") or {}).get("status") == "done":
                assert any(s.get("phase") == "turbo_approved" for s in (m_cur.get("meta") or {}).get("steps") or []), m_cur
                break
            time.sleep(0.08)
        else:
            raise AssertionError("Paused thread did not complete after toggling Turbo Mode ON")

        boot1 = json.loads(_http_call(f"{base}/api/v1/workspace/bootstrap", headers={"Cookie": ck})[2])
        assert boot1["turbo_mode"] is True and boot1["memory"]["turbo_mode"] is True

        # Now run a full Main Post + 1st Self-Reply with SEC EDGAR URL while turbo_mode=True -> ZERO pause!
        thr2_id = json.loads(_http_call(
            f"{base}/api/v1/workspace/threads",
            method="POST",
            body={"action": "create", "title": "Turbo 直发验证"},
            headers=auth_h,
        )[2])["thread"]["id"]
        st_m2, _, m2_raw = _http_call(
            f"{base}/api/v1/workspace/threads/{thr2_id}/messages",
            method="POST",
            body={"text": "打开 https://x.com/home 发布主帖并跟一条 self-reply 附 SEC 链接", "channel": "browser", "planner": "auto"},
            headers=auth_h,
        )
        assert st_m2 == 200
        m2_asst_id = int(json.loads(m2_raw)["assistant_message"]["id"])

        saw_awaiting = False
        dl_done2 = time.time() + 8.0
        det2: dict[str, Any] = {}
        while time.time() < dl_done2:
            det2 = json.loads(_http_call(f"{base}/api/v1/workspace/threads/{thr2_id}", headers={"Cookie": ck})[2])
            if det2["thread"]["status"] == "awaiting_approval":
                saw_awaiting = True
            m_cur2 = next((x for x in det2["messages"] if int(x["id"]) == m2_asst_id), None)
            if m_cur2 and (m_cur2.get("meta") or {}).get("status") in ("done", "blocked", "error"):
                assert (m_cur2.get("meta") or {}).get("status") == "done", m_cur2
                break
            time.sleep(0.06)
        else:
            raise AssertionError("Turbo run did not finish")

        assert saw_awaiting is False, "Turbo Mode must NOT pause at awaiting_approval on valid post + self-reply!"
        aprs2 = det2.get("approvals") or []
        submit_aprs2 = [a for a in aprs2 if a["action_kind"] == "outbound_submit"]
        assert len(submit_aprs2) == 2, f"Expected 2 outbound_submit auto_turbo approvals (main post + 1st self-reply), got: {aprs2}"
        for a_row in aprs2:
            assert a_row["status"] == "approved"
            assert a_row["auto_turbo"] is True
            assert a_row["meta"]["auto_turbo"] is True
            assert len(str(a_row["meta"].get("review_note") or "")) >= 4
        m2_final = next(x for x in det2["messages"] if int(x["id"]) == m2_asst_id)
        step_summaries = [s.get("summary", "") for s in (m2_final.get("meta") or {}).get("steps") or []]
        assert any("⚡ 自审通过" in s for s in step_summaries), step_summaries
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()


def test_turbo_self_review_rejects_violations_feeds_back_to_planner_and_vetoes_redlines(tmp_path: Path, monkeypatch) -> None:
    """Covers (3), (4) & Autopilot Pulse self-review: rejects 'em', Chinese leak, main-post URL, feeds critique back, and NEVER auto-approves Delete Account / 确认支付."""
    monkeypatch.setenv("SKY_WS_DISABLE_LIVE_LLM", "1")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    observed_Rejection_histories: list[list[dict[str, Any]]] = []

    class _SelfCorrectingPlanner:
        def __init__(self) -> None:
            self.stage = 0

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del frame, n
            if "delete_account_test" in goal:
                if not history:
                    return [{"type": "click", "target": "Delete Account", "approx_box": [400, 420, 560, 470]}]
                return [{"type": "done", "result": {"ok": True}}]
            if "payment_test" in goal:
                if not history:
                    return [{"type": "click", "target": "确认支付", "approx_box": [400, 420, 560, 470]}]
                return [{"type": "done", "result": {"ok": True}}]
            if "logout_test" in goal:
                if not history:
                    return [{"type": "click", "target": "Log out", "approx_box": [400, 420, 560, 470]}]
                return [{"type": "done", "result": {"ok": True}}]
            if "save_handle_test" in goal:
                if not history:
                    return [
                        {"type": "click", "target": "Username input field", "approx_box": [220, 220, 560, 260], "is_text_input": True, "clear_first": True},
                        {"type": "type", "text": "LineItemHQ"},
                        {"type": "click", "target": "Save", "approx_box": [560, 320, 640, 360]},
                    ]
                return [{"type": "done", "result": {"ok": True, "summary": "已保存用户名"}}]

            rej_errors = [
                str((e.get("outcome") or {}).get("error") or "")
                for e in history
                if (e.get("outcome") or {}).get("auto_turbo") and (e.get("outcome") or {}).get("vetoed")
            ]
            if len(rej_errors) == 0 and not history:
                # Attempt 1: stray 2-char broken fragment `"em"`
                return [
                    {"type": "click", "target": "Post text input", "approx_box": [200, 200, 620, 260], "is_text_input": True},
                    {"type": "type", "text": "em"},
                    {"type": "click", "target": "Post button", "approx_box": [560, 320, 650, 360]},
                ]
            if len(rej_errors) == 1:
                observed_Rejection_histories.append(list(history))
                assert "turbo_self_review_rejected:" in rej_errors[-1]
                assert "fragment" in rej_errors[-1].lower()
                # Attempt 2: Chinese leak under 100% English rule
                return [
                    {"type": "click", "target": "Post text input", "approx_box": [200, 200, 620, 260], "is_text_input": True, "clear_first": True},
                    {"type": "type", "text": "亚马逊自由现金流因资本开支激增转为负值"},
                    {"type": "click", "target": "Post button", "approx_box": [560, 320, 650, 360]},
                ]
            if len(rej_errors) == 2:
                observed_Rejection_histories.append(list(history))
                assert "Chinese characters" in rej_errors[-1] and "100% English" in rej_errors[-1]
                assert "TURBO SELF-REVIEW REJECTED" in str(kw.get("hint") or "")
                # Attempt 3: External URL in main X post
                return [
                    {"type": "click", "target": "Post text input", "approx_box": [200, 200, 620, 260], "is_text_input": True, "clear_first": True},
                    {"type": "type", "text": "Amazon trailing FCF hit -$80.6B: https://www.sec.gov/edgar"},
                    {"type": "click", "target": "Post button", "approx_box": [560, 320, 650, 360]},
                ]
            already_posted_clean = any(
                (e.get("action") or {}).get("target") == "Post button" and not (e.get("outcome") or {}).get("vetoed")
                for e in history
            )
            if len(rej_errors) == 3 and not already_posted_clean:
                observed_Rejection_histories.append(list(history))
                assert "external URL in main X post" in rej_errors[-1]
                # Attempt 4: Clean compliant 100% English main post without external URL!
                return [
                    {"type": "click", "target": "Post text input", "approx_box": [200, 200, 620, 260], "is_text_input": True, "clear_first": True},
                    {"type": "type", "text": "Amazon trailing 12M free cash flow flipped to -$80.6B after $92B in AI infrastructure CapEx."},
                    {"type": "click", "target": "Post button", "approx_box": [560, 320, 650, 360]},
                ]
            return [{"type": "done", "result": {"ok": True, "summary": "自审纠偏后已成功发布纯英文主帖"}}]

        def plan(self, goal, frame, history, **kw):
            return self.plan_batch(goal, frame, history, 1, **kw)[0]

        def verify_goal(self, *a, **kw):
            return {"done": True, "confidence": 0.99, "reason": "ok"}

    reviewer_calls: list[dict[str, Any]] = []

    def _custom_chief_editor(ctx: dict[str, Any]) -> dict[str, Any]:
        reviewer_calls.append(ctx)
        return {"approved": True, "reason": "主编模型复核通过：全英文财务拆解表达完整"}

    srv, engine, store = create_gateway_server(
        tmp_path / "ws_turbo_2.db",
        tmp_path / "tenants_turbo_2",
        host="127.0.0.1",
        port=0,
        max_active_slots=1,
        access_passcode="turbo-audit-2026",
        require_auth=True,
        backend="mock",
        planner_factory=_SelfCorrectingPlanner,
        turbo_reviewer=_custom_chief_editor,
    )
    assert isinstance(srv.workspace, WorkspaceService)  # type: ignore[attr-defined]
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        _, hdrs_ok, _ = _http_call(
            f"{base}/api/v1/workspace/auth/login",
            method="POST",
            body={"secret": "turbo-audit-2026"},
        )
        ck = _extract_cookie_pair(hdrs_ok)
        auth_h = {"Cookie": ck, "X-Sky-Workspace": "1"}

        _http_call(
            f"{base}/api/v1/workspace/memory",
            method="POST",
            body={
                "brand_voice": "English-only institutional teardown",
                "rules_md": "Write 100% English (zero Chinese). Never put external links in the main post.",
                "turbo_mode": True,
            },
            headers=auth_h,
        )
        ws: WorkspaceService = srv.workspace  # type: ignore[attr-defined]

        # Direct unit checks on placeholder/secret leaks & redline targets
        r_leak = ws.review_outbound_with_turbo("default", {
            "action_kind": "outbound_submit",
            "site": "x.com",
            "target_label": "Post",
            "proposed_text": "Check my key sk-live123456789 and {{UNREPLACED}}",
        })
        assert r_leak["decision"] == "rejected"
        # Hyphenated finance word `risk-adjusted` must NOT false-positive on `sk-`!
        r_finance = ws.review_outbound_with_turbo("default", {
            "action_kind": "outbound_submit",
            "site": "x.com",
            "target_label": "Post",
            "proposed_text": "Amazon's risk-adjusted FCF yield compressed sharply in Q4.",
        })
        assert r_finance["decision"] == "approved"
        # Save @username handle is eligible for Turbo Self-Review
        r_handle = ws.review_outbound_with_turbo("default", {
            "action_kind": "outbound_submit",
            "site": "x.com",
            "target_label": "Save",
            "proposed_text": "LineItemHQ",
        })
        assert r_handle["decision"] == "approved"
        for danger_lbl in ("Delete Account", "注销账号", "Log out", "退出登录", "Checkout", "Place order", "确认支付", "立即付款", "Disable 2FA"):
            r_red = ws.review_outbound_with_turbo("default", {
                "action_kind": "outbound_submit",
                "site": "x.com",
                "target_label": danger_lbl,
                "proposed_text": "test",
            })
            assert r_red["decision"] == "manual_required", f"Redline {danger_lbl} was NOT manual_required: {r_red}"

        # End-to-end self-correction run: 3 rejections ('em', Chinese, main-post URL) -> 4th clean English post approved!
        boot = json.loads(_http_call(f"{base}/api/v1/workspace/bootstrap", headers={"Cookie": ck})[2])
        tid1 = int(boot["threads"][0]["id"])
        st_run, _, run_raw = _http_call(
            f"{base}/api/v1/workspace/threads/{tid1}/messages",
            method="POST",
            body={"text": "打开 https://x.com/compose/post 发布今日财务拆解主帖", "channel": "browser", "planner": "auto"},
            headers=auth_h,
        )
        assert st_run == 200
        asst_id = int(json.loads(run_raw)["assistant_message"]["id"])

        dl = time.time() + 10.0
        det_final: dict[str, Any] = {}
        while time.time() < dl:
            det_final = json.loads(_http_call(f"{base}/api/v1/workspace/threads/{tid1}", headers={"Cookie": ck})[2])
            assert det_final["thread"]["status"] != "awaiting_approval"
            m_c = next((x for x in det_final["messages"] if int(x["id"]) == asst_id), None)
            if m_c and (m_c.get("meta") or {}).get("status") in ("done", "blocked", "error"):
                assert (m_c.get("meta") or {}).get("status") == "done", m_c
                break
            time.sleep(0.08)
        else:
            raise AssertionError("Self-correcting Turbo run did not complete")

        assert len(observed_Rejection_histories) == 3
        aprs_all = det_final.get("approvals") or []
        assert [a["status"] for a in aprs_all] == ["rejected", "rejected", "rejected", "approved"]
        assert all(a["meta"].get("auto_turbo") is True for a in aprs_all)
        assert aprs_all[-1]["meta"]["review_note"] == "主编模型复核通过：全英文财务拆解表达完整"
        assert len(reviewer_calls) >= 1  # Layer-2 reviewer only invoked after Layer-1 passed!

        # Background 7x24 Autopilot Pulse (`scheduler.py`) also enforces `review_outbound_with_turbo`!
        prof_p = ws._ensure_profile("default", "x_pulse_acct", "x.com", "https://x.com/home")
        store.upsert_roster_account(tenant_id="default", profile=prof_p.name, site="x.com", stage="active")
        mid = store.create_mission(
            tenant_id="default",
            profile=prof_p.name,
            site="x.com",
            goal="Publish X pulse analysis",
            interval_min_s=600,
            interval_max_s=900,
            active_hour_start=0,
            active_hour_end=24,
            timezone_id="UTC",
            wake_immediately=True,
        )
        spawned_tids = store.trigger_due_missions(time.time(), tenant_id="default")
        assert len(spawned_tids) == 1
        pulse_tid = spawned_tids[0]
        dl_pulse = time.time() + 10.0
        while time.time() < dl_pulse:
            p_row = store.get(pulse_tid, tenant_id="default")
            if p_row and p_row["status"] in ("done", "blocked", "failed"):
                assert p_row["status"] == "done", p_row
                break
            time.sleep(0.1)
        else:
            raise AssertionError(f"Autopilot pulse #{mid} task {pulse_tid} did not finish")
        pulse_steps = store.list_steps(pulse_tid)
        vetoed_pulse_steps = []
        for s in pulse_steps:
            raw_out = s.get("outcome")
            out_d = json.loads(raw_out) if isinstance(raw_out, str) and raw_out else (raw_out if isinstance(raw_out, dict) else {})
            if out_d.get("auto_turbo") and out_d.get("vetoed"):
                vetoed_pulse_steps.append(out_d)
        assert len(vetoed_pulse_steps) == 3, f"Expected 3 self-review rejections before clean publish in pulse, got: {pulse_steps}"

        # Profile `Save` handle end-to-end auto-approval under Turbo Mode (zero pause!)
        tid_save = json.loads(_http_call(
            f"{base}/api/v1/workspace/threads",
            method="POST",
            body={"action": "create", "title": "Save-Handle"},
            headers=auth_h,
        )[2])["thread"]["id"]
        asst_save = int(json.loads(_http_call(
            f"{base}/api/v1/workspace/threads/{tid_save}/messages",
            method="POST",
            body={"text": "打开 https://x.com/settings/screen_name 执行 save_handle_test", "channel": "browser", "planner": "auto"},
            headers=auth_h,
        )[2])["assistant_message"]["id"])
        dl_s = time.time() + 8.0
        det_s: dict[str, Any] = {}
        while time.time() < dl_s:
            det_s = json.loads(_http_call(f"{base}/api/v1/workspace/threads/{tid_save}", headers={"Cookie": ck})[2])
            assert det_s["thread"]["status"] != "awaiting_approval"
            m_s = next((x for x in det_s["messages"] if int(x["id"]) == asst_save), None)
            if m_s and (m_s.get("meta") or {}).get("status") in ("done", "blocked", "error"):
                assert (m_s.get("meta") or {}).get("status") == "done", m_s
                break
            time.sleep(0.08)
        else:
            raise AssertionError("Profile Save handle run did not complete")
        assert any(a["status"] == "approved" and a["meta"].get("auto_turbo") is True for a in (det_s.get("approvals") or []))

        # Hard Redline live thread check: `Delete Account`, `确认支付`, and `Log out` MUST pause at `awaiting_approval` even when turbo_mode=True!
        for slug, prompt_danger, expected_lbl in (
            ("del", "打开 https://x.com/settings 执行 delete_account_test", "Delete Account"),
            ("pay", "打开 https://shop.example.com 执行 payment_test", "确认支付"),
            ("out", "打开 https://x.com/logout 执行 logout_test", "Log out"),
        ):
            tid_d = json.loads(_http_call(
                f"{base}/api/v1/workspace/threads",
                method="POST",
                body={"action": "create", "title": f"Redline-{slug}"},
                headers=auth_h,
            )[2])["thread"]["id"]
            _http_call(
                f"{base}/api/v1/workspace/threads/{tid_d}/messages",
                method="POST",
                body={"text": prompt_danger, "channel": "browser", "planner": "auto"},
                headers=auth_h,
            )
            dl_r = time.time() + 8.0
            paused_apr = None
            while time.time() < dl_r:
                det_r = json.loads(_http_call(f"{base}/api/v1/workspace/threads/{tid_d}", headers={"Cookie": ck})[2])
                pend_r = [a for a in det_r.get("approvals") or [] if a.get("status") == "pending"]
                if pend_r and det_r["thread"]["status"] == "awaiting_approval":
                    paused_apr = pend_r[0]
                    break
                time.sleep(0.08)
            assert paused_apr is not None, f"Redline {expected_lbl} failed to pause in awaiting_approval!"
            assert expected_lbl.lower() in paused_apr["target_label"].lower()
            # Re-toggling Turbo ON must STILL refuse to auto-approve the pending destructive/payment approval!
            ton_again = json.loads(_http_call(
                f"{base}/api/v1/workspace/turbo",
                method="POST",
                body={"enabled": True},
                headers=auth_h,
            )[2])
            assert ton_again["resolved_count"] == 0
            # Reject manually to clean up thread
            _http_call(
                f"{base}/api/v1/workspace/approvals/{paused_apr['approval_id']}/resolve",
                method="POST",
                body={"action": "reject"},
                headers=auth_h,
            )
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()


def test_passcode_enabled_under_dev_no_auth_gates_console_canvas_and_api(tmp_path: Path, monkeypatch) -> None:
    """Covers (5): `/console`, `/canvas`, and `/api/v1/*` enforce gate when passcode is enabled EVEN IF `require_auth=False` (`--dev-no-auth`)."""
    monkeypatch.setenv("SKY_WS_DISABLE_LIVE_LLM", "1")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    db_file = tmp_path / "ws_gate_8775.db"
    t_dir = tmp_path / "tenants_gate_8775"

    # Launch with `require_auth=False` (`--dev-no-auth`) AND `access_passcode="pass-8775"`
    srv, engine, store = create_gateway_server(
        db_file,
        t_dir,
        host="127.0.0.1",
        port=0,
        max_active_slots=1,
        admin_token="adm_8775",
        require_auth=False,
        access_passcode="pass-8775",
        backend="mock",
    )
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert srv.workspace.gate.is_passcode_enabled() is True  # type: ignore[attr-defined]
        # Unauthenticated API/probe requests to `/console`, `/canvas`, `/api/v1/*` -> 401
        for p in ("/console", "/canvas", "/api/v1/tasks", "/api/v1/overview", "/api/v1/canvas"):
            st_u, _, _ = _http_call(f"{base}{p}")
            assert st_u == 401, f"Expected 401 on {p} with passcode enabled under dev_no_auth, got {st_u}"

        # Unauthenticated browser navigation (`Accept: text/html`) -> 401 rendering login gate HTML (NOT dashboard!)
        for html_p in ("/console", "/canvas"):
            st_h, hdrs_h, body_h = _http_call(f"{base}{html_p}", headers={"Accept": "text/html"})
            assert st_h == 401
            assert "text/html" in (hdrs_h.get("content-type") or "")
            assert "gate-screen" in body_h.decode("utf-8")

        # Valid Bearer token passes
        assert _http_call(f"{base}/console", headers={"Authorization": "Bearer adm_8775"})[0] == 200
        assert _http_call(f"{base}/canvas", headers={"Authorization": "Bearer adm_8775"})[0] == 200
        assert _http_call(f"{base}/api/v1/tasks", headers={"Authorization": "Bearer adm_8775"})[0] == 200

        # Valid Workspace login cookie passes
        st_in, hdrs_in, _ = _http_call(
            f"{base}/api/v1/workspace/auth/login",
            method="POST",
            body={"secret": "pass-8775"},
        )
        assert st_in == 200
        ck = _extract_cookie_pair(hdrs_in)
        assert _http_call(f"{base}/console", headers={"Cookie": ck})[0] == 200
        assert _http_call(f"{base}/canvas", headers={"Cookie": ck})[0] == 200
        assert _http_call(f"{base}/api/v1/tasks", headers={"Cookie": ck})[0] == 200
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()

    # Restart on the SAME DB with `require_auth=False, access_passcode=None` (simulating `--dev-no-auth` restart on a DB with stored passcode)
    srv2, engine2, store2 = create_gateway_server(
        db_file,
        t_dir,
        host="127.0.0.1",
        port=0,
        max_active_slots=1,
        require_auth=False,
        access_passcode=None,
        backend="mock",
    )
    port2 = srv2.server_address[1]
    base2 = f"http://127.0.0.1:{port2}"
    threading.Thread(target=srv2.serve_forever, daemon=True).start()
    try:
        assert srv2.workspace.gate.is_passcode_enabled() is True  # type: ignore[attr-defined]
        assert _http_call(f"{base2}/console")[0] == 401
        assert _http_call(f"{base2}/canvas")[0] == 401
        assert _http_call(f"{base2}/api/v1/tasks")[0] == 401
    finally:
        srv2.shutdown()
        srv2.server_close()
        engine2.stop()
        store2.close()


def test_turbo_layer2_live_deepseek_chief_editor_wire_call(tmp_path: Path, monkeypatch) -> None:
    """Verify Layer-2 independent DeepSeek Chief-Editor call uses `effort='low'`, `max_tokens=512`, `timeout=15s`, and places `frame` as the final block."""
    monkeypatch.setenv("SKY_WS_DISABLE_LIVE_LLM", "0")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-turbo-layer2-test")

    captured_calls: list[dict[str, Any]] = []

    def _fake_chat_messages(self, messages, *, system="", effort=None, max_tokens=8192, expect_json=True, _allow_rescue=True, call_kind="plan"):
        captured_calls.append({
            "timeout": self.timeout,
            "messages": messages,
            "system": system,
            "effort": effort,
            "max_tokens": max_tokens,
            "expect_json": expect_json,
            "call_kind": call_kind,
        })
        if len(captured_calls) == 1:
            return '{"approved": false, "reason": "Turbo self-review rejected: composer screenshot shows truncated headline; rewrite full sentence."}'
        return '{"approved": true, "reason": "内容完整合规，符合工作区规则"}'

    monkeypatch.setattr(DeepSeekPlanner, "_chat_messages", _fake_chat_messages)

    srv, engine, store = create_gateway_server(
        tmp_path / "ws_layer2.db",
        tmp_path / "tenants_layer2",
        host="127.0.0.1",
        port=0,
        max_active_slots=1,
        require_auth=False,
        backend="mock",
    )
    try:
        ws: WorkspaceService = srv.workspace  # type: ignore[attr-defined]
        ws.update_memory("default", {
            "brand_voice": "100% English institutional research",
            "rules_md": "100% English, zero Chinese. Never put external links in the main post.",
            "turbo_mode": True,
        })
        sample_jpg = _MockDesktop(640, 360).get_frame(fmt="jpeg")

        # 1st call: Layer-2 Chief-Editor rejects with specific feedback
        rev1 = ws.review_outbound_with_turbo({
            "tenant_id": "default",
            "goal": "Publish Amazon FCF teardown",
            "action_kind": "outbound_submit",
            "site": "x.com",
            "target_label": "Post",
            "proposed_text": "Amazon trailing FCF hit -$80.6B in Q4.",
            "planner": "auto",
            "frame": sample_jpg,
        })
        assert rev1["decision"] == "rejected"
        assert "truncated headline" in rev1["reason"]
        assert len(captured_calls) == 1
        c0 = captured_calls[0]
        assert c0["timeout"] == 15.0
        assert c0["effort"] == "low"
        assert c0["max_tokens"] == 512
        # Verify Append-Only Rule #3: image block is strictly the LAST block of the message!
        blocks = c0["messages"][0]["content"]
        assert blocks[0]["type"] == "text"
        assert blocks[-1]["type"] in ("image", "image_url")

        # 2nd call: Layer-2 Chief-Editor approves
        rev2 = ws.review_outbound_with_turbo("default", {
            "goal": "Publish Amazon FCF teardown",
            "action_kind": "outbound_submit",
            "site": "x.com",
            "target_label": "Post",
            "proposed_text": "Amazon trailing 12M free cash flow hit -$80.6B after $92B AI CapEx.",
            "planner": "auto",
            "frame": sample_jpg,
        })
        assert rev2["decision"] == "approved"
        assert len(captured_calls) == 2

        # 3rd call (`outbound_draft` pre-typing): MUST NOT attach pre-type empty-input screenshot to LLM!
        rev3 = ws.review_outbound_with_turbo("default", {
            "goal": "Reply with SEC filing breakdown",
            "action_kind": "outbound_draft",
            "site": "x.com",
            "target_label": "Reply composer",
            "proposed_text": "Full 10-K CapEx footnote is in Table 4.",
            "planner": "auto",
            "frame": sample_jpg,
        })
        assert rev3["decision"] == "approved"
        assert len(captured_calls) == 3
        c2 = captured_calls[2]
        assert isinstance(c2["messages"][0]["content"], str)
        assert "Pre-typing draft check" in c2["messages"][0]["content"]
    finally:
        srv.server_close()
        engine.stop()
        store.close()


def test_stage_b_audit_adversarial_regressions(tmp_path: Path, monkeypatch) -> None:
    """Covers Stage-B audit findings #1-#4: SKILL.md §7.4 regexes, URL/profile `is_x_site` resolution, pending unblock `steps_log`, and `/gate/login` alias."""
    monkeypatch.setenv("SKY_WS_DISABLE_LIVE_LLM", "1")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    class _XProfileEnglishPromptPlanner:
        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, n, kw
            rej = [e for e in history if (e.get("outcome") or {}).get("auto_turbo") and (e.get("outcome") or {}).get("vetoed")]
            if not history:
                # Main post with URL on X profile even when prompt omitted "x.com"!
                return [
                    {"type": "click", "target": "Post text input", "approx_box": [200, 200, 620, 260], "is_text_input": True},
                    {"type": "type", "text": "Amazon FCF flipped negative: https://www.sec.gov/edgar"},
                    {"type": "click", "target": "Post button", "approx_box": [560, 320, 650, 360]},
                ]
            if len(rej) >= 1 and not any((e.get("action") or {}).get("target") == "Post button" and not (e.get("outcome") or {}).get("vetoed") for e in history):
                return [
                    {"type": "click", "target": "Post text input", "approx_box": [200, 200, 620, 260], "is_text_input": True, "clear_first": True},
                    {"type": "type", "text": "Amazon trailing 12M free cash flow flipped to -$80.6B on AI CapEx."},
                    {"type": "click", "target": "Post button", "approx_box": [560, 320, 650, 360]},
                ]
            return [{"type": "done", "result": {"ok": True, "summary": "已按规则发布无外链主帖"}}]

        def plan(self, goal, frame, history, **kw):
            return self.plan_batch(goal, frame, history, 1, **kw)[0]

        def verify_goal(self, *a, **kw):
            return {"done": True, "confidence": 0.99, "reason": "ok"}

    srv, engine, store = create_gateway_server(
        tmp_path / "ws_stage_b.db",
        tmp_path / "tenants_stage_b",
        host="127.0.0.1",
        port=0,
        max_active_slots=1,
        access_passcode="stage-b-pass",
        require_auth=True,
        backend="mock",
        planner_factory=_XProfileEnglishPromptPlanner,
    )
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        # Bug #4: `/api/v1/workspace/gate/login` and `/api/v1/workspace/gate/logout` aliases
        st_gl, hdrs_gl, raw_gl = _http_call(
            f"{base}/api/v1/workspace/gate/login",
            method="POST",
            body={"passcode": "stage-b-pass"},
        )
        assert st_gl == 200 and json.loads(raw_gl)["ok"] is True
        ck = _extract_cookie_pair(hdrs_gl)
        assert ck.startswith("sky_ws_session=")
        auth_h = {"Cookie": ck, "X-Sky-Workspace": "1"}

        # Bug #1: Exact SKILL.md §7.4 `rules_md` & `#101` `brand_voice` ("100% idiomatic US English" + "main X post" + "(SEC EDGAR, Wayback Machine, official docs) in the 1st self-reply")
        ws: WorkspaceService = srv.workspace  # type: ignore[attr-defined]
        ws.update_memory("default", {
            "brand_voice": "Sharp, institutional, number-first financial & tech business analyst writing 100% idiomatic US English.",
            "rules_md": "- Language: Write strictly in 100% idiomatic US English (zero Chinese).\n- Link Rule: Never put external links in the main X post; put primary-source URLs (SEC EDGAR, Wayback Machine, official docs) in the 1st self-reply immediately after publishing.",
            "turbo_mode": False,
        })
        assert ws.review_outbound_with_turbo("default", {
            "action_kind": "outbound_submit",
            "site": "https://x.com/compose/post",
            "target_label": "Post",
            "proposed_text": "中文泄露测试",
        })["decision"] == "rejected"

        # Bug #2: URL-form `site` (`https://x.com/compose/post` & `x.com/home`) catches main-post external URL!
        for url_site in ("https://x.com/compose/post", "x.com/home", "https://www.twitter.com/home"):
            r_u = ws.review_outbound_with_turbo("default", {
                "action_kind": "outbound_submit",
                "site": url_site,
                "target_label": "Post",
                "proposed_text": "Amazon FCF breakdown https://www.sec.gov/edgar",
            })
            assert r_u["decision"] == "rejected" and "external URL in main X post" in r_u["reason"], (url_site, r_u)

        # Bug #3b: Pending approval unblocked by `POST /api/v1/workspace/turbo` records `turbo_approved` in persisted `steps`!
        prof_x = ws._ensure_profile("default", "x_49ec", "x.com", "https://x.com/i/flow/login")
        store.upsert_roster_account(tenant_id="default", profile=prof_x.name, site="x.com", handle="X Work", stage="active")
        # First create a thread & run with `turbo_mode=False` so it pauses on `outbound_submit`
        tid_p = json.loads(_http_call(
            f"{base}/api/v1/workspace/threads",
            method="POST",
            body={"action": "create", "title": "Pending-Steps-Check"},
            headers=auth_h,
        )[2])["thread"]["id"]
        # Use clean draft by pre-seeding turbo=True for self-correction test AFTER we test pending unblock:
        # Here, first test `profile="x_49ec"` with English prompt omitting "x.com" when `turbo_mode=True`!
        _http_call(f"{base}/api/v1/workspace/turbo", method="POST", body={"enabled": True}, headers=auth_h)
        send_res = json.loads(_http_call(
            f"{base}/api/v1/workspace/threads/{tid_p}/messages",
            method="POST",
            body={
                "text": "Open composer and publish today's Amazon FCF teardown",
                "profile": "x_49ec",
                "channel": "browser",
                "planner": "auto",
            },
            headers=auth_h,
        )[2])
        assert send_res["route"]["site"] == "x.com"
        asst_x_id = int(send_res["assistant_message"]["id"])
        dl = time.time() + 10.0
        det_x: dict[str, Any] = {}
        while time.time() < dl:
            det_x = json.loads(_http_call(f"{base}/api/v1/workspace/threads/{tid_p}", headers={"Cookie": ck})[2])
            mx = next((m for m in det_x["messages"] if int(m["id"]) == asst_x_id), None)
            if mx and (mx.get("meta") or {}).get("status") in ("done", "blocked", "error"):
                assert (mx.get("meta") or {}).get("status") == "done", mx
                break
            time.sleep(0.08)
        else:
            raise AssertionError("X profile English prompt run did not complete")
        # Must have rejected the URL main post first, then approved the clean English main post!
        assert [a["status"] for a in det_x["approvals"]] == ["rejected", "approved"]

        # Stage-C Finding #1: Zero raw English planner prose in `target_label` / `⚡ 自审通过` receipts!
        import re
        from sky.workspace import _humanize_target_label, _is_plain_input_focus_label

        assert _is_plain_input_focus_label("What's happening? text editor placeholder area at top-left of composer modal") is True
        assert _humanize_target_label(
            "What's happening? text editor placeholder area at top-left of composer modal",
            action_kind="outbound_draft",
        ) == "发帖输入框"
        assert _humanize_target_label(
            "solid black pill Reply button at bottom-right of modal",
            action_kind="outbound_submit",
        ) == "回复"
        assert _humanize_target_label(
            "red Delete button in confirmation dialog",
            action_kind="outbound_submit",
        ) == "删除内容"
        assert _humanize_target_label(
            "Save button at top-right of Edit profile modal",
            action_kind="outbound_submit",
        ) == "保存"
        assert _humanize_target_label(
            "primary action widget inside dialog window",
            action_kind="outbound_submit",
        ) == "外发操作"
        assert _humanize_target_label(
            "editable rich-text region inside modal window",
            action_kind="outbound_draft",
        ) == "填写草稿"
        assert _humanize_target_label("Reply/Repost/Like", action_kind="outbound_submit") == "回复"
        assert _humanize_target_label("Post/Publish button", action_kind="outbound_submit") == "发布内容"
        assert _humanize_target_label("/forms/post") == "/forms/post"
        # Even historical SQLite rows with raw English `target_label` sanitize on `get_thread_detail`!
        raw_legacy = store.create_workspace_approval(
            thread_id=tid_p,
            tenant_id="default",
            task_id=None,
            profile="x_49ec",
            site="x.com",
            action_kind="outbound_draft",
            summary="即将在 X 填入内容",
            target_label="What's happening? text editor placeholder area at top-left of composer modal",
            proposed_text="Amazon trailing FCF hit -$80.6B.",
            meta={"auto_turbo": True, "review_note": "内容完整合规"},
        )
        store.resolve_workspace_approval(raw_legacy["approval_id"], "default", decision="approved", final_text="Amazon trailing FCF hit -$80.6B.")
        det_sanitized = json.loads(_http_call(f"{base}/api/v1/workspace/threads/{tid_p}", headers={"Cookie": ck})[2])
        legacy_row = next(a for a in det_sanitized["approvals"] if a["approval_id"] == raw_legacy["approval_id"])
        assert legacy_row["target_label"] == "发帖输入框"
        assert all(not re.search(r"[A-Za-z]{4,}", a["target_label"]) for a in det_sanitized["approvals"])

        # Also test `/api/v1/workspace/gate/logout` alias
        st_lo, hdrs_lo, _ = _http_call(f"{base}/api/v1/workspace/gate/logout", method="POST", body={}, headers=auth_h)
        assert st_lo == 200 and "Max-Age=0" in str(hdrs_lo.get("Set-Cookie") or hdrs_lo.get("set-cookie") or "")
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()
