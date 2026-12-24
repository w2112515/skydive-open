"""Serverless Hydrated Tenant Super-Agent, Canary-First Campaign DAG, & `Tenant×Site×ASN` Poisson Wave Pacer.

Why Hydrated Disk Memory instead of 500 Always-On Resident Super-Agent Processes:
  - 500 resident Node/Python Super-Agent daemons burn ~125 GB RAM even when idle!
  - Instead, each customer's persistent cognitive state (`persona.md`, `site_lessons.jsonl`,
    `config.json`, and SQLite `account_roster`) lives at 0 MB resident RAM on disk and hydrates in
    `<2ms` upon campaign/dispatch events.
  - On any new `(tenant_id, site, intent_sig, viewport_bucket)` workflow, Target #1 runs alone as
    `role='canary'` while Targets #2..N wait at `status='awaiting_canary'` (0 compute slots, 0 Tokens).
  - Once Canary #1 verifies `done` and post-compiles `SemanticSOP + VisualPlaybook`, Targets #2..N
    unlock automatically with Poisson-staggered `not_before_ts` per `(tenant_id, site, proxy_group)`.
  - If Canary #1 fails/cancels, Targets #2..N halt immediately with 1 consolidated alert (zero rescue storm!).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .notify import notify
from .playbook import _render_template, canonicalize_goal_template, format_viewport_bucket
from .profiles import ProfileStore, default_root, pick_realistic_resolution
from .tasks import TaskStore, _now, notify_task_state_change

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_IPV4_RE = re.compile(r"^(\d{1,3}\.\d{1,3}\.\d{1,3})\.\d{1,3}$")


def proxy_asn_group(
    proxy_url: str | None,
    *,
    assigned_proxy_id: str = "",
    egress_ip: str = "",
) -> str:
    """Group proxies by `assigned_proxy_id` -> `egress_ip` -> `host:port` + hashed user tag (with bare IPv4 `/24` fallback)."""
    pid = (assigned_proxy_id or "").strip()
    if pid:
        return f"proxy_id:{pid}"
    eip = (egress_ip or "").strip()
    if eip:
        return f"egress:{eip}"
    if not proxy_url:
        return "direct"
    try:
        u = urlparse(proxy_url.strip())
        host = (u.hostname or "").lower().strip(".")
        port = u.port
        username = unquote(u.username) if u.username is not None else ""
    except ValueError:
        return "custom"
    if not host:
        return "direct"
    m = _IPV4_RE.match(host)
    if m and port is None and not username:
        return f"ipv4:{m.group(1)}.0/24"
    endpoint = f"{host}:{port}" if port is not None else host
    if username:
        u_hash = hashlib.sha1(username.encode("utf-8")).hexdigest()[:10]
        return f"endpoint:{endpoint}:u={u_hash}"
    return f"endpoint:{endpoint}"


def _sample_shifted_lognormal_gap(r: random.Random, lo: float, hi: float) -> float:
    """Shifted Log-Normal human inter-arrival gap: guaranteed `>= lo`, heavy-tailed without uniform boxcar peaks."""
    span = max(0.0, hi - lo)
    if span <= 1e-6:
        return lo
    ln_factor = math.exp(r.gauss(0.0, 0.52))
    return lo + min(span * 2.1, span * 0.48 * ln_factor)


def compute_dual_cox_schedule(
    proxy_groups: list[str],
    *,
    base_ts: float,
    stagger_min_s: float = 45.0,
    stagger_max_s: float = 110.0,
    site_global_min_s: float = 180.0,
    site_global_max_s: float = 900.0,
    same_ip_multiplier: float = 2.5,
    same_site_shared_groups: set[str] | None = None,
    initial_delay: bool = False,
    rng: random.Random | None = None,
) -> list[float]:
    """Dual-Layer Cox pacing: enforces both `tenant_site_cursor` (global site gap) and `proxy_ip_cursor` (same-IP 2.5x / 15-25m)."""
    r = rng or random.Random()
    lo = max(0.0, float(stagger_min_s))
    hi = max(lo, float(stagger_max_s))
    site_lo = max(0.0, float(site_global_min_s))
    site_hi = max(site_lo, float(site_global_max_s))
    if hi <= 0.0 and site_hi <= 0.0:
        return [0.0 for _ in proxy_groups]

    mult = max(1.0, float(same_ip_multiplier))
    shared_set = set(same_site_shared_groups or ())
    tenant_site_cursor: float | None = None
    proxy_ip_cursor: dict[str, float] = {}
    schedule: list[float] = []

    for grp in proxy_groups:
        if tenant_site_cursor is None:
            if initial_delay:
                if site_hi > 0.0:
                    t_site = base_ts + _sample_shifted_lognormal_gap(r, site_lo, site_hi)
                else:
                    t_site = base_ts + _sample_shifted_lognormal_gap(r, lo, hi)
            else:
                t_site = base_ts
        else:
            if site_hi > 0.0:
                t_site = tenant_site_cursor + _sample_shifted_lognormal_gap(r, site_lo, site_hi)
            else:
                # Legacy mode (`site_global_max_s == 0`): distinct proxies avoid exact same-millisecond start
                t_site = base_ts + r.uniform(0.0, min(8.0, hi * 0.2))

        if grp not in proxy_ip_cursor:
            t_ip = base_ts + (_sample_shifted_lognormal_gap(r, lo, hi) if initial_delay else 0.0)
        else:
            if grp in shared_set:
                ip_lo = max(lo * mult, 900.0)
                ip_hi = max(ip_lo, max(hi * mult, 1500.0))
            else:
                ip_lo = lo * mult
                ip_hi = hi * mult
            t_ip = proxy_ip_cursor[grp] + _sample_shifted_lognormal_gap(r, ip_lo, ip_hi)

        t_next = max(t_site, t_ip)
        tenant_site_cursor = t_next
        proxy_ip_cursor[grp] = t_next
        schedule.append(round(t_next, 3))
    return schedule


def compute_poisson_schedule(
    proxy_groups: list[str],
    *,
    base_ts: float,
    stagger_min_s: float,
    stagger_max_s: float,
    initial_delay: bool = False,
    rng: random.Random | None = None,
    site_global_min_s: float = 0.0,
    site_global_max_s: float = 0.0,
    same_ip_multiplier: float = 2.5,
    same_site_shared_groups: set[str] | None = None,
    enforce_site_floor: bool = False,
) -> list[float]:
    """Compute human-like shifted Log-Normal staggered `not_before_ts` with optional Dual-Layer Cox site floor."""
    eff_site_min = max(0.0, float(site_global_min_s))
    eff_site_max = max(eff_site_min, float(site_global_max_s))
    if enforce_site_floor and eff_site_max <= 0.0:
        eff_site_min = max(float(stagger_min_s), 180.0)
        eff_site_max = max(eff_site_min, float(stagger_max_s), 900.0)
    return compute_dual_cox_schedule(
        proxy_groups,
        base_ts=base_ts,
        stagger_min_s=stagger_min_s,
        stagger_max_s=stagger_max_s,
        site_global_min_s=eff_site_min,
        site_global_max_s=eff_site_max,
        same_ip_multiplier=same_ip_multiplier,
        same_site_shared_groups=same_site_shared_groups,
        initial_delay=initial_delay,
        rng=rng,
    )


class TenantMemoryStore:
    """0-MB-idle on-demand hydrated cognitive memory per tenant (`persona.md` + `site_lessons.jsonl` + `config.json`)."""

    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root else default_root()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _mem_dir(self, tenant_id: str) -> Path:
        tid = (tenant_id or "default").strip()
        if not _ID_RE.match(tid):
            raise ValueError(f"invalid tenant_id: {tenant_id!r}")
        d = (self.root / tid / "memory").resolve()
        if self.root.resolve() not in d.parents:
            raise PermissionError("tenant memory path traversal blocked")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def get_webhook_url(self, tenant_id: str) -> str | None:
        cfg_p = self._mem_dir(tenant_id) / "config.json"
        if not cfg_p.exists():
            return None
        try:
            data = json.loads(cfg_p.read_text(encoding="utf-8"))
            hook = str(data.get("webhook_url") or "").strip()
            return hook or None
        except Exception:  # noqa: BLE001
            return None

    def hydrate_context(self, tenant_id: str, *, site: str = "", lesson_limit: int = 8) -> dict[str, Any]:
        """Hydrate tenant persona & site-specific lessons from disk in <1ms (0 resident memory when idle)."""
        mdir = self._mem_dir(tenant_id)
        persona_p = mdir / "persona.md"
        lessons_p = mdir / "site_lessons.jsonl"
        cfg_p = mdir / "config.json"

        persona = persona_p.read_text(encoding="utf-8", errors="replace").strip() if persona_p.exists() else ""
        lessons: list[dict[str, Any]] = []
        norm_site = (site or "").strip().lower()
        if lessons_p.exists():
            raw_lines = lessons_p.read_text(encoding="utf-8", errors="replace").splitlines()
            for ln in reversed(raw_lines):
                if not ln.strip():
                    continue
                try:
                    obj = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                ls_site = str(obj.get("site") or "").lower()
                if not norm_site or not ls_site or (norm_site in ls_site) or (ls_site in norm_site):
                    lessons.append(obj)
                    if len(lessons) >= lesson_limit:
                        break
            lessons.reverse()

        cfg: dict[str, Any] = {}
        if cfg_p.exists():
            try:
                cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                cfg = {}

        return {
            "tenant_id": tenant_id,
            "persona_md": persona,
            "site_lessons": lessons,
            "webhook_configured": bool(cfg.get("webhook_url")),
            "default_stagger_min_s": float(cfg.get("default_stagger_min_s", 45.0)),
            "default_stagger_max_s": float(cfg.get("default_stagger_max_s", 110.0)),
        }

    def format_planner_context(self, tenant_id: str, *, site: str = "") -> str:
        """Build static read-only tenant memory block (`persona.md` + `site_lessons`) for planner `anchor_block`."""
        ctx = self.hydrate_context(tenant_id, site=site, lesson_limit=5)
        parts: list[str] = []
        persona = str(ctx.get("persona_md") or "").strip()
        if persona:
            parts.append(f"Brand Persona & Rules: {persona[:4800]}")
        lessons = ctx.get("site_lessons") or []
        if lessons:
            ls_lines = [
                f"- [{it.get('site') or 'generic'}] {str(it.get('lesson') or '')[:220]}"
                for it in lessons
            ]
            parts.append("Site Guardrails & Historical Lessons:\n" + "\n".join(ls_lines))
        return "\n".join(parts).strip()

    def upsert_memory(
        self,
        tenant_id: str,
        *,
        persona_md: str | None = None,
        site_lesson: str | None = None,
        site: str = "",
        webhook_url: str | None = None,
        default_stagger_min_s: float | None = None,
        default_stagger_max_s: float | None = None,
    ) -> dict[str, Any]:
        mdir = self._mem_dir(tenant_id)
        with self._lock:
            if persona_md is not None:
                (mdir / "persona.md").write_text(str(persona_md).strip() + "\n", encoding="utf-8")
            if site_lesson:
                rec = {
                    "ts": round(time.time(), 2),
                    "site": (site or "generic").strip().lower(),
                    "lesson": str(site_lesson).strip()[:400],
                }
                lp = mdir / "site_lessons.jsonl"
                with lp.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if webhook_url is not None or default_stagger_min_s is not None or default_stagger_max_s is not None:
                cp = mdir / "config.json"
                cfg: dict[str, Any] = {}
                if cp.exists():
                    try:
                        cfg = json.loads(cp.read_text(encoding="utf-8"))
                    except Exception:  # noqa: BLE001
                        cfg = {}
                if webhook_url is not None:
                    cfg["webhook_url"] = str(webhook_url).strip()
                if default_stagger_min_s is not None:
                    cfg["default_stagger_min_s"] = max(0.0, float(default_stagger_min_s))
                if default_stagger_max_s is not None:
                    cfg["default_stagger_max_s"] = max(0.0, float(default_stagger_max_s))
                fd = os.open(str(cp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
                os.chmod(cp, 0o600)
        return self.hydrate_context(tenant_id, site=site)


def plan_and_enqueue_campaign(
    store: TaskStore,
    profile_store: ProfileStore,
    memory_store: TenantMemoryStore,
    *,
    tenant_id: str,
    goal_template: str,
    targets: list[dict[str, Any]],
    site: str = "",
    name: str = "",
    planner: str = "auto",
    result_schema: dict[str, Any] | None = None,
    stagger_min_s: float | None = None,
    stagger_max_s: float | None = None,
    viewport: tuple[int, int] | list[int] | None = None,
    webhook_url: str | None = None,
) -> dict[str, Any]:
    """Hydrate tenant Super-Agent memory, bind 1-to-1 account parameters, and enqueue Canary -> Wave DAG."""
    tpl = (goal_template or "").strip()
    if not tpl:
        raise ValueError("goal_template must not be empty")
    if not isinstance(targets, list) or not targets:
        raise ValueError("targets must be a non-empty list of {profile, params, ...}")
    if len(targets) > 500:
        raise ValueError("targets per campaign capped at 500")

    ctx = memory_store.hydrate_context(tenant_id, site=site)
    eff_min = float(ctx["default_stagger_min_s"] if stagger_min_s is None else stagger_min_s)
    eff_max = float(ctx["default_stagger_max_s"] if stagger_max_s is None else stagger_max_s)
    eff_max = max(eff_min, eff_max)
    eff_hook = (webhook_url or memory_store.get_webhook_url(tenant_id))

    norm_site = (site or "generic").strip().lower()
    _, intent_sig, required_slots = canonicalize_goal_template(norm_site, tpl)

    # Preserve native hardware resolution of existing profiles (NEVER mutate an existing account's screen geometry!).
    # Only apply explicit `viewport` override when auto-creating brand-new profiles.
    explicit_win = (int(viewport[0]), int(viewport[1])) if (viewport and len(viewport) >= 2) else None
    first_p = str(targets[0].get("profile") or "").strip()
    if first_p and profile_store.exists(first_p, tenant_id=tenant_id):
        canary_win = profile_store.load(first_p, tenant_id=tenant_id).window or (1440, 900)
    elif explicit_win is not None:
        canary_win = explicit_win
    else:
        first_os = str(targets[0].get("os_fingerprint") or "").strip().lower() or None
        canary_win = pick_realistic_resolution(f"{tenant_id}:{first_p or 'canary'}", os_fingerprint=first_os)
    vp_bucket = format_viewport_bucket(canary_win)

    seen_profiles: set[str] = set()
    prepared: list[dict[str, Any]] = []
    for idx, raw_t in enumerate(targets):
        if not isinstance(raw_t, dict) or not raw_t.get("profile"):
            raise ValueError(f"target[{idx}] missing `profile`")
        pname = str(raw_t["profile"]).strip()
        if pname in seen_profiles:
            raise ValueError(f"duplicate profile {pname!r} in same campaign wave; profiles must be distinct")
        seen_profiles.add(pname)

        t_params = dict(raw_t.get("params") or {})
        missing = [sl for sl in required_slots if sl not in t_params or t_params[sl] is None or str(t_params[sl]) == ""]
        if missing:
            raise ValueError(f"target {pname!r} missing required template params: {missing}")

        already_existed = profile_store.exists(pname, tenant_id=tenant_id)
        prof = profile_store.load(pname, tenant_id=tenant_id)
        for opt_k in (
            "proxy", "browser_engine", "os_fingerprint", "mailbox_ref",
            "credential_ref", "timezone_id", "locale", "start_url",
        ):
            if opt_k in raw_t and raw_t[opt_k] is not None:
                setattr(prof, opt_k, raw_t[opt_k])
        if not already_existed:
            if explicit_win is not None:
                prof.window = explicit_win
                prof.viewport = explicit_win
            else:
                native_res = pick_realistic_resolution(
                    f"{tenant_id}:{pname}", os_fingerprint=prof.os_fingerprint
                )
                prof.window = native_res
                prof.viewport = native_res
        profile_store.save(prof, tenant_id=tenant_id)

        assigned_px_id = str(raw_t.get("assigned_proxy_id") or "").strip()
        egress_ip_val = str(raw_t.get("egress_ip") or "").strip()
        p_group = proxy_asn_group(
            prof.proxy, assigned_proxy_id=assigned_px_id, egress_ip=egress_ip_val
        )
        handle_val = str(t_params.get("handle") or t_params.get("username") or t_params.get("email") or "")
        store.upsert_roster_account(
            tenant_id=tenant_id,
            profile=pname,
            site=norm_site,
            handle=handle_val,
            mailbox_ref=str(prof.mailbox_ref or ""),
            proxy_group=p_group,
            os_fingerprint=str(prof.os_fingerprint or "macos"),
            viewport_bucket=vp_bucket,
            stage="initializing",
            assigned_proxy_id=(assigned_px_id or None),
        )

        concrete_goal = _render_template(tpl, t_params)
        prepared.append({
            "profile": pname,
            "goal": concrete_goal,
            "params": {str(k): str(v) for k, v in t_params.items()},
            "proxy_group": p_group,
        })

    existing_pb = store.get_playbook(
        norm_site, intent_sig, tenant_id=tenant_id, viewport_bucket=vp_bucket
    )
    need_canary = (existing_pb is None) and (len(prepared) > 1)
    init_status = "canary_exploring" if need_canary else "wave_running"
    camp_name = (name or f"{norm_site} · {len(prepared)} 工位战役").strip()

    cid = store.create_campaign(
        tenant_id=tenant_id,
        name=camp_name,
        site=norm_site,
        goal_template=tpl,
        intent_sig=intent_sig,
        viewport_bucket=vp_bucket,
        status=init_status,
        total_targets=len(prepared),
        stagger_min_s=eff_min,
        stagger_max_s=eff_max,
        webhook_url=eff_hook,
    )

    now_ts = time.time()
    task_ids: list[int] = []
    if need_canary:
        canary_item = prepared[0]
        canary_tid = store.enqueue(
            canary_item["goal"],
            canary_item["profile"],
            planner=planner,
            site=norm_site,
            tenant_id=tenant_id,
            result_schema=result_schema,
            campaign_id=cid,
            role="canary",
            status="queued",
            intent_key=intent_sig,
            task_params=canary_item["params"],
            not_before_ts=0.0,
        )
        store.set_campaign_canary(cid, canary_tid)
        task_ids.append(canary_tid)

        for fol in prepared[1:]:
            ftid = store.enqueue(
                fol["goal"],
                fol["profile"],
                planner=planner,
                site=norm_site,
                tenant_id=tenant_id,
                result_schema=result_schema,
                campaign_id=cid,
                role="follower",
                status="awaiting_canary",
                intent_key=intent_sig,
                task_params=fol["params"],
                not_before_ts=0.0,
            )
            task_ids.append(ftid)
    else:
        grp_counts: dict[str, int] = {}
        for it in prepared:
            g = it["proxy_group"]
            grp_counts[g] = grp_counts.get(g, 0) + 1
        shared_groups = {g for g, c in grp_counts.items() if c > 1 and g != "direct"}
        use_site_floor = eff_max >= 5.0
        sched = compute_poisson_schedule(
            [it["proxy_group"] for it in prepared],
            base_ts=now_ts,
            stagger_min_s=eff_min,
            stagger_max_s=eff_max,
            initial_delay=False,
            enforce_site_floor=use_site_floor,
            same_site_shared_groups=shared_groups,
        )
        for idx, (it, nb_ts) in enumerate(zip(prepared, sched)):
            role = "canary" if (idx == 0 and existing_pb is None) else "follower"
            ttid = store.enqueue(
                it["goal"],
                it["profile"],
                planner=planner,
                site=norm_site,
                tenant_id=tenant_id,
                result_schema=result_schema,
                campaign_id=cid,
                role=role,
                status="queued",
                intent_key=intent_sig,
                task_params=it["params"],
                not_before_ts=nb_ts,
            )
            if idx == 0:
                store.set_campaign_canary(cid, ttid)
            task_ids.append(ttid)

    camp_view = store.get_campaign(cid, tenant_id=tenant_id) or {"id": cid}
    return {
        "ok": True,
        "campaign_id": cid,
        "campaign": camp_view,
        "task_ids": task_ids,
        "hydrated_persona_chars": len(ctx["persona_md"]),
        "hydrated_lessons_count": len(ctx["site_lessons"]),
        "playbook_preexisting": existing_pb is not None,
    }


def on_campaign_task_finished(
    store: TaskStore,
    memory_store: TenantMemoryStore,
    task_id: int,
    final_status: str,
    *,
    now_ts: float | None = None,
) -> dict[str, Any] | None:
    """Cascade Canary #1 outcome to waiting followers or finalize wave completion atomically."""
    ts = time.time() if now_ts is None else float(now_ts)
    alert_payload: dict[str, Any] | None = None

    with store._lock:
        t_row = store.conn.execute("SELECT * FROM tasks WHERE id=?", (int(task_id),)).fetchone()
        if not t_row or not t_row["campaign_id"]:
            return None
        task = dict(t_row)
        cid = int(task["campaign_id"])
        tenant_id = str(task.get("tenant_id") or "default")
        prof_name = str(task["profile"])

        c_row = store.conn.execute("SELECT * FROM campaigns WHERE id=?", (cid,)).fetchone()
        if not c_row:
            return None
        camp = dict(c_row)
        now_iso = _now()

        # Update account lifecycle stage in roster
        new_stage = "active" if final_status == "done" else "paused"
        store.conn.execute(
            "UPDATE account_roster SET stage=?, updated_at=? WHERE tenant_id=? AND profile=?",
            (new_stage, now_iso, tenant_id, prof_name),
        )

        if task.get("role") == "canary" and camp.get("status") == "canary_exploring":
            waiting_rows = store.conn.execute(
                "SELECT t.id, t.profile, COALESCE(ar.proxy_group, 'direct') AS proxy_group, "
                "COALESCE(ar.assigned_proxy_id, '') AS assigned_proxy_id "
                "FROM tasks t LEFT JOIN account_roster ar "
                "ON ar.tenant_id = t.tenant_id AND ar.profile = t.profile "
                "WHERE t.campaign_id=? AND t.status='awaiting_canary' ORDER BY t.id ASC",
                (cid,),
            ).fetchall()

            if final_status == "done":
                if waiting_rows:
                    w_groups = [
                        (
                            f"proxy_id:{r['assigned_proxy_id']}"
                            if r["assigned_proxy_id"]
                            else str(r["proxy_group"] or "direct")
                        )
                        for r in waiting_rows
                    ]
                    g_counts: dict[str, int] = {}
                    for wg in w_groups:
                        g_counts[wg] = g_counts.get(wg, 0) + 1
                    shared_groups = {g for g, c in g_counts.items() if c > 1 and g != "direct"}
                    c_min = float(camp.get("stagger_min_s") or 0.0)
                    c_max = float(camp.get("stagger_max_s") or 0.0)
                    sched = compute_poisson_schedule(
                        w_groups,
                        base_ts=ts,
                        stagger_min_s=c_min,
                        stagger_max_s=c_max,
                        initial_delay=True,
                        enforce_site_floor=(c_max >= 5.0),
                        same_site_shared_groups=shared_groups,
                    )
                    for r, nb in zip(waiting_rows, sched):
                        store.conn.execute(
                            "UPDATE tasks SET status='queued', not_before_ts=?, updated_at=? WHERE id=?",
                            (nb, now_iso, int(r["id"])),
                        )
                    store.conn.execute(
                        "UPDATE campaigns SET status='wave_running', updated_at=? WHERE id=?",
                        (now_iso, cid),
                    )
                else:
                    store.conn.execute(
                        "UPDATE campaigns SET status='completed', updated_at=? WHERE id=?",
                        (now_iso, cid),
                    )
                store.add_event(
                    "campaign_canary_passed",
                    json.dumps({"campaign_id": cid, "unlocked_followers": len(waiting_rows)}),
                    tenant_id=tenant_id,
                )
            else:
                # Canary failed/blocked/cancelled -> trip circuit breaker so 2..N burn 0 Tokens & 0 rescue slots!
                halted_cnt = len(waiting_rows)
                if waiting_rows:
                    store.conn.execute(
                        "UPDATE tasks SET status='cancelled', report='halted_by_canary_failure', updated_at=? "
                        "WHERE campaign_id=? AND status='awaiting_canary'",
                        (now_iso, cid),
                    )
                summary = json.dumps({
                    "canary_task_id": int(task_id),
                    "canary_status": final_status,
                    "halted_followers": halted_cnt,
                }, ensure_ascii=False)
                store.conn.execute(
                    "UPDATE campaigns SET status='canary_halted', summary_json=?, updated_at=? WHERE id=?",
                    (summary, now_iso, cid),
                )
                alert_payload = {
                    "kind": "campaign_canary_halted",
                    "webhook": camp.get("webhook_url"),
                    "site": camp.get("site") or "generic",
                    "tenant_id": tenant_id,
                    "text": (
                        f"[{tenant_id}] 战役 #{cid} ({camp.get('name')}) 1 号先遣工位 ({prof_name}) "
                        f"状态={final_status}，已自动熔断保护其余 {halted_cnt} 个工位（0 Token 损耗）。"
                    ),
                    "meta": {"campaign_id": cid, "canary_task_id": int(task_id), "halted_followers": halted_cnt},
                }

        # Check whether the entire campaign wave has finished
        c_after = store.conn.execute("SELECT status, total_targets, name, webhook_url FROM campaigns WHERE id=?", (cid,)).fetchone()
        if c_after and c_after["status"] not in ("canary_halted", "completed", "partial"):
            inflight = int(store.conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE campaign_id=? "
                "AND status IN ('queued', 'running', 'waiting_rescue', 'awaiting_canary')",
                (cid,),
            ).fetchone()[0])
            if inflight == 0:
                done_cnt = int(store.conn.execute(
                    "SELECT COUNT(*) FROM tasks WHERE campaign_id=? AND status='done'",
                    (cid,),
                ).fetchone()[0])
                total_t = int(c_after["total_targets"] or 0)
                end_st = "completed" if done_cnt >= total_t else "partial"
                summary = json.dumps({"done": done_cnt, "total": total_t}, ensure_ascii=False)
                store.conn.execute(
                    "UPDATE campaigns SET status=?, summary_json=?, updated_at=? WHERE id=?",
                    (end_st, summary, now_iso, cid),
                )
                if alert_payload is None and c_after["webhook_url"]:
                    alert_payload = {
                        "kind": "campaign_completed",
                        "webhook": c_after["webhook_url"],
                        "site": camp.get("site") or "generic",
                        "tenant_id": tenant_id,
                        "text": f"[{tenant_id}] 战役 #{cid} ({c_after['name']}) 已收官：{done_cnt}/{total_t} 工位核验完成。",
                        "meta": {"campaign_id": cid, "done": done_cnt, "total": total_t},
                    }

        store.conn.commit()

    if alert_payload is not None:
        notify(
            alert_payload["text"],
            kind=alert_payload["kind"],
            meta=alert_payload["meta"],
            webhook=alert_payload.get("webhook"),
        )

    notify_task_state_change()
    return store.get_campaign(cid)
