"""Bidirectional Open-Source Infinite Canvas & MCP App Bridge (`Toonflow` / `TapCanvas` / `@xyflow/react` / `Excalidraw`).

Eliminates custom infinite-canvas UI wheel-reinvention:
  1. License-audited catalog distinguishing `MIT`-safe SaaS embedding (`Toonflow`, `TapCanvas`,
     `DramaCanvas`, `@xyflow/react`, `Excalidraw`) from dual/commercial-restricted shells (`Jaaz`, `tldraw`).
  2. Strict schema-compliant one-click MCP server import generator (respecting `Toonflow`'s
     exact 12-field `importMcpServers` allowlist).
  3. Bidirectional graph projection between `@xyflow/react` v12 / `Toonflow` storyboards,
     `Excalidraw` v2 JSON, and `skydive-open`'s `CampaignFlowDAG` (with write-back receipt & lead cards).
  4. Zero-CDN interactive MCP App HTML viewer (`ui://skydive/campaign-canvas`) & `/canvas` console.
"""
from __future__ import annotations

import html
import json
from typing import Any

from .commander import (
    DAG_NODE_TYPES,
    _validate_external_media_url,
    validate_campaign_dag,
)

CANVAS_MCP_APP_URI = "ui://skydive/campaign-canvas"

CANVAS_ECOSYSTEM_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "toonflow",
        "repo": "HBAI-Ltd/Toonflow-app",
        "license": "MIT",
        "saas_embed_allowed": True,
        "external_mcp_client_allowed": True,
        "mcp_support": "built-in @toonflow/mcp client + 12-field importMcpServers",
        "role": "Primary MIT AI drama/storyboard infinite canvas shell with multi-tenant billing hooks",
    },
    {
        "id": "tapcanvas",
        "repo": "anymouschina/TapCanvas",
        "license": "MIT",
        "saas_embed_allowed": True,
        "external_mcp_client_allowed": True,
        "mcp_support": "@xyflow/react v12 node graph + dual pipeline view + Agent harness bridge",
        "role": "Lightweight MIT @xyflow/react v12 storyboard & commercial video canvas",
    },
    {
        "id": "dramacanvas",
        "repo": "echoD886/dramacanva",
        "license": "MIT",
        "saas_embed_allowed": True,
        "external_mcp_client_allowed": True,
        "mcp_support": "Companion dramacanvas-ai-filmmaking-mcp server + BYOK",
        "role": "Clean MIT React+TS storyboard & character-sheet infinite canvas",
    },
    {
        "id": "xyflow",
        "repo": "xyflow/xyflow",
        "license": "MIT",
        "saas_embed_allowed": True,
        "external_mcp_client_allowed": True,
        "mcp_support": "Standard @xyflow/react v12 {nodes, edges, position} graph protocol",
        "role": "Canonical MIT React Flow / Svelte Flow canvas primitive shared by TapCanvas",
    },
    {
        "id": "excalidraw",
        "repo": "excalidraw/excalidraw",
        "license": "MIT",
        "saas_embed_allowed": True,
        "external_mcp_client_allowed": True,
        "mcp_support": "Excalidraw v2 JSON elements & Excalidraw MCP diagrams",
        "role": "MIT lightweight whiteboard projection for strategy & flow handoffs",
    },
    {
        "id": "jaaz",
        "repo": "11cafe/jaaz",
        "license": "Dual (Community Personal / Paid Commercial)",
        "saas_embed_allowed": False,
        "external_mcp_client_allowed": True,
        "mcp_support": "External user-operated client calling skydive-open MCP",
        "role": "Restricted for SaaS embedding due to commercial dual-license; connect via MCP only",
    },
    {
        "id": "tldraw",
        "repo": "tldraw/tldraw",
        "license": "tldraw Commercial Production License",
        "saas_embed_allowed": False,
        "external_mcp_client_allowed": True,
        "mcp_support": "Official tldraw MCP App / SDK host",
        "role": "Commercial SDK license restricts unpurchased SaaS embedding; connect via MCP only",
    },
)

TOONFLOW_ALLOWED_MCP_FIELDS: frozenset[str] = frozenset({
    "id",
    "name",
    "type",
    "transport",
    "enabled",
    "disabled",
    "command",
    "args",
    "env",
    "cwd",
    "url",
    "headers",
})

_CANVAS_TYPE_TO_DAG: dict[str, str] = {
    "anchor_asset": "anchor_asset",
    "anchor": "anchor_asset",
    "imageanchor": "anchor_asset",
    "character": "anchor_asset",
    "product": "anchor_asset",
    "brandcard": "anchor_asset",
    "hotspot_scout": "hotspot_scout",
    "scout": "hotspot_scout",
    "trendscout": "hotspot_scout",
    "hotspot": "hotspot_scout",
    "creative_gen": "creative_gen",
    "storyboard": "creative_gen",
    "shot": "creative_gen",
    "videogen": "creative_gen",
    "imagegen": "creative_gen",
    "video": "creative_gen",
    "medianode": "creative_gen",
    "ab_test_gate": "ab_test_gate",
    "abgate": "ab_test_gate",
    "abtest": "ab_test_gate",
    "swarm_matrix": "swarm_matrix",
    "publish": "swarm_matrix",
    "publishmatrix": "swarm_matrix",
    "socialmatrix": "swarm_matrix",
    "skydiveswarm": "swarm_matrix",
    "engage_inbox": "engage_inbox",
    "inbox": "engage_inbox",
    "dmreply": "engage_inbox",
    "salesplaybook": "engage_inbox",
}


