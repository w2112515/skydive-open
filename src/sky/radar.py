"""Signal Radar, Tiered Daily Quotas, Author Cooldowns, Lead Ingestion, & Winner Detection.

Pure-Python control plane for Skydive v1.6 (zero CDP/DOM injection, zero heavy middleware):
  1. `RADAR_CANDIDATES_SCHEMA` for structured `radar_scout` & `notifications` pulse outputs.
  2. `default_timezone_for_site` & `resolve_platform_home_url` / `is_login_start_url` self-heal helpers.
  3. Rolling hourly + local-calendar-day quotas backed by `account_rate_events` and `account_roster.warmup_tier`.
  4. `ingest_radar_candidates`: fallback URL/note extraction, self/dup/cooldown filtering,
     `commander.batch_score_buying_intent` + `evaluate_promo_policy`, Sniper Reply drafting,
     `store.upsert_lead`, gated auto-enqueue (ONLY `trusted` + `turbo_enabled` + `>= auto_pilot_min_score`),
     and `notifications_engaged` -> `mutual_or_engaged` CRM promotion.
  5. `check_and_mark_winner`: trailing 20-post median breakout detector (`>=2.0x` median AND `views>=300` or `bookmarks>=5`).
"""
from __future__ import annotations

import json
import random
import re
import statistics
import time
from datetime import datetime
from typing import Any, Callable
from urllib.parse import urlparse

from .commander import (
    batch_score_buying_intent,
    enforce_reply_promo_gate,
    evaluate_promo_policy,
)
from .media_router import CN_WALLED_GARDEN_SITES, normalize_site_domain
from .publish_engine import _resolve_tz
from .site_packs import SitePackRegistry
from .skills import is_duplicate_reply_3gram
from .tasks import canonical_interaction_target_key

PENDING_LEAD_STAGES: tuple[str, ...] = ("new", "captured", "reply_drafted", "drafted")

RADAR_CANDIDATES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "author_handle": {"type": "string"},
                    "text_snippet": {"type": "string"},
                    "age_min": {"type": "integer"},
                    "likes": {"type": "integer"},
                    "replies": {"type": "integer"},
                    "reposts": {"type": "integer"},
                    "topic": {"type": "string"},
                    "community_rules": {"type": "string"},
                    "suggested_reply": {"type": "string"},
                },
            },
        },
        "notifications_engaged": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "author_handle": {"type": "string"},
                    "url": {"type": "string"},
                    "kind": {"type": "string"},
                    "text": {"type": "string"},
                },
            },
        },
        "summary": {"type": "string"},
    },
}

WARMUP_TIER_QUOTAS: dict[str, dict[str, int]] = {
    "cold_start": {"post": 1, "reply": 5, "reply_hourly": 2, "follow": 8, "dm": 0, "like": 20},
    "warming": {"post": 2, "reply": 12, "reply_hourly": 4, "follow": 15, "dm": 3, "like": 40},
    "trusted": {"post": 3, "reply": 20, "reply_hourly": 5, "follow": 20, "dm": 8, "like": 80},
}

AUTHOR_COOLDOWN_HOURS: dict[str, int] = {
    "tier1_sniper": 24,
    "tier2_peer": 48,
    "tier3_keyword": 336,
}

_COLD_START_DB_DEFAULTS = (1, 5, 8, 0)

_FALLBACK_HOME_URLS: dict[str, str] = {
    "x.com": "https://x.com/home",
    "reddit.com": "https://www.reddit.com/",
    "linkedin.com": "https://www.linkedin.com/feed/",
    "xiaohongshu.com": "https://www.xiaohongshu.com/explore",
    "douyin.com": "https://creator.douyin.com/creator-micro/content/upload",
    "channels.weixin.qq.com": "https://channels.weixin.qq.com/platform",
    "bilibili.com": "https://member.bilibili.com/platform/upload/video/frame",
    "kuaishou.com": "https://cp.kuaishou.com/article/publish/video",
    "tiktok.com": "https://www.tiktok.com/tiktokstudio/upload",
    "youtube.com": "https://studio.youtube.com",
    "instagram.com": "https://www.instagram.com/",
}

_LOGIN_PATH_RE = re.compile(
    r"(?:/i/flow/login|/accounts/login|/login\b|/sign[-_]?in\b|/passport/login|/auth/login)",
    re.IGNORECASE,
)
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>\"'{}|\\^`\[\])]+", re.IGNORECASE)
_HANDLE_IN_TEXT_RE = re.compile(r"@([A-Za-z0-9_]{2,32})")


def default_timezone_for_site(site: str) -> str:
    """Return canonical default IANA timezone (`CN` -> `Asia/Shanghai`, `GLOBAL` -> `America/New_York`)."""
    norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
    if norm_site in CN_WALLED_GARDEN_SITES:
        return "Asia/Shanghai"
    return "America/New_York"


def is_login_start_url(url: str) -> bool:
    """Return True if `url` points at a platform login flow instead of an authenticated home/feed page."""
    raw = str(url or "").strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    path = parsed.path or raw
    return bool(_LOGIN_PATH_RE.search(path))


