"""Tests for `sky.canvas_bridge`, `sky_canvas_bridge`, MCP App resource, & Gateway `/canvas` bridge."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest

import pytest

from sky.canvas_bridge import (
    CANVAS_ECOSYSTEM_CATALOG,
    CANVAS_MCP_APP_URI,
    TOONFLOW_ALLOWED_MCP_FIELDS,
    campaign_dag_to_excalidraw,
    campaign_dag_to_xyflow_graph,
    canvas_graph_to_campaign_dag,
    generate_canvas_mcp_configs,
    render_canvas_mcp_app_html,
)
from sky.commander import ABTestGatePolicyError
from sky.gateway import create_gateway_server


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
        with urlrequest.urlopen(req, timeout=8) as resp:
            return int(resp.status), {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urlerror.HTTPError as exc:
        return int(exc.code), {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def test_canvas_ecosystem_license_audit_and_toonflow_12_field_contract() -> None:
    by_id = {c["id"]: c for c in CANVAS_ECOSYSTEM_CATALOG}
    for mit_id in ("toonflow", "tapcanvas", "dramacanvas", "xyflow", "excalidraw"):
        assert by_id[mit_id]["license"] == "MIT"
        assert by_id[mit_id]["saas_embed_allowed"] is True
        assert by_id[mit_id]["external_mcp_client_allowed"] is True
    for restricted_id in ("jaaz", "tldraw"):
        assert by_id[restricted_id]["saas_embed_allowed"] is False
        assert by_id[restricted_id]["external_mcp_client_allowed"] is True

    cfgs = generate_canvas_mcp_configs("https://hub.example.com/")
    tf_http = cfgs["toonflow_http"]["mcpServers"]["skydive-open"]
    tf_stdio = cfgs["toonflow_stdio"]["mcpServers"]["skydive-open"]
    assert set(tf_http.keys()).issubset(TOONFLOW_ALLOWED_MCP_FIELDS)
    assert set(tf_stdio.keys()).issubset(TOONFLOW_ALLOWED_MCP_FIELDS)
    assert tf_http["url"] == "https://hub.example.com/mcp"
    assert tf_http["transport"] == "streamable-http"


def test_canvas_graph_to_dag_ssrf_abgate_and_bidirectional_writeback() -> None:
    xy_storyboard = {
        "dag_id": "canvas_global_cn",
        "nodes": [
            {
                "id": "char_1",
                "type": "character",
                "position": {"x": 20, "y": 50},
                "data": {"label": "主播锚定", "mediaUrl": "https://cdn.example.com/anchor.png", "brandTerms": ["Acme"]},
            },
            {
                "id": "vid_1",
                "type": "videoGen",
                "position": {"x": 320, "y": 50},
                "data": {"label": "开箱视频", "mediaUrl": "https://cdn.example.com/clip.mp4"},
            },
            {
                "id": "pub_1",
                "type": "publishMatrix",
                "position": {"x": 640, "y": 50},
                "data": {
                    "targets": [
                        {"profile": "tt_us", "site": "tiktok.com", "has_official_api": True, "region": "GLOBAL", "mediaUrl": "https://cdn.example.com/clip.mp4"},
                        {"profile": "xhs_cn", "site": "xiaohongshu.com", "region": "CN", "mediaUrl": "https://cdn.example.com/clip.mp4"},
                    ]
                },
            },
        ],
        "edges": [
            {"source": "char_1", "target": "vid_1"},
            {"source": "vid_1", "target": "pub_1"},
        ],
    }

    dag = canvas_graph_to_campaign_dag(xy_storyboard, tenant_id="ten_canvas")
    assert dag["tenant_id"] == "ten_canvas"
    assert [n["type"] for n in dag["nodes"]] == ["anchor_asset", "creative_gen", "swarm_matrix"]
    assert dag["nodes"][1]["config"]["media_url"] == "https://cdn.example.com/clip.mp4"

    # SSRF in creative_gen `mediaUrl` blocked upfront
    bad_ssrf = json.loads(json.dumps(xy_storyboard))
    bad_ssrf["nodes"][1]["data"]["mediaUrl"] = "http://169.254.169.254/latest/meta-data/"
    with pytest.raises(PermissionError, match="SSRF blocked"):
        canvas_graph_to_campaign_dag(bad_ssrf, tenant_id="ten_canvas")

    # Anti-same-platform-raw-video guard enforced through ABTestGate translation
    bad_ab = {
        "nodes": [
            {
                "id": "ab1",
                "type": "abGate",
                "data": {
                    "scaleMode": "same_raw_video",
                    "targets": [
                        {"site": "xhs", "profile": "p1"},
                        {"site": "xiaohongshu.com", "profile": "p2"},
                    ],
                },
            }
        ],
        "edges": [],
    }
    with pytest.raises(ABTestGatePolicyError):
        canvas_graph_to_campaign_dag(bad_ab, tenant_id="ten_canvas")

    exec_mock = {
        "ok": True,
        "node_outputs": {
            "pub_1": {"api_direct_count": 1, "browser_wave_count": 1, "dispatched": []},
        },
    }
    leads_mock = [
        {"id": 7, "site": "xiaohongshu.com", "title": "求矩阵工具报价", "intent_score": 92, "target_key": "xhs/7", "stage": "new"},
    ]
    xy_wb = campaign_dag_to_xyflow_graph(dag, execution_result=exec_mock, leads=leads_mock)
    types_out = {n["type"] for n in xy_wb["nodes"]}
    assert "skydiveReceiptCard" in types_out and "skydiveLeadCard" in types_out

    ex_wb = campaign_dag_to_excalidraw(dag, execution_result=exec_mock, leads=leads_mock)
    assert ex_wb["type"] == "excalidraw" and ex_wb["version"] == 2
    assert any(el["type"] == "arrow" for el in ex_wb["elements"])

    # HTML renderer safely escapes </script> XSS breakouts
    html_out = render_canvas_mcp_app_html({
        "tenant_id": "t</script><script>alert(1)</script>",
        "configs": generate_canvas_mcp_configs("https://hub.example.com"),
    })
    assert "<script>alert(1)</script>" not in html_out


def test_e2e_gateway_and_mcp_canvas_bridge_routes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SKY_CANVAS_CORS_ORIGIN", "https://tapcanvas.local")
    srv, engine, store = create_gateway_server(
        tmp_path / "gw_canvas.db",
        tmp_path / "tenants_canvas",
        host="127.0.0.1",
        port=0,
        max_active_slots=1,
        admin_token="adm_cv",
        backend="mock",
    )
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    try:
        st, _, ten = _http_call(
            f"{base}/api/admin/tenants",
            method="POST",
            body={"name": "Canvas Studio", "tenant_id": "ten_cv"},
            headers={"Authorization": "Bearer adm_cv"},
        )
        assert st == 201
        tkey = json.loads(ten)["api_key"]
        auth_h = {"Authorization": f"Bearer {tkey}", "Origin": "https://tapcanvas.local"}

        # 1. `GET /mcp` returns 405 with `Allow: POST, OPTIONS` & opt-in CORS match
        st_get_mcp, hdrs_mcp, _ = _http_call(f"{base}/mcp", headers={"Origin": "https://tapcanvas.local"})
        assert st_get_mcp == 405
        assert "POST" in hdrs_mcp.get("allow", "")
        assert hdrs_mcp.get("access-control-allow-origin") == "https://tapcanvas.local"

        # Disallowed origin gets NO wildcard CORS header
        st_opt, hdrs_evil_opt, _ = _http_call(f"{base}/mcp", method="OPTIONS", headers={"Origin": "https://evil.example"})
        assert st_opt == 204
        assert "access-control-allow-origin" not in hdrs_evil_opt

        # 2. `/canvas` requires tenant auth (401 without key, 200 with valid key)
        st_noauth, _, _ = _http_call(f"{base}/canvas")
        assert st_noauth == 401
        st_cv, _, cv_html = _http_call(f"{base}/canvas?api_key={tkey}")
        assert st_cv == 200 and "Toonflow 一键导入 MCP 配置" in cv_html.decode("utf-8")

        # 3. `POST /mcp` JSON-RPC `resources/list` & `resources/read` (`ui://skydive/campaign-canvas`)
        st_rl, _, rl_raw = _http_call(
            f"{base}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 1, "method": "resources/list"},
            headers=auth_h,
        )
        assert st_rl == 200
        res_list = json.loads(rl_raw)["result"]["resources"]
        assert any(r["uri"] == CANVAS_MCP_APP_URI for r in res_list)

        st_rr, _, rr_raw = _http_call(
            f"{base}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "resources/read", "params": {"uri": CANVAS_MCP_APP_URI}},
            headers=auth_h,
        )
        assert st_rr == 200
        contents = json.loads(rr_raw)["result"]["contents"]
        assert contents[0]["mimeType"] == "text/html;profile=mcp-app"
        assert "ten_cv" in contents[0]["text"]

        # 4. `POST /api/v1/canvas` `execute_canvas` with lead write-back
        store.upsert_lead(
            tenant_id="ten_cv",
            site="xiaohongshu.com",
            target_key="xhs/lead_99",
            title="求稳定小红书矩阵方案",
            intent_score=93,
        )
        st_ex, _, ex_raw = _http_call(
            f"{base}/api/v1/canvas",
            method="POST",
            body={
                "action": "execute_canvas",
                "canvas_graph": {
                    "dag_id": "cv_live",
                    "nodes": [
                        {"id": "a1", "type": "anchor", "position": {"x": 0, "y": 0}, "data": {"images": ["https://cdn.example.com/a.jpg"]}},
                        {
                            "id": "m1",
                            "type": "publishMatrix",
                            "position": {"x": 300, "y": 0},
                            "data": {
                                "targets": [
                                    {"profile": "tt_1", "site": "tiktok.com", "has_official_api": True, "region": "GLOBAL", "mediaUrl": "https://cdn.example.com/v.mp4"},
                                    {"profile": "xhs_1", "site": "xiaohongshu.com", "region": "CN", "mediaUrl": "https://cdn.example.com/v.mp4"},
                                ]
                            },
                        },
                    ],
                    "edges": [{"source": "a1", "target": "m1"}],
                },
            },
            headers=auth_h,
        )
        assert st_ex == 200
        ex_d = json.loads(ex_raw)
        assert ex_d["ok"] is True
        assert ex_d["execution"]["node_outputs"]["m1"]["api_direct_count"] == 1
        assert ex_d["execution"]["node_outputs"]["m1"]["browser_wave_count"] == 1
        wb_nodes = ex_d["xyflow_writeback"]["nodes"]
        assert any(n["type"] == "skydiveReceiptCard" for n in wb_nodes)
        assert any(n["type"] == "skydiveLeadCard" and n["data"]["intent_score"] == 93 for n in wb_nodes)
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()