def generate_canvas_mcp_configs(
    base_url: str,
    *,
    api_key_placeholder: str = "<YOUR_TENANT_API_KEY>",
    python_cmd: str = "python",
) -> dict[str, Any]:
    """Generate copy-paste `mcpServers` JSON snippets strictly matching `Toonflow` & `TapCanvas` schemas."""
    base = (base_url or "http://127.0.0.1:8770").strip().rstrip("/")
    mcp_http_url = f"{base}/mcp"
    stdio_args = ["-m", "sky.mcp_server"]

    toonflow_http_entry = {
        "transport": "streamable-http",
        "url": mcp_http_url,
        "headers": {"Authorization": f"Bearer {api_key_placeholder}"},
        "enabled": True,
    }
    toonflow_stdio_entry = {
        "transport": "stdio",
        "command": python_cmd,
        "args": stdio_args,
        "env": {"SKY_TENANT_ID": "default"},
        "enabled": True,
    }
    # Assert Toonflow's strict 12-key importMcpServers contract at generation time
    assert set(toonflow_http_entry).issubset(TOONFLOW_ALLOWED_MCP_FIELDS)
    assert set(toonflow_stdio_entry).issubset(TOONFLOW_ALLOWED_MCP_FIELDS)

    return {
        "base_url": base,
        "mcp_endpoint": mcp_http_url,
        "canvas_app_resource_uri": CANVAS_MCP_APP_URI,
        "toonflow_http": {"mcpServers": {"skydive-open": toonflow_http_entry}},
        "toonflow_stdio": {"mcpServers": {"skydive-open": toonflow_stdio_entry}},
        "tapcanvas_cursor_claude_http": {
            "mcpServers": {
                "skydive-open": {
                    "type": "http",
                    "url": mcp_http_url,
                    "headers": {"Authorization": f"Bearer {api_key_placeholder}"},
                }
            }
        },
        "tapcanvas_cursor_claude_stdio": {
            "mcpServers": {
                "skydive-open": {
                    "type": "stdio",
                    "command": python_cmd,
                    "args": stdio_args,
                    "env": {"SKY_TENANT_ID": "default"},
                }
            }
        },
    }


def _extract_canvas_node_config(raw_type: str, data: dict[str, Any]) -> dict[str, Any]:
    """Normalize camelCase `@xyflow/react` / `Toonflow` node `data` fields into `CampaignFlowDAG` config."""
    cfg = dict(data)
    url_val = (
        cfg.pop("mediaUrl", None)
        or cfg.pop("videoUrl", None)
        or cfg.pop("imageUrl", None)
        or cfg.pop("assetUrl", None)
        or cfg.get("media_url")
    )
    if url_val is not None:
        cfg["media_url"] = str(url_val).strip()

    if "brandTerms" in cfg and "brand_terms" not in cfg:
        cfg["brand_terms"] = cfg.pop("brandTerms")
    if "bannedTerms" in cfg and "banned_terms" not in cfg:
        cfg["banned_terms"] = cfg.pop("bannedTerms")
    if "voiceCard" in cfg and "voice_card" not in cfg:
        cfg["voice_card"] = cfg.pop("voiceCard")
    if "anchorImageUrl" in cfg and "anchor_image_url" not in cfg:
        cfg["anchor_image_url"] = cfg.pop("anchorImageUrl")
    if "scaleMode" in cfg and "scale_mode" not in cfg:
        cfg["scale_mode"] = cfg.pop("scaleMode")
    if "targetKeywords" in cfg and "target_keywords" not in cfg:
        cfg["target_keywords"] = cfg.pop("targetKeywords")
    if "negativeTerms" in cfg and "negative_terms" not in cfg:
        cfg["negative_terms"] = cfg.pop("negativeTerms")
    if "minIntentScore" in cfg and "min_intent_score" not in cfg:
        cfg["min_intent_score"] = cfg.pop("minIntentScore")
    if "promoAllowed" in cfg and "promo_allowed" not in cfg:
        cfg["promo_allowed"] = cfg.pop("promoAllowed")
    if "brandMd" in cfg and "brand_md" not in cfg:
        cfg["brand_md"] = cfg.pop("brandMd")

    if raw_type in ("anchor", "imageanchor", "character", "product", "brandcard"):
        if "assets" not in cfg:
            assets: list[str] = []
            if cfg.get("media_url"):
                assets.append(str(cfg["media_url"]))
            if isinstance(cfg.get("images"), list):
                assets.extend(str(x) for x in cfg["images"] if str(x or "").strip())
            cfg["assets"] = assets

    if raw_type in ("creative_gen", "storyboard", "shot", "videogen", "imagegen", "video", "medianode"):
        if cfg.get("media_url"):
            _validate_external_media_url(str(cfg["media_url"]), resolve_dns=False)
        if cfg.get("anchor_image_url"):
            _validate_external_media_url(str(cfg["anchor_image_url"]), resolve_dns=False)

    if raw_type in ("swarm_matrix", "publish", "publishmatrix", "socialmatrix", "skydiveswarm"):
        targets = cfg.get("targets")
        if isinstance(targets, list):
            for t in targets:
                if isinstance(t, dict):
                    t_url = t.get("media_url") or t.get("mediaUrl") or t.get("videoUrl")
                    if t_url:
                        t["media_url"] = str(t_url).strip()
                        _validate_external_media_url(t["media_url"], resolve_dns=False)
    return cfg