def resolve_platform_home_url(
    site: str,
    *,
    site_pack_registry: SitePackRegistry | None = None,
) -> str:
    """Resolve authenticated home/workspace URL for `site` from site packs or built-in defaults."""
    norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
    if not norm_site:
        return ""
    reg = site_pack_registry or SitePackRegistry()
    try:
        pack = reg.load_pack(norm_site) or {}
    except Exception:  # noqa: BLE001
        pack = {}
    caps = pack.get("capabilities") if isinstance(pack.get("capabilities"), dict) else {}
    guard = pack.get("guardrails") if isinstance(pack.get("guardrails"), dict) else {}
    for cand in (caps.get("home_url"), guard.get("home_url")):
        s = str(cand or "").strip()
        if s and not is_login_start_url(s):
            return s
    return _FALLBACK_HOME_URLS.get(norm_site, f"https://{norm_site}/")


def _normalize_handle(raw: str) -> str:
    return str(raw or "").strip().lstrip("@").lower()


def _resolve_tier_and_limits(
    store: Any,
    tenant_id: str,
    profile: str,
    site: str,
    tz_id: str = "",
) -> tuple[str, dict[str, int], str, dict[str, Any] | None]:
    roster = store.get_roster_account(tenant_id, profile) if hasattr(store, "get_roster_account") else None
    tier = str((roster or {}).get("warmup_tier") or "cold_start").strip().lower()
    if tier not in WARMUP_TIER_QUOTAS:
        tier = "cold_start"
    base_limits = dict(WARMUP_TIER_QUOTAS[tier])

    if roster:
        db_tuple = (
            int(roster.get("daily_post_limit", 1) if roster.get("daily_post_limit") is not None else 1),
            int(roster.get("daily_reply_limit", 5) if roster.get("daily_reply_limit") is not None else 5),
            int(roster.get("daily_follow_limit", 8) if roster.get("daily_follow_limit") is not None else 8),
            int(roster.get("daily_dm_limit", 0) if roster.get("daily_dm_limit") is not None else 0),
        )
        # If account bumped warmup_tier without manually editing individual DB limit columns,
        # promote limits cleanly to the tier defaults; otherwise honor explicit DB overrides.
        if tier == "cold_start" or db_tuple != _COLD_START_DB_DEFAULTS:
            base_limits["post"] = max(0, db_tuple[0])
            base_limits["reply"] = max(0, db_tuple[1])
            base_limits["follow"] = max(0, db_tuple[2])
            base_limits["dm"] = max(0, db_tuple[3])

    eff_tz_str = str(tz_id or (roster or {}).get("timezone_id") or default_timezone_for_site(site)).strip()
    _, resolved_tz_name = _resolve_tz(eff_tz_str)
    return tier, base_limits, resolved_tz_name, roster


