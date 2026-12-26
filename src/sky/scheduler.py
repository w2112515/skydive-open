"""Unified Event-Driven Scheduler Engine + Legacy Subprocess Queue Runner.

`SkyServiceEngine` runs in a single daemon loop without starving periodic triggers or deadlocking on
15-minute human rescue freezes:
  - Evaluates `pulse_24x7` circadian missions continuously
  - Enforces `max_active_slots` compute quota + `max_frozen_rescue_slots` frozen rescue quota
  - Executes pre-flight HTTPS proxy egress gate BEFORE opening browser windows
  - Freezes blocked slots (`cgroup.freeze` / `SIGSTOP`) so queued healthy tasks take over immediately!
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from .campaign import TenantMemoryStore, on_campaign_task_finished
from .candidates import ocr_text_for_verification
from .checkin import (
    MorningCheckinCoordinator,
    TeamPinGuard,
    resolve_rescue_base_url,
    scan_profile_cookie_expiry,
)
from .credentials import CredentialVault
from .decision import create_decision_provider
from .egress import preflight_egress_gate
from .mailbox import MailboxVault, poll_verification
from .media_router import EphemeralBrowserPipe, classify_creator_manage_ocr, normalize_site_domain
from .notify import notify, notify_rescue_card
from .orchestrator import history_from_steps, run_task
from .pixels import prepare_planner_jpeg
from .planner_deepseek import DeepSeekPlanner, compact_step_line
from .playbook import ReflexSurfer, feed_unchanged_fast_check
from .policy import Policy
from .profiles import ProfileStore, quarantine_dangerous_downloads
from .publish_engine import execute_due_publish_tick
from .radar import (
    RADAR_CANDIDATES_SCHEMA,
    check_and_mark_winner,
    ingest_radar_candidates,
    is_login_start_url,
    resolve_platform_home_url,
)
from .rescue import RescueCoordinator
from .site_packs import SitePackRegistry
from .skills import inspect_session_health
from .slot_executor import DualTierSlotManager, SlotBusyError
from .tasks import TaskStore

import re

_SURF_GOAL_RE = re.compile(
    r"(\bsurf\b|\bwarm[- ]?up\b|冲浪|养号|随便刷|模拟真人上网|模拟真人浏览)",
    re.IGNORECASE,
)


def snapshot_safe_media_files(media_dir: Path | None) -> dict[str, tuple[int, int]]:
    """Snapshot `(mtime_ns, size_bytes)` of completed non-hidden files in `media_dir`."""
    if media_dir is None or not media_dir.exists():
        return {}
    snap: dict[str, tuple[int, int]] = {}
    for f in media_dir.iterdir():
        if not f.is_file():
            continue
        if f.name.startswith(".") or f.name.endswith((".crdownload", ".part")):
            continue
        try:
            st = f.stat()
            snap[f.name] = (st.st_mtime_ns, st.st_size)
        except OSError:
            continue
    return snap


def harvest_new_task_artifacts(
    store: TaskStore,
    *,
    tenant_id: str,
    task_id: int,
    profile_name: str,
    media_dir: Path | None,
    pre_snapshot: dict[str, tuple[int, int]],
) -> list[dict[str, Any]]:
    """Register any newly downloaded or updated safe files in `media_dir` into `task_artifacts`."""
    if media_dir is None or not media_dir.exists():
        return []
    quarantine_dangerous_downloads(media_dir)
    post_snap = snapshot_safe_media_files(media_dir)
    registered: list[dict[str, Any]] = []
    for fname in sorted(post_snap.keys()):
        if pre_snapshot.get(fname) == post_snap[fname]:
            continue
        fpath = media_dir / fname
        if fpath.is_file():
            try:
                art = store.register_artifact(
                    tenant_id=tenant_id,
                    task_id=task_id,
                    profile=profile_name,
                    file_path=fpath,
                )
                registered.append(art)
            except Exception:  # noqa: BLE001
                continue
    return registered


def hydrate_account_episodic_context(
    store: TaskStore,
    base_tenant_ctx: str,
    *,
    tenant_id: str,
    profile_name: str,
    site: str = "",
    mission: dict[str, Any] | None = None,
) -> str:
    """Append byte-stable `ACCOUNT EPISODIC MEMORY` at `t=0` with Biba taint isolation.

    Never injects raw `mission.cursor_summary` webpage text or raw `text:<site>:<ocr_title>` strings
    back into the prompt (prevents persistent cross-pulse cognitive worms).
    """
    del mission  # Raw `cursor_summary` intentionally excluded by Biba taint firewall (v1.4 Slice 1).
    episodic_lines: list[str] = []
    if hasattr(store, "list_recent_interactions"):
        recent_acct = store.list_recent_interactions(
            tenant_id, site=site, profile=profile_name, limit=8
        )
        if recent_acct:
            episodic_lines.append("Recent Account Interactions (do NOT re-engage same thread or repeat copy):")
            norm_s = (site or "generic").strip().lower()
            for it in recent_acct:
                t_ref = str(it.get("target_key") or it.get("target_url") or "").strip()[:120]
                if t_ref.startswith("text:"):
                    # Redact raw untrusted webpage OCR title into an opaque deterministic digest!
                    t_hash = hashlib.sha1(t_ref.encode("utf-8")).hexdigest()[:10]
                    t_ref = f"text:{norm_s}#{t_hash}"
                r_snip = re.sub(r"\s+", " ", str(it.get("reply_text") or "")).strip()[:64]
                line_ep = f"  - [{it.get('action_kind', 'reply')}] target={t_ref}"
                if r_snip:
                    line_ep += f" text={json.dumps(r_snip, ensure_ascii=False)}"
                episodic_lines.append(line_ep)
    if not episodic_lines:
        return base_tenant_ctx
    ep_block = "ACCOUNT EPISODIC MEMORY:\n" + "\n".join(episodic_lines)
    return f"{base_tenant_ctx}\n\n{ep_block}".strip() if base_tenant_ctx else ep_block

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORKER = ROOT / "scripts" / "worker_runner.py"


class _ScriptedQuickPlanner:
    """Deterministic zero-API offline planner for `planner='scripted'` smoke & integration tests."""

    def plan_batch(self, goal: str, frame: bytes, history: list, n: int = 3, **kwargs) -> list[dict]:
        del frame, n, kwargs
        if "need_rescue" in goal.lower() and not any(
            (e.get("outcome") or {}).get("resumed_from_rescue") for e in history
        ):
            return [{"type": "reset", "screen_state": "captcha_or_2fa"}]
        if not history:
            return [
                {"type": "click", "target": "primary input", "approx_box": [220, 260, 580, 320], "is_text_input": True},
                {"type": "type", "text": "skydive-verified"},
                {"type": "done", "result": {"ok": True, "summary": goal[:120]}},
            ]
        return [{"type": "done", "result": {"ok": True, "summary": goal[:120]}}]

    def plan(self, goal: str, frame: bytes, history: list, **kwargs) -> dict:
        return self.plan_batch(goal, frame, history, 1, **kwargs)[0]

    def verify_goal(self, goal: str, frame: bytes, *, result: Any = None) -> dict:
        del goal, frame, result
        return {"done": True, "confidence": 0.99, "reason": "scripted_done"}


class SkyServiceEngine:
    """In-process multi-tenant SaaS engine coordinating slots, circadian pulses, rescues, and usage ledger."""

    def __init__(
        self,
        store: TaskStore,
        profile_store: ProfileStore,
        *,
        max_active_slots: int = 2,
        max_frozen_rescue_slots: int = 8,
        rescue_ttl_seconds: float = 900.0,
        rescue_hibernate_seconds: float = 180.0,
        base_url: str = "http://127.0.0.1:8770",
        backend: str | None = None,
        planner_factory: Callable[[], Any] | None = None,
        decision_factory: Callable[[], Any] | None = None,
        egress_checker: Callable[[str | None], dict] | None = None,
        max_per_site: int | None = 2,
        site_cooldown: float = 0.0,
        ops_event_callback: Callable[[str, dict[str, Any]], None] | None = None,
    ):
        self.store = store
        self.profile_store = profile_store
        self.mailbox_vault = MailboxVault(profile_store.root)
        self.credential_vault = CredentialVault(profile_store.root)
        self.memory_store = TenantMemoryStore(profile_store.root)
        self.site_pack_registry = SitePackRegistry(profile_store.root / "_site_pack_state")
        self.rescue_hibernate_seconds = max(5.0, float(rescue_hibernate_seconds))
        self.slot_manager = DualTierSlotManager(
            profile_store,
            max_active_slots=max_active_slots,
            max_frozen_rescue_slots=max_frozen_rescue_slots,
            backend=backend,
        )
        eff_rescue_base = resolve_rescue_base_url(base_url)
        self.rescue = RescueCoordinator(
            store=store,
            default_ttl_seconds=rescue_ttl_seconds,
            base_url=eff_rescue_base,
        )
        self._checkin_leases: dict[str, Any] = {}
        self._checkin_lock = threading.Lock()
        self.checkin = MorningCheckinCoordinator(
            base_url=eff_rescue_base,
            activator=self._checkin_activate_account,
            qr_fetcher=self._checkin_fetch_qr,
            deactivator=self._checkin_deactivate_account,
        )
        self.ephemeral_media_pipe = EphemeralBrowserPipe(
            ledger_checker=lambda t_id, s_nm, sha_v: (
                self.store.check_same_platform_video_used(t_id, s_nm, sha_v) is None
            )
        )
        pin_env = (os.environ.get("SKY_TEAM_RESCUE_PIN") or "").strip()
        self.team_pin_guard = (
            TeamPinGuard(pin_code=pin_env, secure_cookie=eff_rescue_base.startswith("https://"))
            if pin_env
            else None
        )
        self.planner_factory = planner_factory
        self.decision_factory = decision_factory
        self.egress_checker = egress_checker
        self.max_per_site = max_per_site
        self.site_cooldown = site_cooldown
        self.ops_event_callback = ops_event_callback

        self._stop = threading.Event()
        self._disp_thread: threading.Thread | None = None
        self._inflight_lock = threading.Lock()
        self._inflight_threads: set[threading.Thread] = set()
        self._inflight_claiming: set[int] = set()
        self._inflight_profiles: dict[int, str] = {}
        self._task_hooks_lock = threading.Lock()
        self._task_hooks: dict[int, dict[str, Any]] = {}
        self._task_leases: dict[int, Any] = {}
        self._reusable_task_leases: dict[int, Any] = {}
        self.workspace: Any = None

    def register_task_hooks(self, task_id: int, hooks: dict[str, Any]) -> None:
        with self._task_hooks_lock:
            self._task_hooks[int(task_id)] = dict(hooks)

    def attach_warm_lease(self, task_id: int, lease: Any) -> None:
        with self._task_hooks_lock:
            self._reusable_task_leases[int(task_id)] = lease

    def unregister_task_hooks(self, task_id: int) -> None:
        with self._task_hooks_lock:
            self._task_hooks.pop(int(task_id), None)
            self._task_leases.pop(int(task_id), None)

    def get_task_lease(self, task_id: int) -> Any:
        with self._task_hooks_lock:
            return self._task_leases.get(int(task_id))

    def get_task_hooks(self, task_id: int) -> dict[str, Any] | None:
        with self._task_hooks_lock:
            h = self._task_hooks.get(int(task_id))
            return dict(h) if h else None

    def _checkin_activate_account(self, tenant_id: str, item: Any) -> bytes:
        prof = self.profile_store.load(item.profile_name, tenant_id=tenant_id)
        lease = self.slot_manager.acquire(prof, url=prof.start_url, timeout=15.0)
        key = f"{tenant_id}:{item.profile_name}"
        with self._checkin_lock:
            old = self._checkin_leases.pop(key, None)
            self._checkin_leases[key] = lease
        if old is not None:
            try:
                self.slot_manager.release(old)
            except Exception:  # noqa: BLE001
                pass
        if lease.desk is not None and hasattr(lease.desk, "get_pil_image"):
            pil = lease.desk.get_pil_image()
            if pil is not None:
                return prepare_planner_jpeg(pil, max_width=1024, quality=80)
        return b""

    def _checkin_fetch_qr(self, tenant_id: str, item: Any) -> bytes:
        key = f"{tenant_id}:{item.profile_name}"
        with self._checkin_lock:
            lease = self._checkin_leases.get(key)
        if lease is not None and lease.desk is not None and hasattr(lease.desk, "get_pil_image"):
            pil = lease.desk.get_pil_image()
            if pil is not None:
                return prepare_planner_jpeg(pil, max_width=1024, quality=80)
        return b""

    def _emit_ops_event(self, event_type: str, payload: dict[str, Any]) -> None:
        cb = getattr(self, "ops_event_callback", None)
        if cb is None:
            return
        try:
            cb(str(event_type), dict(payload))
        except Exception:  # noqa: BLE001
            pass

    def _heal_mission_start_url(
        self,
        tenant_id: str,
        site_val: str,
        raw_url: str,
        *,
        mission: dict[str, Any] | None = None,
        watchlist: dict[str, Any] | None = None,
        roster_stage: str = "",
    ) -> str:
        """Substitute `/i/flow/login` or `/login` on active accounts with watchlist URL or platform `home_url`."""
        cand = str(raw_url or "").strip()
        should_heal = bool(mission is not None or roster_stage == "active")
        if not should_heal or (cand and not is_login_start_url(cand)):
            return cand
        if watchlist and watchlist.get("target_url"):
            wl_u = str(watchlist["target_url"]).strip()
            if wl_u and not is_login_start_url(wl_u):
                return wl_u
        if mission and mission.get("goal"):
            for m_u in re.findall(r"https?://[^\s<>\"')]+", str(mission["goal"])):
                if not is_login_start_url(m_u):
                    return m_u
        return resolve_platform_home_url(site_val, site_pack_registry=self.site_pack_registry) or cand

    def _enrich_spawned_mission_task(self, task_id: int) -> None:
        """Inject `RADAR_CANDIDATES_SCHEMA` and healed `params_json` onto newly spawned mission tasks."""
        t = self.store.get(int(task_id))
        if not t or not t.get("mission_id"):
            return
        tid = str(t.get("tenant_id") or "default")
        mid = int(t["mission_id"])
        mission = self.store.get_mission(mid, tenant_id=tid)
        if not mission:
            return
        mode = str(mission.get("mission_mode") or "radar_scout").strip() or "radar_scout"
        wl = None
        wl_id = mission.get("watchlist_id")
        if wl_id is not None and hasattr(self.store, "get_watchlist"):
            wl = self.store.get_watchlist(int(wl_id), tenant_id=tid)
        site_val = str(t.get("site") or mission.get("site") or "")
        roster = self.store.get_roster_account(tid, str(t["profile"])) if hasattr(self.store, "get_roster_account") else None
        existing_p: dict[str, Any] = {}
        if t.get("params_json"):
            try:
                parsed = json.loads(t["params_json"])
                if isinstance(parsed, dict):
                    existing_p = parsed
            except ValueError:
                existing_p = {}
        raw_start = str(existing_p.get("start_url") or (wl or {}).get("target_url") or "")
        eff_start = self._heal_mission_start_url(
            tid,
            site_val,
            raw_start,
            mission=mission,
            watchlist=wl,
            roster_stage=str((roster or {}).get("stage") or ""),
        )
        new_p = {
            **existing_p,
            "mission_mode": mode,
            "watchlist_id": int(wl_id) if wl_id is not None else existing_p.get("watchlist_id"),
            "start_url": eff_start,
        }
        schema_str = t.get("result_schema")
        is_surf = mode == "warmup" or bool(_SURF_GOAL_RE.search(str(mission.get("goal") or "")))
        if not schema_str and mode in ("radar_scout", "notifications") and not is_surf:
            schema_str = json.dumps(RADAR_CANDIDATES_SCHEMA, ensure_ascii=False)
        with self.store._lock:
            self.store.conn.execute(
                "UPDATE tasks SET params_json=?, result_schema=? WHERE id=?",
                (json.dumps(new_p, ensure_ascii=False), schema_str, int(task_id)),
            )
            self.store.conn.commit()

    def run_mission_now(self, mission_id: int, tenant_id: str = "default") -> dict[str, Any]:
        """Enqueue 1 immediate pulse task without mutating the mission's recurring schedule cursor."""
        tid = (tenant_id or "default").strip()
        mission = self.store.get_mission(int(mission_id), tenant_id=tid)
        if not mission:
            return {"ok": False, "error": "mission_not_found"}
        prof_name = str(mission["profile"])
        site_val = str(mission.get("site") or "")
        mode = str(mission.get("mission_mode") or "radar_scout").strip() or "radar_scout"
        wl = None
        wl_id = mission.get("watchlist_id")
        if wl_id is not None and hasattr(self.store, "get_watchlist"):
            wl = self.store.get_watchlist(int(wl_id), tenant_id=tid)
        roster = self.store.get_roster_account(tid, prof_name) if hasattr(self.store, "get_roster_account") else None
        raw_start = str((wl or {}).get("target_url") or "")
        if not raw_start:
            try:
                prof_obj = self.profile_store.load(prof_name, tenant_id=tid)
                raw_start = str(prof_obj.start_url or "")
            except Exception:  # noqa: BLE001
                raw_start = ""
        eff_start = self._heal_mission_start_url(
            tid,
            site_val,
            raw_start,
            mission=mission,
            watchlist=wl,
            roster_stage=str((roster or {}).get("stage") or ""),
        )
        task_params = {
            "start_url": eff_start,
            "watchlist_id": int(wl_id) if wl_id is not None else None,
            "mission_mode": mode,
            "run_now": True,
        }
        is_surf = mode == "warmup" or bool(_SURF_GOAL_RE.search(str(mission.get("goal") or "")))
        schema = RADAR_CANDIDATES_SCHEMA if (mode in ("radar_scout", "notifications") and not is_surf) else None
        task_id = self.store.enqueue(
            str(mission["goal"]),
            prof_name,
            planner="auto",
            site=site_val,
            tenant_id=tid,
            mission_id=int(mission_id),
            result_schema=schema,
            intent_key=f"pulse_now:{mission_id}",
            task_params=task_params,
            not_before_ts=0.0,
        )
        return {
            "ok": True,
            "task_id": int(task_id),
            "mission_id": int(mission_id),
            "stage": "queued",
            "start_url": eff_start,
            "mission_mode": mode,
        }

    def _enqueue_overdue_verification_tasks(self, now_ts: float) -> list[int]:
        """Enqueue lightweight `max_steps=8` tasks for `verification_jobs` overdue by >20m."""
        if not hasattr(self.store, "list_due_verification_jobs"):
            return []
        cutoff = float(now_ts) - 1200.0
        overdue = self.store.list_due_verification_jobs(cutoff, limit=10)
        spawned: list[int] = []
        for job in overdue:
            tid = str(job.get("tenant_id") or "default")
            prof = str(job.get("profile") or "").strip()
            site = str(job.get("site") or "").strip()
            jid = int(job["id"])
            stage = str(job.get("stage") or "").strip()
            if stage == "T+0_inline":
                try:
                    self.store.finish_verification_job(
                        jid,
                        tenant_id=tid,
                        status="done",
                        result={"skipped_overdue_t0": True},
                    )
                except Exception:  # noqa: BLE001
                    pass
                continue
            t_url = str(job.get("target_url") or "").strip()
            if not prof:
                continue
            with self.store._read_ctx() as rc:
                existing = rc.execute(
                    "SELECT COUNT(*) FROM tasks WHERE tenant_id=? AND profile=? "
                    "AND (intent_key=? OR status IN ('queued','running','waiting_rescue'))",
                    (tid, prof, f"verify_metrics:{jid}"),
                ).fetchone()[0]
            if existing > 0:
                continue
            goal_txt = (
                f"Open {t_url or resolve_platform_home_url(site, site_pack_registry=self.site_pack_registry)} "
                "and verify post liveness and metrics (views, likes, bookmarks, replies, reposts). "
                "Once visible, return done immediately."
            )
            task_id = self.store.enqueue(
                goal_txt,
                prof,
                planner="auto",
                site=site,
                tenant_id=tid,
                intent_key=f"verify_metrics:{jid}",
                task_params={
                    "start_url": t_url or resolve_platform_home_url(site, site_pack_registry=self.site_pack_registry),
                    "verify_job_id": jid,
                    "interaction_id": int(job["interaction_id"]),
                    "max_steps": 8,
                    "mission_mode": "verify_metrics",
                },
                not_before_ts=0.0,
            )
            spawned.append(int(task_id))
        return spawned

    def _harvest_verification_job_on_desk(
        self,
        job: dict[str, Any],
        desk: Any,
        *,
        navigate: bool = True,
    ) -> dict[str, Any]:
        """Inspect a verification job on a warm `desk`, update telemetry, and check winner status."""
        tid = str(job.get("tenant_id") or "default")
        jid = int(job["id"])
        iid = int(job["interaction_id"])
        site = str(job.get("site") or "")
        t_url = str(job.get("target_url") or "").strip()
        stage = str(job.get("stage") or "T+2h_early_screen")
        nav_url = t_url
        if not nav_url and site:
            try:
                pack_v = self.site_pack_registry.load_pack(site)
                c_url = str(((pack_v or {}).get("guardrails") or {}).get("creator_url") or "").strip()
                if c_url:
                    nav_url = c_url
            except Exception:  # noqa: BLE001
                nav_url = ""
        try:
            if navigate and nav_url and desk is not None:
                try:
                    desk.press("ctrl+l")
                    desk.type_text(nav_url)
                    desk.press("Return")
                    waited = False
                    if hasattr(desk, "wait_for_change"):
                        try:
                            desk.wait_for_change(timeout=4.5)
                            waited = True
                        except TypeError:
                            try:
                                desk.wait_for_change(4.5)
                                waited = True
                            except Exception:  # noqa: BLE001
                                waited = False
                        except Exception:  # noqa: BLE001
                            waited = False
                    if not waited:
                        time.sleep(0.35)
                except Exception:  # noqa: BLE001
                    pass
            pil_cur = desk.get_pil_image() if (desk is not None and hasattr(desk, "get_pil_image")) else None
            ocr_txt = ocr_text_for_verification(pil_cur) if pil_cur is not None else ""
            cls = classify_creator_manage_ocr(ocr_txt)
            raw_m = cls.get("metrics") or {}
            clean_m = {k: v for k, v in raw_m.items() if v is not None}
            st_map = {
                "live_confirmed": "published",
                "shadow_or_rejected": "shadow_or_rejected",
                "draft_or_failed": "draft_or_failed",
                "under_review": "under_review",
            }
            live_st = st_map.get(str(cls.get("status") or ""), "submitted")
            if hasattr(self.store, "update_interaction_verification"):
                self.store.update_interaction_verification(
                    iid,
                    live_status=live_st,
                    metrics=clean_m or None,
                    target_url=t_url or None,
                    tenant_id=tid,
                    verify_stage=stage,
                )
            win_info = check_and_mark_winner(self.store, tid, site, iid)
            res_payload = {
                "live_status": live_st,
                "ocr_status": cls.get("status"),
                "metrics": clean_m,
                "winner": bool(win_info.get("is_winner")),
            }
            self.store.finish_verification_job(jid, tenant_id=tid, status="done", result=res_payload)
            self._emit_ops_event(
                "telemetry_updated",
                {"post": {"interaction_id": iid, "site": site, "live_status": live_st, "metrics": clean_m, "winner": bool(win_info.get("is_winner"))}},
            )
            return res_payload
        except Exception as exc:  # noqa: BLE001
            self.store.finish_verification_job(
                jid, tenant_id=tid, status="failed", last_error=f"{type(exc).__name__}: {exc}"
            )
            return {"error": f"{type(exc).__name__}: {exc}"}

    def _piggyback_due_verifications(self, tenant_id: str, profile_name: str, site_val: str, desk: Any) -> int:
        if desk is None or not hasattr(self.store, "list_due_verification_jobs"):
            return 0
        roster = self.store.get_roster_account(tenant_id, profile_name) if hasattr(self.store, "get_roster_account") else None
        if roster and str(roster.get("stage") or "") in ("suspended", "logged_out", "needs_checkin"):
            return 0
        now_ts = time.time()
        due_jobs = self.store.list_due_verification_jobs(
            now_ts,
            tenant_id=tenant_id,
            profile=profile_name,
            site=site_val or "",
            limit=2,
        )
        updated = 0
        for job in due_jobs:
            claimed = self.store.claim_verification_job(int(job["id"]), tenant_id=tenant_id)
            if not claimed:
                continue
            res = self._harvest_verification_job_on_desk(claimed, desk, navigate=True)
            if "error" not in res:
                updated += 1
        return updated

    def _record_mission_outcome_meta(
        self,
        mission: dict[str, Any],
        tenant_id: str,
        *,
        status: str,
        failure_reason: str = "",
        pulse_run: dict[str, Any] | None = None,
    ) -> None:
        mid = int(mission["id"])
        now_ts = time.time()
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_ts))
        prev_fails = int(mission.get("consecutive_failures") or 0)
        is_ok = status in ("done", "idle_skip")
        new_fails = 0 if is_ok else (prev_fails + 1)
        update_kw: dict[str, Any] = {
            "tenant_id": tenant_id,
            "last_status": str(status),
            "last_error": "" if is_ok else str(failure_reason or "")[:400],
            "last_run_at": now_iso,
            "consecutive_failures": new_fails,
        }
        if not is_ok:
            if new_fails >= 5:
                update_kw["status"] = "paused"
                alert_msg = (
                    f"[{tenant_id}] 巡航 #{mid} ({mission.get('profile')}) 连续失败 {new_fails} 次已自动暂停："
                    f"{failure_reason[:160]}"
                )
                try:
                    self.store.add_event(
                        "mission_auto_paused",
                        json.dumps({"mission_id": mid, "consecutive_failures": new_fails, "last_error": failure_reason[:240]}, ensure_ascii=False),
                        tenant_id=tenant_id,
                    )
                    notify(alert_msg, webhook=self.memory_store.get_webhook_url(tenant_id))
                except Exception:  # noqa: BLE001
                    pass
            elif new_fails >= 3:
                base_iv = max(600, int(mission.get("interval_min_s") or 1500))
                update_kw["next_wake_at"] = now_ts + float(base_iv * 3)
        if hasattr(self.store, "update_mission_status_meta"):
            try:
                self.store.update_mission_status_meta(mid, **update_kw)
            except Exception:  # noqa: BLE001
                pass
        if pulse_run is not None:
            self._emit_ops_event("pulse_run_updated", {"run": pulse_run})

    def _checkin_deactivate_account(self, tenant_id: str, item: Any, success: bool) -> None:
        key = f"{tenant_id}:{item.profile_name}"
        with self._checkin_lock:
            lease = self._checkin_leases.pop(key, None)
        if lease is not None:
            try:
                self.slot_manager.release(lease)
            except Exception:  # noqa: BLE001
                pass
        if success:
            now_ts = time.time()
            ck_expires: float | None = None
            try:
                prof = self.profile_store.load(item.profile_name, tenant_id=tenant_id)
                if is_login_start_url(str(prof.start_url or "")):
                    healed = resolve_platform_home_url(item.site, site_pack_registry=self.site_pack_registry)
                    if healed:
                        prof.start_url = healed
                        self.profile_store.save(prof, tenant_id=tenant_id)
                bdir = self.profile_store.browser_data_dir(item.profile_name, tenant_id=tenant_id)
                ck_info = scan_profile_cookie_expiry(
                    bdir,
                    browser_engine=prof.browser_engine,
                    site=item.site,
                    last_login_verified_at=now_ts,
                )
                ck_expires = ck_info.get("effective_expires_at")
            except Exception:  # noqa: BLE001
                ck_expires = None
            try:
                self.store.upsert_roster_account(
                    tenant_id=tenant_id,
                    profile=item.profile_name,
                    site=item.site,
                    stage="active",
                    cookie_expires_at=ck_expires,
                    last_login_verified_at=now_ts,
                )
            except Exception:  # noqa: BLE001
                pass

    def start(self) -> "SkyServiceEngine":
        if self._disp_thread is not None:
            return self
        self._stop.clear()
        self.store.recover_orphaned_rescues()
        self.store.requeue_stale(300.0)
        self._disp_thread = threading.Thread(target=self._dispatch_loop, name="sky-engine-loop", daemon=True)
        self._disp_thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._disp_thread is not None:
            self._disp_thread.join(timeout=3.0)
            self._disp_thread = None
        with self._inflight_lock:
            workers = list(self._inflight_threads)
        deadline = time.time() + 3.0
        for w in workers:
            rem = max(0.05, deadline - time.time())
            w.join(timeout=rem)
        with self._task_hooks_lock:
            pending_warm = list(self._reusable_task_leases.values())
            self._reusable_task_leases.clear()
        for wl in pending_warm:
            try:
                self.slot_manager.release(wl)
            except Exception:  # noqa: BLE001
                pass
        with self._checkin_lock:
            pending_checkin = list(self._checkin_leases.values())
            self._checkin_leases.clear()
        for cl in pending_checkin:
            try:
                self.slot_manager.release(cl)
            except Exception:  # noqa: BLE001
                pass
        ws_obj = getattr(self, "workspace", None)
        if ws_obj is not None and hasattr(ws_obj, "close_all_stages"):
            try:
                ws_obj.close_all_stages()
            except Exception:  # noqa: BLE001
                pass
        self.slot_manager.shutdown()

    def _dispatch_loop(self) -> None:
        last_maint = 0.0
        last_verif_sweep = 0.0
        while not self._stop.is_set():
            now = time.time()
            if now - last_maint >= 2.0:
                last_maint = now
                try:
                    spawned = self.store.trigger_due_missions(now)
                    for stid in spawned or []:
                        try:
                            self._enrich_spawned_mission_task(int(stid))
                        except Exception:  # noqa: BLE001
                            pass
                except Exception:  # noqa: BLE001
                    pass
                try:
                    pub_tick = execute_due_publish_tick(self, now)
                    if pub_tick and (
                        pub_tick.get("reconciled")
                        or pub_tick.get("dispatched")
                        or pub_tick.get("missed_groups")
                        or pub_tick.get("blocked_groups")
                    ):
                        self._emit_ops_event("publish_updated", {"tick": pub_tick})
                except Exception:  # noqa: BLE001
                    pass
                try:
                    self.rescue.sweep_expired()
                    self.slot_manager.hibernate_idle_rescues(idle_seconds=self.rescue_hibernate_seconds)
                    if hasattr(self.checkin, "reap_expired_batches"):
                        self.checkin.reap_expired_batches()
                    ws_obj = getattr(self, "workspace", None)
                    if ws_obj is not None and hasattr(ws_obj, "reap_idle_stages"):
                        ws_obj.reap_idle_stages()
                    self.store.requeue_stale(300.0)
                except Exception:  # noqa: BLE001
                    pass
            if now - last_verif_sweep >= 60.0:
                last_verif_sweep = now
                try:
                    self._enqueue_overdue_verification_tasks(now)
                except Exception:  # noqa: BLE001
                    pass
                if hasattr(self.store, "checkpoint_wal"):
                    try:
                        self.store.checkpoint_wal("PASSIVE")
                    except Exception:  # noqa: BLE001
                        pass

            # Only claim new tasks when at least 1 active compute slot is free OR a warm lease is pre-attached,
            # and no human-rescued slot is waiting!
            stats = self.slot_manager.snapshot_stats()
            with self._task_hooks_lock:
                warm_ids = set(self._reusable_task_leases.keys())
            with self._inflight_lock:
                self._inflight_threads = {t for t in self._inflight_threads if t.is_alive()}
                claiming_cnt = len(self._inflight_claiming)
                inflight_profs = set(self._inflight_profiles.values())
            has_warm = bool(warm_ids)
            slots_full = (stats["active_slots"] + claiming_cnt) >= stats["max_active_slots"]
            ws_obj = getattr(self, "workspace", None)
            if slots_full and not has_warm and not self.slot_manager.has_resuming_waiters():
                if ws_obj is not None and hasattr(ws_obj, "release_one_idle_stage_lease"):
                    try:
                        if self.store.count("queued") > 0 and ws_obj.release_one_idle_stage_lease():
                            stats = self.slot_manager.snapshot_stats()
                            slots_full = (stats["active_slots"] + claiming_cnt) >= stats["max_active_slots"]
                    except Exception:  # noqa: BLE001
                        pass
            if (has_warm or not slots_full) and not self.slot_manager.has_resuming_waiters():
                def _accept_claim(t: dict[str, Any]) -> bool:
                    cand_id = int(t["id"])
                    if cand_id in warm_ids:
                        return True
                    if slots_full:
                        return False
                    c_tenant = str(t.get("tenant_id") or "default")
                    c_prof = str(t.get("profile") or "")
                    pkey = f"{c_tenant}:{c_prof}"
                    if pkey in inflight_profs:
                        return False
                    is_busy = (
                        self.slot_manager.is_profile_busy(c_tenant, c_prof)
                        if hasattr(self.slot_manager, "is_profile_busy")
                        else (pkey in getattr(self.slot_manager, "_profile_leases", {}))
                    )
                    if is_busy:
                        if ws_obj is not None and hasattr(ws_obj, "release_idle_stage_for_profile"):
                            try:
                                if ws_obj.release_idle_stage_for_profile(c_tenant, c_prof):
                                    is_busy = (
                                        self.slot_manager.is_profile_busy(c_tenant, c_prof)
                                        if hasattr(self.slot_manager, "is_profile_busy")
                                        else (pkey in getattr(self.slot_manager, "_profile_leases", {}))
                                    )
                            except Exception:  # noqa: BLE001
                                pass
                        if is_busy:
                            return False
                    return True

                try:
                    task = self.store.claim_next(
                        "engine",
                        max_per_site=self.max_per_site,
                        site_cooldown=self.site_cooldown,
                        accept=_accept_claim,
                    )
                except Exception:  # noqa: BLE001
                    task = None

                if task is not None:
                    claimed_tid = int(task["id"])
                    claimed_pkey = f"{str(task.get('tenant_id') or 'default')}:{str(task.get('profile') or '')}"
                    is_warm_claim = claimed_tid in warm_ids
                    th = threading.Thread(
                        target=self._execute_claimed_task,
                        args=(task,),
                        name=f"sky-task-{claimed_tid}",
                        daemon=True,
                    )
                    with self._inflight_lock:
                        if not is_warm_claim:
                            self._inflight_claiming.add(claimed_tid)
                            self._inflight_profiles[claimed_tid] = claimed_pkey
                        self._inflight_threads.add(th)
                    th.start()
                    continue

            self._stop.wait(0.12)

    def _make_planner(self, mode: str) -> Any:
        if mode == "scripted":
            return _ScriptedQuickPlanner()
        if self.planner_factory is not None:
            return self.planner_factory()
        return DeepSeekPlanner()

    def _make_decision_provider(self) -> Any:
        if self.decision_factory is not None:
            return self.decision_factory()
        return create_decision_provider()

    def _execute_claimed_task(self, task: dict[str, Any]) -> None:
        tid = int(task["id"])
        aid = int(task["assignment_id"])
        tenant_id = str(task.get("tenant_id") or "default")
        prof_name = str(task["profile"])
        t_start = time.time()
        lease = None
        hb_stop = threading.Event()

        def _hb():
            while not hb_stop.wait(10.0):
                try:
                    self.store.heartbeat(aid)
                except Exception:  # noqa: BLE001
                    pass

        threading.Thread(target=_hb, daemon=True).start()
        try:
            profile = self.profile_store.load(prof_name, tenant_id=tenant_id)
            self.profile_store.save(profile, tenant_id=tenant_id)

            task_params: dict[str, Any] | None = None
            if task.get("params_json"):
                try:
                    parsed_p = json.loads(task["params_json"])
                    if isinstance(parsed_p, dict):
                        task_params = parsed_p
                except ValueError:
                    task_params = None

            mission = None
            mission_wl = None
            max_steps_run = 20
            if task_params and task_params.get("max_steps"):
                try:
                    max_steps_run = max(3, min(45, int(task_params["max_steps"])))
                except (TypeError, ValueError):
                    max_steps_run = 20
            if task.get("mission_id"):
                mission = self.store.get_mission(int(task["mission_id"]), tenant_id=tenant_id)
                if mission:
                    max_steps_run = max(3, int(mission.get("max_steps_per_pulse") or 28))
                    wl_id_m = mission.get("watchlist_id") or (task_params or {}).get("watchlist_id")
                    if wl_id_m is not None and hasattr(self.store, "get_watchlist"):
                        try:
                            mission_wl = self.store.get_watchlist(int(wl_id_m), tenant_id=tenant_id)
                        except Exception:  # noqa: BLE001
                            mission_wl = None

            roster_cur = self.store.get_roster_account(tenant_id, prof_name) if hasattr(self.store, "get_roster_account") else None
            planner_mode = str(task.get("planner") or "auto").lower()
            pulse_site_val = str(task.get("site") or (mission or {}).get("site") or "")
            raw_boot_url = str((task_params or {}).get("start_url") or "").strip() or profile.start_url
            boot_url = self._heal_mission_start_url(
                tenant_id,
                pulse_site_val,
                raw_boot_url,
                mission=mission,
                watchlist=mission_wl,
                roster_stage=str((roster_cur or {}).get("stage") or ""),
            )
            if boot_url and boot_url != profile.start_url and is_login_start_url(str(profile.start_url or "")):
                try:
                    profile.start_url = boot_url
                    self.profile_store.save(profile, tenant_id=tenant_id)
                except Exception:  # noqa: BLE001
                    pass

            pulse_run_id: int | None = None
            pulse_run_finished = False
            pulse_run_mode = str((mission or {}).get("mission_mode") or (task_params or {}).get("mission_mode") or "radar_scout")
            if mission is not None and hasattr(self.store, "create_pulse_run"):
                try:
                    pr = self.store.create_pulse_run(
                        tenant_id=tenant_id,
                        mission_id=int(mission["id"]),
                        task_id=tid,
                        profile=prof_name,
                        site=pulse_site_val,
                        run_mode=pulse_run_mode,
                    )
                    pulse_run_id = int(pr["id"])
                except Exception:  # noqa: BLE001
                    pulse_run_id = None

            def _complete_pulse_run(
                st: str,
                *,
                steps: int = 0,
                reflex_steps: int = 0,
                posts_scanned: int = 0,
                leads_captured: int = 0,
                replies_drafted: int = 0,
                replies_sent: int = 0,
                metrics_updated: int = 0,
                failure_reason: str = "",
                summary: dict[str, Any] | None = None,
                desktop_seconds: float = 0.0,
                billed_tokens: int = 0,
            ) -> None:
                nonlocal pulse_run_finished
                if mission is None or pulse_run_finished:
                    return
                pulse_run_finished = True
                finished_pr = None
                if pulse_run_id is not None and hasattr(self.store, "finish_pulse_run"):
                    try:
                        finished_pr = self.store.finish_pulse_run(
                            pulse_run_id,
                            tenant_id=tenant_id,
                            status=st,
                            steps=steps,
                            reflex_steps=reflex_steps,
                            posts_scanned=posts_scanned,
                            leads_captured=leads_captured,
                            replies_drafted=replies_drafted,
                            replies_sent=replies_sent,
                            metrics_updated=metrics_updated,
                            failure_reason=failure_reason,
                            summary=summary,
                            desktop_seconds=desktop_seconds,
                            billed_tokens=billed_tokens,
                        )
                    except Exception:  # noqa: BLE001
                        finished_pr = None
                self._record_mission_outcome_meta(
                    mission,
                    tenant_id,
                    status=st,
                    failure_reason=failure_reason,
                    pulse_run=finished_pr,
                )

            # Mandatory pre-flight HTTPS proxy egress gate BEFORE opening browser window!
            # Initialized AFTER mission/pulse_run so proxy failures increment consecutive_failures and trigger 5-strike auto-pause!
            enforce_hr_proxy = (
                planner_mode != "scripted"
                and os.environ.get("SKY_ALLOW_HIGH_RISK_DIRECT", "0") != "1"
                and getattr(self.slot_manager, "backend", "mock") in ("docker", "process")
                and getattr(self.slot_manager, "desktop_factory", None) is None
            )
            if profile.proxy or enforce_hr_proxy:
                kw_eg: dict[str, Any] = {"site": pulse_site_val}
                if self.egress_checker:
                    kw_eg["checker"] = self.egress_checker
                if enforce_hr_proxy:
                    kw_eg["enforce_high_risk_proxy"] = True
                try:
                    eg = preflight_egress_gate(profile, **kw_eg)
                except TypeError:
                    kw_eg.pop("enforce_high_risk_proxy", None)
                    eg = preflight_egress_gate(profile, **kw_eg)
                self.profile_store.save(profile, tenant_id=tenant_id)
                self.store.add_event("egress_ok", json.dumps(eg, ensure_ascii=False), tenant_id=tenant_id)

            reused_warm = False
            with self._task_hooks_lock:
                warm_lease = self._reusable_task_leases.pop(tid, None)
            if (
                warm_lease is not None
                and getattr(warm_lease, "state", "") == "active"
                and getattr(warm_lease, "desk", None) is not None
            ):
                lease = warm_lease
                reused_warm = True
            else:
                if warm_lease is not None:
                    try:
                        self.slot_manager.release(warm_lease)
                    except Exception:  # noqa: BLE001
                        pass
                lease = self.slot_manager.acquire(profile, url=boot_url, timeout=25.0)
            with self._inflight_lock:
                self._inflight_claiming.discard(tid)
                self._inflight_profiles.pop(tid, None)
            with self._task_hooks_lock:
                self._task_leases[tid] = lease
                task_hooks = dict(self._task_hooks.get(tid) or {})
            hook_stop_ev = task_hooks.get("stop_event")
            if task_hooks.get("on_lease_ready"):
                try:
                    task_hooks["on_lease_ready"](lease)
                except Exception:  # noqa: BLE001
                    pass
            result_schema = None
            if task.get("result_schema"):
                try:
                    result_schema = json.loads(task["result_schema"])
                except ValueError:
                    result_schema = None
            if (
                result_schema is None
                and mission is not None
                and pulse_run_mode in ("radar_scout", "notifications")
                and not _SURF_GOAL_RE.search(str(mission.get("goal") or ""))
            ):
                result_schema = RADAR_CANDIDATES_SCHEMA
            prior = (
                self.store.list_active_epoch_steps(tid)
                if hasattr(self.store, "list_active_epoch_steps")
                else self.store.list_steps(tid)
            )
            init_hist = history_from_steps(prior)
            result_out: dict[str, Any] = {}
            rescue_state = {"cancelled": False}

            decision_prov = (
                None
                if (planner_mode == "scripted" and self.decision_factory is None)
                else self._make_decision_provider()
            )
            radar_hit_note = ""

            def _on_rescue(info: dict[str, Any]) -> bool:
                # Freeze slot (0% CPU; auto-hibernates to 0 MB RAM after 180s) -> release active slot -> push IM card!
                reason_str = str(info.get("reason") or "human_verification_required")
                r_meta = self.rescue.create_rescue(
                    task_id=tid,
                    tenant_id=tenant_id,
                    profile_name=prof_name,
                    reason=reason_str,
                    lease=lease,
                    slot_manager=self.slot_manager,
                    site=str(task.get("site") or ""),
                )
                self.store.set_task_status(
                    tid,
                    "waiting_rescue",
                    report=json.dumps({"rescue_url": r_meta["rescue_url"], "reason": reason_str}, ensure_ascii=False),
                )
                self.store.update_roster_stage(tenant_id, prof_name, "needs_rescue")
                self.store.raise_attention(tid, "waiting_rescue", r_meta["rescue_url"])
                notify_rescue_card(
                    task_id=tid,
                    tenant_id=tenant_id,
                    profile=prof_name,
                    reason=reason_str,
                    rescue_url=r_meta["rescue_url"],
                    ttl_seconds=int(self.rescue.default_ttl_seconds),
                    webhook=self.memory_store.get_webhook_url(tenant_id),
                )
                outcome = self.rescue.wait_for_human(r_meta["token"])
                if outcome == "resumed":
                    self.store.set_task_status(tid, "running")
                    self.store.update_roster_stage(tenant_id, prof_name, "initializing")
                    return True
                if outcome == "cancelled":
                    rescue_state["cancelled"] = True
                return False

            # ---- `pulse_24x7` Pre-Gate (`SessionHealthSentinel`) + Zero-Token Fast Paths ----
            if mission is not None and not init_hist:
                mid = int(mission["id"])
                watch_sigs = mission.get("watch_signals") or []
                pil_init = lease.desk.get_pil_image() if hasattr(lease.desk, "get_pil_image") else None
                init_titles = lease.desk.window_titles() if hasattr(lease.desk, "window_titles") else []
                s_health = inspect_session_health(pil_init, init_titles)
                skip_pulse_fast_paths = False

                if s_health.get("state") == "suspended":
                    sus_reason = str(s_health.get("reason") or "account_suspended")
                    self.store.update_roster_stage(tenant_id, prof_name, "suspended")
                    self.store.control_mission(mid, "pause", tenant_id=tenant_id)
                    self.store.add_step(
                        tid,
                        0,
                        {"type": "session_health_blocked", "state": "suspended"},
                        assignment_id=aid,
                        outcome={"changed": False, "state": "suspended", "reason": sus_reason},
                    )
                    alert_msg = f"[{tenant_id}] Profile {prof_name!r} suspended ({sus_reason}); mission #{mid} auto-paused."
                    self.store.raise_attention(tid, "account_suspended", alert_msg)
                    notify(alert_msg, webhook=self.memory_store.get_webhook_url(tenant_id))
                    elapsed = round(time.time() - t_start, 2)
                    self.store.record_usage(
                        tenant_id=tenant_id,
                        task_id=tid,
                        profile=prof_name,
                        steps=1,
                        reflex_steps=0,
                        desktop_seconds=elapsed,
                    )
                    rep = json.dumps({
                        "status": "blocked",
                        "pulse_fast_exit": "account_suspended",
                        "failure_reason": f"account_suspended:{sus_reason}",
                        "steps": 1,
                        "desktop_seconds": elapsed,
                    }, ensure_ascii=False)
                    self.store.finish(
                        tid,
                        "blocked",
                        rep,
                        assignment_id=aid,
                        result={"ok": False, "session_state": "suspended", "reason": sus_reason},
                    )
                    _complete_pulse_run(
                        "blocked",
                        steps=1,
                        failure_reason=f"account_suspended:{sus_reason}",
                        desktop_seconds=elapsed,
                    )
                    return

                if s_health.get("state") == "logged_out":
                    out_reason = str(s_health.get("reason") or "logged_out")
                    self.store.update_roster_stage(tenant_id, prof_name, "logged_out")
                    skip_pulse_fast_paths = True
                    has_bound_cred = bool(
                        profile.credential_ref
                        and self.credential_vault.available_fields(tenant_id, str(profile.credential_ref))
                    )
                    if has_bound_cred:
                        radar_hit_note = (
                            f"SESSION HEALTH ALERT: Account session is logged out ({out_reason}). "
                            "Re-authenticate first using BOUND CREDENTIAL VAULT (`type_secret` / `type_totp`), "
                            "then complete the mission goal."
                        )
                    elif os.environ.get("SKY_DEFER_PULSES_TO_MORNING_CHECKIN", "0") == "1":
                        # Zero overnight pinned rescue threads/containers: defer to morning `/checkin/<batch_token>`!
                        self.store.update_roster_stage(tenant_id, prof_name, "needs_checkin")
                        elapsed = round(time.time() - t_start, 2)
                        self.store.add_step(
                            tid,
                            0,
                            {"type": "session_health_deferred", "state": "needs_checkin"},
                            assignment_id=aid,
                            outcome={"changed": False, "state": "needs_checkin", "reason": out_reason},
                        )
                        rep = json.dumps({
                            "status": "blocked",
                            "pulse_fast_exit": "deferred_to_morning_checkin",
                            "failure_reason": f"needs_checkin:{out_reason}",
                            "steps": 1,
                            "desktop_seconds": elapsed,
                        }, ensure_ascii=False)
                        self.store.finish(tid, "blocked", rep, assignment_id=aid)
                        _complete_pulse_run(
                            "blocked",
                            steps=1,
                            failure_reason=f"needs_checkin:{out_reason}",
                            desktop_seconds=elapsed,
                        )
                        return
                    else:
                        resumed_out = _on_rescue({
                            "reason": f"session_logged_out:{out_reason}",
                            "state": s_health,
                            "goal": task["goal"],
                        })
                        if not resumed_out:
                            elapsed = round(time.time() - t_start, 2)
                            self.store.add_step(
                                tid,
                                0,
                                {"type": "session_health_blocked", "state": "logged_out"},
                                assignment_id=aid,
                                outcome={"changed": False, "state": "logged_out", "reason": out_reason},
                            )
                            self.store.record_usage(
                                tenant_id=tenant_id,
                                task_id=tid,
                                profile=prof_name,
                                steps=1,
                                reflex_steps=0,
                                desktop_seconds=elapsed,
                            )
                            cur_row = self.store.get(tid)
                            final_st = (
                                "cancelled"
                                if (rescue_state["cancelled"] or (cur_row and cur_row.get("status") == "cancelled"))
                                else "blocked"
                            )
                            rep = json.dumps({
                                "status": final_st,
                                "pulse_fast_exit": "session_logged_out_unsolved",
                                "failure_reason": f"session_logged_out:{out_reason}",
                                "steps": 1,
                                "desktop_seconds": elapsed,
                            }, ensure_ascii=False)
                            self.store.finish(tid, final_st, rep, assignment_id=aid)
                            _complete_pulse_run(
                                final_st,
                                steps=1,
                                failure_reason=f"session_logged_out:{out_reason}",
                                desktop_seconds=elapsed,
                            )
                            return
                        rescue_act = {"type": "human_rescued", "reason": f"session_logged_out:{out_reason}"}
                        rescue_out = {"changed": True, "resumed_from_rescue": True}
                        self.store.add_step(tid, 0, rescue_act, assignment_id=aid, outcome=rescue_out)
                        init_hist.append({"step": 0, "action": rescue_act, "outcome": rescue_out})

                if not skip_pulse_fast_paths and result_schema is None and not watch_sigs and _SURF_GOAL_RE.search(str(mission.get("goal") or "")):
                    surf_status, surf_hist = ReflexSurfer().surf_pulse(
                        lease.desk, steps=min(8, max_steps_run)
                    )
                    if surf_status == "done":
                        for entry in surf_hist:
                            self.store.add_step(tid, entry["step"], entry["action"],
                                                assignment_id=aid, outcome=entry.get("outcome"))
                        elapsed = round(time.time() - t_start, 2)
                        pil_end = lease.desk.get_pil_image() if hasattr(lease.desk, "get_pil_image") else pil_init
                        if pil_end is not None:
                            _, new_dh = feed_unchanged_fast_check(pil_end, None)
                            self.store.update_mission_cursor(mid, cursor_dhash=new_dh, cursor_summary="reflex_surfed")
                        self.store.record_usage(
                            tenant_id=tenant_id, task_id=tid, profile=prof_name,
                            steps=len(surf_hist), reflex_steps=len(surf_hist), desktop_seconds=elapsed,
                        )
                        rep = json.dumps({
                            "status": "done", "pulse_mode": "reflex_surfer",
                            "steps": len(surf_hist), "reflex_steps": len(surf_hist), "desktop_seconds": elapsed,
                        }, ensure_ascii=False)
                        self.store.finish(tid, "done", rep, assignment_id=aid,
                                          result={"ok": True, "pulse_mode": "reflex_surfer", "steps": len(surf_hist)})
                        _complete_pulse_run(
                            "done",
                            steps=len(surf_hist),
                            reflex_steps=len(surf_hist),
                            summary={"pulse_mode": "reflex_surfer"},
                            desktop_seconds=elapsed,
                        )
                        return
                elif not skip_pulse_fast_paths and pil_init is not None:
                    unchanged, cur_dh = feed_unchanged_fast_check(pil_init, mission.get("cursor_dhash"))
                    if unchanged:
                        self.store.add_step(
                            tid, 0, {"type": "feed_unchanged_skip", "reflex": True},
                            assignment_id=aid, outcome={"changed": False, "reflex": True, "dhash": cur_dh},
                        )
                        elapsed = round(time.time() - t_start, 2)
                        self.store.update_mission_cursor(mid, cursor_dhash=cur_dh, idle_pulse=True)
                        self.store.record_usage(
                            tenant_id=tenant_id, task_id=tid, profile=prof_name,
                            steps=1, reflex_steps=1, desktop_seconds=elapsed,
                        )
                        rep = json.dumps({
                            "status": "done", "pulse_fast_exit": "feed_unchanged",
                            "steps": 1, "reflex_steps": 1, "desktop_seconds": elapsed,
                        }, ensure_ascii=False)
                        self.store.finish(
                            tid, "done", rep, assignment_id=aid,
                            result={"unchanged": True, "cursor_dhash": cur_dh},
                        )
                        _complete_pulse_run(
                            "idle_skip",
                            steps=1,
                            reflex_steps=1,
                            summary={"pulse_fast_exit": "feed_unchanged"},
                            desktop_seconds=elapsed,
                        )
                        return

                    if watch_sigs and decision_prov is not None and hasattr(decision_prov, "evaluate_watch_signals"):
                        radar = None
                        try:
                            pulse_jpeg = prepare_planner_jpeg(pil_init, max_width=1024, quality=78)
                            radar = decision_prov.evaluate_watch_signals(
                                pulse_jpeg,
                                list(watch_sigs),
                                threshold=float(mission.get("signal_threshold") or 0.65),
                                site=str(task.get("site") or ""),
                            )
                        except Exception:  # noqa: BLE001
                            radar = None

                        if isinstance(radar, dict):
                            st_info = radar.get("screen_state") or {}
                            st_choice = str(st_info.get("choice") or "normal")
                            st_conf = float(st_info.get("confidence") or 0.0)

                            # Zero-DeepSeek-Token direct host rescue when radar detects CAPTCHA / login wall!
                            if st_choice == "captcha_or_login" and st_conf >= 0.85:
                                resumed = _on_rescue({
                                    "reason": "captcha_or_login",
                                    "state": st_info,
                                    "goal": task["goal"],
                                })
                                if not resumed:
                                    d_usage = getattr(decision_prov, "usage", {}) or {}
                                    elapsed = round(time.time() - t_start, 2)
                                    self.store.add_step(
                                        tid,
                                        0,
                                        {"type": "decision_radar_blocked", "state": st_info},
                                        assignment_id=aid,
                                        outcome={"changed": False, "state": st_info, "reason": "captcha_or_login"},
                                    )
                                    self.store.record_usage(
                                        tenant_id=tenant_id,
                                        task_id=tid,
                                        profile=prof_name,
                                        steps=1,
                                        reflex_steps=0,
                                        desktop_seconds=elapsed,
                                        jev_calls=int(d_usage.get("calls", 0)),
                                        decision_in_tok=int(d_usage.get("input_tokens", 0)),
                                    )
                                    cur_row = self.store.get(tid)
                                    final_st = (
                                        "cancelled"
                                        if (rescue_state["cancelled"] or (cur_row and cur_row.get("status") == "cancelled"))
                                        else "blocked"
                                    )
                                    rep = json.dumps(
                                        {
                                            "status": final_st,
                                            "pulse_fast_exit": "decision_radar_rescue_unsolved",
                                            "steps": 1,
                                            "desktop_seconds": elapsed,
                                        },
                                        ensure_ascii=False,
                                    )
                                    self.store.finish(tid, final_st, rep, assignment_id=aid)
                                    _complete_pulse_run(
                                        final_st,
                                        steps=1,
                                        failure_reason="captcha_or_login",
                                        desktop_seconds=elapsed,
                                    )
                                    return

                                # Human solved CAPTCHA -> record step 0 & re-scan fresh post-rescue feed!
                                rescue_act = {"type": "human_rescued", "reason": "captcha_or_login"}
                                rescue_out = {"changed": True, "resumed_from_rescue": True}
                                self.store.add_step(tid, 0, rescue_act, assignment_id=aid, outcome=rescue_out)
                                init_hist.append({"step": 0, "action": rescue_act, "outcome": rescue_out})
                                pil_post = lease.desk.get_pil_image() if hasattr(lease.desk, "get_pil_image") else None
                                if pil_post is not None:
                                    _, cur_dh = feed_unchanged_fast_check(pil_post, None)
                                    try:
                                        post_jpeg = prepare_planner_jpeg(pil_post, max_width=1024, quality=78)
                                        radar = decision_prov.evaluate_watch_signals(
                                            post_jpeg,
                                            list(watch_sigs),
                                            threshold=float(mission.get("signal_threshold") or 0.65),
                                            site=str(task.get("site") or ""),
                                        )
                                    except Exception:  # noqa: BLE001
                                        radar = None
                                if isinstance(radar, dict):
                                    st_info = radar.get("screen_state") or {}
                                    st_choice = str(st_info.get("choice") or "normal")
                                    st_conf = float(st_info.get("confidence") or 0.0)

                            screen_blocked = st_choice in ("captcha_or_login", "error") and st_conf >= 0.85

                            if isinstance(radar, dict) and not screen_blocked and not radar.get("triggered"):
                                d_usage = getattr(decision_prov, "usage", {}) or {}
                                elapsed = round(time.time() - t_start, 2)
                                max_p = float(radar.get("max_probability") or 0.0)
                                eval_n = int(radar.get("evaluated_count") or len(watch_sigs))
                                skip_step_no = len(init_hist)
                                self.store.add_step(
                                    tid,
                                    skip_step_no,
                                    {"type": "decision_radar_skip", "reflex": True, "evaluated_signals": eval_n},
                                    assignment_id=aid,
                                    outcome={
                                        "changed": False,
                                        "reflex": True,
                                        "max_probability": max_p,
                                        "dhash": cur_dh,
                                    },
                                )
                                self.store.update_mission_cursor(
                                    mid,
                                    cursor_dhash=cur_dh,
                                    cursor_summary=f"radar_clear(max={max_p:.2f},n={eval_n})",
                                    idle_pulse=True,
                                )
                                self.store.record_usage(
                                    tenant_id=tenant_id,
                                    task_id=tid,
                                    profile=prof_name,
                                    steps=skip_step_no + 1,
                                    reflex_steps=1,
                                    desktop_seconds=elapsed,
                                    jev_calls=int(d_usage.get("calls", 0)),
                                    decision_in_tok=int(d_usage.get("input_tokens", 0)),
                                )
                                rep = json.dumps(
                                    {
                                        "status": "done",
                                        "pulse_fast_exit": "decision_radar_clear",
                                        "evaluated_signals": eval_n,
                                        "max_probability": max_p,
                                        "steps": skip_step_no + 1,
                                        "reflex_steps": 1,
                                        "desktop_seconds": elapsed,
                                    },
                                    ensure_ascii=False,
                                )
                                self.store.finish(
                                    tid,
                                    "done",
                                    rep,
                                    assignment_id=aid,
                                    result={
                                        "triggered": False,
                                        "evaluated_signals": eval_n,
                                        "max_probability": max_p,
                                        "cursor_dhash": cur_dh,
                                    },
                                )
                                _complete_pulse_run(
                                    "idle_skip",
                                    steps=skip_step_no + 1,
                                    reflex_steps=1,
                                    summary={"pulse_fast_exit": "decision_radar_clear", "evaluated_signals": eval_n},
                                    desktop_seconds=elapsed,
                                )
                                return

                            if isinstance(radar, dict) and radar.get("triggered") and radar.get("matched_signals"):
                                top_lines = "\n".join(
                                    f"- [{m['probability']:.2f}] {m['signal']}"
                                    for m in list(radar["matched_signals"])[:10]
                                )
                                radar_hit_note = (
                                    "DECISION RADAR MATCHED SIGNALS ON CURRENT SCREEN:\n"
                                    f"{top_lines}"
                                )

            planner = self._make_planner(planner_mode)
            jev = decision_prov

            pb_sig = str((task_params or {}).get("playbook_intent_sig") or "").strip()
            intent_override = pb_sig or str(task.get("intent_key") or "").strip() or None

            mailbox_fetcher = None
            if profile.mailbox_ref:
                m_ref = str(profile.mailbox_ref)

                def _fetch_otp(req: dict[str, Any]) -> dict[str, Any]:
                    p_map = req.get("params") or task_params or {}
                    rcpt = str(p_map.get("email") or p_map.get("recipient") or "")
                    return poll_verification(
                        self.mailbox_vault,
                        tenant_id,
                        m_ref,
                        allowed_site=str(task.get("site") or ""),
                        sender_hint=str(req.get("sender_hint") or ""),
                        recipient_hint=rcpt,
                        since_ts=t_start,
                        timeout=float(os.environ.get("SKY_OTP_POLL_TIMEOUT", "10.0")),
                        poll_interval=float(os.environ.get("SKY_OTP_POLL_INTERVAL", "0.35")),
                    )

                mailbox_fetcher = _fetch_otp

            secret_resolver = None
            bound_credential_fields: list[str] = []
            if profile.credential_ref:
                c_ref = str(profile.credential_ref)
                bound_credential_fields = self.credential_vault.available_fields(tenant_id, c_ref)

                def _resolve_secret(
                    field_name: str,
                    ctx: dict[str, Any] | None = None,
                ) -> tuple[str, dict[str, Any]]:
                    obs_doms = (
                        lease.proxy_bridge.get_observed_domains()
                        if (lease.proxy_bridge is not None and hasattr(lease.proxy_bridge, "get_observed_domains"))
                        else None
                    )
                    rec_doms = (
                        lease.proxy_bridge.get_recent_domains()
                        if (lease.proxy_bridge is not None and hasattr(lease.proxy_bridge, "get_recent_domains"))
                        else None
                    )
                    c_map = ctx or {}
                    return self.credential_vault.resolve_secret(
                        tenant_id,
                        c_ref,
                        field_name,
                        current_site=str(task.get("site") or ""),
                        observed_domains=obs_doms,
                        recent_domains=rec_doms,
                        active_url=str(c_map.get("active_url") or ""),
                        window_title=str(c_map.get("window_title") or ""),
                    )

                secret_resolver = _resolve_secret

            history_ref: list[dict] = list(init_hist)
            allowed_urls = [profile.start_url] if profile.start_url else []
            site_val = str(task.get("site") or "")
            hydrated_tenant_ctx = hydrate_account_episodic_context(
                self.store,
                self.memory_store.format_planner_context(tenant_id, site=site_val),
                tenant_id=tenant_id,
                profile_name=prof_name,
                site=site_val,
                mission=mission,
            )

            if radar_hit_note:
                hydrated_tenant_ctx = (
                    f"{hydrated_tenant_ctx}\n\n{radar_hit_note}".strip()
                    if hydrated_tenant_ctx
                    else radar_hit_note
                )

            ws_ctx = str((task_params or {}).get("workspace_context") or "").strip()
            if ws_ctx:
                ws_block = f"CONVERSATION CONTEXT (prior turns summary, read-only):\n{ws_ctx[:1200]}"
                hydrated_tenant_ctx = (
                    f"{hydrated_tenant_ctx}\n\n{ws_block}".strip()
                    if hydrated_tenant_ctx
                    else ws_block
                )

            prof_media_dir = self.profile_store.media_dir(prof_name, tenant_id=tenant_id)
            active_slot_media_dir = getattr(lease.desk, "media_dir", None) or prof_media_dir
            site_val = str(task.get("site") or "")
            if lease.proxy_bridge is not None and hasattr(lease.proxy_bridge, "set_allowed_domains"):
                site_clean = site_val.strip().lower()
                # Open web browsing tasks (`site` empty or `"generic"`) must NOT lock proxy allowlist to `["generic"]`!
                if site_clean and site_clean != "generic":
                    allow_list: list[str] = [normalize_site_domain(site_val) or site_clean]
                    for u_cand in (profile.start_url, boot_url):
                        if u_cand:
                            su_host = (urlparse(str(u_cand)).hostname or "").strip().lower()
                            if su_host and su_host not in allow_list:
                                allow_list.append(su_host)
                    if allow_list and os.environ.get("SKY_ENFORCE_PROXY_ALLOWLIST", "1") == "1":
                        if reused_warm:
                            # Expand existing allowlist safely instead of shrinking/breaking open browsing!
                            lock_pb = getattr(lease.proxy_bridge, "_telemetry_lock", None)
                            if lock_pb is not None:
                                with lock_pb:
                                    existing_allow = list(getattr(lease.proxy_bridge, "_allowed_domains", []) or [])
                            else:
                                existing_allow = list(getattr(lease.proxy_bridge, "_allowed_domains", []) or [])
                            if existing_allow:
                                lease.proxy_bridge.set_allowed_domains(list(dict.fromkeys(existing_allow + allow_list)))
                        else:
                            lease.proxy_bridge.set_allowed_domains(allow_list)

            # Ephemeral zero-retention media staging from `task_params["media_urls"]` / `media_url` & `_ws_media` `media_paths`
            ephemeral_leases: list[Any] = []
            ephemeral_staged_paths: list[Path] = []
            staged_media_ids: list[str] = []
            media_reservation_ids: list[int] = []
            ephemeral_completed = False
            raw_m_urls: list[str] = []
            raw_m_paths: list[Any] = []
            if isinstance(task_params, dict):
                if isinstance(task_params.get("media_urls"), list):
                    raw_m_urls.extend(str(u).strip() for u in task_params["media_urls"] if str(u or "").strip())
                elif task_params.get("media_url"):
                    raw_m_urls.append(str(task_params["media_url"]).strip())
                if isinstance(task_params.get("media_paths"), list):
                    raw_m_paths.extend(task_params["media_paths"])
            try:
                if raw_m_paths and active_slot_media_dir is not None:
                    ws_media_root = (self.profile_store.root / str(tenant_id or "default") / "_ws_media").resolve()
                    local_idx = 0
                    for m_item in raw_m_paths[:16]:
                        mid = ""
                        rel_p = ""
                        fname_hint = ""
                        if isinstance(m_item, dict):
                            mid = str(m_item.get("media_id") or "").strip()
                            rel_p = str(m_item.get("rel_path") or "").strip()
                            fname_hint = str(m_item.get("filename") or "").strip()
                            if not mid:
                                m_url_s = str(m_item.get("url") or "").strip()
                                if m_url_s.startswith("/api/v1/workspace/media/"):
                                    mid = m_url_s.rsplit("/", 1)[-1].strip()
                        elif isinstance(m_item, str):
                            s_it = m_item.strip()
                            if s_it.startswith("/api/v1/workspace/media/"):
                                mid = s_it.rsplit("/", 1)[-1].strip()
                            elif s_it and "/" not in s_it and "\\" not in s_it and ".." not in s_it:
                                if hasattr(self.store, "get_media_asset") and self.store.get_media_asset(s_it, tenant_id=tenant_id):
                                    mid = s_it
                                else:
                                    rel_p = s_it
                            else:
                                rel_p = s_it
                        if mid and hasattr(self.store, "get_media_asset"):
                            try:
                                asset_row = self.store.get_media_asset(mid, tenant_id=tenant_id)
                            except Exception:  # noqa: BLE001
                                asset_row = None
                            if asset_row:
                                rel_p = str(asset_row.get("rel_path") or "").strip()
                                fname_hint = fname_hint or str(asset_row.get("filename") or "").strip()
                        if not rel_p or ".." in Path(rel_p).parts or Path(rel_p).is_absolute():
                            continue
                        try:
                            src_p = (ws_media_root / rel_p).resolve()
                        except OSError:
                            continue
                        if ws_media_root not in src_p.parents or not src_p.is_file():
                            continue
                        active_slot_media_dir.mkdir(parents=True, exist_ok=True)
                        raw_fn = Path(fname_hint or src_p.name).name
                        safe_fn = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_fn)[:120].strip("._") or f"media{src_p.suffix or '.bin'}"
                        staged_target = active_slot_media_dir / f"{local_idx + 1:02d}_{safe_fn}"
                        shutil.copy2(src_p, staged_target)
                        ephemeral_staged_paths.append(staged_target)
                        local_idx += 1
                        if mid:
                            staged_media_ids.append(mid)

                if raw_m_urls and active_slot_media_dir is not None:
                    active_slot_media_dir.mkdir(parents=True, exist_ok=True)
                    task_pipe = EphemeralBrowserPipe(
                        ledger_checker=lambda t_id, s_nm, sha_v: (
                            self.store.check_same_platform_video_used(
                                t_id, s_nm, sha_v, exclude_profile=prof_name
                            )
                            is None
                        )
                    )
                    for idx_m, m_u in enumerate(raw_m_urls[:9]):
                        ep_lease = task_pipe.lease(
                            tenant_id=tenant_id,
                            site=site_val or "generic",
                            media_url=m_u,
                            filename_hint=f"ephem_{tid}_{idx_m}_{Path(urlparse(m_u).path).name or 'media.mp4'}",
                        )
                        ephemeral_leases.append(ep_lease)
                        if hasattr(self.store, "reserve_same_platform_video"):
                            res_id = self.store.reserve_same_platform_video(
                                tenant_id,
                                site_val or "generic",
                                ep_lease.sha256,
                                prof_name,
                                task_id=tid,
                            )
                            media_reservation_ids.append(res_id)
                        staged_target = active_slot_media_dir / ep_lease.path.name
                        shutil.copy2(ep_lease.path, staged_target)
                        ephemeral_staged_paths.append(staged_target)

                eff_approval_gate = task_hooks.get("approval_gate")
                ws_ref = getattr(self, "workspace", None)
                is_bg_mission = mission is not None or bool(task.get("mission_id"))
                if (
                    eff_approval_gate is None
                    and ws_ref is not None
                    and hasattr(ws_ref, "is_turbo_mode")
                    and is_bg_mission
                ):
                    if ws_ref.is_turbo_mode(tenant_id) and hasattr(ws_ref, "review_outbound_with_turbo"):
                        pulse_approved_cache: dict[tuple[str, str], dict[str, Any]] = {}

                        def _pulse_turbo_gate(req: dict[str, Any]) -> dict[str, Any]:
                            p_site = str(req.get("site") or site_val or "generic")
                            p_kind = str(req.get("action_kind") or "outbound_submit")
                            p_target = str(req.get("target_label") or "").strip()
                            p_prop = str(req.get("proposed_text") or "")
                            p_prop_norm = p_prop.strip()
                            d_key = (
                                (p_site.lower(), p_prop_norm)
                                if p_prop_norm
                                else (p_site.lower(), f"{p_kind}:{p_target}")
                            )
                            if d_key in pulse_approved_cache:
                                return dict(pulse_approved_cache[d_key])
                            frame_bytes = b""
                            if lease is not None and getattr(lease, "desk", None) is not None and hasattr(lease.desk, "get_pil_image"):
                                try:
                                    pil_cur = lease.desk.get_pil_image()
                                    if pil_cur is not None:
                                        frame_bytes = prepare_planner_jpeg(pil_cur, max_width=1024, quality=78)
                                except Exception:  # noqa: BLE001
                                    frame_bytes = b""
                            rev = ws_ref.review_outbound_with_turbo(
                                tenant_id,
                                {
                                    **req,
                                    "goal": str(req.get("goal") or task.get("goal") or ""),
                                    "site": p_site,
                                    "profile": str(req.get("profile") or prof_name or ""),
                                    "planner": planner_mode,
                                    "frame": frame_bytes,
                                    "background": True,
                                    "task_id": tid,
                                },
                            )
                            dec_kind = str(rev.get("decision") or "rejected")
                            reason_txt = str(rev.get("reason") or "").strip()
                            if dec_kind == "approved":
                                ok_res = {
                                    "status": "approved",
                                    "final_text": p_prop,
                                    "auto_turbo": True,
                                    "review_note": reason_txt or "独立 AI 自审通过",
                                }
                                pulse_approved_cache[d_key] = dict(ok_res)
                                return ok_res
                            if dec_kind == "manual_required":
                                return {
                                    "status": "rejected",
                                    "auto_turbo": False,
                                    "reason": reason_txt or "manual_confirmation_required_in_background_pulse",
                                }
                            return {
                                "status": "rejected",
                                "auto_turbo": True,
                                "reason": reason_txt or "Turbo self-review rejected draft",
                            }

                        eff_approval_gate = _pulse_turbo_gate
                    elif not ws_ref.is_turbo_mode(tenant_id):
                        def _non_turbo_bg_gate(req: dict[str, Any]) -> dict[str, Any]:
                            del req
                            return {
                                "status": "rejected",
                                "auto_turbo": False,
                                "reason": "Turbo mode is disabled; background pulse is read-only scouting and cannot post publicly without approval.",
                            }

                        eff_approval_gate = _non_turbo_bg_gate

                raw_max_tok = (task_params or {}).get("max_task_tokens")
                if raw_max_tok is None or raw_max_tok == "":
                    raw_max_tok = os.environ.get("SKY_MAX_TASK_TOKENS") or 65000
                try:
                    eff_max_task_tokens = max(0, int(raw_max_tok))
                except (TypeError, ValueError):
                    eff_max_task_tokens = 65000

                pre_media_snap = snapshot_safe_media_files(prof_media_dir)
                history, status = run_task(
                    lease.desk,
                    planner,
                    jev,
                    task["goal"],
                    max_steps=max_steps_run,
                    store=self.store,
                    task_id=tid,
                    assignment_id=aid,
                    tenant_id=tenant_id,
                    profile_name=prof_name,
                    site=site_val,
                    proxy=profile.proxy,
                    allowed_urls=allowed_urls,
                    result_schema=result_schema,
                    result_out=result_out,
                    task_params=task_params,
                    intent_override=intent_override,
                    tenant_context=hydrated_tenant_ctx,
                    mailbox_fetcher=mailbox_fetcher,
                    secret_resolver=secret_resolver,
                    bound_credential_fields=bound_credential_fields,
                    on_rescue_needed=_on_rescue,
                    should_stop=(lambda: self._stop.is_set() or (hook_stop_ev is not None and hook_stop_ev.is_set())),
                    initial_history=history_ref,
                    privacy=profile.privacy_mode,
                    verify=(planner_mode != "scripted"),
                    media_dir=active_slot_media_dir,
                    proxy_bridge=lease.proxy_bridge,
                    site_pack_registry=self.site_pack_registry,
                    on_step_event=task_hooks.get("on_step_event"),
                    drain_steering=task_hooks.get("drain_steering"),
                    approval_gate=eff_approval_gate,
                    wait_while_takeover=task_hooks.get("wait_while_takeover"),
                    max_task_tokens=eff_max_task_tokens,
                )
                ephemeral_completed = status == "done"
            finally:
                for st_p in ephemeral_staged_paths:
                    try:
                        st_p.unlink(missing_ok=True)
                    except OSError:
                        pass
                for ep_l in ephemeral_leases:
                    try:
                        ep_l.cleanup()
                    except Exception:  # noqa: BLE001
                        pass
                if media_reservation_ids and hasattr(self.store, "finalize_media_reservation"):
                    final_res_st = "submitted" if ephemeral_completed else "cancelled"
                    for r_id in media_reservation_ids:
                        try:
                            self.store.finalize_media_reservation(r_id, final_res_st)
                        except Exception:  # noqa: BLE001
                            pass

            self.slot_manager.flush_media_downloads(lease)
            harvested_artifacts = harvest_new_task_artifacts(
                self.store,
                tenant_id=tenant_id,
                task_id=tid,
                profile_name=prof_name,
                media_dir=prof_media_dir,
                pre_snapshot=pre_media_snap,
            )

            if str(task.get("role") or "") == "canary" and site_val:
                try:
                    pack_info = self.site_pack_registry.load_pack(site_val)
                    pack_ver = str((pack_info or {}).get("version") or "").strip() or None
                    self.site_pack_registry.record_canary_outcome(
                        tenant_id, site_val, success=(status == "done"), pack_version=pack_ver
                    )
                except Exception:  # noqa: BLE001
                    pass

            if status == "done":
                if staged_media_ids and hasattr(self.store, "increment_media_use_count"):
                    for used_mid in dict.fromkeys(staged_media_ids):
                        try:
                            self.store.increment_media_use_count(used_mid, tenant_id=tenant_id)
                        except Exception:  # noqa: BLE001
                            pass
                if not media_reservation_ids and ephemeral_leases and hasattr(self.store, "record_interaction"):
                    for ep_l in ephemeral_leases:
                        try:
                            self.store.record_interaction(
                                tenant_id=tenant_id,
                                profile=prof_name,
                                site=site_val or "generic",
                                action_kind="post",
                                target_key=f"media:{ep_l.sha256[:16]}",
                                media_sha256=ep_l.sha256,
                                task_id=tid,
                            )
                        except Exception:  # noqa: BLE001
                            pass
                if prof_name != "ws-default" and not prof_name.startswith("_ws_"):
                    try:
                        bdir = self.profile_store.browser_data_dir(prof_name, tenant_id=tenant_id)
                        existing_roster = [
                            r for r in self.store.list_roster(tenant_id=tenant_id) if r["profile"] == prof_name
                        ]
                        prev_verified = (
                            existing_roster[0].get("last_login_verified_at")
                            if existing_roster
                            else None
                        )
                        auth_reverified = any(
                            str((e.get("action") or {}).get("type") or "")
                            in ("human_rescued", "type_secret", "type_totp", "fetch_mailbox_otp")
                            for e in history
                        )
                        eff_verified_at = (
                            time.time()
                            if (auth_reverified or prev_verified is None)
                            else prev_verified
                        )
                        ck_info = scan_profile_cookie_expiry(
                            bdir,
                            browser_engine=profile.browser_engine,
                            site=site_val,
                            last_login_verified_at=eff_verified_at,
                        )
                        self.store.upsert_roster_account(
                            tenant_id=tenant_id,
                            profile=prof_name,
                            site=site_val,
                            stage="active",
                            cookie_expires_at=ck_info.get("effective_expires_at"),
                            last_login_verified_at=eff_verified_at,
                        )
                    except Exception:  # noqa: BLE001
                        pass

            p_usage = getattr(planner, "usage", {}) or {}
            j_usage = getattr(jev, "usage", {}) or {}
            elapsed = round(time.time() - t_start, 2)
            reflex_steps = int(result_out.get("reflex_steps") or 0)

            self.store.record_usage(
                tenant_id=tenant_id,
                task_id=tid,
                profile=prof_name,
                steps=len(history),
                reflex_steps=reflex_steps,
                desktop_seconds=elapsed,
                ds_in_tok=int(p_usage.get("input_tokens", 0)),
                ds_cache_tok=int(p_usage.get("cache_read_input_tokens", 0)),
                ds_out_tok=int(p_usage.get("output_tokens", 0)),
                jev_calls=int(j_usage.get("calls", 0)),
                decision_in_tok=int(j_usage.get("input_tokens", 0)),
            )

            if mission is not None and status == "done":
                pil_after = lease.desk.get_pil_image() if hasattr(lease.desk, "get_pil_image") else None
                _, final_dh = feed_unchanged_fast_check(pil_after, None) if pil_after is not None else (False, None)
                summary_str = (
                    json.dumps(result_out["result"], ensure_ascii=False)[:240]
                    if result_out.get("result") is not None else None
                )
                self.store.update_mission_cursor(
                    int(mission["id"]),
                    cursor_dhash=final_dh,
                    cursor_summary=summary_str,
                    idle_pulse=False,
                )

            radar_stats: dict[str, Any] = {}
            if mission is not None and status == "done":
                try:
                    clip_urls: list[str] = []
                    step_notes: list[str] = []
                    for entry in history:
                        act_e = entry.get("action") or {}
                        out_e = entry.get("outcome") or {}
                        if isinstance(act_e, dict) and act_e.get("note"):
                            step_notes.append(str(act_e["note"]))
                        if isinstance(out_e, dict):
                            for cu_k in ("clipboard", "clipboard_url", "copied_url", "url"):
                                cu_v = out_e.get(cu_k)
                                if isinstance(cu_v, str) and cu_v.startswith(("http://", "https://")):
                                    clip_urls.append(cu_v)
                            if out_e.get("new_clips"):
                                for nc in out_e["new_clips"]:
                                    if isinstance(nc, str) and nc.startswith(("http://", "https://")):
                                        clip_urls.append(nc)
                    ws_ref_r = getattr(self, "workspace", None)
                    turbo_on = bool(ws_ref_r.is_turbo_mode(tenant_id)) if (ws_ref_r is not None and hasattr(ws_ref_r, "is_turbo_mode")) else False
                    mem_ctx = self.memory_store.hydrate_context(tenant_id, site=site_val)
                    brand_voice_str = ""
                    if ws_ref_r is not None and hasattr(ws_ref_r, "get_memory"):
                        try:
                            brand_voice_str = str((ws_ref_r.get_memory(tenant_id) or {}).get("brand_voice") or "")
                        except Exception:  # noqa: BLE001
                            brand_voice_str = ""
                    radar_draft_fn = None
                    live_ds_key = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
                    if (
                        planner_mode != "scripted"
                        and os.environ.get("SKY_WS_DISABLE_LIVE_LLM") != "1"
                        and bool(live_ds_key)
                    ):
                        def _radar_planner_draft(cand_ctx: dict[str, Any]) -> str:
                            dp_d = DeepSeekPlanner(api_key=live_ds_key, timeout=12.0)
                            c_site = str(cand_ctx.get("site") or site_val or "x.com")
                            c_snip = str(cand_ctx.get("text_snippet") or "")[:500]
                            c_author = str(cand_ctx.get("author_handle") or "")
                            c_bv = str(cand_ctx.get("brand_voice") or brand_voice_str)[:400]
                            c_rules = str(cand_ctx.get("rules_md") or "")[:800]
                            promo_txt = "No self-promotion or links." if not cand_ctx.get("promo_allowed", True) else "Keep helpful and non-salesy."
                            prompt_d = (
                                f"BRAND VOICE: {c_bv or 'concise peer practitioner'}\n"
                                f"RULES: {c_rules or 'match platform language and stay specific'}\n"
                                f"SITE: {c_site}\n"
                                f"AUTHOR: {c_author}\n"
                                f"POST: {c_snip}\n"
                                f"POLICY: {promo_txt}\n"
                                "Write ONE crisp, specific, natural reply (1-2 sentences, no hashtags, no emojis, no filler). Return ONLY the reply text."
                            )
                            txt = dp_d._chat_messages(
                                [{"role": "user", "content": prompt_d}],
                                system="You write crisp, human, domain-specific social replies.",
                                effort="off",
                                max_tokens=160,
                                expect_json=False,
                                _allow_rescue=False,
                                call_kind="helper",
                            )
                            du = getattr(dp_d, "usage", {}) or {}
                            if int(du.get("calls", 0) or 0) > 0 and hasattr(self.store, "record_usage"):
                                try:
                                    self.store.record_usage(
                                        tenant_id=tenant_id,
                                        task_id=tid,
                                        profile=prof_name,
                                        ds_in_tok=int(du.get("input_tokens", 0) or 0),
                                        ds_cache_tok=int(du.get("cache_read_input_tokens", 0) or 0),
                                        ds_out_tok=int(du.get("output_tokens", 0) or 0),
                                    )
                                except Exception:  # noqa: BLE001
                                    pass
                            return str(txt or "").strip().strip('"').strip("'")

                        radar_draft_fn = _radar_planner_draft

                    radar_stats = ingest_radar_candidates(
                        self.store,
                        tenant_id=tenant_id,
                        profile=prof_name,
                        site=site_val,
                        mission_id=int(mission["id"]),
                        watchlist=mission_wl,
                        result_out=result_out,
                        clipboard_urls=clip_urls,
                        step_notes=step_notes,
                        planner_draft_fn=radar_draft_fn,
                        turbo_enabled=turbo_on,
                        rules_md=str(mem_ctx.get("persona_md") or ""),
                        brand_voice=brand_voice_str,
                        own_handle=str((roster_cur or {}).get("handle") or ""),
                        task_id=tid,
                        pulse_run_id=pulse_run_id,
                        decision_provider=decision_prov,
                        webhook_url=self.memory_store.get_webhook_url(tenant_id),
                    )
                    if radar_stats.get("leads_captured") or radar_stats.get("notifications_promoted"):
                        self._emit_ops_event(
                            "leads_updated",
                            {"stats": radar_stats, "mission_id": int(mission["id"])},
                        )
                except Exception:  # noqa: BLE001
                    radar_stats = {}

            # Complete explicit lightweight `verify_metrics` task if tagged
            explicit_verif_updated = 0
            if task_params and task_params.get("verify_job_id") and lease is not None:
                try:
                    vj = self.store.claim_verification_job(int(task_params["verify_job_id"]), tenant_id=tenant_id)
                    if vj:
                        vr = self._harvest_verification_job_on_desk(vj, lease.desk, navigate=False)
                        if "error" not in vr:
                            explicit_verif_updated += 1
                except Exception:  # noqa: BLE001
                    pass

            cur_row = self.store.get(tid)
            if (
                rescue_state["cancelled"]
                or (hook_stop_ev is not None and hook_stop_ev.is_set())
                or (cur_row and cur_row.get("status") == "cancelled")
            ):
                final_status = "cancelled"
            elif status == "cooldown":
                base_cd = float(result_out.get("cooldown_retry_s") or 180.0)
                jitter_s = random.uniform(15.0, 45.0)
                cd_reason = str(result_out.get("cooldown_reason") or "rate_limited")
                if self.store.defer_task_for_cooldown(
                    tid,
                    base_cd + jitter_s,
                    assignment_id=aid,
                    reason=cd_reason,
                ):
                    self.store.add_event(
                        "task_cooldown_deferred",
                        json.dumps(
                            {
                                "task_id": tid,
                                "profile": prof_name,
                                "retry_after_s": round(base_cd + jitter_s, 1),
                                "reason": cd_reason,
                            },
                            ensure_ascii=False,
                        ),
                        tenant_id=tenant_id,
                    )
                    _complete_pulse_run(
                        "rate_limited",
                        steps=len(history),
                        reflex_steps=reflex_steps,
                        failure_reason=cd_reason,
                        desktop_seconds=elapsed,
                        billed_tokens=max(0, int(p_usage.get("input_tokens", 0)) - int(p_usage.get("cache_read_input_tokens", 0))) + int(p_usage.get("output_tokens", 0)),
                    )
                    return
                final_status = "blocked"
            else:
                final_status = {"done": "done", "blocked": "blocked"}.get(status, "failed")
            report_obj: dict[str, Any] = {
                "status": final_status,
                "steps": len(history),
                "reflex_steps": reflex_steps,
                "playbook_hit": bool(result_out.get("playbook_hit")),
                "playbook_reentry": bool(result_out.get("playbook_reentry")),
                "reused_warm_lease": reused_warm,
                "desktop_seconds": elapsed,
                "usage": p_usage,
                "host_facts": result_out.get("host_facts"),
            }
            if harvested_artifacts:
                report_obj["artifacts_count"] = len(harvested_artifacts)
            if final_status != "done":
                last_out = (history[-1].get("outcome") or {}) if history else {}
                fail_reason = (
                    result_out.get("blocked_reason")
                    or last_out.get("done_reason")
                    or last_out.get("error")
                    or last_out.get("reason")
                    or ("human_rescue_cancelled" if final_status == "cancelled" else f"terminal_status:{status}")
                )
                report_obj["failure_reason"] = str(fail_reason)[:240]
                report_obj["tail_steps"] = [compact_step_line(e) for e in history[-3:]]
                last_ocr = ""
                if lease.desk is not None and hasattr(lease.desk, "get_pil_image"):
                    try:
                        pil_tail = lease.desk.get_pil_image()
                        if pil_tail is not None:
                            last_ocr = re.sub(r"\s+", " ", ocr_text_for_verification(pil_tail) or "").strip()[:220]
                    except Exception:  # noqa: BLE001
                        last_ocr = ""
                report_obj["last_screen_ocr"] = last_ocr
            report = json.dumps(report_obj, ensure_ascii=False)
            final_res_obj = result_out.get("result")
            rel_url_val = str(result_out.get("release_url") or "").strip()
            if rel_url_val:
                if final_res_obj is None:
                    final_res_obj = {"release_url": rel_url_val}
                elif isinstance(final_res_obj, dict):
                    final_res_obj = dict(final_res_obj)
                    final_res_obj.setdefault("release_url", rel_url_val)
            self.store.finish(tid, final_status, report, assignment_id=aid, result=final_res_obj)
            if (
                final_status != "done"
                and isinstance(task_params, dict)
                and task_params.get("lead_id")
                and (not str(task_params.get("source") or "").strip() or str(task_params.get("source") or "").strip() in ("radar_autopilot", "lead_inbox"))
                and hasattr(self.store, "update_lead_stage")
            ):
                try:
                    self.store.update_lead_stage(
                        int(task_params["lead_id"]),
                        "reply_drafted",
                        tenant_id=tenant_id,
                        note=f"reply_task_{final_status}",
                        actor="scheduler",
                    )
                except Exception:  # noqa: BLE001
                    pass
            billed_tok = (
                max(0, int(p_usage.get("input_tokens", 0)) - int(p_usage.get("cache_read_input_tokens", 0)))
                + int(p_usage.get("output_tokens", 0))
            )
            _complete_pulse_run(
                final_status,
                steps=len(history),
                reflex_steps=reflex_steps,
                posts_scanned=int(radar_stats.get("posts_scanned") or 0),
                leads_captured=int(radar_stats.get("leads_captured") or 0),
                replies_drafted=int(radar_stats.get("replies_drafted") or 0),
                replies_sent=int(radar_stats.get("replies_sent") or 0),
                metrics_updated=explicit_verif_updated,
                failure_reason=str(report_obj.get("failure_reason") or ""),
                summary={"radar": radar_stats} if radar_stats else {},
                desktop_seconds=elapsed,
                billed_tokens=billed_tok,
            )
            on_campaign_task_finished(self.store, self.memory_store, tid, final_status)
            if task_hooks.get("on_task_finished"):
                try:
                    task_hooks["on_task_finished"](final_status, report_obj, final_res_obj)
                except Exception:  # noqa: BLE001
                    pass
        except SlotBusyError as exc:
            # End current assignment cleanly and requeue with 12s backoff to avoid 8Hz spin!
            if "pulse_run_finished" in locals():
                pulse_run_finished = True
            if "pulse_run_id" in locals() and pulse_run_id is not None and hasattr(self.store, "finish_pulse_run"):
                try:
                    self.store.finish_pulse_run(
                        pulse_run_id,
                        tenant_id=tenant_id,
                        status="deferred",
                        failure_reason=str(exc)[:200],
                    )
                except Exception:  # noqa: BLE001
                    pass
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            wake_ts = round(time.time() + 12.0, 2)
            rep_busy = json.dumps(
                {"status": "slot_busy_backoff", "retry_at_ts": wake_ts, "reason": str(exc)[:240]},
                ensure_ascii=False,
            )
            try:
                with self.store._lock:
                    self.store.conn.execute(
                        "UPDATE assignments SET status='ended', ended_at=?, report=? WHERE id=?",
                        (now_iso, rep_busy, aid),
                    )
                    self.store.conn.execute(
                        "UPDATE tasks SET status='queued', not_before_ts=?, report=?, updated_at=? WHERE id=?",
                        (wake_ts, rep_busy, now_iso, tid),
                    )
                    self.store.conn.commit()
            except Exception:  # noqa: BLE001
                self.store.set_task_status(tid, "queued", report=str(exc))
        except Exception as exc:  # noqa: BLE001
            err_msg = f"{type(exc).__name__}: {exc}"
            self.store.finish(tid, "failed", err_msg, assignment_id=aid)
            if (
                "task_params" in locals()
                and isinstance(task_params, dict)
                and task_params.get("lead_id")
                and (not str(task_params.get("source") or "").strip() or str(task_params.get("source") or "").strip() in ("radar_autopilot", "lead_inbox"))
                and hasattr(self.store, "update_lead_stage")
            ):
                try:
                    self.store.update_lead_stage(
                        int(task_params["lead_id"]),
                        "reply_drafted",
                        tenant_id=tenant_id,
                        note="reply_task_failed",
                        actor="scheduler",
                    )
                except Exception:  # noqa: BLE001
                    pass
            if "mission" in locals() and mission is not None and "_complete_pulse_run" in locals():
                try:
                    _complete_pulse_run(
                        "failed",
                        failure_reason=err_msg,
                        desktop_seconds=round(time.time() - t_start, 2),
                    )
                except Exception:  # noqa: BLE001
                    pass
            on_campaign_task_finished(self.store, self.memory_store, tid, "failed")
            with self._task_hooks_lock:
                fail_hook = (self._task_hooks.get(tid) or {}).get("on_task_finished")
            if fail_hook:
                try:
                    fail_hook("failed", {"status": "failed", "failure_reason": err_msg}, None)
                except Exception:  # noqa: BLE001
                    pass
        finally:
            hb_stop.set()
            if "mission" in locals() and mission is not None and "pulse_run_finished" in locals() and not pulse_run_finished and "_complete_pulse_run" in locals():
                try:
                    _complete_pulse_run("failed", failure_reason="unexpected_exit", desktop_seconds=round(time.time() - t_start, 2))
                except Exception:  # noqa: BLE001
                    pass
            with self._task_hooks_lock:
                final_hooks = dict(self._task_hooks.get(tid) or {})
                self._task_leases.pop(tid, None)
                self._task_hooks.pop(tid, None)
            if lease is not None and final_hooks.get("on_before_release"):
                try:
                    final_hooks["on_before_release"](lease)
                except Exception:  # noqa: BLE001
                    pass
            lease_retained = False
            if lease is not None and not self._stop.is_set() and final_hooks.get("retain_lease_on_finish"):
                try:
                    lease_retained = bool(final_hooks["retain_lease_on_finish"](lease))
                except Exception:  # noqa: BLE001
                    lease_retained = False
            if lease is not None:
                if lease_retained:
                    try:
                        self.slot_manager.flush_media_downloads(lease)
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    if not self._stop.is_set() and getattr(lease, "desk", None) is not None:
                        try:
                            self._piggyback_due_verifications(
                                tenant_id, prof_name, str(task.get("site") or ""), lease.desk
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    self.slot_manager.release(lease)
            with self._inflight_lock:
                self._inflight_claiming.discard(tid)
                self._inflight_profiles.pop(tid, None)
                self._inflight_threads.discard(threading.current_thread())


def run_queue(
    db_path: str | Path,
    *,
    max_workers: int = 2,
    planner: str | None = None,
    worker_script: str | Path | None = None,
    stale_after: float = 600.0,
    poll: float = 0.25,
    env: dict | None = None,
    verbose: bool = True,
    max_per_site: int | None = 1,
    site_cooldown: float = 0.0,
    policy_path: str | Path | None = None,
    worker_timeout: float = 900.0,
) -> dict:
    """Backward-compatible CLI queue drain with periodic stale-lease recovery and process-group reaping."""
    store = TaskStore(db_path)
    requeued = store.requeue_stale(stale_after)
    policy = Policy.load(policy_path)

    def accept(t):
        return policy.site_allowed(t.get("site") or "")

    for t in store.list("queued"):
        if not accept(t):
            store.mark_denied(t["id"], "site not allowed by current policy")
    if planner:
        with store._lock:
            store.conn.execute("UPDATE tasks SET planner=? WHERE status='queued'", (planner,))
            store.conn.commit()

    worker_script = Path(worker_script or DEFAULT_WORKER)
    procs: dict[int, tuple[subprocess.Popen, dict, float]] = {}
    seq = 0
    last_stale_check = time.time()

    while True:
        now = time.time()
        if now - last_stale_check >= 15.0:
            last_stale_check = now
            requeued += store.requeue_stale(stale_after)

        while len(procs) < max_workers:
            seq += 1
            task = store.claim_next(
                f"worker-{os.getpid()}-{seq}",
                max_per_site=max_per_site,
                site_cooldown=site_cooldown,
                accept=accept,
            )
            if task is None:
                break
            cmd = [
                sys.executable, str(worker_script),
                "--db", str(db_path),
                "--task-id", str(task["id"]),
                "--assignment-id", str(task["assignment_id"]),
            ]
            if policy_path:
                cmd += ["--policy", str(policy_path)]
            p = subprocess.Popen(cmd, env=env, start_new_session=True)
            procs[p.pid] = (p, task, time.time())
            if verbose:
                print(f"[scheduler] start task {task['id']} ({task['profile']}) pid={p.pid}", flush=True)

        for pid, (p, task, started_ts) in list(procs.items()):
            rc = p.poll()
            if rc is None and (time.time() - started_ts) > worker_timeout:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    p.kill()
                rc = -9
            if rc is None:
                continue
            del procs[pid]
            t = store.get(task["id"])
            if t and t["status"] == "running":
                store.finish(task["id"], "failed", f"worker exited rc={rc} without finishing",
                             assignment_id=task.get("assignment_id"))
            if verbose:
                print(f"[scheduler] task {task['id']} exit rc={rc}", flush=True)

        if not procs and store.count("queued") == 0:
            break
        if not procs and not any(accept(t) for t in store.list("queued")):
            break
        time.sleep(poll)

    summary = {
        "requeued": requeued,
        "done": store.count("done"),
        "failed": store.count("failed"),
        "blocked": store.count("blocked"),
        "queued": store.count("queued"),
        "tasks": store.list(),
    }
    store.close()
    return summary