def canvas_graph_to_campaign_dag(
    canvas_graph: dict[str, Any],
    *,
    tenant_id: str = "default",
    auto_rewrite_same_platform_scale: bool = False,
) -> dict[str, Any]:
    """Translate a `@xyflow/react` v12 (`TapCanvas`) / `Toonflow` graph into a validated `CampaignFlowDAG`."""
    if not isinstance(canvas_graph, dict):
        raise ValueError("canvas_graph must be a dict")
    raw_nodes = canvas_graph.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise ValueError("canvas_graph.nodes must be a non-empty list")

    norm_nodes: list[dict[str, Any]] = []
    for idx, node in enumerate(raw_nodes):
        if not isinstance(node, dict):
            raise ValueError(f"canvas_graph.nodes[{idx}] must be a dict")
        nid = str(node.get("id") or f"node_{idx + 1}").strip()
        raw_t = str(node.get("type") or node.get("kind") or "").strip().lower()
        data_obj = node.get("data") if isinstance(node.get("data"), dict) else {}
        if not raw_t and isinstance(data_obj.get("nodeType"), str):
            raw_t = data_obj["nodeType"].strip().lower()
        dag_type = _CANVAS_TYPE_TO_DAG.get(raw_t)
        if dag_type is None or dag_type not in DAG_NODE_TYPES:
            raise ValueError(f"unsupported canvas node type {raw_t!r} on node {nid!r}")

        merged_raw = dict(data_obj)
        if isinstance(node.get("config"), dict):
            merged_raw.update(node["config"])
        cfg = _extract_canvas_node_config(raw_t, merged_raw)

        out_node: dict[str, Any] = {
            "id": nid,
            "type": dag_type,
            "position": node.get("position") or {"x": float(idx * 280), "y": 0.0},
            "config": cfg,
        }
        if node.get("inputs") is not None:
            out_node["inputs"] = list(node["inputs"])
        norm_nodes.append(out_node)

    norm_edges: list[dict[str, str]] = []
    for idx, edge in enumerate(canvas_graph.get("edges") or []):
        if not isinstance(edge, dict):
            raise ValueError(f"canvas_graph.edges[{idx}] must be a dict")
        src = str(edge.get("source") or edge.get("from") or "").strip()
        dst = str(edge.get("target") or edge.get("to") or "").strip()
        if src and dst:
            norm_edges.append({"source": src, "target": dst})

    dag_payload = {
        "dag_id": str(canvas_graph.get("dag_id") or canvas_graph.get("id") or "canvas-dag").strip(),
        "tenant_id": str(tenant_id or "default").strip() or "default",
        "site": str(canvas_graph.get("site") or "").strip(),
        "nodes": norm_nodes,
        "edges": norm_edges,
    }
    return validate_campaign_dag(
        dag_payload,
        auto_rewrite_same_platform_scale=auto_rewrite_same_platform_scale,
    )