def _local_day_start_ts(now_ts: float, tz_id: str) -> float:
    tz_obj, _ = _resolve_tz(tz_id)
    local_now = datetime.fromtimestamp(now_ts, tz=tz_obj)
    return local_now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def get_daily_quota_snapshot(
    store: Any,
    tenant_id: str,
    profile: str,
    site: str,
    tz_id: str = "",
    *,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Non-mutating snapshot of rolling daily + hourly reply usage for `profile`."""
    ts = time.time() if now_ts is None else float(now_ts)
    norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
    tier, limits, eff_tz, _ = _resolve_tier_and_limits(store, tenant_id, profile, norm_site, tz_id)
    day_start = _local_day_start_ts(ts, eff_tz)
    hour_start = ts - 3600.0

    counts: dict[str, int] = {}
    for kind in ("post", "reply", "follow", "dm", "like"):
        if hasattr(store, "count_rate_events_since"):
            counts[kind] = int(
                store.count_rate_events_since(tenant_id, profile, kind, day_start, site=norm_site)
            )
        else:
            counts[kind] = 0

    reply_hourly_used = (
        int(store.count_rate_events_since(tenant_id, profile, "reply", hour_start, site=norm_site))
        if hasattr(store, "count_rate_events_since")
        else 0
    )
    total_used = counts["post"] + counts["reply"] + counts["follow"] + counts["dm"]
    total_limit = limits["post"] + limits["reply"] + limits["follow"] + limits["dm"]
    return {
        "tier": tier,
        "timezone_id": eff_tz,
        "used": total_used,
        "limit": total_limit,
        "breakdown": {
            "post": counts["post"],
            "reply": counts["reply"],
            "follow": counts["follow"],
            "dm": counts["dm"],
            "like": counts["like"],
        },
        "limits": {
            "post": limits["post"],
            "reply": limits["reply"],
            "reply_hourly": limits["reply_hourly"],
            "follow": limits["follow"],
            "dm": limits["dm"],
            "like": limits["like"],
        },
        "reply_hourly_used": reply_hourly_used,
        "reply_hourly_limit": limits["reply_hourly"],
    }


def check_and_reserve_daily_quota(
    store: Any,
    tenant_id: str,
    profile: str,
    site: str,
    action_kind: str,
    *,
    tz_id: str = "",
    reserve: bool = True,
    author_handle: str = "",
    cooldown_hours: float = 0.0,
    tier: str = "",
    target_key: str = "",
    task_id: int | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Check local-day & hourly rate limits (+ optional author cooldown) and reserve atomically."""
    ts = time.time() if now_ts is None else float(now_ts)
    kind = str(action_kind or "").strip().lower()
    norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
    acc_tier, limits, eff_tz, _ = _resolve_tier_and_limits(store, tenant_id, profile, norm_site, tz_id)

    if kind not in limits:
        return {
            "allowed": False,
            "reason": f"unknown_action_kind:{kind}",
            "action_kind": kind,
            "tier": acc_tier,
            "timezone_id": eff_tz,
            "used": 0,
            "limit": 0,
            "remaining": 0,
            "hourly_used": 0,
            "hourly_limit": 0,
            "cooldown_remaining_s": 0.0,
            "reserved": False,
            "event_id": None,
        }

    day_start = _local_day_start_ts(ts, eff_tz)
    used = (
        int(store.count_rate_events_since(tenant_id, profile, kind, day_start, site=norm_site))
        if hasattr(store, "count_rate_events_since")
        else 0
    )
    limit = int(limits[kind])
    hourly_used = 0
    hourly_limit = int(limits["reply_hourly"]) if kind == "reply" else 0
    if kind == "reply" and hasattr(store, "count_rate_events_since"):
        hourly_used = int(
            store.count_rate_events_since(tenant_id, profile, "reply", ts - 3600.0, site=norm_site)
        )

    base = {
        "action_kind": kind,
        "tier": acc_tier,
        "timezone_id": eff_tz,
        "used": used,
        "limit": limit,
        "remaining": max(0, limit - used),
        "hourly_used": hourly_used,
        "hourly_limit": hourly_limit,
        "cooldown_remaining_s": 0.0,
        "reserved": False,
        "event_id": None,
    }

    if used >= limit:
        return {**base, "allowed": False, "reason": f"daily_{kind}_limit_reached:{used}/{limit}"}
    if kind == "reply" and hourly_used >= hourly_limit:
        return {
            **base,
            "allowed": False,
            "reason": f"hourly_reply_limit_reached:{hourly_used}/{hourly_limit}",
        }

    eff_cd_h = float(cooldown_hours or 0.0)
    if eff_cd_h <= 0.0 and tier:
        eff_cd_h = float(AUTHOR_COOLDOWN_HOURS.get(str(tier).strip(), 0))
    norm_author = _normalize_handle(author_handle)
    if norm_author and eff_cd_h > 0.0 and hasattr(store, "last_author_interaction_ts"):
        last_ts = store.last_author_interaction_ts(
            tenant_id, profile, norm_author, site=norm_site
        )
        if last_ts is not None:
            elapsed_s = ts - float(last_ts)
            cd_s = eff_cd_h * 3600.0
            if elapsed_s < cd_s:
                return {
                    **base,
                    "allowed": False,
                    "reason": f"author_cooldown_active:{norm_author}",
                    "cooldown_remaining_s": round(cd_s - elapsed_s, 1),
                }

    event_id: int | None = None
    if reserve and hasattr(store, "record_rate_event"):
        event_id = int(
            store.record_rate_event(
                tenant_id=tenant_id,
                profile=profile,
                site=norm_site,
                action_kind=kind,
                target_key=target_key,
                author_handle=norm_author,
                task_id=task_id,
                created_ts=ts,
            )
        )
        used += 1
        if kind == "reply":
            hourly_used += 1
    return {
        **base,
        "allowed": True,
        "reason": "ok",
        "used": used,
        "remaining": max(0, limit - used),
        "hourly_used": hourly_used,
        "reserved": bool(event_id is not None),
        "event_id": event_id,
    }


def _compute_velocity(cand: dict[str, Any]) -> float:
    age = max(1.0, float(cand.get("age_min") or cand.get("age_minutes") or 1.0))
    likes = max(0.0, float(cand.get("likes") or 0.0))
    reposts = max(0.0, float(cand.get("reposts") or 0.0))
    replies = max(0.0, float(cand.get("replies") or 0.0))
    return round((likes + 2.0 * reposts + 1.5 * replies) / age, 3)


def extract_fallback_candidates_from_notes(
    clipboard_urls: list[str] | None = None,
    step_notes: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Pure-Python fallback candidate extractor when pulse finishes without structured `candidates[]`."""
    urls: list[str] = []
    seen_u: set[str] = set()
    for raw_u in list(clipboard_urls or []):
        u = str(raw_u or "").strip().rstrip(".,;:!?)]}'\"")
        if u.startswith(("http://", "https://")) and u not in seen_u:
            seen_u.add(u)
            urls.append(u)

    notes = [re.sub(r"\s+", " ", str(n or "")).strip() for n in list(step_notes or []) if str(n or "").strip()]
    for note in notes:
        for m in _URL_IN_TEXT_RE.finditer(note):
            u = m.group(0).rstrip(".,;:!?)]}'\"")
            if u not in seen_u:
                seen_u.add(u)
                urls.append(u)

    results: list[dict[str, Any]] = []
    used_notes: set[int] = set()
    for u in urls:
        parsed = urlparse(u)
        path_parts = [p for p in (parsed.path or "").split("/") if p]
        # Skip bare homepages or login pages
        if len(path_parts) < 2 or is_login_start_url(u):
            continue
        handle = ""
        if parsed.hostname and parsed.hostname.endswith(("x.com", "twitter.com")) and path_parts[0] not in ("i", "search", "explore", "home"):
            handle = f"@{path_parts[0]}"
        snippet = ""
        for idx, note in enumerate(notes):
            if u in note or (handle and handle.lower() in note.lower() and idx not in used_notes):
                snippet = note[:480]
                used_notes.add(idx)
                break
        if not snippet and notes:
            for idx, note in enumerate(notes):
                if idx not in used_notes and len(note) >= 16:
                    snippet = note[:480]
                    used_notes.add(idx)
                    break
        if not handle and snippet:
            hm = _HANDLE_IN_TEXT_RE.search(snippet)
            if hm:
                handle = f"@{hm.group(1)}"
        results.append({
            "url": u,
            "author_handle": handle,
            "text_snippet": snippet or u,
            "age_min": 0,
            "likes": 0,
            "replies": 0,
            "reposts": 0,
            "topic": "",
        })

    # If still no URLs, extract informative post-like notes mentioning @handle
    if not results:
        for note in notes:
            hm = _HANDLE_IN_TEXT_RE.search(note)
            if hm and len(note) >= 24:
                results.append({
                    "url": "",
                    "author_handle": f"@{hm.group(1)}",
                    "text_snippet": note[:480],
                    "age_min": 0,
                    "likes": 0,
                    "replies": 0,
                    "reposts": 0,
                    "topic": "",
                })
    return results


def _normalize_candidate(raw: dict[str, Any]) -> dict[str, Any]:
    url = str(raw.get("url") or raw.get("source_url") or "").strip()
    handle = str(raw.get("author_handle") or raw.get("author") or raw.get("handle") or "").strip()
    if handle and not handle.startswith("@"):
        handle = f"@{handle}"
    text = str(raw.get("text_snippet") or raw.get("snippet") or raw.get("body") or raw.get("text") or "").strip()
    title = str(raw.get("title") or raw.get("topic") or "").strip()
    age_val = raw.get("age_min") if raw.get("age_min") is not None else raw.get("age_minutes")
    try:
        age_min = max(0, int(age_val)) if age_val is not None else 30
    except (TypeError, ValueError):
        age_min = 30
    return {
        "url": url,
        "author_handle": handle,
        "title": title,
        "text_snippet": text,
        "age_min": age_min,
        "likes": int(raw.get("likes") or 0),
        "replies": int(raw.get("replies") or 0),
        "reposts": int(raw.get("reposts") or 0),
        "topic": str(raw.get("topic") or "").strip(),
        "community_rules": str(raw.get("community_rules") or "").strip(),
        "suggested_reply": str(raw.get("suggested_reply") or "").strip(),
    }


def _extract_brand_terms(brand_voice: str, rules_md: str) -> list[str]:
    del brand_voice, rules_md
    # Keep empty by default unless explicitly supplied via rules; URLs & currency remain hard-blocked when promo_allowed=False.
    return []


def draft_sniper_reply_fallback(
    candidate: dict[str, Any],
    *,
    promo_allowed: bool = False,
    brand_voice: str = "",
    rules_md: str = "",
    prior_replies: list[str] | None = None,
) -> str:
    """Clean deterministic fallback Sniper Reply (0 external URLs, 0 hashtags, 3-gram deduped)."""
    del brand_voice, rules_md
    topic = str(candidate.get("topic") or candidate.get("title") or "").strip()
    snippet = re.sub(r"https?://\S+", "", str(candidate.get("text_snippet") or "")).strip()
    snippet = re.sub(r"\s+", " ", snippet)
    if not topic:
        words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9'-]{2,}|[\u4e00-\u9fff]{2,}", snippet) if w.lower() not in ("the", "and", "for", "with", "that", "this", "from", "just", "have", "what", "are", "you")]
        topic = " ".join(words[:5]) if words else "this workflow"
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", snippet))
    if has_cjk:
        t = topic[:24]
        variants = [
            f"关于「{t}」这点很关键，我们实际对比时发现先量化失败成本和切换门槛，团队更容易对齐决策。",
            f"补充一个实操视角：针对「{t}」，把触发条件和人工复核边界写进流程里通常比堆规则更稳定。",
            f"「{t}」确实常见，先跑一周小样本对照再扩量，能省下不少返工时间。",
            f"聊到「{t}」时大家常忽略交接环节，把异常回退路径提前定好往往比功能清单更省心。",
            f"我们在处理「{t}」时习惯先记录真实耗时瓶颈，再决定哪一步值得自动化。",
            f"「{t}」这类问题最怕隐性维护开销，先定一个可复现的基线指标会清楚很多。",
            f"赞同对「{t}」的判断，把高频边缘案例单列出来跟踪，后面迭代会顺畅不少。",
            f"从落地经验看，「{t}」核心不在工具多全，而在团队每天是否真的愿意持续维护。",
            f"针对「{t}」有个顺手的小办法：先保留只读观察期，确认稳定后再开放自动执行。",
            f"围绕「{t}」做评估时，把迁移周期和出错恢复时间一起算进去，结论通常会更贴近现实。",
        ]
    else:
        t = topic[:48]
        variants = [
            f"Good point on {t}. In practice, comparing switching cost against the real failure rate makes the tradeoff obvious faster than feature checklists.",
            f"One detail worth tracking on {t}: logging the exact edge case before adding more rules keeps the workflow much easier to audit.",
            f"We saw the same pattern around {t}. Running a small side-by-side baseline first saves a lot of wasted tuning later.",
            f"With {t}, the hidden bottleneck is usually handoff and recovery time rather than the happy-path setup.",
            f"Measuring weekly maintenance hours on {t} tends to clarify the build-vs-switch decision much quicker than demos.",
            f"A simple way to de-risk {t} is keeping a read-only shadow pass for a few days before turning on full automation.",
            f"Most teams underestimate rollback complexity in {t}. Writing down the stop conditions upfront avoids messy surprises.",
            f"For {t}, tracking where manual overrides still happen usually reveals the single fix that matters most.",
            f"Solid observation on {t} — keeping the first iteration narrow and measurable beats chasing every edge case at once.",
            f"When evaluating {t}, separating one-time migration effort from recurring ops overhead usually exposes the real gap.",
        ]
    # Deterministically rotate starting slot by topic/snippet so different topics vary naturally
    seed = sum(ord(ch) for ch in (topic + "|" + snippet[:80])) % len(variants)
    ordered = variants[seed:] + variants[:seed]
    priors = list(prior_replies or [])
    for draft in ordered:
        ok_promo, _ = enforce_reply_promo_gate(draft, promo_allowed=promo_allowed)
        if ok_promo and not is_duplicate_reply_3gram(draft, priors):
            return draft
    # Exhausted all non-repeating templates: return empty string so the lead waits for human/LLM drafting
    # rather than spamming a duplicate canned reply.
    return ""


def _sanitize_draft_reply(
    draft: str,
    *,
    promo_allowed: bool,
    brand_terms: list[str] | None,
    prior_replies: list[str],
) -> str:
    txt = str(draft or "").strip()
    if not txt:
        return ""
    # Strip hashtags & inline URLs for reply hygiene
    if not promo_allowed:
        ok_p, _ = enforce_reply_promo_gate(txt, promo_allowed=False, brand_terms=brand_terms)
        if not ok_p:
            return ""
    if re.search(r"https?://\S+", txt):
        return ""
    if is_duplicate_reply_3gram(txt, prior_replies):
        return ""
    return txt[:600]


def _promote_engaged_notifications(
    store: Any,
    *,
    tenant_id: str,
    site: str,
    notifications_engaged: list[dict[str, Any]],
) -> int:
    if not notifications_engaged or not hasattr(store, "list_leads") or not hasattr(store, "update_lead_stage"):
        return 0
    replied_leads = store.list_leads(tenant_id, stage="replied", site=site, limit=200)
    if not replied_leads:
        return 0
    by_author: dict[str, list[dict[str, Any]]] = {}
    for ld in replied_leads:
        ah = _normalize_handle(str(ld.get("author_handle") or ""))
        if ah:
            by_author.setdefault(ah, []).append(ld)

    promoted = 0
    seen_ids: set[int] = set()
    for ev in notifications_engaged:
        if not isinstance(ev, dict):
            continue
        ah = _normalize_handle(str(ev.get("author_handle") or ev.get("author") or ""))
        kind = str(ev.get("kind") or ev.get("event_kind") or "engaged").strip()
        if not ah or ah not in by_author:
            continue
        for ld in by_author[ah]:
            lid = int(ld["id"])
            if lid in seen_ids:
                continue
            seen_ids.add(lid)
            store.update_lead_stage(
                lid,
                "mutual_or_engaged",
                tenant_id=tenant_id,
                note=f"notification:{kind} {str(ev.get('url') or '').strip()}".strip()[:180],
                actor="pulse_radar",
            )
            promoted += 1
    return promoted


def ingest_radar_candidates(
    store: Any,
    *,
    tenant_id: str,
    profile: str,
    site: str,
    mission_id: int | None = None,
    watchlist: dict[str, Any] | None = None,
    result_out: dict[str, Any] | None = None,
    clipboard_urls: list[str] | None = None,
    step_notes: list[str] | None = None,
    planner_draft_fn: Callable[[dict[str, Any]], str] | None = None,
    turbo_enabled: bool = False,
    rules_md: str = "",
    brand_voice: str = "",
    own_handle: str = "",
    task_id: int | None = None,
    pulse_run_id: int | None = None,
    decision_provider: Any = None,
    webhook_url: str | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Ingest radar pulse candidates -> score -> policy -> draft Sniper Reply -> upsert `leads`."""
    ts = time.time() if now_ts is None else float(now_ts)
    norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
    ro_payload: dict[str, Any] = {}
    if isinstance(result_out, dict):
        if isinstance(result_out.get("result"), dict):
            ro_payload = result_out["result"]
        else:
            ro_payload = result_out

    notif_list = ro_payload.get("notifications_engaged")
    notifications_engaged = list(notif_list) if isinstance(notif_list, list) else []
    promoted_cnt = _promote_engaged_notifications(
        store,
        tenant_id=tenant_id,
        site=norm_site,
        notifications_engaged=notifications_engaged,
    )

    raw_cands = ro_payload.get("candidates")
    candidates_in: list[dict[str, Any]] = []
    if isinstance(raw_cands, list) and raw_cands:
        candidates_in = [_normalize_candidate(c) for c in raw_cands if isinstance(c, dict)]
    else:
        fb_cands = extract_fallback_candidates_from_notes(clipboard_urls, step_notes)
        candidates_in = [_normalize_candidate(c) for c in fb_cands]

    roster = store.get_roster_account(tenant_id, profile) if hasattr(store, "get_roster_account") else None
    eff_own = _normalize_handle(own_handle or str((roster or {}).get("handle") or ""))
    acc_tier = str((roster or {}).get("warmup_tier") or "cold_start").strip().lower()
    eff_tz = str((roster or {}).get("timezone_id") or default_timezone_for_site(norm_site)).strip()

    wl_tier = str((watchlist or {}).get("tier") or "").strip()
    wl_keywords = list((watchlist or {}).get("keywords") or []) if watchlist else []
    wl_neg = list((watchlist or {}).get("negative_terms") or []) if watchlist else []
    wl_handles = {_normalize_handle(h) for h in ((watchlist or {}).get("handles") or []) if _normalize_handle(h)}
    wl_max_age = int((watchlist or {}).get("max_age_min") or 0)
    wl_cd_h = float((watchlist or {}).get("author_cooldown_hours") or AUTHOR_COOLDOWN_HOURS.get(wl_tier, 48))
    wl_auto_min = int((watchlist or {}).get("auto_pilot_min_score") or 88)
    wl_id = int(watchlist["id"]) if (watchlist and watchlist.get("id") is not None) else None

    # Preload existing prior reply texts + drafts for 3-gram dedup
    prior_replies: list[str] = []
    if hasattr(store, "list_recent_interactions"):
        for it in store.list_recent_interactions(tenant_id, site=norm_site, limit=30):
            rt = str(it.get("reply_text") or "").strip()
            if len(rt) >= 12:
                prior_replies.append(rt)
    existing_leads_by_key: dict[str, dict[str, Any]] = {}
    if hasattr(store, "list_leads"):
        for ld in store.list_leads(tenant_id, site=norm_site, limit=300):
            tk = str(ld.get("target_key") or "")
            if tk:
                existing_leads_by_key[tk] = ld
            rd = str(ld.get("reply_draft") or "").strip()
            if len(rd) >= 12:
                prior_replies.append(rd)

    # Filter self posts, stale posts, already-engaged threads, & cooled-down authors
    filtered: list[tuple[dict[str, Any], str]] = []
    skipped = 0
    seen_batch_keys: set[str] = set()
    for cand in candidates_in:
        author_norm = _normalize_handle(cand["author_handle"])
        if eff_own and author_norm and author_norm == eff_own:
            skipped += 1
            continue
        if wl_max_age > 0 and cand["age_min"] > wl_max_age:
            skipped += 1
            continue
        t_key = (
            canonical_interaction_target_key(norm_site, cand["url"])
            if cand["url"]
            else canonical_interaction_target_key(norm_site, cand["title"] or cand["text_snippet"] or author_norm)
        )
        if not t_key or t_key in seen_batch_keys:
            skipped += 1
            continue
        seen_batch_keys.add(t_key)

        ex_lead = existing_leads_by_key.get(t_key)
        if ex_lead and str(ex_lead.get("stage") or "") in ("replied", "mutual_or_engaged", "dm_opened", "won", "dismissed"):
            skipped += 1
            continue
        if hasattr(store, "check_target_claimed"):
            claimed = store.check_target_claimed(
                tenant_id, norm_site, t_key, profile=profile, fleet_dedup=True
            )
            if claimed is not None:
                skipped += 1
                continue
        if author_norm and wl_cd_h > 0 and hasattr(store, "last_author_interaction_ts"):
            last_ts = store.last_author_interaction_ts(
                tenant_id, profile, author_norm, site=norm_site
            )
            if last_ts is not None and (ts - float(last_ts)) < wl_cd_h * 3600.0:
                skipped += 1
                continue
        filtered.append((cand, t_key))

    if not filtered:
        if watchlist and wl_id is not None and hasattr(store, "update_watchlist"):
            store.update_watchlist(wl_id, tenant_id=tenant_id, baseline_done=True, last_scanned_at=ts)
        return {
            "posts_scanned": len(candidates_in),
            "leads_captured": 0,
            "replies_drafted": 0,
            "replies_sent": 0,
            "notifications_promoted": promoted_cnt,
            "skipped": skipped,
            "lead_ids": [],
            "auto_task_ids": [],
        }

    # Score via commander.batch_score_buying_intent (do not hard-drop Tier-1/2 posts lacking keywords)
    posts_for_score = [
        {"title": c["title"] or c["topic"], "body": c["text_snippet"]}
        for c, _ in filtered
    ]
    is_sniper_or_peer = wl_tier in ("tier1_sniper", "tier2_peer")
    scored_list = batch_score_buying_intent(
        posts_for_score,
        target_keywords=None if is_sniper_or_peer else (wl_keywords or None),
        negative_terms=wl_neg or None,
        decision_provider=decision_provider,
    )

    brand_terms = _extract_brand_terms(brand_voice, rules_md)
    lead_ids: list[int] = []
    auto_task_ids: list[int] = []
    leads_captured = 0
    replies_drafted = 0
    replies_sent = 0

    for (cand, t_key), scored in zip(filtered, scored_list):
        if scored.get("filtered_reason") and scored["filtered_reason"] not in ("empty_post",):
            skipped += 1
            continue
        score = int(scored.get("intent_score") or 0)
        reasons = list(scored.get("reasons") or [])

        author_norm = _normalize_handle(cand["author_handle"])
        in_wl_handles = bool(author_norm and author_norm in wl_handles)
        sig_type = wl_tier or "tier3_keyword"
        if is_sniper_or_peer or in_wl_handles:
            # Watchlist Tier-1/Tier-2 relevance boost (+25) so strong peer/sniper posts survive without explicit buyer keywords
            boost = 25
            score = min(100, score + boost)
            tag = "tier1_sniper_boost" if wl_tier == "tier1_sniper" else "tier2_peer_boost"
            if tag not in reasons:
                reasons.append(tag)
            if not wl_tier and in_wl_handles:
                sig_type = "tier2_peer"

        promo = evaluate_promo_policy(cand.get("community_rules") or "", site=norm_site)
        promo_allowed = bool(promo.get("promo_allowed", True))
        if score < 55:
            skipped += 1
            continue

        draft_reply = ""
        stage = "captured"
        if score >= 75:
            if planner_draft_fn is not None:
                try:
                    raw_d = str(
                        planner_draft_fn(
                            {
                                **cand,
                                "site": norm_site,
                                "intent_score": score,
                                "promo_allowed": promo_allowed,
                                "brand_voice": brand_voice,
                                "rules_md": rules_md,
                            }
                        )
                        or ""
                    ).strip()
                    draft_reply = _sanitize_draft_reply(
                        raw_d,
                        promo_allowed=promo_allowed,
                        brand_terms=brand_terms,
                        prior_replies=prior_replies,
                    )
                except Exception:  # noqa: BLE001
                    draft_reply = ""
            if not draft_reply and cand.get("suggested_reply"):
                draft_reply = _sanitize_draft_reply(
                    cand["suggested_reply"],
                    promo_allowed=promo_allowed,
                    brand_terms=brand_terms,
                    prior_replies=prior_replies,
                )
            if not draft_reply:
                draft_reply = draft_sniper_reply_fallback(
                    cand,
                    promo_allowed=promo_allowed,
                    brand_voice=brand_voice,
                    rules_md=rules_md,
                    prior_replies=prior_replies,
                )
            if draft_reply:
                stage = "reply_drafted"
                prior_replies.append(draft_reply)
                replies_drafted += 1

        has_real_url = bool(str(cand.get("url") or "").strip().startswith(("http://", "https://")))
        now_iso = datetime.now().isoformat(timespec="seconds")
        custom_fields: dict[str, Any] = {
            "signal_type": sig_type,
            "watchlist_id": wl_id,
            "velocity": _compute_velocity(cand),
            "age_min": cand["age_min"],
            "likes": cand["likes"],
            "replies": cand["replies"],
            "reposts": cand["reposts"],
            "pulse_run_id": pulse_run_id,
            "url_missing": not has_real_url,
            "stage_history": [{"at": now_iso, "from": "", "to": stage, "actor": "pulse_radar"}],
        }

        lead = store.upsert_lead(
            tenant_id=tenant_id,
            site=norm_site,
            source_url=cand["url"],
            target_key=t_key,
            author_handle=cand["author_handle"],
            title=cand["title"] or cand["topic"],
            snippet=cand["text_snippet"],
            intent_score=score,
            promo_allowed=promo_allowed,
            stage=stage,
            actor_origin="AGENT",
            assigned_profile=profile,
            reply_draft=draft_reply if draft_reply else None,
            source_mission_id=mission_id,
            score_reasons=reasons,
            custom_fields=custom_fields,
            webhook_url=webhook_url,
        )
        lead_ids.append(int(lead["id"]))
        leads_captured += 1

        # Auto-enqueue staggered 5m reply ONLY when real http(s) URL + trusted + turbo + high score + quota/cooldown pass!
        if (
            has_real_url
            and draft_reply
            and acc_tier == "trusted"
            and bool(turbo_enabled)
            and score >= wl_auto_min
        ):
            q_res = check_and_reserve_daily_quota(
                store,
                tenant_id,
                profile,
                norm_site,
                "reply",
                tz_id=eff_tz,
                reserve=True,
                author_handle=cand["author_handle"],
                cooldown_hours=wl_cd_h,
                target_key=t_key,
                task_id=task_id,
                now_ts=ts,
            )
            if q_res["allowed"]:
                stagger_s = random.uniform(270.0, 330.0)
                goal_txt = (
                    f"Open {cand['url'] or t_key} and reply to {cand['author_handle'] or 'the post'} "
                    f"with the exact approved text:\n{draft_reply}\n"
                    "Confirm the reply is posted and copy its permalink if visible."
                )
                sniper_tid = store.enqueue(
                    goal_txt,
                    profile,
                    planner="auto",
                    site=norm_site,
                    tenant_id=tenant_id,
                    intent_key=f"sniper_reply:{lead['id']}",
                    task_params={
                        "start_url": cand["url"] or "",
                        "lead_id": int(lead["id"]),
                        "author_handle": cand["author_handle"],
                        "reply_text": draft_reply,
                        "source": "radar_autopilot",
                        "playbook_intent_sig": f"sniper_reply:{norm_site}",
                    },
                    not_before_ts=ts + stagger_s,
                )
                if hasattr(store, "record_interaction"):
                    store.record_interaction(
                        tenant_id=tenant_id,
                        profile=profile,
                        site=norm_site,
                        action_kind="reply",
                        target_key=t_key,
                        target_url=cand["url"],
                        reply_text=draft_reply,
                        task_id=sniper_tid,
                        author_handle=cand["author_handle"],
                        lead_id=int(lead["id"]),
                        live_status="scheduled",
                    )
                if hasattr(store, "update_lead_stage"):
                    store.update_lead_stage(
                        int(lead["id"]),
                        "replied",
                        tenant_id=tenant_id,
                        sniper_task_id=sniper_tid,
                        note="auto_pilot_queued_5m",
                        actor="radar_autopilot",
                    )
                auto_task_ids.append(sniper_tid)
                replies_sent += 1

    if watchlist and wl_id is not None and hasattr(store, "update_watchlist"):
        store.update_watchlist(wl_id, tenant_id=tenant_id, baseline_done=True, last_scanned_at=ts)

    return {
        "posts_scanned": len(candidates_in),
        "leads_captured": leads_captured,
        "replies_drafted": replies_drafted,
        "replies_sent": replies_sent,
        "notifications_promoted": promoted_cnt,
        "skipped": skipped,
        "lead_ids": lead_ids,
        "auto_task_ids": auto_task_ids,
    }


def check_and_mark_winner(
    store: Any,
    tenant_id: str,
    site: str,
    interaction_id: int,
) -> dict[str, Any]:
    """Mark `winner_flag=1` when post exceeds 2.0x trailing 20-post median AND (`views>=300` or `bookmarks>=5`)."""
    norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
    rows = (
        store.list_interactions_telemetry(tenant_id, site=norm_site, days=90, limit=100)
        if hasattr(store, "list_interactions_telemetry")
        else []
    )
    target = next((r for r in rows if int(r["id"]) == int(interaction_id)), None)
    if target is None:
        return {"ok": False, "is_winner": False, "reason": "interaction_not_found"}

    prof = str(target.get("profile") or "")
    peers = [
        r for r in rows
        if int(r["id"]) != int(interaction_id)
        and str(r.get("profile") or "") == prof
    ][:20]

    views = int(target.get("views_count") or 0)
    bookmarks = int(target.get("bookmarks_count") or 0)
    if views == 0 and isinstance(target.get("metrics"), dict) and target["metrics"].get("views") is not None:
        views = int(target["metrics"]["views"])
    if bookmarks == 0 and isinstance(target.get("metrics"), dict) and target["metrics"].get("bookmarks") is not None:
        bookmarks = int(target["metrics"]["bookmarks"])

    med_views = float(statistics.median([int(p.get("views_count") or 0) for p in peers])) if peers else 0.0
    med_bms = float(statistics.median([int(p.get("bookmarks_count") or 0) for p in peers])) if peers else 0.0

    abs_hit = (views >= 300) or (bookmarks >= 5)
    rel_views = (views >= 2.0 * med_views) if med_views > 0 else (views >= 300)
    rel_bms = (bookmarks >= 2.0 * med_bms) if med_bms > 0 else (bookmarks >= 5)
    is_winner = bool(abs_hit and (rel_views or rel_bms))

    if is_winner and hasattr(store, "mark_interaction_winner"):
        store.mark_interaction_winner(int(interaction_id), True, tenant_id=tenant_id)

    return {
        "ok": True,
        "interaction_id": int(interaction_id),
        "is_winner": is_winner,
        "views": views,
        "bookmarks": bookmarks,
        "median_views": med_views,
        "median_bookmarks": med_bms,
        "peer_count": len(peers),
    }
