"""Zero-Polling Task-Level MCP Server (JSON-RPC 2.0 over stdio AND Streamable HTTP `POST /mcp`).

Exposes 6 high-leverage tools to external agents (Claude Code, Claude Desktop, Cursor, DSH):
  1. `sky_profile_upsert`: create/update isolated browser identity, realistic viewport, proxy, engine (`chromium`|`camoufox`)
  2. `sky_media_stage`: stage video/image bytes or local file into the profile's private `/workspace/media/` vault
  3. `sky_dispatch`: 1-sentence dispatch across 1..N profiles (`on_demand` or `pulse_24x7`) with inline `wait_seconds=25`
     fast-return so VSCR playbook hits return structured results in a single MCP tool call!
  4. `sky_task_wait`: server-side zero-Token blocking long-poll (waits up to 45s until `done` or `waiting_rescue`)
     cutting client LLM polling token burn by >90%!
  5. `sky_task_status`: instant status, persistent Task Sheet progress, verified result, and one-time `rescue_url`
  6. `sky_mission_control`: pause/resume/stop `pulse_24x7` circadian missions and inspect `usage_ledger` & playbooks
"""
from __future__ import annotations

import base64
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

import requests

from .campaign import plan_and_enqueue_campaign
from .canvas_bridge import (
    CANVAS_ECOSYSTEM_CATALOG,
    CANVAS_MCP_APP_URI,
    campaign_dag_to_excalidraw,
    campaign_dag_to_xyflow_graph,
    canvas_graph_to_campaign_dag,
    generate_canvas_mcp_configs,
    render_canvas_mcp_app_html,
)
from .checkin import scan_profile_cookie_expiry
from .commander import (
    CampaignFlowExecutor,
    CommanderBackend,
    LegionMandate,
    LegionToolbelt,
    rehearse_sales_playbook,
    score_buying_intent,
    validate_campaign_dag,
)
from .mailbox import validate_public_mailbox_host
from .media_router import DirectPlatformPublisher, pinned_public_stream_get
from .publish_engine import (
    compute_request_hash,
    default_slot_rules_for_site,
    list_platform_capabilities,
    preflight_publish_group,
    resolve_next_open_slots,
    run_publish_group_action,
    split_outlinks_to_self_reply,
    split_topics_from_body,
)


def _strip_mcp_tenant(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_mcp_tenant(v) for k, v in obj.items() if k != "tenant_id"}
    if isinstance(obj, list):
        return [_strip_mcp_tenant(v) for v in obj]
    return obj


def _to_compact_yaml(obj: Any, indent: int = 0) -> str:
    """Zero-dependency compact YAML serializer for token-lean MCP tool outputs."""
    pad = "  " * indent
    if obj is None:
        return "null"
    if isinstance(obj, bool):
        return "true" if obj else "false"
    if isinstance(obj, (int, float)):
        return str(obj)
    if isinstance(obj, str):
        if "\n" in obj or any(ch in obj for ch in (":", "#", "{", "}", "[", "]", ",")) or obj == "" or obj.strip() != obj:
            return json.dumps(obj, ensure_ascii=False)
        return obj
    if isinstance(obj, list):
        if not obj:
            return "[]"
        lines: list[str] = []
        for item in obj:
            if isinstance(item, (dict, list)) and item:
                sub = _to_compact_yaml(item, indent + 1)
                first, *rest = sub.splitlines()
                lines.append(f"{pad}- {first.lstrip()}")
                for ln in rest:
                    lines.append(ln)
            else:
                lines.append(f"{pad}- {_to_compact_yaml(item, indent + 1)}")
        return "\n".join(lines)
    if isinstance(obj, dict):
        if not obj:
            return "{}"
        lines = []
        for k, v in obj.items():
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{pad}{k}:\n{_to_compact_yaml(v, indent + 1)}")
            else:
                lines.append(f"{pad}{k}: {_to_compact_yaml(v, indent + 1)}")
        return "\n".join(lines)
    return json.dumps(str(obj), ensure_ascii=False)

_ORIG_MCP_REQUESTS_GET = requests.get
from .profiles import Profile, ProfileStore
from .rescue import normalize_public_base_url
from .scheduler import SkyServiceEngine
from .tasks import TaskStore
from .ui import render_rescue_html

PROTOCOL_VERSION = "2025-03-26"


def _opt_float(args: dict[str, Any], key: str, default: float) -> float:
    v = args.get(key)
    return default if v is None else float(v)


def _opt_int(args: dict[str, Any], key: str, default: int) -> int:
    v = args.get(key)
    return default if v is None else int(v)