def campaign_dag_to_xyflow_graph(
    dag: dict[str, Any],
    *,
    execution_result: dict[str, Any] | None = None,
    leads: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Project a `CampaignFlowDAG` (+ execution receipts & leads) into `@xyflow/react` v12 `{nodes, edges}`."""
    nodes_out: list[dict[str, Any]] = []
    edges_out: list[dict[str, Any]] = []
    node_outputs = (execution_result or {}).get("node_outputs") or {}

    max_x = 0.0
    last_matrix_id = ""
    last_scout_id = ""
    for idx, node in enumerate(dag.get("nodes") or []):
        nid = str(node.get("id") or f"n_{idx}")
        ntype = str(node.get("type") or "anchor_asset")
        pos = dict(node.get("position") or {"x": float(idx * 280), "y": 0.0})
        max_x = max(max_x, float(pos.get("x", 0.0)))
        if ntype == "swarm_matrix":
            last_matrix_id = nid
        if ntype == "hotspot_scout":
            last_scout_id = nid
        data_out: dict[str, Any] = {
            "label": f"{ntype}:{nid}",
            "nodeType": ntype,
            **dict(node.get("config") or {}),
        }
        if nid in node_outputs:
            data_out["status"] = "done"
            data_out["output"] = node_outputs[nid]
        nodes_out.append({
            "id": nid,
            "type": ntype,
            "position": {"x": float(pos.get("x", 0.0)), "y": float(pos.get("y", 0.0))},
            "data": data_out,
        })

    for idx, edge in enumerate(dag.get("edges") or []):
        src = str(edge.get("source") or edge.get("from") or "").strip()
        dst = str(edge.get("target") or edge.get("to") or "").strip()
        if src and dst:
            edges_out.append({"id": str(edge.get("id") or f"e_{idx}_{src}_{dst}"), "source": src, "target": dst})

    anchor_src = last_matrix_id or last_scout_id or (nodes_out[-1]["id"] if nodes_out else "")
    writeback_x = max_x + 320.0
    card_y = 0.0

    for nid, out_obj in node_outputs.items():
        if not isinstance(out_obj, dict) or ("api_direct_count" not in out_obj and "browser_wave_count" not in out_obj):
            continue
        rid = f"receipt_{nid}"
        nodes_out.append({
            "id": rid,
            "type": "skydiveReceiptCard",
            "position": {"x": writeback_x, "y": card_y},
            "data": {
                "label": f"分发回执 · {nid}",
                "api_direct_count": int(out_obj.get("api_direct_count") or 0),
                "browser_wave_count": int(out_obj.get("browser_wave_count") or 0),
                "server_video_retention_mb": 0,
                "dispatched": list(out_obj.get("dispatched") or []),
            },
        })
        edges_out.append({"id": f"e_{nid}_{rid}", "source": nid, "target": rid})
        card_y += 150.0

    for idx, ld in enumerate(list(leads or [])[:8]):
        lid = f"lead_{ld.get('id') or idx}"
        nodes_out.append({
            "id": lid,
            "type": "skydiveLeadCard",
            "position": {"x": writeback_x, "y": card_y},
            "data": {
                "label": str(ld.get("title") or ld.get("target_key") or "高意向线索")[:80],
                "site": str(ld.get("site") or ""),
                "intent_score": int(ld.get("intent_score") or 0),
                "target_key": str(ld.get("target_key") or ""),
                "stage": str(ld.get("stage") or "new"),
            },
        })
        if anchor_src:
            edges_out.append({"id": f"e_{anchor_src}_{lid}", "source": anchor_src, "target": lid})
        card_y += 140.0

    return {
        "dag_id": str(dag.get("dag_id") or "canvas-dag"),
        "nodes": nodes_out,
        "edges": edges_out,
    }


def campaign_dag_to_excalidraw(
    dag: dict[str, Any],
    *,
    execution_result: dict[str, Any] | None = None,
    leads: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Project a `CampaignFlowDAG` (via xyflow write-back) into valid Excalidraw v2 JSON elements."""
    xy = campaign_dag_to_xyflow_graph(dag, execution_result=execution_result, leads=leads)
    elements: list[dict[str, Any]] = []
    pos_by_id: dict[str, tuple[float, float]] = {}

    for node in xy["nodes"]:
        nid = str(node["id"])
        px = float((node.get("position") or {}).get("x", 0.0))
        py = float((node.get("position") or {}).get("y", 0.0))
        w, h = 220.0, 88.0
        pos_by_id[nid] = (px, py)
        data = node.get("data") or {}
        title = str(data.get("label") or nid)[:48]
        sub = ""
        if node.get("type") == "skydiveReceiptCard":
            sub = f"\nAPI直传:{data.get('api_direct_count', 0)} | 浏览器:{data.get('browser_wave_count', 0)} | 0MB"
        elif node.get("type") == "skydiveLeadCard":
            sub = f"\n{data.get('site', '')} · 意向 {data.get('intent_score', 0)}"
        elements.append({
            "id": f"rect_{nid}",
            "type": "rectangle",
            "x": px,
            "y": py,
            "width": w,
            "height": h,
            "strokeColor": "#1e293b",
            "backgroundColor": "#f8fafc",
            "fillStyle": "solid",
        })
        elements.append({
            "id": f"txt_{nid}",
            "type": "text",
            "x": px + 12.0,
            "y": py + 14.0,
            "width": w - 24.0,
            "height": h - 24.0,
            "text": f"{title}{sub}",
            "fontSize": 14,
            "fontFamily": 1,
        })

    for edge in xy["edges"]:
        src = str(edge["source"])
        dst = str(edge["target"])
        if src not in pos_by_id or dst not in pos_by_id:
            continue
        sx, sy = pos_by_id[src]
        dx, dy = pos_by_id[dst]
        elements.append({
            "id": f"arrow_{edge['id']}",
            "type": "arrow",
            "x": sx + 220.0,
            "y": sy + 44.0,
            "width": max(20.0, dx - (sx + 220.0)),
            "height": dy - sy,
            "points": [[0.0, 0.0], [dx - (sx + 220.0), dy - sy]],
        })

    return {
        "type": "excalidraw",
        "version": 2,
        "source": "skydive-open",
        "elements": elements,
    }


def _safe_inline_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2).replace("</", "<\\/")


