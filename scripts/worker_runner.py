#!/usr/bin/env python3
"""One task -> one worker process -> one private Xvfb desktop (zero mandatory JEV dependency)."""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.desktop import Desktop  # noqa: E402
from sky.egress import preflight_egress_gate  # noqa: E402
from sky.orchestrator import history_from_steps, run_task  # noqa: E402
from sky.planner_deepseek import compact_step_line  # noqa: E402
from sky.policy import Policy  # noqa: E402
from sky.profiles import ProfileStore  # noqa: E402
from sky.scheduler import (  # noqa: E402
    harvest_new_task_artifacts,
    hydrate_account_episodic_context,
    snapshot_safe_media_files,
)
from sky.tasks import TaskStore  # noqa: E402

INPUT_XY = (460, 419)
SUBMIT_XY = (300, 516)


class ScriptedPlanner:
    """Offline planner for the local demo page (no model calls)."""

    def __init__(self, name: str):
        self.name = name

    def plan(self, goal, frame, history, **kwargs):
        del goal, frame, kwargs
        n = len(history)
        if n == 0:
            return {"type": "click", "x": INPUT_XY[0], "y": INPUT_XY[1], "is_text_input": True}
        if n == 1:
            return {"type": "type", "text": f"User {self.name}"}
        if n == 2:
            return {"type": "click", "x": SUBMIT_XY[0], "y": SUBMIT_XY[1]}
        return {"type": "done"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--task-id", type=int, required=True)
    ap.add_argument("--assignment-id", type=int, default=None)
    ap.add_argument("--policy", default=None)
    args = ap.parse_args()

    store = TaskStore(args.db)
    task = store.get(args.task_id)
    if not task:
        print("task not found", args.task_id)
        return 2

    tenant_id = str(task.get("tenant_id") or "default")
    policy = Policy.load(args.policy or (ROOT / ".state" / "policy.json"))

    stop_hb = threading.Event()

    def beat():
        hb = TaskStore(args.db)
        try:
            while not stop_hb.wait(10):
                if args.assignment_id is not None:
                    hb.heartbeat(args.assignment_id)
        finally:
            hb.close()

    if args.assignment_id is not None:
        threading.Thread(target=beat, daemon=True).start()

    pstore = ProfileStore(ROOT / ".profiles")
    profile = pstore.load(task["profile"], tenant_id=tenant_id)

    # Pre-flight HTTPS proxy verification BEFORE opening browser (prevents datacenter IP leak!)
    if profile.proxy:
        eg = preflight_egress_gate(profile)
        store.add_event("egress", json.dumps(eg, ensure_ascii=False), tenant_id=tenant_id)
        print(f"egress: {eg.get('ip')} {eg.get('country')} tz={eg.get('timezone')}", flush=True)

    pstore.save(profile, tenant_id=tenant_id)
    w, h = profile.window or (1366, 768)
    desk = Desktop(
        w,
        h,
        speed=profile.speed,
        allowed_apps=profile.allowed_apps,
        persona_seed=f"{tenant_id}:{profile.name}",
    ).start()
    try:
        url = profile.start_url or (ROOT / "scripts" / "demo_page.html").resolve().as_uri()
        desk.launch_browser(
            str(pstore.browser_data_dir(profile.name, tenant_id=tenant_id)),
            url=url,
            engine=profile.browser_engine,
            proxy=profile.proxy,
            locale=profile.locale,
            timezone_id=profile.timezone_id,
            os_fingerprint=profile.os_fingerprint,
            download_dir=str(pstore.media_dir(profile.name, tenant_id=tenant_id)),
        )
        desk.wait_until_ready(timeout=4.5)

        esc_ev = desk.start_esc2_stop()

        def should_stop() -> bool:
            return (
                esc_ev.is_set()
                or desk.human_moved()
                or (ROOT / ".state" / "STOP").exists()
                or (ROOT / ".state" / f"STOP-{task['id']}").exists()
            )

        from sky.campaign import TenantMemoryStore, on_campaign_task_finished
        from sky.credentials import CredentialVault
        from sky.mailbox import MailboxVault, poll_verification

        mem_store = TenantMemoryStore(pstore.root)
        budget_steps = 999
        if policy.max_steps_per_profile_per_day is not None:
            remaining = policy.max_steps_per_profile_per_day - store.count_steps_day(profile.name)
            if remaining <= 0:
                store.finish(task["id"], "blocked", "daily step budget exhausted",
                             assignment_id=args.assignment_id)
                on_campaign_task_finished(store, mem_store, int(task["id"]), "blocked")
                return 0
            budget_steps = remaining
        shots = ROOT / ".screenshots" / "tasks" / f"task-{task['id']}"
        prior = store.list_active_epoch_steps(task["id"])
        initial_history = history_from_steps(prior)
        planner_mode = (task.get("planner") or "auto").lower()
        usage = None
        result_out: dict = {}
        t_run_start = time.time()

        result_schema = None
        if task.get("result_schema"):
            try:
                result_schema = json.loads(task["result_schema"])
            except ValueError:
                result_schema = None
        task_params = None
        if task.get("params_json"):
            try:
                parsed_p = json.loads(task["params_json"])
                if isinstance(parsed_p, dict):
                    task_params = parsed_p
            except ValueError:
                task_params = None
        intent_override = str(task.get("intent_key") or "").strip() or None
        allowed_urls = [url] if url else []
        site_str = str(task.get("site") or "")

        mailbox_fetcher = None
        if profile.mailbox_ref:
            m_ref = str(profile.mailbox_ref)
            vault = MailboxVault(pstore.root)

            def _fetch_otp(req: dict) -> dict:
                p_map = req.get("params") or task_params or {}
                rcpt = str(p_map.get("email") or p_map.get("recipient") or "")
                return poll_verification(
                    vault,
                    tenant_id,
                    m_ref,
                    allowed_site=site_str,
                    sender_hint=str(req.get("sender_hint") or ""),
                    recipient_hint=rcpt,
                    since_ts=t_run_start,
                    timeout=float(os.environ.get("SKY_OTP_POLL_TIMEOUT", "10.0")),
                    poll_interval=float(os.environ.get("SKY_OTP_POLL_INTERVAL", "0.35")),
                )

            mailbox_fetcher = _fetch_otp

        secret_resolver = None
        bound_credential_fields: list[str] = []
        if profile.credential_ref:
            c_ref = str(profile.credential_ref)
            cred_vault = CredentialVault(pstore.root)
            bound_credential_fields = cred_vault.available_fields(tenant_id, c_ref)

            def _resolve_secret(field_name: str, ctx: dict | None = None) -> tuple[str, dict]:
                obs_doms = (
                    desk._bridges[-1].get_observed_domains()
                    if (getattr(desk, "_bridges", None) and hasattr(desk._bridges[-1], "get_observed_domains"))
                    else None
                )
                rec_doms = (
                    desk._bridges[-1].get_recent_domains()
                    if (getattr(desk, "_bridges", None) and hasattr(desk._bridges[-1], "get_recent_domains"))
                    else None
                )
                c_map = ctx or {}
                return cred_vault.resolve_secret(
                    tenant_id,
                    c_ref,
                    field_name,
                    current_site=site_str,
                    observed_domains=obs_doms,
                    recent_domains=rec_doms,
                    active_url=str(c_map.get("active_url") or ""),
                    window_title=str(c_map.get("window_title") or ""),
                )

            secret_resolver = _resolve_secret

        prof_media_dir = pstore.media_dir(profile.name, tenant_id=tenant_id)
        pre_media_snap = snapshot_safe_media_files(prof_media_dir)

        if planner_mode == "auto":
            from sky.decision import create_decision_provider
            from sky.planner_deepseek import DeepSeekPlanner
            planner = DeepSeekPlanner(reasoning_effort=os.environ.get("SKY_DEEPSEEK_EFFORT", "low"))
            jev = create_decision_provider()
            mission_row = (
                store.get_mission(int(task["mission_id"]), tenant_id=tenant_id)
                if task.get("mission_id")
                else None
            )
            tenant_ctx = hydrate_account_episodic_context(
                store,
                mem_store.format_planner_context(tenant_id, site=site_str),
                tenant_id=tenant_id,
                profile_name=profile.name,
                site=site_str,
                mission=mission_row,
            )
            history, status = run_task(
                desk, planner, jev, task["goal"],
                max_steps=min(18, budget_steps),
                shots=shots, store=store, task_id=task["id"], assignment_id=args.assignment_id,
                tenant_id=tenant_id,
                profile_name=profile.name,
                site=site_str,
                proxy=profile.proxy,
                allowed_urls=allowed_urls,
                result_schema=result_schema,
                result_out=result_out,
                task_params=task_params,
                intent_override=intent_override,
                tenant_context=tenant_ctx,
                mailbox_fetcher=mailbox_fetcher,
                secret_resolver=secret_resolver,
                bound_credential_fields=bound_credential_fields,
                should_stop=should_stop,
                plan_batch=int(os.environ.get("SKY_PLAN_BATCH", "3")),
                privacy=profile.privacy_mode,
                initial_history=initial_history,
                dry_run=(profile.mode == "guide"),
                review_all=(profile.mode == "review"),
                use_sheet=os.environ.get("SKY_USE_SHEET", "0") == "1",
                auto_sheet=os.environ.get("SKY_AUTO_SHEET", "0") == "1",
                policy=policy,
                media_dir=prof_media_dir,
            )
            p_usage = dict(planner.usage)
            j_usage = dict(jev.usage) if jev else {}
            usage = {"deepseek": p_usage, "jev": j_usage if jev else None}
            store.record_usage(
                tenant_id=tenant_id,
                task_id=int(task["id"]),
                profile=profile.name,
                steps=len(history),
                reflex_steps=int(result_out.get("reflex_steps") or 0),
                desktop_seconds=round(time.time() - t_run_start, 2),
                ds_in_tok=int(p_usage.get("input_tokens", 0)),
                ds_cache_tok=int(p_usage.get("cache_read_input_tokens", 0)),
                ds_out_tok=int(p_usage.get("output_tokens", 0)),
                jev_calls=int(j_usage.get("calls", 0)),
                decision_in_tok=int(j_usage.get("input_tokens", 0)),
            )
        else:
            history, status = run_task(
                desk, ScriptedPlanner(profile.name), None, task["goal"],
                max_steps=min(8, budget_steps),
                shots=shots, store=store, task_id=task["id"], assignment_id=args.assignment_id,
                tenant_id=tenant_id,
                verify=False, should_stop=should_stop, privacy=profile.privacy_mode,
                initial_history=initial_history, enable_playbooks=False,
            )
            store.record_usage(
                tenant_id=tenant_id,
                task_id=int(task["id"]),
                profile=profile.name,
                steps=len(history),
                reflex_steps=int(result_out.get("reflex_steps") or 0),
                desktop_seconds=round(time.time() - t_run_start, 2),
            )

        if status == "cooldown":
            cd_sec = float(result_out.get("cooldown_retry_s") or 180.0)
            cd_reason = str(result_out.get("cooldown_reason") or "rate_limited")
            if store.defer_task_for_cooldown(
                int(task["id"]),
                cd_sec + 25.0,
                assignment_id=args.assignment_id,
                reason=cd_reason,
            ):
                print(f"task {task['id']} cooldown_deferred ({cd_sec}s) display={desk.display}", flush=True)
                return 0
            status = "blocked"

        harvested_arts = harvest_new_task_artifacts(
            store,
            tenant_id=tenant_id,
            task_id=int(task["id"]),
            profile_name=profile.name,
            media_dir=prof_media_dir,
            pre_snapshot=pre_media_snap,
        )
        final_status = {"done": "done", "blocked": "blocked"}.get(status, "failed")
        rep_obj: dict = {"status": status, "steps": len(history), "usage": usage}
        if harvested_arts:
            rep_obj["artifacts_count"] = len(harvested_arts)
        if final_status != "done":
            last_out = (history[-1].get("outcome") or {}) if history else {}
            rep_obj["failure_reason"] = str(
                result_out.get("blocked_reason")
                or last_out.get("done_reason")
                or last_out.get("error")
                or last_out.get("reason")
                or f"terminal_status:{status}"
            )[:240]
            rep_obj["tail_steps"] = [compact_step_line(e) for e in history[-3:]]
        report = json.dumps(rep_obj, ensure_ascii=False)
        store.finish(task["id"], final_status, report, assignment_id=args.assignment_id,
                     result=result_out.get("result"))
        on_campaign_task_finished(store, mem_store, int(task["id"]), final_status)
        if final_status == "blocked":
            from sky.notify import notify
            q = f"task {task['id']} ({task['profile']}) is blocked and needs rescue: {(task['goal'] or '')[:120]}"
            store.raise_attention(task["id"], "blocked", q)
            notify(q)
        print(f"task {task['id']} {status} display={desk.display} steps={len(history)}", flush=True)
    except Exception as exc:  # noqa: BLE001
        from sky.campaign import TenantMemoryStore, on_campaign_task_finished
        store.finish(task["id"], "failed", f"error: {exc}", assignment_id=args.assignment_id)
        on_campaign_task_finished(store, TenantMemoryStore(pstore.root), int(task["id"]), "failed")
        print(f"task {task['id']} failed: {exc}", flush=True)
        return 1
    finally:
        stop_hb.set()
        desk.stop()
        pstore.prune_volatile_caches(profile.name, tenant_id=tenant_id)
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