def _stream_public_media_url(source_url: str, *, max_bytes: int = 150 * 1024 * 1024):
    """Stream media from a public HTTP(S) URL with per-hop DNS/IP SSRF validation and size cap."""
    cur_url = (source_url or "").strip()
    if not cur_url.startswith(("https://", "http://")):
        raise ValueError("`source_url` must start with https:// or http://")

    for _hop in range(4):
        pu = urlparse(cur_url)
        if (pu.scheme or "").lower() not in ("https", "http") or not pu.hostname:
            raise ValueError(f"invalid `source_url`: {cur_url!r}")
        port = pu.port or (443 if pu.scheme.lower() == "https" else 80)
        validate_public_mailbox_host(pu.hostname, port=port)
        if (
            requests.get is _ORIG_MCP_REQUESTS_GET
            and os.environ.get("SKY_ALLOW_PRIVATE_MAILBOX_HOSTS") != "1"
            and not any(os.environ.get(k) for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"))
        ):
            resp = pinned_public_stream_get(cur_url, timeout=30.0)
        else:
            resp = requests.get(cur_url, stream=True, timeout=30.0, allow_redirects=False)
        if 300 <= resp.status_code < 400 and resp.headers.get("Location"):
            nxt = urljoin(cur_url, resp.headers["Location"])
            resp.close()
            cur_url = nxt
            continue
        try:
            resp.raise_for_status()
            clen = resp.headers.get("Content-Length")
            if clen and clen.isdigit() and int(clen) > max_bytes:
                raise ValueError(f"remote media Content-Length ({clen}) exceeds {max_bytes} byte limit")
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    yield chunk
            return
        finally:
            resp.close()
    raise PermissionError("SSRF guard: too many HTTP redirects while fetching `source_url`")


def start_local_rescue_http_server(
    engine: SkyServiceEngine,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
) -> ThreadingHTTPServer:
    """Start a lightweight background HTTP daemon for `/rescue/<token>` during local `stdio` MCP sessions."""

    class _LocalRescueHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # noqa: D401
            pass

        def _send(self, code: int, body: bytes | str, ctype: str = "application/json; charset=utf-8") -> None:
            raw = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if raw:
                try:
                    self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def _json(self, code: int, payload: Any) -> None:
            self._send(code, json.dumps(payload, ensure_ascii=False))

        def do_GET(self) -> None:
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/api/health":
                return self._json(200, {"ok": True, "mode": "stdio_rescue_daemon"})
            if u.path.startswith("/rescue/"):
                raw_tok = u.path.split("/rescue/", 1)[1].strip("/")
                info = engine.rescue.inspect_shell(raw_tok)
                code = 200 if (info and info.get("usable")) else 410
                return self._send(code, render_rescue_html(raw_tok, info), "text/html; charset=utf-8")
            if u.path.startswith("/api/rescue/") and u.path.endswith("/frame"):
                raw_tok = u.path.split("/api/rescue/", 1)[1].rsplit("/frame", 1)[0].strip("/")
                nonce = (q.get("nonce") or [""])[0]
                try:
                    jpg = engine.rescue.grab_live_frame(raw_tok, nonce)
                    return self._send(200, jpg, "image/jpeg")
                except PermissionError as exc:
                    return self._json(403, {"error": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    return self._json(500, {"error": str(exc)})
            return self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            u = urlparse(self.path)
            if not u.path.startswith("/api/rescue/"):
                return self._json(404, {"error": "not found"})
            tail = u.path.split("/api/rescue/", 1)[1]
            if "/" not in tail:
                return self._json(404, {"error": "not found"})
            raw_tok, action = tail.rsplit("/", 1)
            raw_tok = raw_tok.strip("/")
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 2 * 1024 * 1024:
                    raise ValueError("rescue payload too large")
                body = json.loads(self.rfile.read(n).decode("utf-8")) if n > 0 else {}
                if action == "activate":
                    return self._json(200, engine.rescue.activate_stream(raw_tok))
                if action == "input":
                    nonce = str(body.get("nonce") or "")
                    return self._json(200, engine.rescue.send_input(raw_tok, nonce, body))
                if action == "complete":
                    act_mode = str(body.get("action") or "resume")
                    return self._json(200, engine.rescue.complete(raw_tok, action=act_mode))
            except PermissionError as exc:
                return self._json(403, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                return self._json(400, {"error": str(exc)})
            return self._json(404, {"error": "unknown rescue action"})

    srv = ThreadingHTTPServer((host, int(port)), _LocalRescueHandler)
    actual_port = int(srv.server_address[1])
    engine.rescue.base_url = normalize_public_base_url(
        f"http://{host}:{actual_port}", fallback_port=actual_port
    )
    threading.Thread(target=srv.serve_forever, name="sky-stdio-rescue-http", daemon=True).start()
    return srv

MCP_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "sky_profile_upsert",
        "description": (
            "Create or update a persistent anti-detect browser identity (Cookies, proxy, timezone, "
            "realistic resolution, and `chromium` or `camoufox` engine). Idle profiles consume 0 MB RAM."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile": {"type": "string", "description": "Profile identifier ([A-Za-z0-9_.-]{1,64})"},
                "proxy": {"type": "string", "description": "Optional http(s):// or socks5://[user:pass@]host:port"},
                "browser_engine": {"type": "string", "enum": ["chromium", "camoufox"], "default": "chromium"},
                "os_fingerprint": {
                    "type": "string",
                    "enum": ["macos", "windows", "linux"],
                    "description": "Engine-level desktop fingerprint spoofed inside Linux container (Camoufox)",
                },
                "mailbox_ref": {
                    "type": "string",
                    "description": "Optional host-side mailbox key registered via `sky_mailbox_upsert` (0 secrets in container)",
                },
                "credential_ref": {
                    "type": "string",
                    "description": "Optional host-side zero-knowledge credential/TOTP key registered via `sky_credential_upsert`",
                },
                "timezone_id": {"type": "string", "description": "IANA timezone (auto-aligned to proxy exit IP)"},
                "locale": {"type": "string", "default": "en-US"},
                "start_url": {"type": "string"},
                "privacy_mode": {"type": "string", "enum": ["full", "hash", "none"], "default": "hash"},
            },
            "required": ["profile"],
        },
    },
    {
        "name": "sky_media_stage",
        "description": "Stage an uploadable video/image into a profile's isolated `media/` directory, or list staged files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile": {"type": "string"},
                "filename": {"type": "string", "description": "Target filename inside /workspace/media/ (omit to list)"},
                "content_base64": {"type": "string", "description": "Base64-encoded file payload"},
                "source_url": {
                    "type": "string",
                    "description": "Public HTTP(S) URL streamed directly on host (SSRF-guarded, up to 150MB)",
                },
                "source_path": {"type": "string", "description": "Optional local path (stdio mode only)"},
            },
            "required": ["profile"],
        },
    },
    {
        "name": "sky_artifact_get",
        "description": (
            "List or retrieve files downloaded/exported by a task (`task_artifacts`), returning metadata and "
            "base64 payload (or `/api/v1/artifacts/<artifact_id>` download path for large exports)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string", "description": "Specific artifact ID (e.g. 'art_12_...')"},
                "task_id": {"type": "integer", "description": "List all artifacts produced by `task_id`"},
                "include_base64": {"type": "boolean", "default": True},
                "max_inline_bytes": {"type": "integer", "default": 10485760},
            },
        },
    },
    {
        "name": "sky_dispatch",
        "description": (
            "Dispatch a natural-language browser/desktop goal to one profile or a batch of profiles. "
            "In `on_demand` mode, waits inline up to `wait_seconds` (default 25s) so fast tasks return "
            "their verified structured result in ONE call without polling."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "Plain-language goal (include exact parameters in quotes)"},
                "profile": {"type": "string", "description": "Single profile name"},
                "profiles": {"type": "array", "items": {"type": "string"}, "description": "Batch matrix of profiles"},
                "targets": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Optional 1-to-1 heterogeneous campaign targets [{profile, params, mailbox_ref, ...}]",
                },
                "site": {"type": "string", "description": "Target domain e.g. x.com, reddit.com, xiaohongshu.com"},
                "mode": {"type": "string", "enum": ["on_demand", "pulse_24x7"], "default": "on_demand"},
                "planner": {"type": "string", "enum": ["auto", "scripted"], "default": "auto"},
                "result_schema": {"type": "object", "description": "Optional JSON schema for verified extraction"},
                "wait_seconds": {"type": "number", "default": 25.0, "description": "Inline wait (0..50s) before returning"},
                "interval_min_s": {"type": "integer", "default": 1500},
                "interval_max_s": {"type": "integer", "default": 2700},
                "active_hour_start": {"type": "integer", "default": 8},
                "active_hour_end": {"type": "integer", "default": 23},
                "watch_signals": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional `pulse_24x7` yes/no lead signals (up to 1,000+ Qs) evaluated in one ~123ms "
                        "0-output-token pass via DecisionProvider; skips DeepSeek entirely when 0 signals match"
                    ),
                },
                "signal_threshold": {
                    "type": "number",
                    "default": 0.65,
                    "description": "Minimum calibrated probability (0.05..0.99) required to trigger DeepSeek on a pulse",
                },
            },
            "required": ["goal"],
        },
    },
    {
        "name": "sky_task_wait",
        "description": (
            "Server-side zero-Token blocking long-poll: waits up to `timeout_seconds` (max 50s) until a single "
            "`task_id` OR an entire `campaign_id` completes OR hits `waiting_rescue` (returning `rescue_url`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer", "description": "Single task ID to wait on"},
                "campaign_id": {"type": "integer", "description": "Campaign ID to wait on (wakes on wave finish or rescue)"},
                "timeout_seconds": {"type": "number", "default": 45.0},
            },
        },
    },
    {
        "name": "sky_task_status",
        "description": "Fetch instant status, Task Sheet milestones, verified result, `rescue_url`, or Campaign wave progress.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer"},
                "task_ids": {"type": "array", "items": {"type": "integer"}},
                "campaign_id": {"type": "integer", "description": "Optional campaign ID to inspect Canary + wave tasks"},
            },
        },
    },
    {
        "name": "sky_campaign_dispatch",
        "description": (
            "Hydrate the tenant's 0-MB-idle Super-Agent to dispatch a multi-account heterogeneous Campaign (`targets`). "
            "Automatically enforces Canary #1 exploration -> post-run Dual-Artifact compilation (`SemanticSOP` + "
            "viewport-bucketed `VisualPlaybook`) -> `Tenant×Site×ASN` Poisson staggered wave execution."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal_template": {
                    "type": "string",
                    "description": "Parameterized goal e.g. \"Initialize profile with email '{email}' and handle '{handle}'\"",
                },
                "site": {"type": "string", "description": "Target site domain e.g. reddit.com, x.com"},
                "name": {"type": "string", "description": "Optional human-readable campaign label"},
                "targets": {
                    "type": "array",
                    "description": "List of {profile, params: {...}, proxy?, mailbox_ref?, credential_ref?, browser_engine?, os_fingerprint?}",
                    "items": {"type": "object"},
                },
                "planner": {"type": "string", "enum": ["auto", "scripted"], "default": "auto"},
                "result_schema": {"type": "object"},
                "stagger_min_s": {"type": "number", "default": 45.0},
                "stagger_max_s": {"type": "number", "default": 110.0},
                "viewport": {"type": "array", "items": {"type": "integer"}, "description": "Optional [width, height]"},
                "wait_seconds": {"type": "number", "default": 0.0, "description": "Optional inline wait (0..50s)"},
            },
            "required": ["goal_template", "targets"],
        },
    },
    {
        "name": "sky_memory_upsert",
        "description": (
            "Read or update the tenant Super-Agent's persistent disk memory (0 MB idle RAM): brand `persona_md`, "
            "`site_lesson`, IM alert `webhook_url`, default stagger pacing, and `account_roster`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["read", "upsert"], "default": "upsert"},
                "persona_md": {"type": "string"},
                "site": {"type": "string"},
                "site_lesson": {"type": "string"},
                "webhook_url": {"type": "string", "description": "WeCom / Feishu / Telegram / JSON webhook URL"},
                "default_stagger_min_s": {"type": "number"},
                "default_stagger_max_s": {"type": "number"},
            },
        },
    },
    {
        "name": "sky_mailbox_upsert",
        "description": (
            "Bind or list host-only (`0o600`, 0 secrets in container) read-only email OTP / activation-link "
            "mailboxes (`imap`, `http_json`, or `local`) for automated `await_otp` verification."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["upsert", "list", "deliver_local"], "default": "upsert"},
                "mailbox_ref": {"type": "string", "description": "Vault reference ID ([A-Za-z0-9_.-]{1,64})"},
                "provider": {"type": "string", "enum": ["imap", "http_json", "local"], "default": "imap"},
                "address": {"type": "string"},
                "host": {"type": "string"},
                "port": {"type": "integer", "default": 993},
                "username": {"type": "string"},
                "password": {"type": "string"},
                "folder": {"type": "string", "default": "INBOX"},
                "url": {"type": "string"},
                "headers": {"type": "object"},
                "allowed_domains": {"type": "array", "items": {"type": "string"}},
                "sender": {"type": "string"},
                "recipient": {"type": "string"},
                "subject": {"type": "string"},
                "body": {"type": "string"},
            },
        },
    },
    {
        "name": "sky_credential_upsert",
        "description": (
            "Bind, list, or delete host-only (`0o600`, 0 secrets in container/prompt/clipboard) account credentials "
            "and RFC 6238 TOTP 2FA seeds (`otpauth://...` or Base32) for zero-knowledge `type_secret` / `type_totp` injection."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["upsert", "list", "delete"], "default": "upsert"},
                "credential_ref": {"type": "string", "description": "Vault reference ID ([A-Za-z0-9_.-]{1,64})"},
                "username": {"type": "string"},
                "password": {"type": "string"},
                "totp_secret": {"type": "string", "description": "otpauth://totp/... URI or Base32 TOTP secret"},
                "extra_secrets": {"type": "object", "description": "Optional extra named secret fields"},
                "allowed_domains": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Allowed target domains e.g. ['reddit.com'] (blocks cross-domain phishing exfiltration)",
                },
            },
        },
    },
    {
        "name": "sky_mission_control",
        "description": "Inspect/pause/resume/stop `pulse_24x7` missions and query tenant `usage_ledger` & VSCR playbooks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["overview", "pause", "resume", "stop"],
                    "default": "overview",
                },
                "mission_id": {"type": "integer"},
            },
        },
    },
    {
        "name": "sky_commander_run",
        "description": (
            "Run the built-in pluggable Digital Legion Commander Harness (`native_deepseek` / `acp_stdio` / "
            "`claude_cli`), validate/execute a `CampaignFlowDAG` (auto-splitting global official API vs domestic "
            "zero-retention browser delivery), rehearse sales DM playbooks, allocate `4:1` regional proxies, or "
            "configure/inspect tenant quotas and credits."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "execute_dag",
                        "validate_dag",
                        "rehearse_playbook",
                        "allocate_proxy_4to1",
                        "register_proxy",
                        "configure_quotas",
                        "get_quotas",
                        "run_commander",
                    ],
                    "default": "execute_dag",
                },
                "dag": {"type": "object"},
                "goal": {"type": "string"},
                "driver": {"type": "string", "enum": ["native_deepseek", "acp_stdio", "claude_cli"], "default": "native_deepseek"},
                "brand_md": {"type": "string"},
                "playbook": {"type": "object"},
                "promo_allowed": {"type": "boolean", "default": True},
                "site": {"type": "string"},
                "profile": {"type": "string"},
                "proxy_id": {"type": "string"},
                "proxy_url": {"type": "string"},
                "region_pool": {"type": "string", "enum": ["CN", "GLOBAL"]},
                "egress_ip": {"type": "string"},
                "media_accounts_quota": {"type": "integer"},
                "proxy_ips_quota": {"type": "integer"},
                "credits_balance": {"type": "integer"},
                "auto_rewrite_same_platform_scale": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "sky_leads_manage",
        "description": (
            "Score buying intent (0..100), upsert, or perform exact <3ms CJK/English bigram search across "
            "the tenant's lean `leads` ledger (pushes `lead_captured` webhook when score >= 85)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["search", "upsert", "score_intent"], "default": "search"},
                "query": {"type": "string"},
                "site": {"type": "string"},
                "min_score": {"type": "integer", "default": 0},
                "stage": {"type": "string"},
                "limit": {"type": "integer", "default": 50},
                "post": {"type": "object"},
                "lead": {"type": "object"},
                "target_keywords": {"type": "array", "items": {"type": "string"}},
                "negative_terms": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "sky_checkin_manage",
        "description": (
            "Scan dual-engine Chromium/Camoufox Cookie + empirical session TTLs, group accounts needing login "
            "by physical `device_label` into `/checkin/<batch_token>`, or drive on-demand QR activation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["create_batches", "inspect", "start_next", "refresh_qr", "complete", "scan_cookies"],
                    "default": "create_batches",
                },
                "batch_token": {"type": "string"},
                "profile": {"type": "string"},
                "site": {"type": "string"},
                "accounts": {"type": "array", "items": {"type": "object"}},
                "ttl_seconds": {"type": "number"},
                "success": {"type": "boolean", "default": True},
                "note": {"type": "string"},
            },
        },
    },
    {
        "name": "sky_canvas_bridge",
        "description": (
            "Bidirectional open-source infinite canvas bridge (`Toonflow` / `TapCanvas` / `@xyflow/react` / "
            "`Excalidraw`): returns strict `mcpServers` configs, translates canvas storyboard graphs to "
            "`CampaignFlowDAG`, executes global API + domestic browser distribution, and writes back receipt/lead cards."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["mcp_config", "ecosystem", "import_dag", "execute_canvas", "export_xyflow", "export_excalidraw"],
                    "default": "mcp_config",
                },
                "canvas_graph": {"type": "object"},
                "dag": {"type": "object"},
                "execution_result": {"type": "object"},
                "auto_rewrite_same_platform_scale": {"type": "boolean", "default": False},
                "include_leads": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "sky_publish_studio",
        "description": (
            "[SIDE EFFECT] Collapsed multi-platform publishing studio tool (`inspect_context`, `list_platforms`, "
            "`preflight`, `compose_and_schedule`, `mutate`, `slots_config`). Automatically decouples #topics and "
            "splits X main-post outbound URLs into a +60s delayed self-reply. When Workspace Turbo Mode is OFF, "
            "`publish_now`, `delete`/`cancel`, and `force_republish_after_check` REQUIRE `confirm=true`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "inspect_context",
                        "list_platforms",
                        "preflight",
                        "compose_and_schedule",
                        "mutate",
                        "slots_config",
                    ],
                    "default": "inspect_context",
                },
                "idempotency_key": {"type": "string", "description": "Optional 24h write idempotency key"},
                "profile": {"type": "string"},
                "profiles": {"type": "array", "items": {"type": "string"}},
                "site": {"type": "string"},
                "mode": {"type": "string", "enum": ["draft", "next_slot", "schedule_at", "publish_now"], "default": "draft"},
                "scheduled_at": {"type": "string", "description": "Local ISO datetime or epoch seconds"},
                "timezone_id": {"type": "string"},
                "auto_split_outlinks": {"type": "boolean", "default": True},
                "title": {"type": "string"},
                "topics": {"type": "array", "items": {"type": "string"}},
                "platform_settings": {"type": "object"},
                "nodes": {"type": "array", "items": {"type": "object"}},
                "group_id": {"type": "string"},
                "mutate_action": {
                    "type": "string",
                    "enum": [
                        "update",
                        "publish_now",
                        "resume_failed",
                        "mark_confirmed_published",
                        "force_republish_after_check",
                        "reschedule",
                        "cancel",
                        "delete",
                    ],
                },
                "rules": {"type": "array", "items": {"type": "object"}},
                "wait_seconds": {"type": "number", "default": 0.0},
                "confirm": {"type": "boolean", "default": False, "description": "Required for destructive/live publish actions when Turbo Mode is OFF"},
                "format": {"type": "string", "enum": ["json", "yaml"], "default": "json"},
            },
        },
    },
    {
        "name": "sky_publish_ledger",
        "description": (
            "Read-only publishing calendar, node-level detail/attempts log, and T+0/T+2h/T+24h performance "
            "telemetry (`calendar`, `detail`, `performance`). Supports compact `format='yaml'`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["calendar", "detail", "performance"],
                    "default": "calendar",
                },
                "profile": {"type": "string"},
                "site": {"type": "string"},
                "status": {"type": "string"},
                "from_iso": {"type": "string"},
                "to_iso": {"type": "string"},
                "group_id": {"type": "string"},
                "days": {"type": "integer", "default": 7},
                "limit": {"type": "integer", "default": 50},
                "format": {"type": "string", "enum": ["json", "yaml"], "default": "json"},
            },
        },
    },
]