def render_canvas_mcp_app_html(snapshot: dict[str, Any]) -> str:
    """Render zero-CDN interactive pan/zoom MCP App & open-source canvas bridge view."""
    raw_tid = str(snapshot.get("tenant_id") or "default")
    tenant_id = html.escape(raw_tid)
    ws_label = "默认工作区" if raw_tid == "default" else f"租户 {tenant_id}"
    configs = dict(snapshot.get("configs") or {})
    catalog = list(snapshot.get("catalog") or CANVAS_ECOSYSTEM_CATALOG)
    sample_xy = dict(snapshot.get("sample_xyflow") or {
        "dag_id": "global-cn-storyboard",
        "nodes": [
            {"id": "n1", "type": "character", "position": {"x": 20, "y": 40}, "data": {"label": "主播锚定图", "mediaUrl": "https://cdn.example.com/anchor.jpg"}},
            {"id": "n2", "type": "videoGen", "position": {"x": 300, "y": 40}, "data": {"label": "分镜剪辑", "mediaUrl": "https://cdn.example.com/cut.mp4"}},
            {"id": "n3", "type": "publishMatrix", "position": {"x": 580, "y": 40}, "data": {"label": "全球+国内矩阵", "targets": [{"profile": "tt_1", "site": "tiktok.com", "has_official_api": True, "region": "GLOBAL", "mediaUrl": "https://cdn.example.com/cut.mp4"}, {"profile": "xhs_1", "site": "xiaohongshu.com", "region": "CN", "mediaUrl": "https://cdn.example.com/cut.mp4"}]}},
        ],
        "edges": [{"source": "n1", "target": "n2"}, {"source": "n2", "target": "n3"}],
    })

    _ROLE_ZH = {
        "toonflow": "MIT 开源 AI 分镜/漫剧无限画布，支持多租户计费与直连 MCP",
        "tapcanvas": "轻量 MIT @xyflow/react v12 分镜与商业视频工作流画布",
        "dramacanvas": "清爽 MIT React+TS 分镜与角色设定无限画布",
        "xyflow": "标准 MIT React Flow / Svelte Flow 节点图协议底座",
        "excalidraw": "MIT 轻量白板投影，适合策略与流程交接",
        "jaaz": "双许可（商业嵌入受限），仅建议通过外部客户端调用 MCP",
        "tldraw": "商业生产许可（嵌入受限），仅建议通过外部客户端调用 MCP",
    }
    cat_rows = []
    for item in catalog:
        allowed = bool(item.get("saas_embed_allowed"))
        badge = "MIT 可嵌商用 + MCP" if allowed else "仅限外部客户端 MCP"
        badge_cls = "badge badge-ok" if allowed else "badge badge-warn"
        role_txt = _ROLE_ZH.get(str(item.get("id", "")), str(item.get("role", "")))
        cat_rows.append(
            f"<tr><td class=\"mono\">{html.escape(str(item.get('repo', '')))}</td>"
            f"<td>{html.escape(str(item.get('license', '')))}</td>"
            f"<td><span class=\"{badge_cls}\">{badge}</span></td>"
            f"<td>{html.escape(role_txt)}</td></tr>"
        )
    cat_html = "\n".join(cat_rows)
    toonflow_cfg_json = _safe_inline_json(configs.get("toonflow_http") or {}).replace("<YOUR_TENANT_API_KEY>", "<你的访问密钥>")
    tapcanvas_cfg_json = _safe_inline_json(configs.get("tapcanvas_cursor_claude_http") or {}).replace("<YOUR_TENANT_API_KEY>", "<你的访问密钥>")
    sample_graph_json = _safe_inline_json(sample_xy)

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Crect width='24' height='24' rx='6' fill='%23121215'/%3E%3Cpath d='M12 5 6 9.5l6 4.5 6-4.5L12 5Zm-6 9.5 6 4.5 6-4.5' fill='none' stroke='%23f9f8f5' stroke-width='1.7' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E">
  <title>Skydive · 无限画布直连桥 ({ws_label})</title>
  <style>
    :root {{
      --bg-l: #f9f8f5; --bg-d: #0b0b0e;
      --surf-l: #ffffff; --surf-d: #131317;
      --sub-l: #f2f1ec; --sub-d: #1a1a20;
      --line-l: rgba(18,18,21,0.08); --line-d: rgba(255,255,255,0.085);
      --line-s-l: rgba(18,18,21,0.16); --line-s-d: rgba(255,255,255,0.16);
      --ink-l: #121215; --ink-d: #f4f4f7;
      --muted-l: #5a5a62; --muted-d: #9c9ca6;
      --cta-l: #121215; --cta-d: #f4f4f7;
      --cta-fg-l: #f9f8f5; --cta-fg-d: #0b0b0e;
      --dot-l: rgba(18,18,21,0.075); --dot-d: rgba(255,255,255,0.075);
      --bg: var(--bg-l); --surf: var(--surf-l); --sub: var(--sub-l);
      --line: var(--line-l); --line-s: var(--line-s-l);
      --ink: var(--ink-l); --muted: var(--muted-l);
      --cta: var(--cta-l); --cta-fg: var(--cta-fg-l); --dot: var(--dot-l);
      --ok-bg-l: #e7f4ec; --ok-fg-l: #146c3a; --ok-bg-d: rgba(52,211,153,0.12); --ok-fg-d: #4ade80;
      --warn-bg-l: #fbf1df; --warn-fg-l: #935306; --warn-bg-d: rgba(251,191,36,0.12); --warn-fg-d: #fbbf24;
      --ok-bg: var(--ok-bg-l); --ok-fg: var(--ok-fg-l); --warn-bg: var(--warn-bg-l); --warn-fg: var(--warn-fg-l);
      color-scheme: light dark;
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Inter", "PingFang SC", "Hiragino Sans GB", "Segoe UI", sans-serif;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: var(--bg-d); --surf: var(--surf-d); --sub: var(--sub-d);
        --line: var(--line-d); --line-s: var(--line-s-d);
        --ink: var(--ink-d); --muted: var(--muted-d);
        --cta: var(--cta-d); --cta-fg: var(--cta-fg-d); --dot: var(--dot-d);
        --ok-bg: var(--ok-bg-d); --ok-fg: var(--ok-fg-d); --warn-bg: var(--warn-bg-d); --warn-fg: var(--warn-fg-d);
      }}
    }}
    @supports (color: light-dark(white, black)) {{
      :root {{
        --bg: light-dark(var(--bg-l), var(--bg-d));
        --surf: light-dark(var(--surf-l), var(--surf-d));
        --sub: light-dark(var(--sub-l), var(--sub-d));
        --line: light-dark(var(--line-l), var(--line-d));
        --line-s: light-dark(var(--line-s-l), var(--line-s-d));
        --ink: light-dark(var(--ink-l), var(--ink-d));
        --muted: light-dark(var(--muted-l), var(--muted-d));
        --cta: light-dark(var(--cta-l), var(--cta-d));
        --cta-fg: light-dark(var(--cta-fg-l), var(--cta-fg-d));
        --dot: light-dark(var(--dot-l), var(--dot-d));
        --ok-bg: light-dark(var(--ok-bg-l), var(--ok-bg-d));
        --ok-fg: light-dark(var(--ok-fg-l), var(--ok-fg-d));
        --warn-bg: light-dark(var(--warn-bg-l), var(--warn-bg-d));
        --warn-fg: light-dark(var(--warn-fg-l), var(--warn-fg-d));
      }}
    }}
    html[data-theme="light"] {{
      --bg: var(--bg-l); --surf: var(--surf-l); --sub: var(--sub-l);
      --line: var(--line-l); --line-s: var(--line-s-l);
      --ink: var(--ink-l); --muted: var(--muted-l);
      --cta: var(--cta-l); --cta-fg: var(--cta-fg-l); --dot: var(--dot-l);
      --ok-bg: var(--ok-bg-l); --ok-fg: var(--ok-fg-l); --warn-bg: var(--warn-bg-l); --warn-fg: var(--warn-fg-l);
      color-scheme: light;
    }}
    html[data-theme="dark"] {{
      --bg: var(--bg-d); --surf: var(--surf-d); --sub: var(--sub-d);
      --line: var(--line-d); --line-s: var(--line-s-d);
      --ink: var(--ink-d); --muted: var(--muted-d);
      --cta: var(--cta-d); --cta-fg: var(--cta-fg-d); --dot: var(--dot-d);
      --ok-bg: var(--ok-bg-d); --ok-fg: var(--ok-fg-d); --warn-bg: var(--warn-bg-d); --warn-fg: var(--warn-fg-d);
      color-scheme: dark;
    }}
    *, *::before, *::after {{ box-sizing: border-box; }}
    body {{ margin: 0; background: var(--bg); color: var(--ink); font-size: 14px; line-height: 1.55; -webkit-font-smoothing: antialiased; }}
    .wrap {{ max-width: 1180px; margin: 0 auto; padding: 24px 20px 48px; }}
    .hdr {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 14px; margin-bottom: 20px; padding-bottom: 18px; border-bottom: 1px solid var(--line); }}
    .hdr-l {{ display: flex; flex-wrap: wrap; align-items: center; gap: 14px; }}
    .hdr-title {{ margin: 0; font-size: 19px; line-height: 1.35; font-weight: 600; letter-spacing: -0.02em; }}
    .hdr-sub {{ margin: 3px 0 0; font-size: 12.5px; line-height: 1.45; color: var(--muted); }}
    .theme-btn {{ width: 32px; height: 32px; padding: 0; border-radius: 999px; border: 1px solid var(--line-s); background: var(--surf); color: var(--muted); display: inline-flex; align-items: center; justify-content: center; cursor: pointer; }}
    .theme-btn:hover {{ background: var(--sub); color: var(--ink); opacity: 1; }}
    .back-link {{ display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 12px 0 9px; border-radius: 999px; border: 1px solid var(--line-s); background: var(--surf); color: var(--muted); font-size: 13px; font-weight: 500; text-decoration: none; white-space: nowrap; transition: background 140ms ease, color 140ms ease; }}
    .back-link:hover {{ background: var(--sub); color: var(--ink); }}
    .mono, .num {{ font-family: ui-monospace, "SF Mono", Menlo, Consolas, monospace; font-variant-numeric: tabular-nums; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 14px; margin-bottom: 16px; }}
    .card {{ background: var(--surf); border: 1px solid var(--line); border-radius: 16px; padding: 18px 20px; }}
    .viewport {{ position: relative; height: 296px; overflow: hidden; background-color: var(--surf); background-image: radial-gradient(circle, var(--dot) 1px, transparent 1px); background-size: 20px 20px; border: 1px solid var(--line); border-radius: 18px; margin-bottom: 16px; cursor: grab; }}
    .viewport:active {{ cursor: grabbing; }}
    .vp-controls {{ position: absolute; right: 12px; bottom: 12px; z-index: 4; display: inline-flex; align-items: center; gap: 4px; padding: 4px; border-radius: 999px; border: 1px solid var(--line-s); background: color-mix(in srgb, var(--surf) 82%, transparent); backdrop-filter: blur(12px); }}
    .vp-controls button {{ height: 28px; padding: 0 11px; font-size: 12px; border-color: transparent; background: transparent; color: var(--ink); }}
    .vp-controls button:hover {{ background: var(--sub); }}
    .stage {{ transform-origin: 0 0; position: absolute; inset: 0; }}
    .toolbar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
    button {{ height: 34px; padding: 0 14px; border-radius: 999px; border: 1px solid transparent; background: var(--cta); color: var(--cta-fg); cursor: pointer; font: inherit; font-size: 13px; font-weight: 500; transition: opacity 140ms ease, background 140ms ease; }}
    button:hover {{ opacity: 0.88; }}
    button.sec {{ background: var(--surf); color: var(--ink); border-color: var(--line-s); }}
    button.sec:hover {{ background: var(--sub); opacity: 1; }}
    pre, textarea {{ width: 100%; padding: 12px 14px; border-radius: 12px; border: 1px solid var(--line); background: var(--sub); color: var(--ink); font-size: 12px; overflow: auto; margin: 0; }}
    textarea:focus {{ outline: 2px solid var(--ink); outline-offset: 1px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--line); }}
    th {{ color: var(--muted); font-weight: 500; font-size: 12px; }}
    .badge {{ display: inline-block; padding: 2px 9px; border-radius: 999px; border: 1px solid var(--line-s); background: var(--sub); color: var(--ink); font-size: 11.5px; font-weight: 500; white-space: nowrap; }}
    .badge-ok {{ background: var(--ok-bg); color: var(--ok-fg); border-color: transparent; }}
    .badge-warn {{ background: var(--warn-bg); color: var(--warn-fg); border-color: transparent; }}
    .table-scroll {{ overflow-x: auto; }}
  </style>
  <script>try{{const t=localStorage.getItem('sky_muse_theme');if(t==='dark'||t==='light')document.documentElement.setAttribute('data-theme',t);}}catch(_e){{}}</script>
