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
from pathlib import Path
from typing import Any

from .profiles import Profile, ProfileStore
from .scheduler import SkyServiceEngine
from .tasks import TaskStore

PROTOCOL_VERSION = "2025-03-26"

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
                "source_path": {"type": "string", "description": "Optional local path (stdio mode only)"},
            },
            "required": ["profile"],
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
                "site": {"type": "string", "description": "Target domain e.g. x.com, reddit.com, xiaohongshu.com"},
                "mode": {"type": "string", "enum": ["on_demand", "pulse_24x7"], "default": "on_demand"},
                "planner": {"type": "string", "enum": ["auto", "scripted"], "default": "auto"},
                "result_schema": {"type": "object", "description": "Optional JSON schema for verified extraction"},
                "wait_seconds": {"type": "number", "default": 25.0, "description": "Inline wait (0..50s) before returning"},
                "interval_min_s": {"type": "integer", "default": 1500},
                "interval_max_s": {"type": "integer", "default": 2700},
                "active_hour_start": {"type": "integer", "default": 8},
                "active_hour_end": {"type": "integer", "default": 23},
            },
            "required": ["goal"],
        },
    },
    {
        "name": "sky_task_wait",
        "description": (
            "Server-side zero-Token blocking long-poll: waits up to `timeout_seconds` (max 50s) until the task "
            "completes OR hits `waiting_rescue` (returning a one-time human `rescue_url`). Eliminates rapid polling."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer"},
                "timeout_seconds": {"type": "number", "default": 45.0},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "sky_task_status",
        "description": "Fetch instant status, Task Sheet milestones, verified result, and `rescue_url` for 1..N tasks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer"},
                "task_ids": {"type": "array", "items": {"type": "integer"}},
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
        return out

    def call_tool(self, name: str, args: dict[str, Any], *, tenant_id: str = "default") -> dict[str, Any]:
        if name == "sky_profile_upsert":
            pname = str(args["profile"])
            prof = self.profile_store.load(pname, tenant_id=tenant_id)
            for field_k in ("proxy", "browser_engine", "timezone_id", "locale", "start_url", "privacy_mode"):
                if field_k in args and args[field_k] is not None:
                    setattr(prof, field_k, args[field_k])
            self.profile_store.save(prof, tenant_id=tenant_id)
            return {"ok": True, "profile": prof.to_dict()}

        if name == "sky_media_stage":
            pname = str(args["profile"])
            if not args.get("filename"):
                return {"ok": True, "profile": pname, "files": self.profile_store.list_media(pname, tenant_id=tenant_id)}
            if args.get("content_base64"):
                raw = base64.b64decode(str(args["content_base64"]))
            elif args.get("source_path") and self.allow_local_paths:
                raw = Path(str(args["source_path"])).read_bytes()
            else:
                raise ValueError("Provide `content_base64` (or `source_path` in local stdio mode)")
            dest = self.profile_store.stage_media_bytes(pname, str(args["filename"]), raw, tenant_id=tenant_id)
            return {"ok": True, "filename": dest.name, "size_bytes": len(raw), "container_path": f"/workspace/media/{dest.name}"}

        if name == "sky_dispatch":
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
                        interval_min_s=int(args.get("interval_min_s", 1500)),
                        interval_max_s=int(args.get("interval_max_s", 2700)),
                        active_hour_start=int(args.get("active_hour_start", 8)),
                        active_hour_end=int(args.get("active_hour_end", 23)),
                        timezone_id=prof.timezone_id or "UTC",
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
            wait_s = max(0.0, min(50.0, float(args.get("wait_seconds", 25.0))))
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
            tid = int(args["task_id"])
            timeout_s = max(0.5, min(50.0, float(args.get("timeout_seconds", 45.0))))
            t = self.store.wait_for_task(tid, tenant_id=tenant_id, timeout=timeout_s, wake_on_rescue=True)
            if t is None:
                raise PermissionError(f"Task {tid} not found under tenant {tenant_id!r}")
            return {"ok": True, "task": self.format_task_view(t)}

        if name == "sky_task_status":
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
                "missions": self.store.list_missions(tenant_id=tenant_id),
                "playbooks": self.store.list_playbooks(tenant_id=tenant_id),
            }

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
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "skydive-open", "version": "1.0.0"},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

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
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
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
        engine.stop()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main_stdio())