class SkyMcpDispatcher:
    """Stateless JSON-RPC 2.0 MCP handler bound to a `SkyServiceEngine`."""

    def __init__(self, engine: SkyServiceEngine, *, allow_local_paths: bool = False):
        self.engine = engine
        self.store: TaskStore = engine.store
        self.profile_store: ProfileStore = engine.profile_store
        self.allow_local_paths = allow_local_paths

    def format_task_view(self, task: dict[str, Any]) -> dict[str, Any]:
        tid = int(task["id"])
        out: dict[str, Any] = {
            "task_id": tid,
            "tenant_id": task.get("tenant_id") or "default",
            "profile": task["profile"],
            "site": task.get("site") or "",
            "status": task["status"],
            "role": task.get("role") or "single",
            "campaign_id": task.get("campaign_id"),
            "goal": task["goal"],
            "result": task.get("result"),
            "updated_at": task.get("updated_at"),
        }
        if task.get("report"):
            try:
                out["report"] = json.loads(task["report"])
            except ValueError:
                out["report"] = task["report"]
        sheet = self.store.get_sheet(tid)
        if sheet:
            out["sheet"] = sheet
        r_url = self.engine.rescue.rescue_url_for_task(tid)
        if r_url:
            out["rescue_url"] = r_url
        out["artifacts"] = self.store.list_task_artifacts(tid, tenant_id=out["tenant_id"])
        return out

    def _build_dag_publish_router(self, tenant_id: str, dag_obj: dict[str, Any]):
        direct_pub = DirectPlatformPublisher(
            token_resolver=lambda t_id, st_nm, acc_id: (
                self.engine.credential_vault.resolve_secret(
                    t_id,
                    str(acc_id or f"{st_nm}_oauth"),
                    "oauth_token",
                    current_site=st_nm,
                )[0]
            )
        )

        def _route_target(tgt: dict[str, Any]) -> dict[str, Any]:
            ch = str(tgt.get("channel") or "browser_canary_wave")
            site_t = str(tgt.get("site") or tgt.get("platform") or dag_obj.get("site") or "")
            prof_t = str(tgt.get("profile") or "")
            m_url = str(tgt.get("media_url") or "")
            if ch == "official_api_direct" and m_url and tgt.get("execute_api_direct"):
                return direct_pub.publish(
                    tenant_id=tenant_id,
                    site=site_t,
                    media_url=m_url,
                    account_id=str(tgt.get("credential_ref") or prof_t),
                    title=str(tgt.get("title") or ""),
                    caption=str(tgt.get("caption") or ""),
                )
            if prof_t and tgt.get("goal"):
                t_params_row = dict(tgt.get("params") or {})
                if m_url:
                    t_params_row["media_url"] = m_url
                tid_enq = self.store.enqueue(
                    str(tgt["goal"]),
                    prof_t,
                    site=site_t,
                    tenant_id=tenant_id,
                    task_params=t_params_row or None,
                )
                return {"ok": True, "channel": ch, "task_id": tid_enq}
            return {"ok": True, "channel": ch, "profile": prof_t, "planned": True}

        return _route_target

    def call_tool(self, name: str, args: dict[str, Any], *, tenant_id: str = "default") -> dict[str, Any]:
        if name == "sky_profile_upsert":
            pname = str(args["profile"])
            prof = self.profile_store.load(pname, tenant_id=tenant_id)
            for field_k in (
                "proxy", "browser_engine", "os_fingerprint", "mailbox_ref", "credential_ref",
                "timezone_id", "locale", "start_url", "privacy_mode",
            ):
                if field_k in args and args[field_k] is not None:
                    setattr(prof, field_k, args[field_k])
            self.profile_store.save(prof, tenant_id=tenant_id)
            return {"ok": True, "profile": prof.to_dict()}

        if name == "sky_media_stage":
            pname = str(args["profile"])
            if not args.get("filename"):
                return {"ok": True, "profile": pname, "files": self.profile_store.list_media(pname, tenant_id=tenant_id)}
            max_stage_b = int(os.environ.get("SKY_MAX_MEDIA_BYTES", str(150 * 1024 * 1024)))
            if args.get("content_base64"):
                raw = base64.b64decode(str(args["content_base64"]))
                if len(raw) > max_stage_b:
                    raise ValueError(f"staged media exceeds {max_stage_b} byte limit")
                dest = self.profile_store.stage_media_bytes(pname, str(args["filename"]), raw, tenant_id=tenant_id)
                n_bytes = len(raw)
            elif args.get("source_url"):
                dest, n_bytes = self.profile_store.stage_media_stream(
                    pname,
                    str(args["filename"]),
                    _stream_public_media_url(str(args["source_url"]), max_bytes=max_stage_b),
                    max_bytes=max_stage_b,
                    tenant_id=tenant_id,
                )
            elif args.get("source_path") and self.allow_local_paths:
                src_p = Path(str(args["source_path"]))
                def _file_chunks():
                    with src_p.open("rb") as fh:
                        while True:
                            blk = fh.read(65536)
                            if not blk:
                                break
                            yield blk
                dest, n_bytes = self.profile_store.stage_media_stream(
                    pname,
                    str(args["filename"]),
                    _file_chunks(),
                    max_bytes=max_stage_b,
                    tenant_id=tenant_id,
                )
            else:
                raise ValueError("Provide `content_base64`, `source_url`, or (in local stdio mode) `source_path`")
            return {"ok": True, "filename": dest.name, "size_bytes": n_bytes, "container_path": f"/workspace/media/{dest.name}"}

        if name == "sky_artifact_get":
            if args.get("artifact_id"):
                aid = str(args["artifact_id"]).strip()
                art = self.store.get_artifact(aid, tenant_id=tenant_id, include_host_path=True)
                if art is None:
                    raise PermissionError(f"Artifact {aid!r} not found under tenant {tenant_id!r}")
                raw_hp = str(art.pop("host_path"))
                hp = self.profile_store.verify_artifact_file_path(
                    str(art["profile"]), raw_hp, tenant_id=tenant_id
                )
                if not hp.is_file():
                    raise FileNotFoundError(f"Artifact file missing on host: {art['filename']!r}")
                inc_b64 = bool(args.get("include_base64", True))
                max_inl = max(0, min(50 * 1024 * 1024, _opt_int(args, "max_inline_bytes", 10 * 1024 * 1024)))
                out_art: dict[str, Any] = {"ok": True, "artifact": art}
                if self.allow_local_paths:
                    out_art["local_path"] = str(hp)
                if inc_b64 and int(art["size_bytes"]) <= max_inl:
                    out_art["content_base64"] = base64.b64encode(hp.read_bytes()).decode("ascii")
                    out_art["truncated"] = False
                elif inc_b64:
                    out_art["truncated"] = True
                return out_art
            if args.get("task_id") is not None:
                tid_a = int(args["task_id"])
                t_row = self.store.get(tid_a, tenant_id=tenant_id)
                if t_row is None:
                    raise PermissionError(f"Task {tid_a} not found under tenant {tenant_id!r}")
                return {"ok": True, "task_id": tid_a, "artifacts": self.store.list_task_artifacts(tid_a, tenant_id=tenant_id)}
            raise ValueError("Provide either `artifact_id` or `task_id` to `sky_artifact_get`")

        if name == "sky_dispatch":
            if isinstance(args.get("targets"), list) and args["targets"]:
                return self.call_tool(
                    "sky_campaign_dispatch",
                    {**args, "goal_template": args.get("goal_template") or args.get("goal", "")},
                    tenant_id=tenant_id,
                )
            goal = str(args["goal"]).strip()
            if not goal:
                raise ValueError("goal must not be empty")
            profiles: list[str] = []
            if args.get("profiles"):
                profiles.extend(str(p) for p in args["profiles"] if p)
            if args.get("profile"):
                profiles.append(str(args["profile"]))
            if not profiles:
                profiles = ["default"]
            profiles = list(dict.fromkeys(profiles))

            site = str(args.get("site") or "")
            mode = str(args.get("mode") or "on_demand").lower()
            planner_mode = str(args.get("planner") or "auto").lower()
            result_schema = args.get("result_schema") if isinstance(args.get("result_schema"), dict) else None

            for pname in profiles:
                if not self.profile_store.exists(pname, tenant_id=tenant_id):
                    self.profile_store.save(Profile(name=pname, tenant_id=tenant_id), tenant_id=tenant_id)

            if mode == "pulse_24x7":
                mission_ids = []
                for pname in profiles:
                    prof = self.profile_store.load(pname, tenant_id=tenant_id)
                    mid = self.store.create_mission(
                        tenant_id=tenant_id,
                        profile=pname,
                        goal=goal,
                        site=site,
                        interval_min_s=_opt_int(args, "interval_min_s", 1500),
                        interval_max_s=_opt_int(args, "interval_max_s", 2700),
                        active_hour_start=_opt_int(args, "active_hour_start", 8),
                        active_hour_end=_opt_int(args, "active_hour_end", 23),
                        timezone_id=prof.timezone_id or "UTC",
                        watch_signals=args.get("watch_signals"),
                        signal_threshold=_opt_float(args, "signal_threshold", 0.65),
                    )
                    mission_ids.append(mid)
                spawned = self.store.trigger_due_missions(tenant_id=tenant_id)
                return {"ok": True, "mode": "pulse_24x7", "mission_ids": mission_ids, "initial_task_ids": spawned}

            task_ids = [
                self.store.enqueue(
                    goal, pname, planner=planner_mode, site=site,
                    tenant_id=tenant_id, result_schema=result_schema,
                )
                for pname in profiles
            ]
            wait_s = max(0.0, min(50.0, _opt_float(args, "wait_seconds", 25.0)))
            if wait_s > 0 and len(task_ids) == 1:
                t = self.store.wait_for_task(task_ids[0], tenant_id=tenant_id, timeout=wait_s, wake_on_rescue=True)
                return {"ok": True, "mode": "on_demand", "task": self.format_task_view(t) if t else None}

            views = []
            if wait_s > 0 and len(task_ids) <= 4:
                per_w = wait_s / len(task_ids)
                for tid in task_ids:
                    t = self.store.wait_for_task(tid, tenant_id=tenant_id, timeout=per_w, wake_on_rescue=True)
                    if t:
                        views.append(self.format_task_view(t))
            else:
                for tid in task_ids:
                    t = self.store.get(tid, tenant_id=tenant_id)
                    if t:
                        views.append(self.format_task_view(t))
            return {"ok": True, "mode": "on_demand", "task_ids": task_ids, "tasks": views}

        if name == "sky_task_wait":
            timeout_s = max(0.5, min(50.0, _opt_float(args, "timeout_seconds", 45.0)))
            if args.get("campaign_id") is not None and args.get("task_id") is None:
                cid = int(args["campaign_id"])
                camp = self.store.wait_for_campaign(cid, tenant_id=tenant_id, timeout=timeout_s, wake_on_rescue=True)
                if camp is None:
                    raise PermissionError(f"Campaign {cid} not found under tenant {tenant_id!r}")
                ctasks = self.store.list_campaign_tasks(cid, tenant_id=tenant_id)
                return {
                    "ok": True,
                    "campaign": camp,
                    "tasks": [self.format_task_view(t) for t in ctasks],
                }
            if args.get("task_id") is None:
                raise ValueError("`sky_task_wait` requires either `task_id` or `campaign_id`")
            tid = int(args["task_id"])
            t = self.store.wait_for_task(tid, tenant_id=tenant_id, timeout=timeout_s, wake_on_rescue=True)
            if t is None:
                raise PermissionError(f"Task {tid} not found under tenant {tenant_id!r}")
            return {"ok": True, "task": self.format_task_view(t)}

        if name == "sky_task_status":
            if args.get("campaign_id") is not None:
                cid = int(args["campaign_id"])
                camp = self.store.get_campaign(cid, tenant_id=tenant_id)
                if camp is None:
                    raise PermissionError(f"Campaign {cid} not found under tenant {tenant_id!r}")
                ctasks = self.store.list_campaign_tasks(cid, tenant_id=tenant_id)
                return {
                    "ok": True,
                    "campaign": camp,
                    "tasks": [self.format_task_view(t) for t in ctasks],
                }
            ids: list[int] = []
            if args.get("task_id") is not None:
                ids.append(int(args["task_id"]))
            if args.get("task_ids"):
                ids.extend(int(x) for x in args["task_ids"])
            if ids:
                items = []
                for tid in ids:
                    t = self.store.get(tid, tenant_id=tenant_id)
                    if t is None:
                        raise PermissionError(f"Task {tid} not found under tenant {tenant_id!r}")
                    items.append(self.format_task_view(t))
                return {"ok": True, "tasks": items}
            recent = self.store.list(tenant_id=tenant_id, limit=20)
            return {"ok": True, "tasks": [self.format_task_view(t) for t in recent]}

        if name == "sky_mission_control":
            action = str(args.get("action") or "overview").lower()
            if action in ("pause", "resume", "stop"):
                if args.get("mission_id") is None:
                    raise ValueError(f"`mission_id` is required for action={action!r}")
                m = self.store.control_mission(int(args["mission_id"]), action, tenant_id=tenant_id)
                if m is None:
                    raise PermissionError("Mission not found under current tenant")
                return {"ok": True, "mission": m}
            return {
                "ok": True,
                "tenant_id": tenant_id,
                "slots": self.engine.slot_manager.snapshot_stats(tenant_id=tenant_id, include_profiles=True),
                "usage": self.store.summarize_usage(tenant_id),
                "campaigns": self.store.list_campaigns(tenant_id=tenant_id, limit=10),
                "missions": self.store.list_missions(tenant_id=tenant_id),
                "playbooks": self.store.list_playbooks(tenant_id=tenant_id),
                "roster": self.store.list_roster(tenant_id=tenant_id),
            }

        if name == "sky_campaign_dispatch":
            res = plan_and_enqueue_campaign(
                self.store,
                self.profile_store,
                self.engine.memory_store,
                tenant_id=tenant_id,
                goal_template=str(args.get("goal_template") or ""),
                targets=list(args.get("targets") or []),
                site=str(args.get("site") or ""),
                name=str(args.get("name") or ""),
                planner=str(args.get("planner") or "auto").lower(),
                result_schema=args.get("result_schema") if isinstance(args.get("result_schema"), dict) else None,
                stagger_min_s=args.get("stagger_min_s"),
                stagger_max_s=args.get("stagger_max_s"),
                viewport=args.get("viewport") if isinstance(args.get("viewport"), list) else None,
            )
            wait_s = max(0.0, min(50.0, _opt_float(args, "wait_seconds", 0.0)))
            cid = int(res["campaign_id"])
            if wait_s > 0:
                c_after = self.store.wait_for_campaign(cid, tenant_id=tenant_id, timeout=wait_s, wake_on_rescue=True)
                if c_after:
                    res["campaign"] = c_after
            ctasks = self.store.list_campaign_tasks(cid, tenant_id=tenant_id)
            res["tasks"] = [self.format_task_view(t) for t in ctasks]
            return res

        if name == "sky_memory_upsert":
            act = str(args.get("action") or "upsert").lower()
            site = str(args.get("site") or "")
            if act == "read":
                ctx = self.engine.memory_store.hydrate_context(tenant_id, site=site)
            else:
                ctx = self.engine.memory_store.upsert_memory(
                    tenant_id,
                    persona_md=args.get("persona_md"),
                    site_lesson=args.get("site_lesson"),
                    site=site,
                    webhook_url=args.get("webhook_url"),
                    default_stagger_min_s=args.get("default_stagger_min_s"),
                    default_stagger_max_s=args.get("default_stagger_max_s"),
                )
            return {
                "ok": True,
                "memory": ctx,
                "roster": self.store.list_roster(tenant_id=tenant_id),
            }

        if name == "sky_mailbox_upsert":
            act = str(args.get("action") or "upsert").lower()
            if act == "list":
                return {"ok": True, "mailboxes": self.engine.mailbox_vault.list_mailboxes(tenant_id)}
            mref = str(args.get("mailbox_ref") or "").strip()
            if not mref:
                raise ValueError("`mailbox_ref` is required")
            if act == "deliver_local":
                mid = self.engine.mailbox_vault.deliver_local_email(
                    tenant_id,
                    mref,
                    sender=str(args.get("sender") or "noreply@example.com"),
                    recipient=str(args.get("recipient") or ""),
                    subject=str(args.get("subject") or ""),
                    body=str(args.get("body") or ""),
                )
                return {"ok": True, "mailbox_ref": mref, "message_id": mid}
            saved = self.engine.mailbox_vault.upsert_mailbox(tenant_id, mref, args)
            return {"ok": True, "mailbox": saved}

        if name == "sky_credential_upsert":
            act = str(args.get("action") or "upsert").lower()
            if act == "list":
                return {"ok": True, "credentials": self.engine.credential_vault.list_credentials(tenant_id)}
            cref = str(args.get("credential_ref") or "").strip()
            if not cref:
                raise ValueError("`credential_ref` is required")
            if act == "delete":
                removed = self.engine.credential_vault.delete_credential(tenant_id, cref)
                return {"ok": True, "credential_ref": cref, "deleted": removed}
            saved_c = self.engine.credential_vault.upsert_credential(
                tenant_id,
                cref,
                username=args.get("username"),
                password=args.get("password"),
                totp_secret=args.get("totp_secret"),
                extra_secrets=args.get("extra_secrets") if isinstance(args.get("extra_secrets"), dict) else None,
                allowed_domains=list(args["allowed_domains"]) if isinstance(args.get("allowed_domains"), list) else None,
            )
            return {"ok": True, "credential": saved_c}

        if name == "sky_commander_run":
            act = str(args.get("action") or "execute_dag").lower()
            if act == "get_quotas":
                return {"ok": True, "quotas": self.store.get_tenant_quotas(tenant_id)}
            if act == "configure_quotas":
                q = self.store.configure_tenant_quotas(
                    tenant_id,
                    media_accounts_quota=args.get("media_accounts_quota"),
                    proxy_ips_quota=args.get("proxy_ips_quota"),
                    credits_balance=args.get("credits_balance"),
                    share_public_reflex=args.get("share_public_reflex"),
                    share_motor_telemetry=args.get("share_motor_telemetry"),
                )
                return {"ok": True, "quotas": q}
            if act == "register_proxy":
                reg = self.store.register_tenant_proxy(
                    tenant_id,
                    str(args["proxy_id"]),
                    str(args["proxy_url"]),
                    region_pool=str(args.get("region_pool") or "GLOBAL"),
                    egress_ip=str(args.get("egress_ip") or ""),
                    max_accounts=int(args.get("max_accounts") or 4),
                )
                return {"ok": True, "proxy": reg}
            if act == "allocate_proxy_4to1":
                alloc = self.store.allocate_proxy_4to1(
                    tenant_id,
                    str(args["profile"]),
                    str(args.get("site") or ""),
                    region_pool=args.get("region_pool"),
                )
                return {"ok": True, "allocation": alloc}
            if act == "rehearse_playbook":
                ctx_mem = self.engine.memory_store.hydrate_context(tenant_id, site=str(args.get("site") or ""))
                bmd = str(args.get("brand_md") or ctx_mem.get("persona_md") or "")
                res_reh = rehearse_sales_playbook(
                    bmd,
                    dict(args.get("playbook") or {}),
                    promo_allowed=bool(args.get("promo_allowed", True)),
                    brand_terms=list(args.get("brand_terms") or []),
                    site=str(args.get("site") or ""),
                )
                return {"ok": True, "rehearsal": res_reh}
            if act == "validate_dag":
                dag_v = validate_campaign_dag(
                    dict(args.get("dag") or {}),
                    auto_rewrite_same_platform_scale=bool(args.get("auto_rewrite_same_platform_scale", False)),
                )
                return {"ok": True, "dag_id": dag_v["dag_id"], "topo_order": dag_v["_topo_order"], "policy_rewrites": dag_v["_policy_rewrites"]}
            if act == "execute_dag":
                dag_obj = dict(args.get("dag") or {})
                dag_obj["tenant_id"] = tenant_id
                exec_res = CampaignFlowExecutor(
                    publish_router=self._build_dag_publish_router(tenant_id, dag_obj),
                    auto_rewrite_same_platform_scale=bool(args.get("auto_rewrite_same_platform_scale", False)),
                ).execute(dag_obj)
                return exec_res
            if act == "run_commander":
                goal_txt = str(args.get("goal") or "").strip()
                if not goal_txt:
                    raise ValueError("`goal` is required for action='run_commander'")
                ctx_mem = self.engine.memory_store.hydrate_context(tenant_id, site=str(args.get("site") or ""))
                toolbelt = LegionToolbelt(
                    brand_md=str(args.get("brand_md") or ctx_mem.get("persona_md") or ""),
                    mandate=LegionMandate(tenant_id=tenant_id),
                )
                drv = str(args.get("driver") or "native_deepseek")
                cmd_be = CommanderBackend(
                    driver=drv,
                    toolbelt=toolbelt,
                    self_hosted=bool(self.allow_local_paths and args.get("self_hosted", False)),
                )
                return cmd_be.run(goal_txt)
            raise ValueError(f"unsupported sky_commander_run action: {act!r}")

        if name == "sky_leads_manage":
            act = str(args.get("action") or "search").lower()
            if act == "score_intent":
                res_s = score_buying_intent(
                    dict(args.get("post") or {}),
                    target_keywords=args.get("target_keywords"),
                    negative_terms=args.get("negative_terms"),
                )
                return {"ok": True, "intent": res_s}
            if act == "upsert":
                ld = dict(args.get("lead") or args)
                hook = self.engine.memory_store.get_webhook_url(tenant_id)
                saved_l = self.store.upsert_lead(
                    tenant_id=tenant_id,
                    site=str(ld.get("site") or args.get("site") or "generic"),
                    source_url=str(ld.get("source_url") or ""),
                    target_key=str(ld.get("target_key") or ""),
                    author_handle=str(ld.get("author_handle") or ""),
                    title=str(ld.get("title") or ""),
                    snippet=str(ld.get("snippet") or ""),
                    intent_score=int(ld.get("intent_score") or 0),
                    promo_allowed=bool(ld.get("promo_allowed", False)),
                    stage=str(ld.get("stage") or "new"),
                    actor_origin=str(ld.get("actor_origin") or "AGENT"),
                    assigned_profile=str(ld.get("assigned_profile") or ""),
                    custom_fields=ld.get("custom_fields") if isinstance(ld.get("custom_fields"), dict) else None,
                    webhook_url=hook,
                )
                return {"ok": True, "lead": saved_l}
            rows = self.store.search_leads(
                tenant_id,
                query=str(args.get("query") or ""),
                site=str(args.get("site") or ""),
                min_score=int(args.get("min_score") or 0),
                stage=str(args.get("stage") or ""),
                limit=int(args.get("limit") or 50),
            )
            return {"ok": True, "count": len(rows), "leads": rows}

        if name == "sky_checkin_manage":
            act = str(args.get("action") or "create_batches").lower()
            if act == "scan_cookies":
                pname = str(args["profile"])
                prof = self.profile_store.load(pname, tenant_id=tenant_id)
                bdir = self.profile_store.browser_data_dir(pname, tenant_id=tenant_id)
                roster_rows = [r for r in self.store.list_roster(tenant_id=tenant_id) if r["profile"] == pname]
                last_ver = roster_rows[0].get("last_login_verified_at") if roster_rows else None
                info = scan_profile_cookie_expiry(
                    bdir,
                    browser_engine=prof.browser_engine,
                    site=str(args.get("site") or (roster_rows[0].get("site") if roster_rows else "") or ""),
                    last_login_verified_at=last_ver,
                )
                return {"ok": True, "profile": pname, "cookie_status": info}
            if act == "create_batches":
                accs = list(args.get("accounts") or [])
                if not accs:
                    accs = [
                        {
                            "profile_name": r["profile"],
                            "site": r.get("site") or "",
                            "device_label": r.get("device_label") or "unassigned",
                            "reason": r.get("stage") or "needs_checkin",
                        }
                        for r in self.store.list_roster(tenant_id=tenant_id)
                        if r.get("stage") in ("needs_checkin", "logged_out", "needs_rescue")
                    ]
                batches = self.engine.checkin.create_batches_by_device(
                    tenant_id=tenant_id,
                    accounts=accs,
                    ttl_seconds=args.get("ttl_seconds"),
                )
                return {"ok": True, "batches": batches}
            btok = str(args.get("batch_token") or "").strip()
            if not btok:
                raise ValueError("`batch_token` is required")
            info = self.engine.checkin.inspect_batch(btok)
            if info is None or str(info.get("tenant_id") or "") != tenant_id:
                raise PermissionError("Checkin batch not found")
            if act == "inspect":
                return {"ok": True, "batch": info}
            if act == "start_next":
                return self.engine.checkin.start_next_account(btok)
            if act == "refresh_qr":
                return self.engine.checkin.refresh_active_qr(btok)
            if act == "complete":
                return self.engine.checkin.complete_current(
                    btok,
                    success=bool(args.get("success", True)),
                    note=str(args.get("note") or ""),
                )
            raise ValueError(f"unsupported sky_checkin_manage action: {act!r}")

        if name == "sky_canvas_bridge":
            act = str(args.get("action") or "mcp_config").lower()
            if act == "ecosystem":
                return {"ok": True, "catalog": list(CANVAS_ECOSYSTEM_CATALOG)}
            if act == "mcp_config":
                return {"ok": True, "configs": generate_canvas_mcp_configs(self.engine.rescue.base_url)}
            if act == "import_dag":
                dag_obj = canvas_graph_to_campaign_dag(
                    dict(args.get("canvas_graph") or {}),
                    tenant_id=tenant_id,
                    auto_rewrite_same_platform_scale=bool(args.get("auto_rewrite_same_platform_scale", False)),
                )
                return {"ok": True, "dag": dag_obj}
            if act == "execute_canvas":
                dag_obj = canvas_graph_to_campaign_dag(
                    dict(args.get("canvas_graph") or {}),
                    tenant_id=tenant_id,
                    auto_rewrite_same_platform_scale=bool(args.get("auto_rewrite_same_platform_scale", False)),
                )
                exec_res = CampaignFlowExecutor(
                    publish_router=self._build_dag_publish_router(tenant_id, dag_obj),
                    auto_rewrite_same_platform_scale=bool(args.get("auto_rewrite_same_platform_scale", False)),
                ).execute(dag_obj)
                top_leads = (
                    self.store.search_leads(tenant_id, min_score=70, limit=5)
                    if bool(args.get("include_leads", True)) and hasattr(self.store, "search_leads")
                    else []
                )
                return {
                    "ok": True,
                    "execution": exec_res,
                    "xyflow_writeback": campaign_dag_to_xyflow_graph(dag_obj, execution_result=exec_res, leads=top_leads),
                    "excalidraw_writeback": campaign_dag_to_excalidraw(dag_obj, execution_result=exec_res, leads=top_leads),
                }
            if act in ("export_xyflow", "export_excalidraw"):
                if args.get("dag"):
                    dag_obj = dict(args["dag"])
                    dag_obj["tenant_id"] = tenant_id
                else:
                    dag_obj = canvas_graph_to_campaign_dag(
                        dict(args.get("canvas_graph") or {}),
                        tenant_id=tenant_id,
                    )
                exec_res = args.get("execution_result") if isinstance(args.get("execution_result"), dict) else None
                top_leads = (
                    self.store.search_leads(tenant_id, min_score=70, limit=5)
                    if bool(args.get("include_leads", True)) and hasattr(self.store, "search_leads")
                    else []
                )
                if act == "export_xyflow":
                    return {"ok": True, "xyflow": campaign_dag_to_xyflow_graph(dag_obj, execution_result=exec_res, leads=top_leads)}
                return {"ok": True, "excalidraw": campaign_dag_to_excalidraw(dag_obj, execution_result=exec_res, leads=top_leads)}
            raise ValueError(f"unsupported sky_canvas_bridge action: {act!r}")

        if name == "sky_publish_studio":
            act = str(args.get("action") or "inspect_context").strip().lower()
            ws_obj = getattr(self.engine, "workspace", None)
            turbo_on = bool(ws_obj.is_turbo_mode(tenant_id)) if (ws_obj is not None and hasattr(ws_obj, "is_turbo_mode")) else False
            confirm_flag = bool(args.get("confirm", False))

            if act == "list_platforms":
                return {"ok": True, "platforms": list_platform_capabilities(getattr(self.engine, "site_pack_registry", None))}

            if act == "inspect_context":
                accts = (
                    ws_obj._friendly_account_list(tenant_id)
                    if (ws_obj is not None and hasattr(ws_obj, "_friendly_account_list"))
                    else _strip_mcp_tenant(self.store.list_roster(tenant_id=tenant_id))
                )
                wls = _strip_mcp_tenant(self.store.list_watchlists(tenant_id))
                return {
                    "ok": True,
                    "turbo_mode": turbo_on,
                    "accounts": _strip_mcp_tenant(accts),
                    "watchlists": wls,
                    "platforms": list_platform_capabilities(getattr(self.engine, "site_pack_registry", None)),
                }

            if act == "slots_config":
                prof_s = str(args.get("profile") or "").strip()
                site_s = str(args.get("site") or "x.com").strip().lower()
                tz_s = str(args.get("timezone_id") or "").strip()
                if ws_obj is not None and hasattr(ws_obj, "save_publish_slots") and args.get("rules") is not None:
                    return _strip_mcp_tenant(ws_obj.save_publish_slots(tenant_id, prof_s, site=site_s, timezone_id=tz_s, rules=list(args["rules"])))
                if args.get("rules") is not None:
                    self.store.replace_publish_slot_rules(tenant_id, prof_s or f"__site__:{site_s}", list(args["rules"]), site=site_s, timezone_id=tz_s or "America/New_York")
                if ws_obj is not None and hasattr(ws_obj, "get_publish_slots"):
                    return _strip_mcp_tenant(ws_obj.get_publish_slots(tenant_id, profile=prof_s, site=site_s, count=10))
                tpl = default_slot_rules_for_site(site_s, tz_id=tz_s or None)
                slots = resolve_next_open_slots(self.store, tenant_id=tenant_id, profile=prof_s or f"__site__:{site_s}", site=site_s, count=10)
                return _strip_mcp_tenant({"ok": True, "profile": prof_s, "site": site_s, "timezone_id": tpl.get("timezone_id"), "rules": self.store.list_publish_slot_rules(tenant_id, profile=prof_s or f"__site__:{site_s}") or tpl.get("rules", []), "open_slots": slots})

            if act == "preflight":
                raw_nodes = [dict(n) for n in (args.get("nodes") or [])]
                topics_found: list[str] = []
                for nd in raw_nodes:
                    t_list, cleaned = split_topics_from_body(str(nd.get("content_text") or ""))
                    if t_list:
                        topics_found.extend(t_list)
                        nd["content_text"] = cleaned
                rep = preflight_publish_group(
                    self.store,
                    tenant_id=tenant_id,
                    profile=str(args.get("profile") or "").strip(),
                    site=str(args.get("site") or "x.com").strip().lower(),
                    title=str(args.get("title") or ""),
                    nodes=raw_nodes,
                    platform_settings=dict(args.get("platform_settings") or {}),
                    auto_split_outlinks=bool(args.get("auto_split_outlinks", True)),
                    tz_id=str(args.get("timezone_id") or "") or None,
                    site_pack_registry=getattr(self.engine, "site_pack_registry", None),
                )
                return _strip_mcp_tenant({"ok": True, "extracted_topics": list(dict.fromkeys(topics_found)), "report": rep, **rep})

            if act == "compose_and_schedule":
                mode = str(args.get("mode") or "draft").strip().lower()
                if mode == "publish_now" and not turbo_on and not confirm_flag:
                    return {
                        "ok": False,
                        "requires_confirmation": True,
                        "action": "publish_now",
                        "message": "Turbo Mode is OFF. Pass confirm=true to execute immediate live publish.",
                    }
                raw_nodes = [dict(n) for n in (args.get("nodes") or [])]
                extracted_topics: list[str] = list(args.get("topics") or [])
                for nd in raw_nodes:
                    t_list, cleaned = split_topics_from_body(str(nd.get("content_text") or ""))
                    if t_list:
                        extracted_topics.extend(t_list)
                        nd["content_text"] = cleaned
                dedup_topics = list(dict.fromkeys(str(t).strip() for t in extracted_topics if str(t).strip()))
                ik = str(args.get("idempotency_key") or "").strip()
                payload_in = {
                    **{k: v for k, v in args.items() if k not in ("action", "format", "confirm")},
                    "nodes": raw_nodes,
                    "topics": dedup_topics,
                    "mode": mode,
                    "source": "mcp",
                }
                if ws_obj is not None and hasattr(ws_obj, "create_publish_group"):
                    res_c = ws_obj.create_publish_group(tenant_id, payload_in, idempotency_key=ik)
                    return _strip_mcp_tenant({**res_c, "extracted_topics": dedup_topics})
                idem_scope = f"{tenant_id}:mcp_sky_publish_studio"
                if ik:
                    chk = self.store.check_or_reserve_idempotency_key(idem_scope, ik, compute_request_hash(payload_in))
                    if chk["state"] == "replay":
                        rep_o = chk.get("response") or {"ok": True}
                        return _strip_mcp_tenant({**rep_o, "idempotent_replay": True}) if isinstance(rep_o, dict) else rep_o
                    if chk["state"] in ("conflict", "in_flight"):
                        raise ValueError(f"Idempotency-Key conflict ({chk['state']})")
                site_c = str(args.get("site") or "x.com").strip().lower()
                prof_c = str(args.get("profile") or ((args.get("profiles") or [""])[0])).strip() or "default"
                if bool(args.get("auto_split_outlinks", True)) and mode != "draft" and site_c in ("x.com", "twitter.com"):
                    split_res = split_outlinks_to_self_reply(raw_nodes, delay_s=60)
                    if isinstance(split_res, dict) and isinstance(split_res.get("nodes"), list):
                        raw_nodes = split_res["nodes"]
                grp = self.store.create_publish_group(
                    tenant_id=tenant_id,
                    profile=prof_c,
                    site=site_c,
                    nodes=raw_nodes,
                    status="draft" if mode == "draft" else "scheduled",
                    title=str(args.get("title") or ""),
                    topics=dedup_topics,
                    platform_settings=dict(args.get("platform_settings") or {}),
                    timezone_id=str(args.get("timezone_id") or "America/New_York"),
                    source="mcp",
                )
                out_c: dict[str, Any] = {"ok": True, "group": _strip_mcp_tenant(grp), "extracted_topics": dedup_topics}
                if mode == "publish_now":
                    rr = run_publish_group_action(self.engine, tenant_id, grp["group_id"], "publish_now")
                    out_c["group"] = _strip_mcp_tenant(rr.get("group") or grp)
                    if rr.get("task_id") is not None:
                        out_c["task_id"] = int(rr["task_id"])
                if ik:
                    self.store.finalize_idempotency_key(idem_scope, ik, response_status=200, response_body=out_c)
                return out_c

            if act == "mutate":
                gid = str(args.get("group_id") or "").strip()
                if not gid:
                    raise ValueError("`group_id` is required for action='mutate'")
                m_act = str(args.get("mutate_action") or args.get("mode") or "update").strip().lower()
                if m_act in ("publish_now", "delete", "cancel", "force_republish_after_check") and not turbo_on and not confirm_flag:
                    return {
                        "ok": False,
                        "requires_confirmation": True,
                        "action": m_act,
                        "group_id": gid,
                        "message": f"Turbo Mode is OFF. Pass confirm=true to execute `{m_act}` on {gid}.",
                    }
                ik = str(args.get("idempotency_key") or "").strip()
                if m_act in ("delete", "cancel"):
                    if ws_obj is not None and hasattr(ws_obj, "delete_publish_group"):
                        return _strip_mcp_tenant(ws_obj.delete_publish_group(tenant_id, gid))
                    deleted = self.store.soft_delete_publish_group(gid, tenant_id=tenant_id, reason="mcp_delete")
                    if deleted is None:
                        raise KeyError(f"publish_group not found: {gid}")
                    return {"ok": True, "group": _strip_mcp_tenant(deleted)}
                if m_act == "update":
                    if ws_obj is not None and hasattr(ws_obj, "update_publish_group"):
                        return _strip_mcp_tenant(ws_obj.update_publish_group(tenant_id, gid, dict(args)))
                    updated = self.store.update_publish_group(gid, tenant_id=tenant_id, title=args.get("title"), nodes=args.get("nodes"))
                    if updated is None:
                        raise KeyError(f"publish_group not found: {gid}")
                    return {"ok": True, "group": _strip_mcp_tenant(updated)}
                if ws_obj is not None and hasattr(ws_obj, "run_publish_group"):
                    return _strip_mcp_tenant(ws_obj.run_publish_group(tenant_id, gid, m_act, dict(args), idempotency_key=ik))
                res_m = run_publish_group_action(self.engine, tenant_id, gid, m_act)
                return _strip_mcp_tenant(res_m)

            raise ValueError(f"unsupported sky_publish_studio action: {act!r}")

        if name == "sky_publish_ledger":
            act = str(args.get("action") or "calendar").strip().lower()
            ws_obj = getattr(self.engine, "workspace", None)
            if act == "calendar":
                st_f = str(args.get("status") or "").strip()
                statuses = (st_f,) if (st_f and st_f != "all") else None
                rows = self.store.list_publish_groups(
                    tenant_id,
                    statuses=statuses,
                    profile=str(args.get("profile") or "").strip(),
                    site=str(args.get("site") or "").strip().lower(),
                    limit=max(1, min(200, _opt_int(args, "limit", 50))),
                )
                return _strip_mcp_tenant({"ok": True, "count": len(rows), "groups": rows})
            if act == "detail":
                gid = str(args.get("group_id") or "").strip()
                if not gid:
                    raise ValueError("`group_id` is required for action='detail'")
                grp = self.store.get_publish_group(gid, tenant_id=tenant_id)
                if grp is None:
                    raise PermissionError(f"publish_group {gid!r} not found")
                attempts: list[dict[str, Any]] = []
                for nd in (grp.get("nodes") or []):
                    attempts.extend(self.store.list_publish_attempts(nd["node_id"], tenant_id=tenant_id))
                return _strip_mcp_tenant({"ok": True, "group": grp, "attempts": attempts})
            if act == "performance":
                days_i = max(1, min(365, _opt_int(args, "days", 7)))
                if ws_obj is not None and hasattr(ws_obj, "get_telemetry"):
                    return _strip_mcp_tenant(ws_obj.get_telemetry(
                        tenant_id,
                        days=days_i,
                        site=str(args.get("site") or ""),
                        profile=str(args.get("profile") or ""),
                        limit=max(1, min(200, _opt_int(args, "limit", 50))),
                    ))
                rows = self.store.list_interactions_telemetry(
                    tenant_id,
                    site=str(args.get("site") or ""),
                    profile=str(args.get("profile") or ""),
                    days=days_i,
                    limit=max(1, min(200, _opt_int(args, "limit", 50))),
                )
                return _strip_mcp_tenant({"ok": True, "posts": rows})
            raise ValueError(f"unsupported sky_publish_ledger action: {act!r}")

        raise KeyError(f"Unknown MCP tool: {name!r}")

    def handle_jsonrpc(self, req: Any, *, tenant_id: str = "default") -> dict[str, Any] | None:
        """Process a single MCP JSON-RPC 2.0 message. Returns `None` for notifications."""
        if not isinstance(req, dict):
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request: expected JSON-RPC object"},
            }

        method = req.get("method")
        has_id = "id" in req and req.get("id") is not None
        req_id = req.get("id")
        if not isinstance(method, str) or not method:
            return {
                "jsonrpc": "2.0",
                "id": req_id if has_id else None,
                "error": {"code": -32600, "message": "Invalid Request: `method` must be a non-empty string"},
            }

        raw_params = req.get("params")
        if raw_params is not None and not isinstance(raw_params, dict):
            if not has_id:
                return None
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "Invalid params: `params` must be an object"},
            }
        params = raw_params or {}

        # Notifications have no `id` -> no response frame per JSON-RPC 2.0 spec
        if not has_id:
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False},
                    },
                    "serverInfo": {"name": "skydive-open", "version": "1.4.0"},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "resources/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "resources": [
                        {
                            "uri": CANVAS_MCP_APP_URI,
                            "name": "Skydive Campaign Infinite Canvas Bridge",
                            "description": "Interactive pan/zoom storyboard-to-swarm canvas & Toonflow/TapCanvas MCP bridge",
                            "mimeType": "text/html;profile=mcp-app",
                        }
                    ]
                },
            }

        if method == "resources/read":
            uri = params.get("uri")
            if uri != CANVAS_MCP_APP_URI:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Invalid params: unknown resource uri {uri!r}"},
                }
            configs = generate_canvas_mcp_configs(self.engine.rescue.base_url)
            html_app = render_canvas_mcp_app_html({"tenant_id": tenant_id, "configs": configs})
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "contents": [
                        {
                            "uri": CANVAS_MCP_APP_URI,
                            "mimeType": "text/html;profile=mcp-app",
                            "text": html_app,
                        }
                    ]
                },
            }

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS_SCHEMA}}

        if method == "tools/call":
            t_name = params.get("name")
            known_tools = {t["name"] for t in MCP_TOOLS_SCHEMA}
            if not isinstance(t_name, str) or t_name not in known_tools:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Invalid params: unknown tool {t_name!r}"},
                }
            raw_t_args = params.get("arguments")
            if raw_t_args is not None and not isinstance(raw_t_args, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "Invalid params: `arguments` must be an object"},
                }
            t_args = raw_t_args or {}
            try:
                payload = self.call_tool(t_name, t_args, tenant_id=tenant_id)
                out_fmt = str(t_args.get("format") or "json").strip().lower()
                text_out = (
                    _to_compact_yaml(payload)
                    if out_fmt == "yaml" and t_name in ("sky_publish_studio", "sky_publish_ledger")
                    else json.dumps(payload, ensure_ascii=False)
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": text_out}],
                        "structuredContent": payload,
                        "isError": False,
                    },
                }
            except Exception as exc:  # noqa: BLE001
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


def main_stdio() -> int:
    root = Path(os.environ.get("SKY_STATE_DIR") or (Path.cwd() / ".state"))
    db_path = root / "skydive.db"
    tenants_dir = Path(os.environ.get("SKY_TENANTS_DIR") or (Path.cwd() / ".tenants"))
    max_slots = int(os.environ.get("SKY_MAX_ACTIVE_SLOTS", "2"))
    tenant_id = os.environ.get("SKY_TENANT_ID", "default")

    store = TaskStore(db_path)
    pstore = ProfileStore(tenants_dir)
    engine = SkyServiceEngine(store, pstore, max_active_slots=max_slots).start()
    rescue_port = int(os.environ.get("SKY_RESCUE_PORT", "0"))
    rescue_srv = start_local_rescue_http_server(engine, host="127.0.0.1", port=rescue_port)
    dispatcher = SkyMcpDispatcher(engine, allow_local_paths=True)

    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            resp = dispatcher.handle_jsonrpc(msg, tenant_id=tenant_id)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    finally:
        try:
            rescue_srv.shutdown()
            rescue_srv.server_close()
        except Exception:  # noqa: BLE001
            pass
        engine.stop()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main_stdio())