</head>
<body>
  <main class="wrap">
    <header class="hdr">
      <div class="hdr-l">
        <a href="/" class="back-link">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 18-6-6 6-6"/></svg>
          返回工作台
        </a>
        <div>
          <h1 class="hdr-title">无限画布直连桥</h1>
          <p class="hdr-sub">{ws_label} · 直接对接 Toonflow / TapCanvas / @xyflow/react / Excalidraw</p>
        </div>
      </div>
      <div class="toolbar">
        <button type="button" onclick="dryRunSample()">预检导入画布图</button>
        <a href="/console" class="back-link">运行概览</a>
        <button type="button" class="theme-btn" id="cv-theme-btn" onclick="toggleCanvasTheme()" title="切换外观" aria-label="切换外观">
          <svg id="cv-theme-ico" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
        </button>
      </div>
    </header>

    <section class="viewport" id="vp" tabindex="0" aria-label="战役与分镜交互画布预览">
      <svg id="canvas-svg" width="1600" height="700" class="stage"></svg>
      <div class="vp-controls" role="group" aria-label="画布视角控制">
        <button type="button" onclick="zoomCanvas(0.87)" title="缩小">−</button>
        <button type="button" onclick="resetCanvas()" title="重置视角">重置</button>
        <button type="button" onclick="zoomCanvas(1.15)" title="放大">+</button>
      </div>
    </section>

    <section class="grid">
      <article class="card">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;">
          <h2 style="margin:0;font-size:15px;">Toonflow 一键导入 MCP 配置</h2>
          <button type="button" class="sec" style="height:26px;padding:0 10px;font-size:12px;" onclick="copyPre('cfg-toonflow', this)">复制</button>
        </div>
        <pre id="cfg-toonflow" class="mono">{html.escape(toonflow_cfg_json)}</pre>
      </article>
      <article class="card">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;">
          <h2 style="margin:0;font-size:15px;">TapCanvas / Cursor / Claude 配置</h2>
          <button type="button" class="sec" style="height:26px;padding:0 10px;font-size:12px;" onclick="copyPre('cfg-tapcanvas', this)">复制</button>
        </div>
        <pre id="cfg-tapcanvas" class="mono">{html.escape(tapcanvas_cfg_json)}</pre>
      </article>
    </section>

    <section class="card" style="margin-bottom:16px;">
      <h2 style="margin:0 0 10px;font-size:14.5px;font-weight:600;">开源协议审计清单（避开双许可陷阱）</h2>
      <div class="table-scroll">
        <table>
          <thead><tr><th>项目仓库</th><th>开源协议</th><th>商用策略</th><th>对接定位</th></tr></thead>
          <tbody>{cat_html}</tbody>
        </table>
      </div>
    </section>

    <section class="card">
      <h2 style="margin:0 0 8px;font-size:15px;">实时 @xyflow/react JSON 映射沙盒</h2>
      <textarea id="graph-json" rows="12" style="min-height:220px;" class="mono">{html.escape(sample_graph_json)}</textarea>
      <pre id="bridge-out" class="mono" style="margin-top:8px;">点击「预检导入画布图」查看路由结果…</pre>
    </section>
  </main>
  <script>
    const sample = {sample_graph_json};
    let currentGraph = sample;
    let scale = 1, tx = 16, ty = 16, dragging = false, sx = 0, sy = 0;
    const vp = document.getElementById('vp');
    const svg = document.getElementById('canvas-svg');
    function applyTf() {{ if (svg) svg.style.transform = `translate(${{tx}}px, ${{ty}}px) scale(${{scale}})`; }}
    function zoomCanvas(f) {{ scale = Math.max(0.4, Math.min(2.4, scale * f)); applyTf(); }}
    function resetCanvas() {{
      const nodes = (currentGraph && Array.isArray(currentGraph.nodes)) ? currentGraph.nodes : [];
      if (!vp || !nodes.length) {{ scale = 1; tx = 16; ty = 16; applyTf(); return; }}
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      nodes.forEach(n => {{
        const x = Number(n.position?.x || 0), y = Number(n.position?.y || 0);
        if (x < minX) minX = x;
        if (y < minY) minY = y;
        if (x + 216 > maxX) maxX = x + 216;
        if (y + 84 > maxY) maxY = y + 84;
      }});
      const gw = Math.max(1, maxX - minX), gh = Math.max(1, maxY - minY);
      const vw = vp.clientWidth || 1000, vh = vp.clientHeight || 296;
      const pad = 36;
      scale = Math.max(0.5, Math.min(1.0, (vw - pad * 2) / gw, (vh - pad * 2) / gh));
      tx = Math.round((vw - gw * scale) / 2 - minX * scale);
      ty = Math.round((vh - gh * scale) / 2 - minY * scale);
      applyTf();
    }}
    const NODE_TYPE_ZH = {{
      character: '角色锚定',
      anchor_asset: '资产锚定',
      anchor: '资产锚定',
      imageanchor: '图像锚定',
      product: '商品锚定',
      brandcard: '品牌卡',
      hotspot_scout: '热点侦察',
      scout: '热点侦察',
      trendscout: '趋势侦察',
      creative_gen: '创意生成',
      storyboard: '分镜脚本',
      shot: '分镜镜头',
      videogen: '视频生成',
      imagegen: '图像生成',
      video: '视频生成',
      ab_test_gate: '对比筛选',
      abgate: '对比筛选',
      swarm_matrix: '矩阵发布',
      publish: '多端分发',
      publishmatrix: '多端分发',
      socialmatrix: '社媒矩阵',
      engage_inbox: '私信接待',
      dmreply: '私信回复',
      skydiveReceiptCard: '分发回执',
      skydiveLeadCard: '意向线索',
    }};
    function humanNodeType(raw) {{
      const s = String(raw || '').trim();
      return NODE_TYPE_ZH[s] || NODE_TYPE_ZH[s.toLowerCase()] || s;
    }}
    function copyPre(id, btn) {{
      const el = document.getElementById(id);
      if (!el || !navigator.clipboard) return;
      navigator.clipboard.writeText(el.textContent || '').then(() => {{
        const orig = btn.textContent;
        btn.textContent = '已复制';
        setTimeout(() => {{ btn.textContent = orig; }}, 1400);
      }}).catch(() => {{}});
    }}
    function toggleCanvasTheme() {{
      const root = document.documentElement;
      const cur = root.getAttribute('data-theme') || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
      const next = cur === 'dark' ? 'light' : 'dark';
      root.setAttribute('data-theme', next);
      try {{ localStorage.setItem('sky_muse_theme', next); }} catch (_e) {{}}
      syncThemeIcon(next);
      renderGraph(currentGraph);
    }}
    function syncThemeIcon(eff) {{
      const ico = document.getElementById('cv-theme-ico');
      if (!ico) return;
      ico.innerHTML = eff === 'dark'
        ? '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/>'
        : '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>';
    }}
    function renderGraph(g) {{
      if (!svg) return;
      currentGraph = g || sample;
      const byId = {{}};
      (g.nodes || []).forEach(n => byId[n.id] = n);
      const isDark = document.documentElement.getAttribute('data-theme') === 'dark' ||
        (!document.documentElement.getAttribute('data-theme') && window.matchMedia('(prefers-color-scheme: dark)').matches);
      const edgeC = isDark ? '#52525b' : '#a1a1aa';
      const fillC = isDark ? '#1a1a20' : '#ffffff';
      const strokeC = isDark ? 'rgba(255,255,255,0.16)' : 'rgba(18,18,21,0.14)';
      const shadowOp = isDark ? '0.28' : '0.06';
      const tpC = isDark ? '#9c9ca6' : '#5a5a62';
      const lblC = isDark ? '#f4f4f7' : '#121215';
      let out = `<defs><filter id="node-shadow" x="-12%" y="-16%" width="124%" height="140%"><feDropShadow dx="0" dy="2" stdDeviation="3" flood-color="#000000" flood-opacity="${{shadowOp}}"/></filter></defs>`;
      (g.edges || []).forEach(e => {{
        const a = byId[e.source], b = byId[e.target];
        if (!a || !b) return;
        const x1 = (a.position?.x || 0) + 216, y1 = (a.position?.y || 0) + 42;
        const x2 = (b.position?.x || 0), y2 = (b.position?.y || 0) + 42;
        const mx = (x1 + x2) / 2;
        out += `<path d="M${{x1}},${{y1}} C${{mx}},${{y1}} ${{mx}},${{y2}} ${{x2}},${{y2}}" fill="none" stroke="${{edgeC}}" stroke-width="1.5" />`;
      }});
      (g.nodes || []).forEach(n => {{
        const x = n.position?.x || 0, y = n.position?.y || 0;
        const lbl = String(n.data?.label || n.id || '').replace(/[<>&]/g, '');
        const tp = humanNodeType(n.type || '').replace(/[<>&]/g, '');
        out += `<g transform="translate(${{x}},${{y}})"><rect width="216" height="84" rx="14" fill="${{fillC}}" stroke="${{strokeC}}" stroke-width="1" filter="url(#node-shadow)"/>` +
               `<text x="16" y="30" fill="${{tpC}}" font-size="11.5" font-weight="500">${{tp}}</text>` +
               `<text x="16" y="54" fill="${{lblC}}" font-size="13.5" font-weight="500">${{lbl.slice(0,22)}}</text></g>`;
      }});
      svg.innerHTML = out;
    }}
    async function dryRunSample() {{
      const outEl = document.getElementById('bridge-out');
      try {{
        const g = JSON.parse(document.getElementById('graph-json').value);
        renderGraph(g);
        resetCanvas();
        const key = new URLSearchParams(location.search).get('api_key') || '';
        const hdrs = {{'Content-Type': 'application/json', 'X-Sky-Workspace': '1'}};
        if (key) hdrs['Authorization'] = 'Bearer ' + key;
        const r = await fetch('/api/v1/canvas', {{method: 'POST', credentials: 'same-origin', headers: hdrs, body: JSON.stringify({{action: 'import_dag', canvas_graph: g}})}});
        const j = await r.json();
        outEl.textContent = JSON.stringify(j, null, 2);
      }} catch (err) {{
        if (outEl) outEl.textContent = String(err);
      }}
    }}
    if (vp) {{
      vp.addEventListener('pointerdown', e => {{ dragging = true; sx = e.clientX - tx; sy = e.clientY - ty; }});
      window.addEventListener('pointermove', e => {{ if (dragging) {{ tx = e.clientX - sx; ty = e.clientY - sy; applyTf(); }} }});
      window.addEventListener('pointerup', () => {{ dragging = false; }});
      vp.addEventListener('wheel', e => {{ e.preventDefault(); zoomCanvas(e.deltaY < 0 ? 1.08 : 0.92); }}, {{passive: false}});
      vp.addEventListener('keydown', e => {{
        if (e.key === '+' || e.key === '=') zoomCanvas(1.1);
        else if (e.key === '-') zoomCanvas(0.9);
        else if (e.key === '0') resetCanvas();
      }});
    }}
    syncThemeIcon(document.documentElement.getAttribute('data-theme') || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'));
    renderGraph(sample);
    resetCanvas();
    window.addEventListener('resize', resetCanvas);
  </script>
</body>
</html>"""
