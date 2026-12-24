"""Multi-Tenant SaaS Gateway: REST API + Streamable HTTP MCP (`/mcp`) + Rescue & Console UI.

Single shared `TaskStore` + `SkyServiceEngine` instance (zero per-request SQLite DDL overhead).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .canvas_bridge import generate_canvas_mcp_configs, render_canvas_mcp_app_html
from .checkin import render_checkin_html
from .mcp_server import SkyMcpDispatcher
from .profiles import ProfileStore
from .rescue import normalize_public_base_url
from .scheduler import SkyServiceEngine
from .tasks import TaskStore
from .ui import render_console_html, render_rescue_html
from .workspace import IdempotencyConflictError, WorkspaceCoordinator, _coerce_bool, _strip_tenant_id
from .workspace_ui import render_workspace_html


def _parse_multipart_upload(content_type: str, raw_body: bytes) -> tuple[str, str, bytes, str]:
    """Pure-Python minimal `multipart/form-data` parser (no deprecated `cgi` module).

    Returns `(filename, mime_type, file_bytes, profile)`.
    """
    m = re.search(r'boundary=(?:"([^"]+)"|([^\s;]+))', content_type, re.IGNORECASE)
    if not m:
        raise ValueError("Missing multipart boundary")
    boundary = (m.group(1) or m.group(2) or "").encode("latin-1")
    delim = b"--" + boundary
    parts = raw_body.split(delim)
    filename = "upload.bin"
    mime_type = ""
    file_bytes = b""
    profile = ""
    for part in parts:
        if not part or part in (b"--", b"--\r\n", b"\r\n"):
            continue
        if part.startswith(b"\r\n"):
            part = part[2:]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        if b"\r\n\r\n" not in part:
            continue
        hdr_blob, payload = part.split(b"\r\n\r\n", 1)
        hdr_txt = hdr_blob.decode("utf-8", "ignore")
        name_m = re.search(r'name="([^"]+)"', hdr_txt, re.IGNORECASE)
        fname_m = re.search(r'filename="([^"]+)"', hdr_txt, re.IGNORECASE)
        ct_m = re.search(r"^Content-Type:\s*([^\r\n;]+)", hdr_txt, re.IGNORECASE | re.MULTILINE)
        field_name = (name_m.group(1) if name_m else "").strip()
        if fname_m:
            filename = fname_m.group(1).strip() or filename
            mime_type = (ct_m.group(1).strip().lower() if ct_m else "")
            file_bytes = payload
        elif field_name == "profile":
            profile = payload.decode("utf-8", "ignore").strip()
        elif field_name == "filename" and payload:
            filename = payload.decode("utf-8", "ignore").strip() or filename
        elif field_name == "mime_type" and payload:
            mime_type = payload.decode("utf-8", "ignore").strip().lower()
    if not file_bytes:
        raise ValueError("Multipart upload contains no file payload")
    return filename, mime_type, file_bytes, profile


class _DaemonThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


def create_gateway_server(
    db_path: str | Path,
    tenants_dir: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8770,
    max_active_slots: int = 2,
    max_frozen_rescue_slots: int = 8,
    rescue_ttl_seconds: float = 900.0,
    admin_token: str | None = None,
    require_auth: bool = True,
    access_passcode: str | None = None,
    backend: str | None = None,
    planner_factory=None,
    decision_factory=None,
    egress_checker=None,
    turbo_reviewer=None,
) -> tuple[ThreadingHTTPServer, SkyServiceEngine, TaskStore]:
    store = TaskStore(db_path)
    pstore = ProfileStore(tenants_dir)
    srv_holder: list[ThreadingHTTPServer] = []

    engine = SkyServiceEngine(
        store,
        pstore,
        max_active_slots=max_active_slots,
        max_frozen_rescue_slots=max_frozen_rescue_slots,
        rescue_ttl_seconds=rescue_ttl_seconds,
        base_url=normalize_public_base_url(f"http://{host}:{port}", fallback_port=port),
        backend=backend,
        planner_factory=planner_factory,
        decision_factory=decision_factory,
        egress_checker=egress_checker,
    ).start()
    mcp = SkyMcpDispatcher(engine, allow_local_paths=False)
    master_admin = admin_token or os.environ.get("SKY_ADMIN_TOKEN")
    ws = WorkspaceCoordinator(
        engine,
        require_auth=require_auth,
        owner_passcode=access_passcode,
        turbo_reviewer=turbo_reviewer,
    )
    engine.workspace = ws

    class GatewayHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        workspace = ws

        def setup(self) -> None:
            super().setup()
            try:
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

        def log_message(self, *args):  # noqa: D401
            pass

        def _allowed_cors_origin(self) -> str | None:
            raw_cfg = (os.environ.get("SKY_CANVAS_CORS_ORIGIN") or "").strip()
            req_orig = (self.headers.get("Origin") or "").strip()
            if not raw_cfg or not req_orig:
                return None
            allowed = {o.strip().rstrip("/") for o in raw_cfg.split(",") if o.strip()}
            if req_orig.rstrip("/") in allowed:
                return req_orig.rstrip("/")
            return None

        def _send(
            self,
            code: int,
            body: bytes | str,
            ctype: str = "application/json; charset=utf-8",
            *,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            raw = b"" if code in (204, 304) else (body.encode("utf-8") if isinstance(body, str) else body)
            self.send_response(code)
            if code not in (204, 304):
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if code in (400, 401, 403, 404, 409, 413):
                raw_cl_hdr = self.headers.get("Content-Length")
                has_unread_or_bad_cl = False
                if raw_cl_hdr is not None and str(raw_cl_hdr).strip() != "":
                    try:
                        has_unread_or_bad_cl = int(raw_cl_hdr) > 0
                    except ValueError:
                        has_unread_or_bad_cl = True
                if has_unread_or_bad_cl:
                    self.close_connection = True
                    self.send_header("Connection", "close")
            if ctype.startswith("text/html"):
                self.send_header("X-Frame-Options", "SAMEORIGIN")
                self.send_header("Referrer-Policy", "no-referrer")
            cors_orig = self._allowed_cors_origin()
            if cors_orig:
                self.send_header("Access-Control-Allow-Origin", cors_orig)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Accept, X-Sky-Api-Key, X-Sky-Token, X-Sky-Workspace, Idempotency-Key")
            if extra_headers:
                for hk, hv in extra_headers.items():
                    self.send_header(hk, hv)
            self.end_headers()
            if raw:
                try:
                    self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def do_OPTIONS(self) -> None:  # noqa: N802
            self._send(204, b"", "text/plain; charset=utf-8")

        def _json(self, code: int, payload: Any) -> None:
            self._send(code, "" if payload is None else json.dumps(payload, ensure_ascii=False))

        def _read_json_any(self) -> Any:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return {}
            if n > 25 * 1024 * 1024:
                raise ValueError("Payload exceeds 25MB limit")
            raw = self.rfile.read(n).decode("utf-8")
            return json.loads(raw) if raw else {}

        def _read_json(self) -> dict[str, Any]:
            parsed = self._read_json_any()
            if not isinstance(parsed, dict):
                raise ValueError("Expected JSON object payload")
            return parsed

        def _extract_bearer(self) -> str | None:
            auth = self.headers.get("Authorization") or ""
            if auth.lower().startswith("bearer "):
                return auth[7:].strip()
            return self.headers.get("X-Sky-Api-Key") or self.headers.get("X-Sky-Token")

        def _resolve_ws_session(self) -> dict[str, Any] | None:
            cookie_hdr = self.headers.get("Cookie") or ""
            sess = self.workspace.gate.verify_cookie(cookie_hdr)
            if sess is not None:
                return sess
            tok = self._extract_bearer()
            if master_admin and tok == master_admin:
                return {"role": "owner", "tenant_id": self.headers.get("X-Sky-Tenant") or "default", "label": "主人工作台", "via_bearer": True}
            rec = store.authenticate_api_key(tok)
            if rec:
                return {"role": "owner", "tenant_id": str(rec["id"]), "label": str(rec.get("name") or "成员"), "via_bearer": True}
            if not self.workspace.gate.is_passcode_enabled() and not require_auth:
                return {"role": "owner", "tenant_id": "default", "label": "主人工作台", "via_open_dev": True}
            return None

        def _require_ws_csrf_if_cookie(self, sess: dict[str, Any]) -> bool:
            if sess.get("via_bearer") or sess.get("via_open_dev"):
                return True
            return (self.headers.get("X-Sky-Workspace") or "").strip() == "1"

        def _resolve_tenant(self) -> str | None:
            tok = self._extract_bearer()
            if master_admin and tok == master_admin:
                return self.headers.get("X-Sky-Tenant") or "default"
            rec = store.authenticate_api_key(tok)
            if rec:
                return str(rec["id"])
            if not require_auth and not self.workspace.gate.is_passcode_enabled() and not tok:
                return "default"
            return None

        def _send_unauth_html_or_json(self, msg: str = "Missing or invalid tenant API key") -> None:
            accept_hdr = (self.headers.get("Accept") or "").lower()
            if "text/html" in accept_hdr:
                return self._send(
                    401,
                    render_workspace_html({
                        "authenticated": False,
                        "gate": self.workspace.gate.status_summary(is_owner=False),
                        "ai_live_enabled": bool(os.environ.get("DEEPSEEK_API_KEY")),
                    }),
                    "text/html; charset=utf-8",
                )
            return self._json(401, {"error": msg})

        def _console_snapshot(self, tenant_id: str) -> dict[str, Any]:
            prof_names = pstore.list_names(tenant_id=tenant_id)
            profs = []
            for pn in prof_names:
                pd = pstore.load(pn, tenant_id=tenant_id).to_dict()
                pd["media_files"] = len(pstore.list_media(pn, tenant_id=tenant_id))
                profs.append(pd)
            t_list = store.list(tenant_id=tenant_id, limit=25)
            for t in t_list:
                t["rescue_url"] = engine.rescue.rescue_url_for_task(int(t["id"]))
            return {
                "tenant_id": tenant_id,
                "slots": engine.slot_manager.snapshot_stats(tenant_id=tenant_id, include_profiles=True),
                "usage": store.summarize_usage(tenant_id),
                "campaigns": store.list_campaigns(tenant_id=tenant_id, limit=12),
                "profiles": profs,
                "tasks": t_list,
                "playbooks": store.list_playbooks(tenant_id=tenant_id),
                "mailboxes": engine.mailbox_vault.list_mailboxes(tenant_id),
                "credentials": engine.credential_vault.list_credentials(tenant_id),
            }

        # -- GET routes -----------------------------------------------------
        def do_GET(self) -> None:
            u = urlparse(self.path)
            q = parse_qs(u.query)

            if u.path == "/api/health":
                return self._json(200, {"ok": True, "slots": engine.slot_manager.snapshot_stats(include_profiles=False)})

            def _pin_cookie_valid(tenant_id_check: str) -> bool:
                guard = getattr(engine, "team_pin_guard", None)
                if guard is None:
                    return True
                cookie_hdr = self.headers.get("Cookie") or ""
                dev_fp = self.headers.get("User-Agent") or ""
                ver = guard.verify_cookie(cookie_hdr, tenant_id=tenant_id_check, device_fingerprint=dev_fp)
                return bool(ver.get("valid"))

            # Public capability-token rescue shell (link-preview-bot safe!)
            if u.path.startswith("/rescue/"):
                raw_tok = u.path.split("/rescue/", 1)[1].strip("/")
                info = engine.rescue.inspect_shell(raw_tok)
                if info and info.get("usable") and getattr(engine, "team_pin_guard", None) is not None:
                    if not _pin_cookie_valid(str(info.get("tenant_id") or "default")):
                        return self._send(
                            200,
                            render_checkin_html(raw_tok, {"usable": True, "device_label": info.get("profile")}, require_pin=True, pin_verified=False)
                            .replace(f"/api/checkin/{raw_tok}/pin", f"/api/rescue/{raw_tok}/pin"),
                            "text/html; charset=utf-8",
                        )
                code = 200 if (info and info.get("usable")) else 410
                return self._send(code, render_rescue_html(raw_tok, info), "text/html; charset=utf-8")

            if u.path.startswith("/checkin/"):
                btok = u.path.split("/checkin/", 1)[1].strip("/")
                info = engine.checkin.inspect_batch(btok)
                if info and info.get("usable") and getattr(engine, "team_pin_guard", None) is not None:
                    pin_ok = _pin_cookie_valid(str(info.get("tenant_id") or "default"))
                    return self._send(
                        200,
                        render_checkin_html(btok, info, require_pin=True, pin_verified=pin_ok),
                        "text/html; charset=utf-8",
                    )
                code = 200 if (info and info.get("usable")) else 410
                return self._send(code, render_checkin_html(btok, info), "text/html; charset=utf-8")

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

            # Streamable HTTP MCP probe guard
            if u.path == "/mcp":
                return self._send(
                    405,
                    json.dumps({"error": "Use POST /mcp for Streamable HTTP JSON-RPC"}, ensure_ascii=False),
                    extra_headers={"Allow": "POST, OPTIONS"},
                )

            # Open-source infinite canvas direct bridge UI (`/canvas`) — accepts API key OR valid Workspace cookie!
            if u.path == "/canvas":
                tid = self._resolve_tenant()
                if tid is None and (q.get("api_key") or [None])[0]:
                    rec = store.authenticate_api_key(q["api_key"][0])
                    tid = str(rec["id"]) if rec else None
                if tid is None:
                    ws_sess = self.workspace.gate.verify_cookie(self.headers.get("Cookie") or "")
                    if ws_sess is not None:
                        tid = str(ws_sess["tenant_id"])
                if tid is None:
                    return self._send_unauth_html_or_json("Missing or invalid tenant API key")
                req_host = (self.headers.get("Host") or "").strip()
                if req_host and re.fullmatch(r"[A-Za-z0-9.\-:\[\]]{1,120}", req_host):
                    xf_proto = (self.headers.get("X-Forwarded-Proto") or "").split(",", 1)[0].strip().lower()
                    req_scheme = xf_proto if xf_proto in ("http", "https") else "http"
                    req_base = f"{req_scheme}://{req_host}"
                else:
                    req_base = engine.rescue.base_url
                cfgs = generate_canvas_mcp_configs(req_base)
                return self._send(200, render_canvas_mcp_app_html({"tenant_id": tid, "configs": cfgs}), "text/html; charset=utf-8")

            # Official v1.5 Muse-style Super-Agent Web Workspace (`/` and `/app`)
            if u.path in ("/", "/app"):
                ws_sess = self._resolve_ws_session()
                return self._send(
                    200,
                    render_workspace_html({
                        "authenticated": ws_sess is not None,
                        "gate": self.workspace.gate.status_summary(is_owner=bool(ws_sess and ws_sess.get("role") == "owner")),
                        "turbo_mode": self.workspace.is_turbo_mode(str(ws_sess["tenant_id"])) if ws_sess is not None else False,
                        "ai_live_enabled": bool(os.environ.get("DEEPSEEK_API_KEY")),
                    }),
                    "text/html; charset=utf-8",
                )

            # v1.5 Workspace API (GET)
            if u.path == "/api/v1/workspace/bootstrap":
                ws_sess = self._resolve_ws_session()
                if ws_sess is None:
                    return self._json(200, {
                        "ok": True,
                        "authenticated": False,
                        "gate": ws.gate.status_summary(is_owner=False),
                    })
                return self._json(200, ws.bootstrap(
                    str(ws_sess["tenant_id"]),
                    role=str(ws_sess["role"]),
                    label=str(ws_sess["label"]),
                ))

            if u.path.startswith("/api/v1/workspace/"):
                ws_sess = self._resolve_ws_session()
                if ws_sess is None:
                    return self._json(401, {"error": "请先输入访问口令或邀请令牌"})
                ws_tid = str(ws_sess["tenant_id"])

                if u.path == "/api/v1/workspace/gate":
                    if ws_sess.get("role") != "owner":
                        return self._json(403, {"error": "仅工作台主人可管理访问门禁"})
                    return self._json(200, {"ok": True, "gate": ws.gate.status_summary(is_owner=True)})

                if u.path == "/api/v1/workspace/stage/state":
                    return self._json(200, {"ok": True, "stage": ws.get_stage_state(ws_tid)})

                if u.path == "/api/v1/workspace/memory":
                    return self._json(200, ws.get_memory(ws_tid))

                if u.path == "/api/v1/workspace/turbo":
                    return self._json(200, {"ok": True, "turbo_mode": ws.is_turbo_mode(ws_tid)})

                # v1.6 Growth Operations OS — Global SSE Event Bus
                if u.path == "/api/v1/workspace/events":
                    last_eid_hdr = self.headers.get("Last-Event-ID") or (q.get("last_event_id") or ["0"])[0]
                    try:
                        last_eid = int(last_eid_hdr or 0)
                    except ValueError:
                        last_eid = 0
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    self.end_headers()
                    try:
                        self.wfile.write(b"retry: 1200\n: connected\n\n")
                        self.wfile.flush()
                        deadline = __import__("time").time() + 3600.0
                        while __import__("time").time() < deadline:
                            evs = ws.subscribe_global_events(ws_tid, last_event_id=last_eid, timeout=10.0)
                            if not evs:
                                self.wfile.write(b": ping\n\n")
                                self.wfile.flush()
                                continue
                            for ev in evs:
                                last_eid = int(ev["id"])
                                clean_ev_data = _strip_tenant_id(ev["data"])
                                chunk = (
                                    f"id: {last_eid}\n"
                                    f"event: {ev['event']}\n"
                                    f"data: {json.dumps(clean_ev_data, ensure_ascii=False)}\n\n"
                                ).encode("utf-8")
                                self.wfile.write(chunk)
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    return

                # v1.6 Canonical GET routes
                if u.path == "/api/v1/workspace/platforms":
                    return self._json(200, ws.get_platforms_capabilities())

                if u.path == "/api/v1/workspace/media":
                    return self._json(200, ws.list_media(ws_tid, profile=(q.get("profile") or [""])[0]))

                if u.path.startswith("/api/v1/workspace/media/"):
                    mid = unquote(u.path.split("/api/v1/workspace/media/", 1)[1].strip("/"))
                    found = ws.read_media(ws_tid, mid)
                    if found is None:
                        return self._json(404, {"error": "媒体文件不存在"})
                    mbytes, mmime, _mfname = found
                    return self._send(
                        200,
                        mbytes,
                        mmime,
                        extra_headers={"Cache-Control": "private, max-age=3600"},
                    )

                if u.path == "/api/v1/workspace/publish/slots":
                    try:
                        cnt_i = int((q.get("count") or ["10"])[0])
                    except ValueError:
                        cnt_i = 10
                    return self._json(200, ws.get_publish_slots(
                        ws_tid,
                        profile=(q.get("profile") or q.get("account") or [""])[0],
                        site=(q.get("site") or [""])[0],
                        count=cnt_i,
                    ))

                if u.path == "/api/v1/workspace/publish/groups":
                    try:
                        lim_i = int((q.get("limit") or ["100"])[0])
                    except ValueError:
                        lim_i = 100
                    return self._json(200, ws.list_publish_groups(
                        ws_tid,
                        status=(q.get("status") or [""])[0],
                        profile=(q.get("profile") or q.get("account") or [""])[0],
                        site=(q.get("site") or [""])[0],
                        limit=lim_i,
                    ))

                if u.path.startswith("/api/v1/workspace/publish/groups/"):
                    gid = unquote(u.path.split("/api/v1/workspace/publish/groups/", 1)[1].strip("/"))
                    grp = store.get_publish_group(gid, tenant_id=ws_tid)
                    if grp is None:
                        return self._json(404, {"error": "内容组不存在"})
                    fmt_g = ws._format_publish_group(grp)
                    return self._json(200, {"ok": True, "group": fmt_g})

                if u.path == "/api/v1/workspace/leads":
                    try:
                        ms_i = int((q.get("min_score") or ["0"])[0])
                        lim_i = int((q.get("limit") or ["100"])[0])
                    except ValueError:
                        return self._json(400, {"error": "无效数字参数"})
                    return self._json(200, ws.list_leads_inbox(
                        ws_tid,
                        stage=(q.get("stage") or [""])[0],
                        site=(q.get("site") or [""])[0],
                        account=(q.get("account") or q.get("profile") or [""])[0],
                        min_score=ms_i,
                        limit=lim_i,
                    ))

                if u.path == "/api/v1/workspace/watchlists":
                    return self._json(200, ws.list_watchlists(
                        ws_tid,
                        site=(q.get("site") or [""])[0],
                        profile=(q.get("profile") or [None])[0],
                        tier=(q.get("tier") or [""])[0],
                        enabled_only=(q.get("enabled_only") or [""])[0] in ("1", "true", "yes"),
                    ))

                if u.path == "/api/v1/workspace/pulses/runs":
                    mid_raw = (q.get("mission_id") or [""])[0]
                    mid_val = int(mid_raw) if mid_raw.isdigit() else None
                    try:
                        lim_i = int((q.get("limit") or ["50"])[0])
                    except ValueError:
                        lim_i = 50
                    return self._json(200, ws.list_pulse_runs(
                        ws_tid,
                        mission_id=mid_val,
                        profile=(q.get("profile") or q.get("account") or [""])[0],
                        status=(q.get("status") or [""])[0],
                        limit=lim_i,
                    ))

                if u.path == "/api/v1/workspace/telemetry":
                    try:
                        days_i = int((q.get("days") or ["7"])[0])
                        lim_i = int((q.get("limit") or ["100"])[0])
                    except ValueError:
                        return self._json(400, {"error": "无效数字参数"})
                    return self._json(200, ws.get_telemetry(
                        ws_tid,
                        days=days_i,
                        site=(q.get("site") or [""])[0],
                        profile=(q.get("profile") or q.get("account") or [""])[0],
                        winner_only=(q.get("winner_only") or [""])[0] in ("1", "true", "yes"),
                        limit=lim_i,
                    ))

                if u.path == "/api/v1/workspace/checkin/batch":
                    return self._json(200, ws.get_checkin_batch_summary(ws_tid))

                if u.path.startswith("/api/v1/workspace/tasks/"):
                    t_rest = u.path.split("/api/v1/workspace/tasks/", 1)[1].strip("/")
                    if t_rest.endswith("/keyframes"):
                        tid_s = t_rest.rsplit("/keyframes", 1)[0].strip("/")
                        if not tid_s.isdigit():
                            return self._json(400, {"error": "无效任务"})
                        tid_i = int(tid_s)
                        if store.get(tid_i, tenant_id=ws_tid) is None:
                            return self._json(404, {"error": "任务不存在"})
                        return self._json(200, {"ok": True, "keyframes": ws.list_task_keyframes(ws_tid, tid_i)})
                    if "/keyframes/" in t_rest:
                        tid_s, kf_part = t_rest.split("/keyframes/", 1)
                        tid_s = tid_s.strip("/")
                        kf_part = kf_part.strip("/").removesuffix(".jpg")
                        if not tid_s.isdigit() or not kf_part.isdigit():
                            return self._json(400, {"error": "无效帧序号"})
                        tid_i = int(tid_s)
                        if store.get(tid_i, tenant_id=ws_tid) is None:
                            return self._json(404, {"error": "任务不存在"})
                        jpg = ws.read_task_keyframe(ws_tid, tid_i, int(kf_part))
                        if not jpg:
                            return self._json(404, {"error": "帧不存在"})
                        return self._send(200, jpg, "image/jpeg")

                if u.path == "/api/v1/workspace/stage/frame":
                    raw_seq = (q.get("seq") or ["-1"])[0]
                    try:
                        c_seq = int(raw_seq)
                    except ValueError:
                        c_seq = -1
                    raw_wait = (q.get("wait_ms") or ["0"])[0]
                    try:
                        w_ms = max(0, min(1500, int(raw_wait)))
                    except ValueError:
                        w_ms = 0
                    code, jpg, hdrs = ws.grab_stage_frame(ws_tid, client_seq=c_seq, wait_ms=w_ms)
                    if code == 304:
                        if (q.get("unchanged") or [""])[0] == "json":
                            hdrs2 = dict(hdrs)
                            hdrs2["X-Unchanged"] = "1"
                            return self._send(200, b'{"unchanged":true}', "application/json; charset=utf-8", extra_headers=hdrs2)
                        if (q.get("unchanged") or [""])[0] == "204":
                            hdrs2 = dict(hdrs)
                            hdrs2["X-Unchanged"] = "1"
                            return self._send(204, b"", "text/plain; charset=utf-8", extra_headers=hdrs2)
                        return self._send(304, b"", "image/jpeg", extra_headers=hdrs)
                    if code == 204:
                        return self._send(204, b"", "text/plain; charset=utf-8", extra_headers=hdrs)
                    return self._send(200, jpg, "image/jpeg", extra_headers=hdrs)

                m_thr = u.path.split("/api/v1/workspace/threads/", 1)
                if len(m_thr) == 2:
                    rest = m_thr[1].strip("/")
                    if rest.endswith("/stream"):
                        tid_s = rest.rsplit("/stream", 1)[0].strip("/")
                        if not tid_s.isdigit():
                            return self._json(400, {"error": "无效会话"})
                        thr_id = int(tid_s)
                        if store.get_workspace_thread(thr_id, tenant_id=ws_tid) is None:
                            return self._json(404, {"error": "会话不存在"})
                        last_eid_hdr = self.headers.get("Last-Event-ID") or (q.get("last_event_id") or ["0"])[0]
                        try:
                            last_eid = int(last_eid_hdr or 0)
                        except ValueError:
                            last_eid = 0
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Connection", "keep-alive")
                        self.send_header("X-Accel-Buffering", "no")
                        self.end_headers()
                        try:
                            self.wfile.write(b"retry: 1200\n: connected\n\n")
                            self.wfile.flush()
                            deadline = __import__("time").time() + 3600.0
                            while __import__("time").time() < deadline:
                                evs = ws.bus.wait_events(thr_id, last_eid, timeout=10.0)
                                if not evs:
                                    self.wfile.write(b": ping\n\n")
                                    self.wfile.flush()
                                    continue
                                for ev in evs:
                                    last_eid = int(ev["id"])
                                    chunk = (
                                        f"id: {last_eid}\n"
                                        f"event: {ev['event']}\n"
                                        f"data: {json.dumps(ev['data'], ensure_ascii=False)}\n\n"
                                    ).encode("utf-8")
                                    self.wfile.write(chunk)
                                self.wfile.flush()
                        except (BrokenPipeError, ConnectionResetError, OSError):
                            pass
                        return

                    if rest.endswith("/keyframes"):
                        tid_s = rest.rsplit("/keyframes", 1)[0].strip("/")
                        if not tid_s.isdigit():
                            return self._json(400, {"error": "无效会话"})
                        thr_id = int(tid_s)
                        if store.get_workspace_thread(thr_id, tenant_id=ws_tid) is None:
                            return self._json(404, {"error": "会话不存在"})
                        return self._json(200, {"ok": True, "keyframes": ws.list_thread_keyframes(thr_id, ws_tid)})

                    if "/keyframes/" in rest:
                        tid_s, kf_part = rest.split("/keyframes/", 1)
                        tid_s = tid_s.strip("/")
                        kf_part = kf_part.strip("/").removesuffix(".jpg")
                        if not tid_s.isdigit() or not kf_part.isdigit():
                            return self._json(400, {"error": "无效帧序号"})
                        thr_id = int(tid_s)
                        if store.get_workspace_thread(thr_id, tenant_id=ws_tid) is None:
                            return self._json(404, {"error": "会话不存在"})
                        jpg = ws.get_thread_keyframe_jpeg(thr_id, ws_tid, int(kf_part))
                        if not jpg:
                            return self._json(404, {"error": "帧不存在"})
                        return self._send(200, jpg, "image/jpeg")

                    if rest.isdigit():
                        det = ws.get_thread_detail(int(rest), ws_tid)
                        if det is None:
                            return self._json(404, {"error": "会话不存在"})
                        return self._json(200, det)

                return self._json(404, {"error": "not found"})

            # Operator / tenant telemetry console (`/console` remains 100% intact)
            if u.path == "/console":
                tid = self._resolve_tenant()
                if tid is None and (q.get("api_key") or [None])[0]:
                    rec = store.authenticate_api_key(q["api_key"][0])
                    tid = str(rec["id"]) if rec else None
                if tid is None:
                    ws_sess = self.workspace.gate.verify_cookie(self.headers.get("Cookie") or "")
                    if ws_sess is not None and ws_sess.get("role") == "owner":
                        tid = str(ws_sess["tenant_id"])
                if tid is None:
                    return self._send_unauth_html_or_json("Missing or invalid tenant API key")
                snap = self._console_snapshot(tid)
                return self._send(200, render_console_html(snap), "text/html; charset=utf-8")

            # `/api/v1/canvas` accepts API key OR valid Workspace cookie (read-only GET)
            if u.path == "/api/v1/canvas":
                tid = self._resolve_tenant()
                if tid is None:
                    ws_sess = self.workspace.gate.verify_cookie(self.headers.get("Cookie") or "")
                    if ws_sess is not None:
                        tid = str(ws_sess["tenant_id"])
                if tid is None:
                    return self._json(401, {"error": "Unauthorized"})
                return self._json(
                    200,
                    mcp.call_tool(
                        "sky_canvas_bridge",
                        {"action": (q.get("action") or ["mcp_config"])[0]},
                        tenant_id=tid,
                    ),
                )

            # Authenticated tenant REST endpoints (`/api/v1/*` accepts API key OR valid owner Workspace cookie)
            tid = self._resolve_tenant()
            if tid is None and u.path.startswith("/api/v1/"):
                ws_sess_api = self.workspace.gate.verify_cookie(self.headers.get("Cookie") or "")
                if ws_sess_api is not None and ws_sess_api.get("role") == "owner":
                    tid = str(ws_sess_api["tenant_id"])
            if tid is None:
                return self._json(401, {"error": "Unauthorized"})

            if u.path == "/api/v1/overview":
                return self._json(200, self._console_snapshot(tid))

            if u.path == "/api/v1/tasks":
                res = mcp.call_tool("sky_task_status", {}, tenant_id=tid)
                return self._json(200, res)

            if u.path.startswith("/api/v1/tasks/"):
                task_id_s = u.path.split("/api/v1/tasks/", 1)[1].strip("/")
                if not task_id_s.isdigit():
                    return self._json(400, {"error": "invalid task id"})
                try:
                    wait_s = float((q.get("wait") or ["0"])[0])
                except (TypeError, ValueError):
                    return self._json(400, {"error": "invalid numeric query parameter: wait"})
                try:
                    if wait_s > 0:
                        res = mcp.call_tool("sky_task_wait", {"task_id": int(task_id_s), "timeout_seconds": wait_s}, tenant_id=tid)
                    else:
                        res = mcp.call_tool("sky_task_status", {"task_id": int(task_id_s)}, tenant_id=tid)
                    return self._json(200, res)
                except PermissionError as exc:
                    return self._json(404, {"error": str(exc)})

            if u.path == "/api/v1/usage":
                return self._json(200, {"ok": True, "tenant_id": tid, "usage": store.summarize_usage(tid)})

            if u.path == "/api/v1/campaigns":
                return self._json(200, {"ok": True, "campaigns": store.list_campaigns(tenant_id=tid, limit=25)})

            if u.path.startswith("/api/v1/campaigns/"):
                cid_s = u.path.split("/api/v1/campaigns/", 1)[1].strip("/")
                if not cid_s.isdigit():
                    return self._json(400, {"error": "invalid campaign id"})
                try:
                    wait_s = float((q.get("wait") or ["0"])[0])
                except (TypeError, ValueError):
                    return self._json(400, {"error": "invalid numeric query parameter: wait"})
                try:
                    if wait_s > 0:
                        store.wait_for_campaign(int(cid_s), tenant_id=tid, timeout=wait_s, wake_on_rescue=True)
                    res = mcp.call_tool("sky_task_status", {"campaign_id": int(cid_s)}, tenant_id=tid)
                    return self._json(200, res)
                except PermissionError as exc:
                    return self._json(404, {"error": str(exc)})

            if u.path == "/api/v1/memory":
                return self._json(200, mcp.call_tool("sky_memory_upsert", {"action": "read"}, tenant_id=tid))

            if u.path == "/api/v1/mailboxes":
                return self._json(200, mcp.call_tool("sky_mailbox_upsert", {"action": "list"}, tenant_id=tid))

            if u.path == "/api/v1/credentials":
                return self._json(200, mcp.call_tool("sky_credential_upsert", {"action": "list"}, tenant_id=tid))

            if u.path == "/api/v1/leads":
                try:
                    min_score_i = int((q.get("min_score") or ["0"])[0])
                    limit_i = int((q.get("limit") or ["50"])[0])
                except (TypeError, ValueError):
                    return self._json(400, {"error": "invalid numeric query parameter: min_score/limit"})
                return self._json(
                    200,
                    mcp.call_tool(
                        "sky_leads_manage",
                        {
                            "action": "search",
                            "query": (q.get("q") or q.get("query") or [""])[0],
                            "site": (q.get("site") or [""])[0],
                            "min_score": min_score_i,
                            "stage": (q.get("stage") or [""])[0],
                            "limit": limit_i,
                        },
                        tenant_id=tid,
                    ),
                )

            if u.path == "/api/v1/quotas":
                return self._json(200, mcp.call_tool("sky_commander_run", {"action": "get_quotas"}, tenant_id=tid))

            if u.path.startswith("/api/v1/artifacts/"):
                aid = unquote(u.path.split("/api/v1/artifacts/", 1)[1].strip("/"))
                art = store.get_artifact(aid, tenant_id=tid, include_host_path=True)
                if art is None:
                    return self._json(404, {"error": "artifact not found"})
                try:
                    hp = pstore.verify_artifact_file_path(
                        str(art["profile"]), str(art["host_path"]), tenant_id=tid
                    )
                except PermissionError as exc:
                    return self._json(403, {"error": str(exc)})
                if not hp.is_file():
                    return self._json(404, {"error": "artifact file unavailable"})
                safe_disp_name = str(art["filename"]).replace('"', "_").replace("\r", "").replace("\n", "")
                size_b = hp.stat().st_size
                self.send_response(200)
                self.send_header("Content-Type", str(art.get("mime_type") or "application/octet-stream"))
                self.send_header("Content-Length", str(size_b))
                self.send_header("Content-Disposition", f'attachment; filename="{safe_disp_name}"')
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                try:
                    with hp.open("rb") as fh:
                        while True:
                            blk = fh.read(65536)
                            if not blk:
                                break
                            self.wfile.write(blk)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return

            return self._json(404, {"error": "not found"})

        # -- POST routes ----------------------------------------------------
        def do_POST(self) -> None:
            u = urlparse(self.path)

            def _read_body_or_form() -> dict[str, Any]:
                ctype = (self.headers.get("Content-Type") or "").lower()
                if "application/x-www-form-urlencoded" in ctype:
                    n = int(self.headers.get("Content-Length") or 0)
                    raw_f = self.rfile.read(min(65536, max(0, n))).decode("utf-8", "ignore")
                    parsed_f = parse_qs(raw_f)
                    return {k: (v[0] if v else "") for k, v in parsed_f.items()}
                return self._read_json()

            # Morning device-grouped checkin actions (`/api/checkin/<batch_token>/<action>`)
            if u.path.startswith("/api/checkin/"):
                tail = u.path.split("/api/checkin/", 1)[1]
                if "/" not in tail:
                    return self._json(404, {"error": "not found"})
                btok, action = tail.rsplit("/", 1)
                btok = btok.strip("/")
                def _parse_bool(val: Any, default: bool = True) -> bool:
                    if val is None:
                        return default
                    if isinstance(val, bool):
                        return val
                    if isinstance(val, (int, float)):
                        return bool(val)
                    return str(val).strip().lower() not in ("false", "0", "no", "off", "")

                try:
                    info = engine.checkin.inspect_batch(btok)
                    if info is None or not info.get("usable"):
                        return self._json(410, {"error": "Checkin batch expired or invalid"})
                    t_owner = str(info.get("tenant_id") or "default")
                    guard = getattr(engine, "team_pin_guard", None)
                    body = _read_body_or_form()
                    client_ip = str((self.client_address or ("",))[0] or "")
                    if action == "pin":
                        if guard is None:
                            return self._json(200, {"ok": True, "pin_required": False})
                        issued = guard.issue_for_pin(
                            str(body.get("pin") or ""),
                            tenant_id=t_owner,
                            device_fingerprint=self.headers.get("User-Agent") or "",
                            rate_limit_key=f"{t_owner}:{client_ip}",
                        )
                        raw_resp = json.dumps({"ok": True, "expires_at": issued["expires_at"]}, ensure_ascii=False).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.send_header("Content-Length", str(len(raw_resp)))
                        self.send_header("Set-Cookie", issued["set_cookie"])
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(raw_resp)
                        return
                    if guard is not None:
                        ver = guard.verify_cookie(
                            self.headers.get("Cookie") or "",
                            tenant_id=t_owner,
                            device_fingerprint=self.headers.get("User-Agent") or "",
                        )
                        if not ver.get("valid"):
                            return self._json(403, {"error": f"team_pin_required:{ver.get('reason')}"})
                    if action == "next":
                        return self._json(200, engine.checkin.start_next_account(btok))
                    if action == "refresh":
                        return self._json(200, engine.checkin.refresh_active_qr(btok))
                    if action == "complete":
                        return self._json(
                            200,
                            engine.checkin.complete_current(
                                btok,
                                success=_parse_bool(body.get("success"), default=True),
                                note=str(body.get("note") or ""),
                            ),
                        )
                except PermissionError as exc:
                    return self._json(403, {"error": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    return self._json(400, {"error": str(exc)})
                return self._json(404, {"error": "unknown checkin endpoint"})

            # One-time rescue actions (capability-token authenticated)
            if u.path.startswith("/api/rescue/"):
                tail = u.path.split("/api/rescue/", 1)[1]
                if "/" not in tail:
                    return self._json(404, {"error": "not found"})
                raw_tok, action = tail.rsplit("/", 1)
                raw_tok = raw_tok.strip("/")
                try:
                    guard = getattr(engine, "team_pin_guard", None)
                    info = engine.rescue.inspect_shell(raw_tok)
                    body = _read_body_or_form()
                    client_ip = str((self.client_address or ("",))[0] or "")
                    if action == "pin":
                        if info is None or not info.get("usable"):
                            return self._json(410, {"error": "Rescue session expired or invalid"})
                        if guard is None:
                            return self._json(200, {"ok": True, "pin_required": False})
                        t_owner = str(info.get("tenant_id") or "default")
                        issued = guard.issue_for_pin(
                            str(body.get("pin") or ""),
                            tenant_id=t_owner,
                            device_fingerprint=self.headers.get("User-Agent") or "",
                            rate_limit_key=f"{t_owner}:{client_ip}",
                        )
                        raw_resp = json.dumps({"ok": True, "expires_at": issued["expires_at"]}, ensure_ascii=False).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.send_header("Content-Length", str(len(raw_resp)))
                        self.send_header("Set-Cookie", issued["set_cookie"])
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(raw_resp)
                        return
                    if guard is not None and info is not None:
                        ver = guard.verify_cookie(
                            self.headers.get("Cookie") or "",
                            tenant_id=str(info.get("tenant_id") or "default"),
                            device_fingerprint=self.headers.get("User-Agent") or "",
                        )
                        if not ver.get("valid"):
                            return self._json(403, {"error": f"team_pin_required:{ver.get('reason')}"})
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
                return self._json(404, {"error": "unknown rescue endpoint"})

            # v1.5 Workspace auth endpoints (login / logout; supports both `/auth/*` and `/gate/*` aliases)
            if u.path in ("/api/v1/workspace/auth/login", "/api/v1/workspace/gate/login"):
                try:
                    body = self._read_json()
                    client_ip = str((self.client_address or ("",))[0] or "local")
                    res = ws.gate.login(str(body.get("secret") or body.get("passcode") or ""), client_ip=client_ip)
                    set_ck = res.pop("set_cookie")
                    return self._send(
                        200,
                        json.dumps(res, ensure_ascii=False),
                        extra_headers={"Set-Cookie": set_ck},
                    )
                except PermissionError as exc:
                    return self._json(403, {"error": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    return self._json(400, {"error": str(exc)})

            if u.path in ("/api/v1/workspace/auth/logout", "/api/v1/workspace/gate/logout"):
                return self._send(
                    200,
                    json.dumps({"ok": True}, ensure_ascii=False),
                    extra_headers={"Set-Cookie": ws.gate.clear_cookie()},
                )

            # v1.5 Workspace authenticated mutating endpoints (CSRF header protected for cookie sessions)
            if u.path.startswith("/api/v1/workspace/"):
                ws_sess = self._resolve_ws_session()
                if ws_sess is None:
                    return self._json(401, {"error": "请先登录工作台"})
                if not self._require_ws_csrf_if_cookie(ws_sess):
                    return self._json(403, {"error": "Missing X-Sky-Workspace CSRF header"})
                ws_tid = str(ws_sess["tenant_id"])
                idem_key_hdr = (self.headers.get("Idempotency-Key") or "").strip()
                try:
                    # Handle binary/multipart media upload BEFORE `_read_json()`
                    if u.path == "/api/v1/workspace/media":
                        ctype_m = (self.headers.get("Content-Type") or "").lower()
                        if "multipart/form-data" in ctype_m:
                            clen = int(self.headers.get("Content-Length") or 0)
                            if clen <= 0 or clen > 25 * 1024 * 1024:
                                raise ValueError("媒体上传大小须在 1B..25MB 之间")
                            raw_mp = self.rfile.read(clen)
                            fname, mmime, fbytes, mprof = _parse_multipart_upload(self.headers.get("Content-Type") or "", raw_mp)
                            return self._json(200, ws.upload_media(ws_tid, fname, fbytes, mmime, profile=mprof))
                        body_m = self._read_json()
                        import base64 as _b64
                        raw_b64 = str(body_m.get("data_b64") or body_m.get("content_base64") or "").strip()
                        if "," in raw_b64 and raw_b64.startswith("data:"):
                            raw_b64 = raw_b64.split(",", 1)[1]
                        if not raw_b64:
                            raise ValueError("缺少媒体数据 data_b64")
                        fbytes = _b64.b64decode(raw_b64)
                        return self._json(200, ws.upload_media(
                            ws_tid,
                            str(body_m.get("filename") or "upload.png"),
                            fbytes,
                            str(body_m.get("mime_type") or ""),
                            profile=str(body_m.get("profile") or ""),
                            width=int(body_m.get("width") or 0),
                            height=int(body_m.get("height") or 0),
                            duration_s=float(body_m.get("duration_s") or 0.0),
                        ))

                    body = self._read_json()
                    if u.path == "/api/v1/workspace/publish/preflight":
                        return self._json(200, ws.preflight_publish(ws_tid, body))

                    if u.path == "/api/v1/workspace/publish/slots":
                        return self._json(200, ws.save_publish_slots(
                            ws_tid,
                            str(body.get("profile") or body.get("account") or ""),
                            site=str(body.get("site") or ""),
                            timezone_id=str(body.get("timezone_id") or ""),
                            rules=list(body.get("rules") or body.get("slots") or []),
                        ))

                    if u.path == "/api/v1/workspace/publish/groups":
                        return self._json(200, ws.create_publish_group(ws_tid, body, idempotency_key=idem_key_hdr))

                    if u.path.startswith("/api/v1/workspace/publish/groups/") and u.path.endswith("/run"):
                        gid = unquote(u.path.split("/api/v1/workspace/publish/groups/", 1)[1].rsplit("/run", 1)[0].strip("/"))
                        return self._json(200, ws.run_publish_group(
                            ws_tid,
                            gid,
                            str(body.get("action") or ""),
                            body,
                            idempotency_key=idem_key_hdr,
                        ))

                    if u.path.startswith("/api/v1/workspace/leads/") and u.path.endswith("/action"):
                        lid_s = u.path.split("/api/v1/workspace/leads/", 1)[1].rsplit("/action", 1)[0].strip("/")
                        if not lid_s.isdigit():
                            return self._json(400, {"error": "无效线索编号"})
                        return self._json(200, ws.act_on_lead(
                            ws_tid,
                            int(lid_s),
                            str(body.get("action") or ""),
                            body,
                        ))

                    if u.path == "/api/v1/workspace/watchlists":
                        return self._json(200, ws.manage_watchlist(ws_tid, body))

                    if u.path.startswith("/api/v1/workspace/pulses/") and u.path.endswith("/run"):
                        pid_s = u.path.split("/api/v1/workspace/pulses/", 1)[1].rsplit("/run", 1)[0].strip("/")
                        if not pid_s.isdigit():
                            return self._json(400, {"error": "无效巡航编号"})
                        return self._json(200, ws.run_pulse_now(ws_tid, int(pid_s)))

                    if u.path.startswith("/api/v1/workspace/telemetry/") and u.path.endswith("/verify"):
                        iid_s = u.path.split("/api/v1/workspace/telemetry/", 1)[1].rsplit("/verify", 1)[0].strip("/")
                        if not iid_s.isdigit():
                            return self._json(400, {"error": "无效记录编号"})
                        return self._json(200, ws.verify_telemetry_post(ws_tid, int(iid_s)))

                    if u.path.startswith("/api/v1/workspace/telemetry/") and u.path.endswith("/remake"):
                        iid_s = u.path.split("/api/v1/workspace/telemetry/", 1)[1].rsplit("/remake", 1)[0].strip("/")
                        if not iid_s.isdigit():
                            return self._json(400, {"error": "无效记录编号"})
                        return self._json(200, ws.remake_from_winner(
                            ws_tid,
                            int(iid_s),
                            profile=str(body.get("profile") or body.get("account") or ""),
                        ))

                    if u.path.startswith("/api/v1/workspace/accounts/") and u.path.endswith("/config"):
                        prof_s = unquote(u.path.split("/api/v1/workspace/accounts/", 1)[1].rsplit("/config", 1)[0].strip("/"))
                        return self._json(200, ws.update_account_config(ws_tid, prof_s, body))

                    if u.path == "/api/v1/workspace/checkin/batch":
                        return self._json(200, ws.create_checkin_batch(
                            ws_tid,
                            device_label=str(body.get("device_label") or ""),
                            profiles=list(body["profiles"]) if isinstance(body.get("profiles"), list) else None,
                        ))

                    if u.path == "/api/v1/workspace/stage/attach":
                        if body.get("task_id") is None:
                            raise ValueError("缺少 task_id")
                        return self._json(200, ws.attach_stage_to_task(
                            ws_tid,
                            int(body["task_id"]),
                            context_label=str(body.get("context_label") or ""),
                        ))

                    if u.path == "/api/v1/workspace/gate":
                        if ws_sess.get("role") != "owner":
                            return self._json(403, {"error": "仅工作台主人可修改访问门禁"})
                        g_act = str(body.get("action") or "update").lower()
                        if g_act == "create_invite":
                            inv = store.create_workspace_invite(
                                str(body.get("label") or "受邀成员"),
                                max_uses=int(body.get("max_uses") if body.get("max_uses") is not None else 1),
                                ttl_hours=float(body.get("ttl_hours") if body.get("ttl_hours") is not None else 168.0),
                            )
                            inv.pop("tenant_id", None)
                            return self._json(200, {"ok": True, "invite": inv, "gate": ws.gate.status_summary(is_owner=True)})
                        if g_act == "revoke_invite":
                            store.revoke_workspace_invite(str(body.get("invite_id") or ""))
                            return self._json(200, {"ok": True, "gate": ws.gate.status_summary(is_owner=True)})
                        updated_g = ws.gate.update_config(
                            mode=body.get("mode"),
                            new_passcode=body.get("new_passcode"),
                            disable_passcode=bool(body.get("disable_passcode", False)),
                        )
                        return self._json(200, {"ok": True, "gate": updated_g})

                    if u.path == "/api/v1/workspace/threads":
                        t_act = str(body.get("action") or "create").lower()
                        if t_act == "create":
                            return self._json(200, ws.create_thread(
                                ws_tid,
                                title=str(body.get("title") or "新对话"),
                                mode=str(body.get("mode") or "single"),
                                active_profile=str(body.get("active_profile") or ""),
                            ))
                        thr_id = int(body["id"])
                        if t_act == "delete":
                            return self._json(200, ws.delete_thread(thr_id, ws_tid))
                        if t_act == "rename":
                            return self._json(200, ws.update_thread(thr_id, ws_tid, title=str(body.get("title") or "新对话")))
                        if t_act == "pin":
                            return self._json(200, ws.update_thread(thr_id, ws_tid, pinned=bool(body.get("pinned", True))))
                        return self._json(400, {"error": f"unknown thread action: {t_act}"})

                    if u.path.startswith("/api/v1/workspace/threads/"):
                        tail = u.path.split("/api/v1/workspace/threads/", 1)[1].strip("/")
                        if "/" not in tail:
                            return self._json(404, {"error": "not found"})
                        tid_s, t_op = tail.split("/", 1)
                        if not tid_s.isdigit():
                            return self._json(400, {"error": "无效会话"})
                        thr_id = int(tid_s)
                        if t_op == "messages":
                            return self._json(200, ws.send_message(
                                thr_id,
                                ws_tid,
                                str(body.get("text") or ""),
                                mode=str(body.get("mode") or "single"),
                                profile_name=str(body.get("profile") or ""),
                                profiles=list(body.get("profiles") or []),
                                channel_override=str(body.get("channel") or "auto"),
                                planner_mode=str(body.get("planner") or "auto"),
                            ))
                        if t_op == "steer":
                            return self._json(200, ws.steer_thread(thr_id, ws_tid, str(body.get("text") or "")))
                        if t_op == "stop":
                            return self._json(200, ws.stop_thread(thr_id, ws_tid))
                        return self._json(404, {"error": "not found"})

                    if u.path.startswith("/api/v1/workspace/approvals/") and u.path.endswith("/resolve"):
                        aid = u.path.split("/api/v1/workspace/approvals/", 1)[1].rsplit("/resolve", 1)[0].strip("/")
                        return self._json(200, ws.resolve_approval(
                            aid,
                            ws_tid,
                            action=str(body.get("action") or "reject"),
                            edited_text=body.get("edited_text"),
                        ))

                    if u.path == "/api/v1/workspace/accounts/connect":
                        return self._json(200, ws.connect_account(
                            ws_tid,
                            site=str(body.get("site") or "xiaohongshu.com"),
                            label=str(body.get("label") or ""),
                            os_fingerprint=str(body.get("os_fingerprint") or "macos"),
                            proxy=str(body.get("proxy") or ""),
                            username=str(body.get("username") or ""),
                            password=str(body.get("password") or ""),
                            totp_secret=str(body.get("totp_secret") or ""),
                        ))
                    if u.path == "/api/v1/workspace/accounts/complete-login":
                        return self._json(200, ws.complete_account_login(ws_tid, str(body.get("account_id") or "")))
                    if u.path == "/api/v1/workspace/accounts/delete":
                        return self._json(200, ws.delete_account(ws_tid, str(body.get("account_id") or "")))

                    if u.path == "/api/v1/workspace/pulses":
                        return self._json(200, ws.manage_pulse(ws_tid, body))

                    if u.path == "/api/v1/workspace/memory":
                        return self._json(200, ws.update_memory(ws_tid, body))

                    if u.path == "/api/v1/workspace/turbo":
                        raw_en = body.get("enabled") if "enabled" in body else body.get("turbo_mode")
                        if raw_en is None:
                            raise ValueError("请指定 enabled 布尔开关")
                        return self._json(200, ws.set_turbo_mode(ws_tid, _coerce_bool(raw_en)))

                    if u.path == "/api/v1/workspace/stage/open":
                        return self._json(200, ws.open_stage(
                            ws_tid,
                            profile_name=str(body.get("account_id") or body.get("profile") or ""),
                            site=str(body.get("site") or ""),
                            url=str(body.get("url") or ""),
                        ))
                    if u.path == "/api/v1/workspace/stage/takeover":
                        return self._json(200, ws.begin_takeover(ws_tid))
                    if u.path == "/api/v1/workspace/stage/input":
                        return self._json(200, ws.send_stage_input(ws_tid, body))
                    if u.path == "/api/v1/workspace/stage/handback":
                        return self._json(200, ws.handback_to_ai(ws_tid))
                    if u.path == "/api/v1/workspace/stage/close":
                        return self._json(200, ws.close_stage(ws_tid))
                except IdempotencyConflictError as exc:
                    return self._json(409, {"error": str(exc)})
                except KeyError as exc:
                    return self._json(404, {"error": str(exc)})
                except PermissionError as exc:
                    return self._json(403, {"error": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    return self._json(400, {"error": str(exc)})
                return self._json(404, {"error": "not found"})

            # Admin tenant creation
            if u.path == "/api/admin/tenants":
                tok = self._extract_bearer()
                if not master_admin or tok != master_admin:
                    return self._json(403, {"error": "Admin token required"})
                try:
                    body = self._read_json()
                    created = store.create_tenant(
                        str(body.get("name") or "tenant"),
                        tenant_id=body.get("tenant_id"),
                    )
                except Exception as exc:  # noqa: BLE001
                    return self._json(400, {"error": f"{type(exc).__name__}: {exc}"})
                return self._json(201, created)

            # `/api/v1/canvas` accepts API key OR valid Workspace cookie + CSRF header
            if u.path == "/api/v1/canvas":
                tid = self._resolve_tenant()
                if tid is None:
                    ws_sess = ws.gate.verify_cookie(self.headers.get("Cookie") or "")
                    if ws_sess is not None:
                        if (self.headers.get("X-Sky-Workspace") or "").strip() != "1":
                            return self._json(403, {"error": "Missing X-Sky-Workspace CSRF header"})
                        tid = str(ws_sess["tenant_id"])
                if tid is None:
                    return self._json(401, {"error": "Unauthorized"})
                try:
                    body = self._read_json()
                    return self._json(200, mcp.call_tool("sky_canvas_bridge", body, tenant_id=tid))
                except PermissionError as exc:
                    return self._json(403, {"error": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    return self._json(400, {"error": f"{type(exc).__name__}: {exc}"})

            tid = self._resolve_tenant()
            if tid is None and u.path.startswith("/api/v1/"):
                ws_sess_mut = self.workspace.gate.verify_cookie(self.headers.get("Cookie") or "")
                if ws_sess_mut is not None and ws_sess_mut.get("role") == "owner":
                    if (self.headers.get("X-Sky-Workspace") or "").strip() != "1":
                        return self._json(403, {"error": "Missing X-Sky-Workspace CSRF header"})
                    tid = str(ws_sess_mut["tenant_id"])
            if tid is None:
                return self._json(401, {"error": "Unauthorized"})

            # Streamable HTTP MCP endpoint (`POST /mcp`)
            if u.path == "/mcp":
                try:
                    rpc_req = self._read_json_any()
                except Exception as exc:  # noqa: BLE001
                    return self._json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}})
                rpc_resp = mcp.handle_jsonrpc(rpc_req, tenant_id=tid)
                if rpc_resp is None:
                    return self._send(202, "")
                status_code = 400 if (isinstance(rpc_resp.get("error"), dict) and rpc_resp["error"].get("code") == -32600) else 200
                return self._json(status_code, rpc_resp)

            try:
                body = self._read_json()
                if u.path == "/api/v1/profiles":
                    return self._json(200, mcp.call_tool("sky_profile_upsert", body, tenant_id=tid))
                if u.path == "/api/v1/media":
                    return self._json(200, mcp.call_tool("sky_media_stage", body, tenant_id=tid))
                if u.path == "/api/v1/dispatch":
                    return self._json(200, mcp.call_tool("sky_dispatch", body, tenant_id=tid))
                if u.path == "/api/v1/campaigns":
                    return self._json(200, mcp.call_tool("sky_campaign_dispatch", body, tenant_id=tid))
                if u.path == "/api/v1/memory":
                    return self._json(200, mcp.call_tool("sky_memory_upsert", body, tenant_id=tid))
                if u.path == "/api/v1/mailboxes":
                    return self._json(200, mcp.call_tool("sky_mailbox_upsert", body, tenant_id=tid))
                if u.path == "/api/v1/credentials":
                    return self._json(200, mcp.call_tool("sky_credential_upsert", body, tenant_id=tid))
                if u.path == "/api/v1/missions":
                    return self._json(200, mcp.call_tool("sky_mission_control", body, tenant_id=tid))
                if u.path == "/api/v1/commander":
                    return self._json(200, mcp.call_tool("sky_commander_run", body, tenant_id=tid))
                if u.path == "/api/v1/leads":
                    return self._json(200, mcp.call_tool("sky_leads_manage", body, tenant_id=tid))
                if u.path == "/api/v1/checkin":
                    return self._json(200, mcp.call_tool("sky_checkin_manage", body, tenant_id=tid))
            except PermissionError as exc:
                return self._json(403, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                return self._json(400, {"error": f"{type(exc).__name__}: {exc}"})

            return self._json(404, {"error": "not found"})

        # -- PATCH routes ---------------------------------------------------
        def do_PATCH(self) -> None:  # noqa: N802
            u = urlparse(self.path)
            if u.path.startswith("/api/v1/workspace/"):
                ws_sess = self._resolve_ws_session()
                if ws_sess is None:
                    return self._json(401, {"error": "请先登录工作台"})
                if not self._require_ws_csrf_if_cookie(ws_sess):
                    return self._json(403, {"error": "Missing X-Sky-Workspace CSRF header"})
                ws_tid = str(ws_sess["tenant_id"])
                try:
                    body = self._read_json()
                    if u.path.startswith("/api/v1/workspace/publish/groups/"):
                        gid = unquote(u.path.split("/api/v1/workspace/publish/groups/", 1)[1].strip("/"))
                        return self._json(200, ws.update_publish_group(ws_tid, gid, body))
                except IdempotencyConflictError as exc:
                    return self._json(409, {"error": str(exc)})
                except KeyError as exc:
                    return self._json(404, {"error": str(exc)})
                except PermissionError as exc:
                    return self._json(403, {"error": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    return self._json(400, {"error": str(exc)})
                return self._json(404, {"error": "not found"})
            return self._json(404, {"error": "not found"})

        # -- DELETE routes --------------------------------------------------
        def do_DELETE(self) -> None:  # noqa: N802
            u = urlparse(self.path)
            if u.path.startswith("/api/v1/workspace/"):
                ws_sess = self._resolve_ws_session()
                if ws_sess is None:
                    return self._json(401, {"error": "请先登录工作台"})
                if not self._require_ws_csrf_if_cookie(ws_sess):
                    return self._json(403, {"error": "Missing X-Sky-Workspace CSRF header"})
                ws_tid = str(ws_sess["tenant_id"])
                try:
                    if u.path.startswith("/api/v1/workspace/publish/groups/"):
                        gid = unquote(u.path.split("/api/v1/workspace/publish/groups/", 1)[1].strip("/"))
                        return self._json(200, ws.delete_publish_group(ws_tid, gid))
                except KeyError as exc:
                    return self._json(404, {"error": str(exc)})
                except PermissionError as exc:
                    return self._json(403, {"error": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    return self._json(400, {"error": str(exc)})
                return self._json(404, {"error": "not found"})
            return self._json(404, {"error": "not found"})

        # -- PUT routes (workspace slots + streaming large media upload) ----
        def do_PUT(self) -> None:
            u = urlparse(self.path)
            if u.path == "/api/v1/workspace/publish/slots":
                ws_sess = self._resolve_ws_session()
                if ws_sess is None:
                    return self._json(401, {"error": "请先登录工作台"})
                if not self._require_ws_csrf_if_cookie(ws_sess):
                    return self._json(403, {"error": "Missing X-Sky-Workspace CSRF header"})
                ws_tid = str(ws_sess["tenant_id"])
                try:
                    body = self._read_json()
                    return self._json(200, ws.save_publish_slots(
                        ws_tid,
                        str(body.get("profile") or body.get("account") or ""),
                        site=str(body.get("site") or ""),
                        timezone_id=str(body.get("timezone_id") or ""),
                        rules=list(body.get("rules") or body.get("slots") or []),
                    ))
                except PermissionError as exc:
                    return self._json(403, {"error": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    return self._json(400, {"error": str(exc)})
            tid = self._resolve_tenant()
            if tid is None and u.path.startswith("/api/v1/"):
                ws_sess_put = self.workspace.gate.verify_cookie(self.headers.get("Cookie") or "")
                if ws_sess_put is not None and ws_sess_put.get("role") == "owner":
                    if (self.headers.get("X-Sky-Workspace") or "").strip() != "1":
                        return self._json(403, {"error": "Missing X-Sky-Workspace CSRF header"})
                    tid = str(ws_sess_put["tenant_id"])
            if tid is None:
                return self._json(401, {"error": "Unauthorized"})
            # `PUT /api/v1/profiles/<profile>/media/<filename>`
            if u.path.startswith("/api/v1/profiles/"):
                rest = u.path.split("/api/v1/profiles/", 1)[1]
                parts = [unquote(p) for p in rest.split("/") if p]
                if len(parts) == 3 and parts[1] == "media":
                    prof_name, _, fname = parts
                    max_b = int(os.environ.get("SKY_MAX_MEDIA_BYTES", str(150 * 1024 * 1024)))
                    raw_clen = self.headers.get("Content-Length")
                    try:
                        clen = int(raw_clen) if raw_clen is not None else 0
                    except ValueError:
                        return self._json(400, {"error": f"Invalid Content-Length header: {raw_clen!r}"})
                    if clen <= 0:
                        return self._json(400, {"error": "Content-Length required for binary PUT"})
                    if clen > max_b:
                        return self._json(413, {"error": f"Media payload exceeds {max_b} byte limit"})

                    def _body_chunks():
                        rem = clen
                        while rem > 0:
                            blk = self.rfile.read(min(65536, rem))
                            if not blk:
                                break
                            rem -= len(blk)
                            yield blk

                    try:
                        dest, written = pstore.stage_media_stream(
                            prof_name, fname, _body_chunks(), max_bytes=max_b, tenant_id=tid
                        )
                        return self._json(200, {
                            "ok": True,
                            "profile": prof_name,
                            "filename": dest.name,
                            "size_bytes": written,
                            "container_path": f"/workspace/media/{dest.name}",
                        })
                    except PermissionError as exc:
                        return self._json(403, {"error": str(exc)})
                    except Exception as exc:  # noqa: BLE001
                        return self._json(400, {"error": f"{type(exc).__name__}: {exc}"})
            return self._json(404, {"error": "not found"})

    srv = _DaemonThreadingHTTPServer((host, port), GatewayHandler)
    actual_port = int(srv.server_address[1])
    engine.rescue.base_url = normalize_public_base_url(
        f"http://{host}:{actual_port}", fallback_port=actual_port
    )
    srv.workspace = ws  # type: ignore[attr-defined]
    srv_holder.append(srv)
    return srv, engine, store


def main() -> int:
    ap = argparse.ArgumentParser(description="skydive-open Official Muse Workspace & Multi-Tenant SaaS Gateway")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--db", default=str(Path.cwd() / ".state" / "skydive.db"))
    ap.add_argument("--tenants-dir", default=str(Path.cwd() / ".tenants"))
    ap.add_argument("--max-active-slots", type=int, default=int(os.environ.get("SKY_MAX_ACTIVE_SLOTS", "2")))
    ap.add_argument("--max-rescue-slots", type=int, default=8)
    ap.add_argument("--passcode", default=None, help="Set owner access passcode for / and /app")
    ap.add_argument("--dev-no-auth", action="store_true", help="Allow unauthenticated default tenant in local dev")
    args = ap.parse_args()

    srv, engine, store = create_gateway_server(
        args.db,
        args.tenants_dir,
        host=args.host,
        port=args.port,
        max_active_slots=args.max_active_slots,
        max_frozen_rescue_slots=args.max_rescue_slots,
        require_auth=not args.dev_no_auth,
        access_passcode=args.passcode,
    )
    actual_port = srv.server_address[1]
    print(f"skydive-open v1.6 listening on http://{args.host}:{actual_port} (Workspace: /app, Canvas: /canvas, Console: /console, MCP: POST /mcp)", flush=True)
    ws_obj = getattr(srv, "workspace", None)
    if ws_obj is not None and ws_obj.gate.generated_passcode:
        print(f"  [Access Gate] Initial owner passcode: {ws_obj.gate.generated_passcode}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        engine.stop()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
