#!/usr/bin/env python3
"""Benchmark runner for long tasks (`n>=5` gate): supports pure-DeepSeek single-core (`DS`) and optional JEV."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.desktop import Desktop, find_browser  # noqa: E402
from sky.egress import preflight_egress_gate  # noqa: E402
from sky.orchestrator import run_task  # noqa: E402
from sky.planner_deepseek import DeepSeekPlanner  # noqa: E402
from sky.profiles import Profile, ProfileStore  # noqa: E402
from sky.slot_executor import DualTierSlotManager  # noqa: E402
from sky.tasks import TaskStore  # noqa: E402

BENCH_EMAIL = "skydive.tester.978450@mailinator.com"
BENCH_PASSWORD = "SkyDive2026"

GOAL = (
    f"Log in with Email Address '{BENCH_EMAIL}' and Password '{BENCH_PASSWORD}', click Login. "
    "Then open the Products page, search for 'Blue Top', add the first result to the cart, open the Cart page, "
    "and click 'Proceed To Checkout'. The task is done when the Checkout page (address details) is shown."
)


def ensure_bench_account(proxy: str | None = None) -> bool:
    """Idempotently verify or re-seed the public QA fixture account on `automationexercise.com` before runs."""
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) skydive-bench/1.4"}
    if proxy and not str(proxy).lower().startswith(("http://", "https://")):
        return False
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
    opener = urllib.request.build_opener(*handlers)
    try:
        v_data = urllib.parse.urlencode({"email": BENCH_EMAIL, "password": BENCH_PASSWORD}).encode("utf-8")
        v_req = urllib.request.Request(
            "https://automationexercise.com/api/verifyLogin", data=v_data, headers=headers, method="POST"
        )
        with opener.open(v_req, timeout=12) as resp:
            v_json = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if int(v_json.get("responseCode") or 0) == 200:
            return True
        c_fields = {
            "name": "SkyDive Tester",
            "email": BENCH_EMAIL,
            "password": BENCH_PASSWORD,
            "title": "Mr",
            "birth_date": "15",
            "birth_month": "6",
            "birth_year": "1995",
            "firstname": "SkyDive",
            "lastname": "Tester",
            "company": "SkyDive Open",
            "address1": "100 Cloud Ave",
            "address2": "Suite 200",
            "country": "United States",
            "zipcode": "94107",
            "state": "California",
            "city": "San Francisco",
            "mobile_number": "4155550199",
        }
        c_data = urllib.parse.urlencode(c_fields).encode("utf-8")
        c_req = urllib.request.Request(
            "https://automationexercise.com/api/createAccount", data=c_data, headers=headers, method="POST"
        )
        with opener.open(c_req, timeout=12) as c_resp:
            c_json = json.loads(c_resp.read().decode("utf-8", errors="ignore"))
        return int(c_json.get("responseCode") or 0) in (200, 201)
    except Exception:  # noqa: BLE001
        return False

CONFIGS = {
    # Pure-blood DeepSeek single-core (`low` effort baseline, 5/5 verified)
    "DS": dict(use_sheet=False, auto_sheet=False, on_demand_sheet=True, multi_frame=1, _use_jev=False),
    # A/B candidate: `DS` + translucent 0..1000 top/left edge coordinate ruler on planner frames
    "DS_RULER": dict(use_sheet=False, auto_sheet=False, on_demand_sheet=True, multi_frame=1, _use_jev=False, _planner=dict(planner_ruler=True)),
    # Pure-blood DeepSeek 0-thinking fast mode (`effort="off"` across all routine steps)
    "DS_OFF": dict(use_sheet=False, auto_sheet=False, on_demand_sheet=True, multi_frame=1, _use_jev=False, _planner=dict(reasoning_effort="off")),
    # A/B candidate: `DS_OFF` + 0..1000 edge coordinate ruler (tests whether ruler eliminates off-thinking grounding retries)
    "DS_OFF_RULER": dict(use_sheet=False, auto_sheet=False, on_demand_sheet=True, multi_frame=1, _use_jev=False, _planner=dict(reasoning_effort="off", planner_ruler=True)),
    # Adaptive cost-performance mode: `effort="off"` on smooth steps, auto-escalating to `low` only on obstacle/stall recovery!
    "DS_ADAPT": dict(use_sheet=False, auto_sheet=False, on_demand_sheet=True, multi_frame=1, _use_jev=False, _planner=dict(reasoning_effort="adaptive")),
    # VSCR local conditional reflex + `low` effort
    "VSCR": dict(use_sheet=False, auto_sheet=False, on_demand_sheet=True, multi_frame=1, _use_jev=False, enable_playbooks=True),
    # A/B candidate: `VSCR` + 0..1000 edge coordinate ruler
    "VSCR_RULER": dict(use_sheet=False, auto_sheet=False, on_demand_sheet=True, multi_frame=1, _use_jev=False, enable_playbooks=True, _planner=dict(planner_ruler=True)),
    # VSCR local conditional reflex + Adaptive `off/low` effort (highest cost-performance SaaS combo!)
    "VSCR_ADAPT": dict(use_sheet=False, auto_sheet=False, on_demand_sheet=True, multi_frame=1, _use_jev=False, enable_playbooks=True, _planner=dict(reasoning_effort="adaptive")),
    # Optional JEV comparison baselines
    "GJ": dict(use_sheet=False, auto_sheet=False, on_demand_sheet=True, multi_frame=1, _use_jev=True, _planner=dict(use_tools=False)),
    "GT": dict(use_sheet=False, auto_sheet=False, on_demand_sheet=True, multi_frame=1, _use_jev=True, _planner=dict(use_tools=True)),
    "GM": dict(use_sheet=False, auto_sheet=False, on_demand_sheet=True, multi_frame=2, _use_jev=True, _planner=dict(use_tools=True)),
}


def _has_host_chromium() -> bool:
    try:
        return bool(find_browser("chromium"))
    except RuntimeError:
        return False


def _extract_bench_telemetry(history: list[dict], result_out: dict) -> dict:
    unfocused_from_hist = 0
    focus_gate_blocks = 0
    local_snap_hits = 0
    tombstone_hits = 0
    compound_substeps = 0
    destructive_vetoes = 0
    terminal_cues = 0
    for entry in history:
        act = entry.get("action") or {}
        grd = entry.get("grounded") or {}
        out = entry.get("outcome") or {}
        err = str(out.get("error") or "")
        blk = str(out.get("blocked") or "")
        src = str(grd.get("source") or "")
        if err in ("unfocused_typing", "unfocused_whole_page_select"):
            unfocused_from_hist += 1
        if "input_focus_unverified" in err or "unexpected_overlay_stole_focus" in blk or "unexpected_overlay_stole_focus" in err:
            focus_gate_blocks += 1
        if src in ("local_ocr_snap", "local_icon_snap") or src.startswith("local_"):
            local_snap_hits += 1
        if grd.get("tombstone_repelled") or out.get("tombstone_recorded"):
            tombstone_hits += 1
        if act.get("_compound") or out.get("compound_substep") or out.get("batch_index") is not None:
            compound_substeps += 1
        if "destructive_click_veto" in err:
            destructive_vetoes += 1
        if out.get("terminal_cue"):
            terminal_cues += 1
    return {
        "unfocused_typing": max(unfocused_from_hist, int(result_out.get("unfocused_typing", 0) or 0)),
        "focus_gate_blocks": max(
            focus_gate_blocks,
            int(result_out.get("input_focus_blocks", 0) or 0) + int(result_out.get("overlay_focus_vetoes", 0) or 0),
        ),
        "tombstone_hits": max(tombstone_hits, int(result_out.get("tombstone_hits", 0) or 0)),
        "tombstones_recorded": int(result_out.get("tombstones_recorded", 0) or 0),
        "local_snap_hits": max(local_snap_hits, int(result_out.get("local_snap_hits", 0) or 0)),
        "compound_batches": int(result_out.get("compound_batches", 0) or compound_substeps),
        "completion_salvaged": bool(
            result_out.get("completion_salvaged", False)
            or any((e.get("outcome") or {}).get("completion_salvaged") for e in history)
        ),
        "destructive_vetoes": destructive_vetoes,
        "terminal_cues": max(terminal_cues, int(result_out.get("terminal_cues", 0) or 0)),
    }


def run_once(
    cfg: str,
    run_idx: int,
    proxy: str | None,
    max_steps: int,
    shared_db: Path | None = None,
    *,
    executor: str = "auto",
    trace_dir: Path | None = None,
) -> dict:
    use_docker = executor == "docker" or (executor == "auto" and not _has_host_chromium())
    ps_root = (ROOT / ".tenants_cua_bench") if use_docker else (ROOT / ".profiles")
    ps = ProfileStore(ps_root)
    name = f"bench-{cfg}-{run_idx}-{secrets.token_hex(2)}"
    prof = Profile(
        name=name,
        proxy=proxy,
        browser_engine=("camoufox" if use_docker else "chromium"),
        window=(1366, 768),
        viewport=(1366, 768),
    )
    if proxy:
        preflight_egress_gate(prof)
    ensure_bench_account(proxy=prof.proxy)
    ps.save(prof)

    db_dir = (ROOT / ".state" / "cua-bench" / "dbs") if trace_dir is not None else (ROOT / ".state")
    db_dir.mkdir(parents=True, exist_ok=True)
    db = shared_db or (db_dir / f"{name}.db")
    if shared_db is None:
        for f in db.parent.glob(db.name + "*"):
            f.unlink()
    st = TaskStore(db)
    tid = st.enqueue(GOAL, name, planner="auto", site="automationexercise.com")
    mgr: DualTierSlotManager | None = None
    lease = None
    d = None
    rec: dict = {
        "cfg": cfg,
        "run": run_idx,
        "profile": name,
        "pid": os.getpid(),
        "executor": ("docker:camoufox" if use_docker else "process:chromium"),
        "ts": datetime.now(timezone.utc).isoformat(),
    }
    try:
        if use_docker:
            mgr = DualTierSlotManager(
                ps,
                max_active_slots=1,
                warm_pool_size=0,
                backend="docker",
                docker_image="skydive-slot:camoufox",
                camoufox_docker_image="skydive-slot:camoufox",
                runtime_dir=ROOT / ".state" / "cua-bench" / "runtime_slots",
            )
            prev_direct = os.environ.get("SKY_ALLOW_DIRECT_DOCKER_EGRESS")
            if not prof.proxy:
                os.environ["SKY_ALLOW_DIRECT_DOCKER_EGRESS"] = "1"
            try:
                lease = mgr.acquire(prof, url="https://automationexercise.com/login", timeout=40.0)
            finally:
                if not prof.proxy:
                    if prev_direct is None:
                        os.environ.pop("SKY_ALLOW_DIRECT_DOCKER_EGRESS", None)
                    else:
                        os.environ["SKY_ALLOW_DIRECT_DOCKER_EGRESS"] = prev_direct
            d = lease.desk
            # Wait for cold-booted Camoufox to render initial URL document title before starting timer
            w_deadline = time.time() + 10.0
            while time.time() < w_deadline:
                titles_now = [t.lower() for t in d.window_titles()]
                if any("automation" in t or "login" in t or "signup" in t for t in titles_now):
                    time.sleep(0.5)
                    break
                time.sleep(0.25)
            d.wait_until_ready(timeout=3.0)
        else:
            d = Desktop(prof.window[0], prof.window[1]).start()
            d.launch_browser(
                str(ps.browser_data_dir(name)),
                url="https://automationexercise.com/login",
                proxy=prof.proxy,
                locale=prof.locale,
                timezone_id=prof.timezone_id,
            )
            d.wait_until_ready(timeout=5.0)
        run_kw = dict(CONFIGS[cfg])
        plan_kw = dict(run_kw.pop("_planner", {}))
        want_jev = run_kw.pop("_use_jev", False)
        run_kw.setdefault("enable_playbooks", cfg.startswith("VSCR"))
        plan_kw.setdefault("reasoning_effort", "low")

        p = DeepSeekPlanner(**plan_kw)
        j = None
        if want_jev and os.environ.get("TYPESAFE_API_KEY"):
            from sky.jev import Jev
            j = Jev()

        result_out: dict = {}
        t0 = time.time()
        h, status = run_task(
            d, p, j, GOAL,
            max_steps=max_steps, plan_batch=3, store=st, task_id=tid,
            site="automationexercise.com", proxy=prof.proxy,
            result_out=result_out,
            risk_review=lambda info: not any(
                bad in str(info.get("target") or "").lower()
                for bad in ("delete account", "deactivate", "close account", "logout")
            ),
            **run_kw,
        )
        in_tok = max(1, p.usage["input_tokens"])
        plan_in_tok = int(p.usage.get("plan_input_tokens", 0) or 0)
        plan_cache_tok = int(p.usage.get("plan_cache_read_tokens", 0) or 0)
        uncached_tok = int(p.usage.get("uncached_input_tokens", 0) or 0)
        out_tok = int(p.usage.get("output_tokens", 0) or 0)
        billable_tok = int(round(uncached_tok + 0.1 * p.usage["cache_read_input_tokens"] + out_tok))
        telem = _extract_bench_telemetry(h, result_out)
        rec.update(
            status=status,
            steps=len(h),
            reflex_steps=result_out.get("reflex_steps", 0),
            playbook_hit=result_out.get("playbook_hit", False),
            playbook_reentry=result_out.get("playbook_reentry", False),
            seconds=round(time.time() - t0, 1),
            ds_calls=p.usage["calls"],
            ds_plan_calls=int(p.usage.get("plan_calls", 0) or 0),
            ds_off_plan_calls=int(p.usage.get("off_plan_calls", 0) or 0),
            ds_thinking_plan_calls=int(p.usage.get("thinking_plan_calls", 0) or 0),
            ds_helper_calls=int(p.usage.get("helper_calls", 0) or 0),
            ds_in_tok=p.usage["input_tokens"],
            ds_cache_tok=p.usage["cache_read_input_tokens"],
            ds_uncached_tok=uncached_tok,
            ds_billable_tok=billable_tok,
            ds_cache_ratio=round(p.usage["cache_read_input_tokens"] / in_tok, 3) if p.usage["calls"] else 1.0,
            ds_plan_cache_ratio=round(plan_cache_tok / max(1, plan_in_tok), 3) if plan_in_tok else 1.0,
            ds_ruler=bool(getattr(p, "planner_ruler", False)),
            jev_calls=j.usage["calls"] if j else 0,
            **telem,
        )
        sheet = st.get_sheet(tid)
        rec["sheet"] = bool(sheet)
        rec["checkpoints"] = [{"title": c["title"], "status": c["status"]} for c in (sheet or {}).get("checkpoints", [])]
        rec["titles"] = d.window_titles()
        final_jpg = d.get_frame(fmt="jpeg")
        shots_dir = ROOT / ".screenshots"
        shots_dir.mkdir(exist_ok=True)
        (shots_dir / f"{name}-final.jpg").write_bytes(final_jpg)
        if trace_dir is not None:
            trace_dir.mkdir(parents=True, exist_ok=True)
            (trace_dir / f"{name}-final.jpg").write_bytes(final_jpg)
            (trace_dir / f"{name}.json").write_text(
                json.dumps(
                    {
                        "record": rec,
                        "usage": p.usage,
                        "result_out": {k: v for k, v in result_out.items() if k != "frame"},
                        "history": h,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
    except Exception as exc:  # noqa: BLE001
        rec.update(status="error", error=f"{type(exc).__name__}: {exc}")
    finally:
        if mgr is not None:
            if lease is not None:
                mgr.release(lease)
            mgr.shutdown()
        elif d is not None:
            d.stop()
            ps.prune_volatile_caches(name)
        st.close()
    return rec


def vscr_shared_db_path(cfg: str, base_dir: Path | None = None) -> Path:
    """Isolate shared VSCR playbook SQLite DB per config name so A/B presets never cross-pollinate."""
    safe = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in str(cfg).strip().lower())
    root_dir = base_dir if base_dir is not None else (ROOT / ".state")
    return root_dir / f"bench_{safe}_shared.db"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--configs", default="DS")
    ap.add_argument("--proxy", default=None)
    ap.add_argument("--max-steps", type=int, default=40)
    ap.add_argument("--executor", choices=("auto", "process", "docker"), default="auto")
    ap.add_argument("--out", default=str(ROOT / "docs" / "bench-results.jsonl"))
    ap.add_argument("--keep-vscr-db", action="store_true", help="Keep existing per-config bench_<cfg>_shared.db instead of cold-starting run 0")
    args = ap.parse_args()
    cfgs = [c.strip().upper() for c in args.configs.split(",") if c.strip()]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    in_cua_bench = "cua-bench" in out.as_posix()
    trace_dir = (out.parent / "runs") if in_cua_bench else None
    vscr_dir = out.parent if in_cua_bench else (ROOT / ".state")
    vscr_dir.mkdir(parents=True, exist_ok=True)
    vscr_dbs = {c: vscr_shared_db_path(c, base_dir=vscr_dir) for c in cfgs if c.startswith("VSCR")}
    if not args.keep_vscr_db:
        for sdb in vscr_dbs.values():
            for f in sdb.parent.glob(sdb.name + "*"):
                f.unlink()
    for i in range(args.runs):
        for cfg in cfgs:
            sdb = vscr_dbs.get(cfg)
            rec = run_once(
                cfg,
                i,
                args.proxy,
                args.max_steps,
                shared_db=sdb,
                executor=args.executor,
                trace_dir=trace_dir,
            )
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(json.dumps({
                k: rec.get(k) for k in (
                    "cfg", "run", "status", "steps", "reflex_steps", "playbook_hit",
                    "seconds", "ds_calls", "ds_plan_calls", "ds_off_plan_calls",
                    "ds_thinking_plan_calls", "ds_helper_calls",
                    "ds_cache_ratio", "ds_plan_cache_ratio", "ds_billable_tok", "ds_ruler",
                    "unfocused_typing", "focus_gate_blocks", "tombstone_hits",
                    "local_snap_hits", "compound_batches", "completion_salvaged",
                    "jev_calls", "error",
                )
            }, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
