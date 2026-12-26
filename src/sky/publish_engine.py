"""Clean-room Publishing Engine: Precheck Guardrails, DST Slot Resolver, & Zero-Double-Post Orchestrator.

Pure-Python implementation with zero external heavy middleware (no Redis/Temporal/Node) and zero AGPL code:
  1. Single-choke `preflight_publish_group(...)` shared by UI, REST API, Scheduler, and MCP.
  2. Pure-Python X Weighted Length v3 counter (URLs=23, CJK/fullwidth/emoji=2, rest=1).
  3. DST-safe wall-clock `resolve_next_open_slots(...)` with `slot_key` locking, triangular jitter,
     and cross-account `min_site_gap_s` anti-volley staggering.
  4. Five Zero-Double-Post Laws in `execute_due_publish_tick(...)` & `run_publish_group_action(...)`:
       - Law 1: Worker irreversible submit `max_attempts` hard-locked to `1`.
       - Law 2: `armed_at_ts` & `content_fingerprint` committed BEFORE submit.
       - Law 3: Timeout/crash after arming -> `unconfirmed` (never blind retry).
       - Law 4: Per-node checkpoint; `partial` resume strictly skips `published` root.
       - Law 5: `delay_s <= 45` warm lease reuse vs `delay_s > 45` cold wake to `parent.release_url`.
  5. YouTube unaudited Data API protection (`publisher_mode='browser'` fallback by default).
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import time
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any
from urllib.parse import urlparse

from .commander import evaluate_promo_policy
from .media_router import (
    GLOBAL_API_CAPABLE_SITES,
    classify_platform_region,
    normalize_site_domain,
    plan_verification_schedule,
)
from .site_packs import SitePackRegistry

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

REANCHOR_GRACE_S = 7200.0
WARM_LEASE_DELAY_THRESHOLD_S = 45
ACTIVE_SLOT_STATUSES: tuple[str, ...] = ("scheduled", "queued", "publishing", "waiting_child")

# X URL detection (RFC-ish HTTP(S) URLs + common bare domains excluding @handles/emails)
_EXPLICIT_URL_RE = re.compile(r"https?://[^\s<>\"'{}|\\^`\[\]]+", re.IGNORECASE)
_BARE_DOMAIN_RE = re.compile(
    r"(?<![A-Za-z0-9_@/.])(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"(?:com|org|net|io|ai|app|co|dev|gov|edu|me|info|xyz|cn|tv|ly|be|gg|to|cc|uk|de|jp|fr)"
    r"(?:/[^\s<>\"'{}|\\^`\[\]]*)?(?=$|[\s,.;:!?)\]}'\"])",
    re.IGNORECASE,
)
_TRAILING_URL_PUNCT = ".,;:!?)]}'\""
_HASHTAG_RE = re.compile(r"(?<![A-Za-z0-9_/&?#])#([\w\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+)", re.UNICODE)
_CASHTAG_RE = re.compile(r"(?<![A-Za-z0-9_])\$[A-Za-z]{1,6}(?![A-Za-z0-9_])")
_DEFERRED_PLACEHOLDER_RE = re.compile(r"\{\{\s*(root|parent)\.release_url\s*\}\}")
_ANY_PLACEHOLDER_RE = re.compile(r"\{\{\s*[^}]+\s*\}\}")
_SECRET_LEAK_RE = re.compile(
    r"(?:\bsk-[A-Za-z0-9_-]{16,}\b|\bAKIA[0-9A-Z]{16}\b|\bghp_[A-Za-z0-9]{20,}\b|"
    r"\bAIza[0-9A-Za-z_-]{20,}\b|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)
_CN_DIVERSION_RE = re.compile(
    r"(?:加\s*微\s*信|微\s*信\s*号|vx\s*[:：]|v\s*信\s*[:：]|wechat\s*[:：]|"
    r"扫码\s*加|私\s*信\s*领|导\s*流|进\s*群\s*领|qq\s*群\s*[:：])",
    re.IGNORECASE,
)
_CHINESE_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
_AI_SLOP_RE = re.compile(
    r"(?:\bdelve\s+into\b|\bgame[-\s]?changer\b|\bin\s+today's\s+fast[-\s]?paced\s+world\b|"
    r"\blet's\s+dive\s+in\b|\bit's\s+worth\s+noting\b|\bunleash\s+the\s+power\b)",
    re.IGNORECASE,
)
_PRE_SUBMIT_ERROR_KINDS: frozenset[str] = frozenset({
    "validation",
    "auth_expired",
    "rate_limited",
    "duplicate",
    "media_missing",
    "preflight_blocked",
})
_WARMUP_DEFAULT_POST_LIMITS: dict[str, int] = {
    "cold_start": 1,
    "warming": 2,
    "trusted": 3,
}
_WEIXIN_SHORT_TITLE_ALLOWED_PUNCT = set("《》“”:+?%°")
_SUBMIT_ACTION_RE = re.compile(
    r"(?:(?<![A-Za-z])(?:post|publish|reply|tweet|submit|send)(?![A-Za-z])|"
    r"(?:ctrl|control|cmd|meta)\s*\+\s*(?:enter|return)|"
    r"发布|发帖|发表|回复|评论|发送)",
    re.IGNORECASE,
)
_INPUT_TARGET_RE = re.compile(
    r"(?:\b(?:input|textbox|textarea|editor|placeholder|composer|search)\b|输入框|文本框|搜索框)",
    re.IGNORECASE,
)
_BUTTON_TARGET_RE = re.compile(
    r"(?:\b(?:button|btn)\b|按钮)",
    re.IGNORECASE,
)


def _has_submit_like_step(steps: list[dict[str, Any]]) -> bool:
    """Detect whether task steps include a submit-like action (avoiding false positives on cookie/input clicks)."""
    saw_body_type = False
    n_steps = len(steps)
    for step in steps or []:
        raw_act = step.get("action") if isinstance(step, dict) else step
        if isinstance(raw_act, str):
            try:
                parsed = json.loads(raw_act)
                act = parsed if isinstance(parsed, dict) else {"raw": raw_act}
            except Exception:  # noqa: BLE001
                act = {"raw": raw_act}
        elif isinstance(raw_act, dict):
            act = raw_act
        else:
            continue

        act_type = str(act.get("type") or act.get("action") or "").strip().lower()
        target_txt = " ".join(
            str(act.get(k) or "")
            for k in ("target", "label", "element", "selector", "text", "key", "keys", "code", "raw")
        ).strip()

        if act_type in ("type", "type_text", "paste", "insert_text"):
            if str(act.get("text") or "").strip():
                saw_body_type = True
            continue

        if act_type == "submit":
            return True

        if act_type == "run_code":
            if _SUBMIT_ACTION_RE.search(target_txt) or not target_txt:
                return True
            continue

        if act_type in ("press", "hotkey", "key"):
            key_txt = " ".join(str(act.get(k) or "") for k in ("key", "keys", "text", "target", "raw")).strip()
            if _SUBMIT_ACTION_RE.search(key_txt):
                return True
            continue

        if act_type in ("click", "double_click"):
            if bool(act.get("is_text_input")):
                continue
            click_target = " ".join(
                str(act.get(k) or "") for k in ("target", "label", "element", "text", "raw")
            ).strip()
            # Avoid treating clicks into a text composer/input box as a submit unless explicitly a button
            is_input_box = bool(_INPUT_TARGET_RE.search(click_target)) and not bool(_BUTTON_TARGET_RE.search(click_target))
            if not is_input_box and _SUBMIT_ACTION_RE.search(click_target):
                return True
            if n_steps >= 4 and saw_body_type and not is_input_box:
                return True
            continue

        # Fallback for unstructured raw step strings
        if not act_type and _SUBMIT_ACTION_RE.search(target_txt):
            return True
    return False


def compute_request_hash(payload: Any) -> str:
    """Deterministic SHA-256 request digest for 24h API/MCP idempotency checks."""
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _nth_weekday_of_month(year: int, month: int, weekday: int, nth: int) -> int:
    """Return day-of-month for the `nth` (1-indexed) occurrence of `weekday` (0=Mon..6=Sun)."""
    first = datetime(year, month, 1).weekday()
    offset = (weekday - first) % 7
    return 1 + offset + (nth - 1) * 7


def _last_weekday_of_month(year: int, month: int, weekday: int) -> int:
    """Return day-of-month for the last occurrence of `weekday` (0=Mon..6=Sun)."""
    if month == 12:
        nxt = datetime(year + 1, 1, 1)
    else:
        nxt = datetime(year, month + 1, 1)
    last_day = (nxt - timedelta(days=1)).day
    last_wd = datetime(year, month, last_day).weekday()
    return last_day - ((last_wd - weekday) % 7)


class _FixedIANAFallback(tzinfo):
    """Minimal fixed-offset fallback when OS lacks `tzdata` (e.g. stock Windows Python)."""

    def __init__(self, key: str, offset_hours: float, abbr: str) -> None:
        self.key = key
        self._off = timedelta(hours=offset_hours)
        self._abbr = abbr

    def utcoffset(self, dt: datetime | None) -> timedelta:
        return self._off

    def dst(self, dt: datetime | None) -> timedelta:
        return timedelta(0)

    def tzname(self, dt: datetime | None) -> str:
        return self._abbr


class _USRuleDSTFallback(tzinfo):
    """Exact US DST rule (2nd Sun Mar 02:00 -> 1st Sun Nov 02:00) for Windows without `tzdata`."""

    def __init__(self, key: str, std_hours: int, std_abbr: str, dst_abbr: str) -> None:
        self.key = key
        self._std = timedelta(hours=std_hours)
        self._dst = timedelta(hours=std_hours + 1)
        self._std_abbr = std_abbr
        self._dst_abbr = dst_abbr

    def _is_dst(self, dt: datetime | None) -> bool:
        if dt is None:
            return False
        naive = dt.replace(tzinfo=None)
        mar_sun = _nth_weekday_of_month(naive.year, 3, 6, 2)
        nov_sun = _nth_weekday_of_month(naive.year, 11, 6, 1)
        spring = datetime(naive.year, 3, mar_sun, 2, 0)
        spring_end = datetime(naive.year, 3, mar_sun, 3, 0)
        fall_start = datetime(naive.year, 11, nov_sun, 1, 0)
        fall_end = datetime(naive.year, 11, nov_sun, 2, 0)
        if spring <= naive < spring_end:
            return True
        if fall_start <= naive < fall_end:
            return getattr(dt, "fold", 0) == 0
        return spring_end <= naive < fall_start

    def utcoffset(self, dt: datetime | None) -> timedelta:
        return self._dst if self._is_dst(dt) else self._std

    def dst(self, dt: datetime | None) -> timedelta:
        return timedelta(hours=1) if self._is_dst(dt) else timedelta(0)

    def tzname(self, dt: datetime | None) -> str:
        return self._dst_abbr if self._is_dst(dt) else self._std_abbr


class _EURuleDSTFallback(tzinfo):
    """Exact EU DST rule (last Sun Mar 01:00 UTC -> last Sun Oct 01:00 UTC) for Windows without `tzdata`."""

    def __init__(self, key: str, std_hours: int, std_abbr: str, dst_abbr: str) -> None:
        self.key = key
        self._std = timedelta(hours=std_hours)
        self._dst = timedelta(hours=std_hours + 1)
        self._std_abbr = std_abbr
        self._dst_abbr = dst_abbr

    def _is_dst(self, dt: datetime | None) -> bool:
        if dt is None:
            return False
        naive = dt.replace(tzinfo=None)
        mar_sun = _last_weekday_of_month(naive.year, 3, 6)
        oct_sun = _last_weekday_of_month(naive.year, 10, 6)
        spring_local = datetime(naive.year, 3, mar_sun, 1 + int(self._std.total_seconds() // 3600), 0)
        fall_local = datetime(naive.year, 10, oct_sun, 1 + int(self._std.total_seconds() // 3600), 0)
        fall_end = fall_local + timedelta(hours=1)
        if spring_local <= naive < spring_local + timedelta(hours=1):
            return True
        if fall_local <= naive < fall_end:
            return getattr(dt, "fold", 0) == 0
        return spring_local + timedelta(hours=1) <= naive < fall_local

    def utcoffset(self, dt: datetime | None) -> timedelta:
        return self._dst if self._is_dst(dt) else self._std

    def dst(self, dt: datetime | None) -> timedelta:
        return timedelta(hours=1) if self._is_dst(dt) else timedelta(0)

    def tzname(self, dt: datetime | None) -> str:
        return self._dst_abbr if self._is_dst(dt) else self._std_abbr


_FALLBACK_TZ_MAP: dict[str, tzinfo] = {
    "America/New_York": _USRuleDSTFallback("America/New_York", -5, "EST", "EDT"),
    "America/Chicago": _USRuleDSTFallback("America/Chicago", -6, "CST", "CDT"),
    "America/Denver": _USRuleDSTFallback("America/Denver", -7, "MST", "MDT"),
    "America/Los_Angeles": _USRuleDSTFallback("America/Los_Angeles", -8, "PST", "PDT"),
    "Europe/London": _EURuleDSTFallback("Europe/London", 0, "GMT", "BST"),
    "Europe/Amsterdam": _EURuleDSTFallback("Europe/Amsterdam", 1, "CET", "CEST"),
    "Europe/Berlin": _EURuleDSTFallback("Europe/Berlin", 1, "CET", "CEST"),
    "Europe/Paris": _EURuleDSTFallback("Europe/Paris", 1, "CET", "CEST"),
    "Asia/Shanghai": _FixedIANAFallback("Asia/Shanghai", 8, "CST"),
    "Asia/Hong_Kong": _FixedIANAFallback("Asia/Hong_Kong", 8, "HKT"),
    "Asia/Singapore": _FixedIANAFallback("Asia/Singapore", 8, "SGT"),
    "Asia/Taipei": _FixedIANAFallback("Asia/Taipei", 8, "CST"),
    "Asia/Tokyo": _FixedIANAFallback("Asia/Tokyo", 9, "JST"),
}


def _resolve_tz(tz_id: str | None) -> tuple[tzinfo, str]:
    raw = str(tz_id or "UTC").strip() or "UTC"
    if raw.upper() in ("UTC", "ETC/UTC", "GMT"):
        return timezone.utc, "UTC"
    if ZoneInfo is not None:
        try:
            return ZoneInfo(raw), raw
        except Exception:  # noqa: BLE001
            pass
    fb = _FALLBACK_TZ_MAP.get(raw)
    if fb is not None:
        return fb, raw
    return timezone.utc, "UTC"


def _clean_url_match(raw: str) -> str:
    return raw.rstrip(_TRAILING_URL_PUNCT)


def extract_urls(text: str, *, include_bare_domains: bool = False) -> list[str]:
    """Extract unique HTTP(S) URLs (and optionally bare domains) from post text in appearance order."""
    src = str(text or "")
    if not src:
        return []
    found: list[str] = []
    seen: set[str] = set()
    spans: list[tuple[int, int]] = []
    for m in _EXPLICIT_URL_RE.finditer(src):
        u = _clean_url_match(m.group(0))
        if u and u not in seen:
            seen.add(u)
            found.append(u)
        spans.append((m.start(), m.start() + len(u)))
    if include_bare_domains:
        for m in _BARE_DOMAIN_RE.finditer(src):
            if any(s <= m.start() < e for s, e in spans):
                continue
            u = _clean_url_match(m.group(0))
            if u and u not in seen:
                seen.add(u)
                found.append(u)
    return found


def _is_x_weight_one(cp: int) -> bool:
    return (
        0x0000 <= cp <= 0x10FF
        or 0x2000 <= cp <= 0x200D
        or 0x2010 <= cp <= 0x201F
        or 0x2032 <= cp <= 0x2037
    )


def _is_regional_indicator(cp: int) -> bool:
    return 0x1F1E6 <= cp <= 0x1F1FF


def _is_skin_tone_modifier(cp: int) -> bool:
    return 0x1F3FB <= cp <= 0x1F3FF


def _is_emoji_base(cp: int) -> bool:
    return (
        0x1F000 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or 0x2300 <= cp <= 0x23FF
        or cp in (0x2B50, 0x2B55, 0x203C, 0x2049, 0x2122, 0x2139)
    )


def _weight_plain_segment(seg: str) -> int:
    total = 0
    i = 0
    n = len(seg)
    while i < n:
        ch = seg[i]
        cp = ord(ch)
        # Skip standalone variation selectors & keycap combining mark attached to preceding glyph
        if cp in (0xFE0E, 0xFE0F, 0x20E3):
            i += 1
            continue
        # Regional indicator flag pair counts as a single emoji weight 2
        if _is_regional_indicator(cp) and i + 1 < n and _is_regional_indicator(ord(seg[i + 1])):
            total += 2
            i += 2
            continue
        # Emoji cluster with optional variation selector, skin tone, and ZWJ tail
        if _is_emoji_base(cp):
            total += 2
            i += 1
            while i < n:
                nxt_cp = ord(seg[i])
                if nxt_cp in (0xFE0E, 0xFE0F, 0x20E3) or _is_skin_tone_modifier(nxt_cp):
                    i += 1
                elif nxt_cp == 0x200D and i + 1 < n:
                    i += 2
                else:
                    break
            continue
        total += 1 if _is_x_weight_one(cp) else 2
        i += 1
    return total


def x_weighted_length(text: str) -> int:
    """Pure-Python X Weighted Length v3 counter (URLs=23, CJK/fullwidth/emoji=2, rest=1)."""
    src = str(text or "")
    if not src:
        return 0
    # Collect non-overlapping URL spans (explicit first, then bare domains)
    url_spans: list[tuple[int, int]] = []
    for m in _EXPLICIT_URL_RE.finditer(src):
        cleaned = _clean_url_match(m.group(0))
        if cleaned:
            url_spans.append((m.start(), m.start() + len(cleaned)))
    for m in _BARE_DOMAIN_RE.finditer(src):
        if any(not (m.end() <= s or m.start() >= e) for s, e in url_spans):
            continue
        cleaned = _clean_url_match(m.group(0))
        if cleaned:
            url_spans.append((m.start(), m.start() + len(cleaned)))
    url_spans.sort()

    total = 0
    cursor = 0
    for s, e in url_spans:
        if s > cursor:
            total += _weight_plain_segment(src[cursor:s])
        total += 23
        cursor = e
    if cursor < len(src):
        total += _weight_plain_segment(src[cursor:])
    return total


def extract_hashtags(text: str) -> list[str]:
    """Extract unique `#topic` / `#话题` tags without touching URL fragments or markdown headings."""
    src = str(text or "")
    if not src:
        return []
    # Strip explicit URLs first so `#section` URL fragments are not misclassified as hashtags
    url_stripped = _EXPLICIT_URL_RE.sub(" ", src)
    tags: list[str] = []
    seen: set[str] = set()
    for m in _HASHTAG_RE.finditer(url_stripped):
        tag = m.group(1).strip()
        if not tag or tag.isdigit():
            continue
        low = tag.lower()
        if low not in seen:
            seen.add(low)
            tags.append(tag)
    return tags


def split_topics_from_body(text: str) -> tuple[list[str], str]:
    """Decouple `#hashtags` from body copy for platforms with native tag fields (e.g. Bilibili)."""
    tags = extract_hashtags(text)
    if not tags:
        return [], str(text or "").strip()
    url_spans = [(m.start(), m.end()) for m in _EXPLICIT_URL_RE.finditer(str(text or ""))]

    def _keep_or_drop(match: re.Match[str]) -> str:
        if any(s <= match.start() < e for s, e in url_spans):
            return match.group(0)
        return ""

    cleaned = _HASHTAG_RE.sub(_keep_or_drop, str(text or ""))
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return tags, cleaned


def split_outlinks_to_self_reply(
    nodes: list[dict[str, Any]],
    *,
    delay_s: int = 60,
    delay_jitter_s: int = 15,
) -> dict[str, Any]:
    """Move `https?://` outlinks from root node (`seq=0`) into a `+60s` `delayed_self_reply` node."""
    cloned = [dict(n) for n in (nodes or [])]
    if not cloned:
        return {"changed": False, "removed_urls": [], "nodes": []}
    root = cloned[0]
    root_text = str(root.get("content_text") or "")
    urls = extract_urls(root_text, include_bare_domains=False)
    if not urls:
        return {"changed": False, "removed_urls": [], "nodes": cloned}

    new_root = root_text
    for u in urls:
        new_root = new_root.replace(u, "")
    # Clean dangling spacing/brackets/colons left behind on lines where URLs were stripped
    tidy_lines: list[str] = []
    for line in new_root.splitlines():
        ln = re.sub(r"[ \t]{2,}", " ", line).strip()
        ln = re.sub(r"[:：\-–—]\s*$", "", ln).strip()
        ln = re.sub(r"\(\s*\)", "", ln).strip()
        if ln:
            tidy_lines.append(ln)
    root["content_text"] = "\n".join(tidy_lines).strip()

    existing_reply_idx: int | None = None
    for idx in range(1, len(cloned)):
        if str(cloned[idx].get("node_kind") or "") in ("delayed_self_reply", "self_reply"):
            cloned[idx]["node_kind"] = "delayed_self_reply"
            existing_reply_idx = idx
            break

    if existing_reply_idx is not None:
        rep = cloned[existing_reply_idx]
        rep_text = str(rep.get("content_text") or "").strip()
        missing = [u for u in urls if u not in rep_text]
        if missing:
            rep["content_text"] = (f"{rep_text}\n" + "\n".join(missing)).strip() if rep_text else "\n".join(missing)
        if not int(rep.get("delay_s") or 0):
            rep["delay_s"] = max(1, int(delay_s))
        rep.setdefault("delay_jitter_s", int(delay_jitter_s))
    else:
        cloned.append({
            "seq_index": len(cloned),
            "node_kind": "delayed_self_reply",
            "reply_anchor": "root",
            "delay_s": max(1, int(delay_s)),
            "delay_jitter_s": max(0, int(delay_jitter_s)),
            "content_text": "Source:\n" + "\n".join(urls) if len(urls) == 1 else "Sources:\n" + "\n".join(urls),
            "media_paths": [],
        })

    for i, item in enumerate(cloned):
        item["seq_index"] = i
        if i == 0:
            item.setdefault("node_kind", "root")
            item.setdefault("reply_anchor", "none")
            item.setdefault("delay_s", 0)

    return {"changed": True, "removed_urls": urls, "nodes": cloned}


# ---------------------------------------------------------------------------
# DST-Safe Golden Time Slot Templates & Anti-Volley Resolver
# ---------------------------------------------------------------------------

def default_slot_rules_for_site(site: str, tz_id: str | None = None) -> dict[str, Any]:
    """Return built-in golden slot template (`x_us_east_growth` or `cn_evening_prime`)."""
    norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
    region = classify_platform_region(norm_site)
    if region == "CN":
        eff_tz = str(tz_id or "Asia/Shanghai").strip() or "Asia/Shanghai"
        rules: list[dict[str, Any]] = []
        for wd in range(7):
            for hr, mn in ((12, 15), (18, 30), (21, 0)):
                rules.append({
                    "weekday": wd,
                    "hour": hr,
                    "minute": mn,
                    "jitter_minutes": 15,
                    "enabled": True,
                    "timezone_id": eff_tz,
                    "site": norm_site,
                })
        return {"template": "cn_evening_prime", "timezone_id": eff_tz, "rules": rules}

    eff_tz = str(tz_id or "America/New_York").strip() or "America/New_York"
    rules = []
    # Monday: 12:30 / 19:15
    for hr, mn in ((12, 30), (19, 15)):
        rules.append({"weekday": 0, "hour": hr, "minute": mn, "jitter_minutes": 12, "enabled": True, "timezone_id": eff_tz, "site": norm_site})
    # Tue-Thu: 08:45 / 12:30 / 19:15
    for wd in (1, 2, 3):
        for hr, mn in ((8, 45), (12, 30), (19, 15)):
            rules.append({"weekday": wd, "hour": hr, "minute": mn, "jitter_minutes": 12, "enabled": True, "timezone_id": eff_tz, "site": norm_site})
    # Friday: 09:00 / 13:00
    for hr, mn in ((9, 0), (13, 0)):
        rules.append({"weekday": 4, "hour": hr, "minute": mn, "jitter_minutes": 12, "enabled": True, "timezone_id": eff_tz, "site": norm_site})
    # Sat-Sun: optional disabled 11:00
    for wd in (5, 6):
        rules.append({"weekday": wd, "hour": 11, "minute": 0, "jitter_minutes": 15, "enabled": False, "timezone_id": eff_tz, "site": norm_site})
    return {"template": "x_us_east_growth", "timezone_id": eff_tz, "rules": rules}


def _wall_clock_to_utc_dt(local_date: Any, hour: int, minute: int, tz: Any) -> datetime:
    """Convert `(date, hour, minute)` in `tz` to UTC-aware datetime safely across DST shifts.

    - Spring-forward nonexistent gap hour advances +60m onto valid local time.
    - Autumn fall-back overlap hour explicitly selects `fold=0` (first occurrence).
    """
    naive = datetime(local_date.year, local_date.month, local_date.day, int(hour), int(minute), 0)
    cand = naive.replace(tzinfo=tz, fold=0)
    if tz is timezone.utc:
        return cand
    roundtrip = cand.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None)
    if roundtrip != naive:
        cand = (naive + timedelta(minutes=60)).replace(tzinfo=tz, fold=0)
    return cand


def resolve_next_open_slots(
    store: Any,
    *,
    tenant_id: str = "default",
    profile: str,
    site: str,
    count: int = 10,
    min_lead_s: int = 120,
    min_site_gap_s: int = 180,
    horizon_days: int = 90,
    now_ts: float | None = None,
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    """Resolve the next `count` DST-correct open posting slots with `slot_key` locking and anti-volley gap."""
    norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
    want = max(1, min(100, int(count)))
    ts_now = time.time() if now_ts is None else float(now_ts)
    lead_s = max(0, int(min_lead_s))
    gap_s = max(0, int(min_site_gap_s))
    gen = rng if rng is not None else random.Random()

    rules = store.list_publish_slot_rules(tenant_id, profile=profile, enabled_only=True)
    if not rules:
        rules = store.list_publish_slot_rules(tenant_id, profile=f"__site__:{norm_site}", enabled_only=True)
    if not rules:
        roster = store.get_roster_account(tenant_id, profile) if hasattr(store, "get_roster_account") else None
        roster_tz = (roster or {}).get("timezone_id") or None
        tpl = default_slot_rules_for_site(norm_site, tz_id=roster_tz)
        rules = [
            {**r, "id": idx + 1}
            for idx, r in enumerate(tpl["rules"])
            if r.get("enabled", True)
        ]

    if not rules:
        return []

    active_groups = store.list_publish_groups(
        tenant_id,
        statuses=ACTIVE_SLOT_STATUSES,
        limit=500,
    )
    occupied_keys = {
        str(g.get("slot_key") or "")
        for g in active_groups
        if g.get("slot_key") and str(g.get("profile") or "") == str(profile)
    }
    site_busy_ts: list[float] = [
        float(g["scheduled_at_ts"])
        for g in active_groups
        if g.get("scheduled_at_ts") is not None
        and (normalize_site_domain(str(g.get("site") or "")) or str(g.get("site") or "").lower()) == norm_site
    ]

    # Pick primary timezone from first rule
    primary_tz, primary_tz_name = _resolve_tz(rules[0].get("timezone_id"))
    by_weekday: dict[int, list[dict[str, Any]]] = {}
    for r in rules:
        by_weekday.setdefault(int(r["weekday"]), []).append(r)
    for wd in by_weekday:
        by_weekday[wd].sort(key=lambda item: (int(item["hour"]), int(item["minute"]), int(item.get("id") or 0)))

    local_today = datetime.fromtimestamp(ts_now, tz=primary_tz).date()
    picked: list[dict[str, Any]] = []
    for day_off in range(max(1, int(horizon_days))):
        d_local = local_today + timedelta(days=day_off)
        day_rules = by_weekday.get(d_local.weekday())
        if not day_rules:
            continue
        for rule in day_rules:
            rule_tz, rule_tz_name = _resolve_tz(rule.get("timezone_id") or primary_tz_name)
            rule_id = rule.get("id") or f"{rule['hour']:02d}{rule['minute']:02d}"
            slot_key = f"{profile}:{d_local.isoformat()}:{rule_id}"
            if slot_key in occupied_keys:
                continue
            local_dt = _wall_clock_to_utc_dt(d_local, int(rule["hour"]), int(rule["minute"]), rule_tz)
            base_ts = local_dt.timestamp()
            if base_ts <= ts_now + lead_s:
                continue
            jitter_max_s = max(0.0, float(rule.get("jitter_minutes", 12) or 0) * 60.0)
            jitter_s = gen.triangular(-jitter_max_s, jitter_max_s, 0.0) if jitter_max_s > 0 else 0.0
            cand_ts = max(ts_now + lead_s, base_ts + jitter_s)

            # Anti-volley staggering across same-tenant same-site accounts
            if gap_s > 0:
                for _ in range(12):
                    conflict = next((b for b in site_busy_ts if abs(cand_ts - b) < gap_s), None)
                    if conflict is None:
                        break
                    push = gap_s + gen.uniform(30.0, 90.0)
                    cand_ts = max(ts_now + lead_s, conflict + push)

            eff_jitter = round(cand_ts - base_ts, 2)
            site_busy_ts.append(cand_ts)
            occupied_keys.add(slot_key)
            picked.append({
                "slot_key": slot_key,
                "rule_id": rule_id,
                "base_local_iso": local_dt.isoformat(),
                "base_utc_ts": round(base_ts, 2),
                "scheduled_at_ts": round(cand_ts, 2),
                "jitter_s": eff_jitter,
                "timezone_id": rule_tz_name,
            })
            if len(picked) >= want:
                return picked
    return picked


# ---------------------------------------------------------------------------
# Single-Choke Deterministic Preflight Guardrails
# ---------------------------------------------------------------------------

def _is_video_media(item: dict[str, Any]) -> bool:
    mime = str(item.get("mime_type") or item.get("mime") or "").lower()
    if mime.startswith("video/"):
        return True
    name = str(item.get("filename") or item.get("rel_path") or item.get("url") or "").lower()
    return name.endswith((".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv"))


def _is_gif_media(item: dict[str, Any]) -> bool:
    mime = str(item.get("mime_type") or item.get("mime") or "").lower()
    if mime == "image/gif":
        return True
    name = str(item.get("filename") or item.get("rel_path") or item.get("url") or "").lower()
    return name.endswith(".gif")


def _normalize_media_entry(item: Any) -> dict[str, Any]:
    if isinstance(item, dict):
        return dict(item)
    return {"rel_path": str(item), "filename": str(item)}


def _compute_daily_quota_preview(
    store: Any,
    *,
    tenant_id: str,
    profile: str,
    site: str,
    tz_id: str | None,
    now_ts: float,
) -> dict[str, Any]:
    roster = store.get_roster_account(tenant_id, profile) if hasattr(store, "get_roster_account") else None
    stage = str((roster or {}).get("warmup_tier") or "cold_start")
    limit = int((roster or {}).get("daily_post_limit") or _WARMUP_DEFAULT_POST_LIMITS.get(stage, 1))
    eff_tz, _ = _resolve_tz(tz_id or (roster or {}).get("timezone_id") or "UTC")
    local_now = datetime.fromtimestamp(now_ts, tz=eff_tz)
    day_start_ts = local_now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    used = 0
    if hasattr(store, "count_rate_events_since"):
        used = int(store.count_rate_events_since(tenant_id, profile, "post", day_start_ts, site=site))
    return {"used": used, "limit": limit, "stage": stage, "timezone_id": eff_tz.key if hasattr(eff_tz, "key") else "UTC"}


def preflight_publish_group(
    store: Any,
    *,
    tenant_id: str = "default",
    profile: str,
    site: str,
    title: str = "",
    nodes: list[dict[str, Any]],
    platform_settings: dict[str, Any] | None = None,
    auto_split_outlinks: bool = True,
    tz_id: str | None = None,
    daily_quota_preview: dict[str, Any] | None = None,
    scheduled_at_ts: float | None = None,
    now_ts: float | None = None,
    site_pack_registry: SitePackRegistry | None = None,
) -> dict[str, Any]:
    """Single-choke deterministic preflight returning `ReadinessReport` (0 LLM tokens, 0 containers)."""
    norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
    settings = dict(platform_settings or {})
    ts_now = time.time() if now_ts is None else float(now_ts)
    reg = site_pack_registry or SitePackRegistry()
    pack = reg.load_pack(norm_site) or {}
    guardrails = pack.get("guardrails") if isinstance(pack.get("guardrails"), dict) else {}

    hard_blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    node_metrics: list[dict[str, Any]] = []
    auto_split_preview: dict[str, Any] | None = None

    def _block(seq: int, code: str, message: str, **extra: Any) -> None:
        hard_blockers.append({"node_seq": seq, "code": code, "message": message, **extra})

    def _warn(seq: int, code: str, message: str, **extra: Any) -> None:
        warnings.append({"node_seq": seq, "code": code, "message": message, **extra})

    if not nodes:
        _block(0, "empty_nodes", "至少需要 1 个发布节点（主帖）")

    lang_ok = "pass"
    stray_ok = "pass"
    leaks_ok = "pass"
    spam_ok = "pass"
    video_lock_ok = "pass"

    post_type = str(settings.get("post_type") or "post").strip().lower()
    is_premium = bool(settings.get("is_premium")) or post_type in ("long", "premium")
    is_article = post_type == "article"
    strict_en = bool(settings.get("strict_en")) or str(settings.get("expected_lang") or "").lower() == "en"
    enforce_main_outlink_block = bool(settings.get("block_main_post_outlink"))

    # Platform-level title & settings checks
    t_str = str(title or "").strip()
    if norm_site == "xiaohongshu.com":
        max_t = int(guardrails.get("max_title_len", 20))
        if len(t_str) < 1 or len(t_str) > max_t:
            _block(0, "xhs_title_length", f"小红书标题须为 1–{max_t} 字（当前 {len(t_str)}）", measured=len(t_str), limit=max_t)
    elif norm_site == "douyin.com":
        has_img_root = any(not _is_video_media(_normalize_media_entry(m)) for m in ((nodes[0].get("media_paths") or nodes[0].get("media") or []) if nodes else []))
        max_t = int(guardrails.get("max_note_title_len", 20) if has_img_root else guardrails.get("max_video_title_len", 30))
        if len(t_str) > max_t:
            _block(0, "douyin_title_length", f"抖音标题上限 {max_t} 字（当前 {len(t_str)}）", measured=len(t_str), limit=max_t)
    elif norm_site == "channels.weixin.qq.com":
        st_val = str(settings.get("short_title") or t_str).strip()
        min_st = int(guardrails.get("short_title_min_len", 6))
        max_st = int(guardrails.get("short_title_max_len", 16))
        if len(st_val) < min_st or len(st_val) > max_st:
            _block(0, "weixin_short_title_length", f"视频号短标题须为 {min_st}–{max_st} 字（当前 {len(st_val)}）", measured=len(st_val), limit=max_st)
        elif not (7 <= len(st_val) <= 15):
            _warn(0, "weixin_short_title_golden_range", f"视频号短标题黄金长度为 7–15 字（当前 {len(st_val)}）")
        bad_chars = [
            ch for ch in st_val
            if not (ch.isalnum() or "\u4e00" <= ch <= "\u9fff" or ch in _WEIXIN_SHORT_TITLE_ALLOWED_PUNCT or ch == " ")
        ]
        if bad_chars:
            _block(0, "weixin_short_title_chars", f"视频号短标题含不支持字符：{''.join(sorted(set(bad_chars)))[:12]}")
        _warn(0, "weixin_dual_cover_hint", "视频号建议准备横版 4:3 与竖版 3:4 双封面")
    elif norm_site == "bilibili.com":
        max_t = int(guardrails.get("max_title_len", 80))
        if len(t_str) > max_t:
            _block(0, "bilibili_title_length", f"B 站标题上限 {max_t} 字（当前 {len(t_str)}）", measured=len(t_str), limit=max_t)
        raw_tags = settings.get("tags") or []
        if isinstance(raw_tags, str):
            raw_tags = [x.strip() for x in raw_tags.split(",") if x.strip()]
        tags_list = [str(x).strip() for x in raw_tags if str(x).strip()]
        if len(tags_list) > int(guardrails.get("max_tags", 10)):
            _block(0, "bilibili_tags_count", f"B 站标签最多 {guardrails.get('max_tags', 10)} 个（当前 {len(tags_list)}）")
        total_tag_len = sum(len(x) for x in tags_list)
        if total_tag_len > int(guardrails.get("max_tags_total_len", 199)):
            _block(0, "bilibili_tags_length", f"B 站标签总长上限 199 字符（当前 {total_tag_len}）")
    elif norm_site == "youtube.com":
        raw_tags = settings.get("tags") or []
        tag_str = ",".join(str(x).strip() for x in raw_tags if str(x).strip()) if isinstance(raw_tags, list) else str(raw_tags or "")
        if len(tag_str) > int(guardrails.get("tags_max_chars", 500)):
            _block(0, "youtube_tags_length", f"YouTube 标签总长上限 500 字符（当前 {len(tag_str)}）")
        if not settings.get("youtube_api_audited"):
            _warn(
                0,
                "youtube_unaudited_api_private_lock",
                "未经 Google 合规审计的 YouTube Data API 会强制锁定视频为 private，建议保持 publisher_mode=browser",
                recommended_publisher_mode="browser",
            )
    elif norm_site == "reddit.com":
        sub = str(settings.get("subreddit") or "").strip().lstrip("/").removeprefix("r/").strip()
        if not sub:
            _block(0, "reddit_subreddit_required", "Reddit 发布必须指定 subreddit")
        if not t_str or len(t_str) > 300:
            _block(0, "reddit_title_length", f"Reddit 标题须为 1–300 字符（当前 {len(t_str)}）")
        rules_txt = str(settings.get("community_rules_text") or "")
        if rules_txt:
            promo = evaluate_promo_policy(rules_txt, site="reddit.com")
            if not promo.get("promo_allowed", True):
                _warn(0, "reddit_anti_promo_policy", f"目标版块禁硬广：{', '.join(promo.get('matched_rules') or [])}")

    # Schedule lead checks
    if scheduled_at_ts is not None:
        lead_h = (float(scheduled_at_ts) - ts_now) / 3600.0
        min_h = float(guardrails.get("min_schedule_lead_hours") or 0)
        if min_h > 0 and lead_h < min_h:
            _warn(0, "schedule_lead_too_short", f"{norm_site} 定时发布建议提前 >={int(min_h)} 小时（当前 {lead_h:.1f}h）")
        if norm_site == "tiktok.com":
            dt_m = datetime.fromtimestamp(float(scheduled_at_ts), tz=timezone.utc).minute
            if dt_m % 5 != 0:
                _warn(0, "tiktok_schedule_5m_rounding", "TikTok 定时发布分钟数需按 5 分钟档位取整")

    # Per-node checks
    for idx, node in enumerate(nodes):
        seq = int(node.get("seq_index", idx))
        text = str(node.get("content_text") or "")
        stripped = text.strip()
        raw_media = node.get("media_paths") if "media_paths" in node else node.get("media")
        media = [_normalize_media_entry(m) for m in (raw_media or [])]
        videos = [m for m in media if _is_video_media(m)]
        gifs = [m for m in media if _is_gif_media(m)]
        images = [m for m in media if not _is_video_media(m) and not _is_gif_media(m)]
        kind = str(node.get("node_kind") or ("root" if seq == 0 else "thread_part"))

        if not stripped and not media:
            _block(seq, "empty_node", f"节点 #{seq} 正文与媒体不能同时为空")
            stray_ok = "fail"

        # Layer 1 hygiene checks
        if _SECRET_LEAK_RE.search(stripped):
            _block(seq, "secret_leak_detected", f"节点 #{seq} 疑似包含 API 密钥或私钥，已阻断")
            leaks_ok = "fail"

        # Unresolved placeholders (allow deferred root/parent release_url on child nodes)
        for m_ph in _ANY_PLACEHOLDER_RE.finditer(stripped):
            token = m_ph.group(0)
            if seq > 0 and _DEFERRED_PLACEHOLDER_RE.fullmatch(token):
                continue
            _block(seq, "unresolved_placeholder", f"节点 #{seq} 含未替换模板占位符 {token}")
            stray_ok = "fail"

        if strict_en and _CHINESE_CHAR_RE.search(stripped):
            _warn(seq, "language_purity_mixed_cjk", f"节点 #{seq} 在纯英文模式下检测到中文字符")
            lang_ok = "warn"

        if _AI_SLOP_RE.search(stripped):
            _warn(seq, "ai_slop_phrase", f"节点 #{seq} 命中高频 AI 套话表达，建议改为口语化实证句式")

        if stripped and not media and len(stripped) == 1 and not stripped.isalnum():
            _block(seq, "stray_fragment", f"节点 #{seq} 疑似残余标点碎片：{stripped!r}")
            stray_ok = "fail"

        # Media constraints & same-platform SHA-256 lock + use_count guard
        for m in media:
            sha = str(m.get("sha256") or "").strip().lower()
            if sha and hasattr(store, "check_same_platform_video_used"):
                dup = store.check_same_platform_video_used(tenant_id, norm_site, sha, exclude_profile=profile)
                if dup is not None:
                    _block(
                        seq,
                        "same_platform_video_duplicate",
                        f"同平台原片 SHA-256 已被账号 {dup.get('profile')} 使用，禁止撞库复用",
                        sha256=sha[:12],
                    )
                    video_lock_ok = "fail"
            mid = str(m.get("media_id") or "").strip()
            if mid and hasattr(store, "get_media_asset"):
                asset = store.get_media_asset(mid, tenant_id=tenant_id)
                if asset and asset.get("max_use_count") is not None:
                    if int(asset.get("use_count") or 0) >= int(asset["max_use_count"]):
                        _block(
                            seq,
                            "media_max_use_exceeded",
                            f"素材 {asset.get('filename') or mid} 已达复用上限 ({asset['use_count']}/{asset['max_use_count']})",
                        )
                        video_lock_ok = "fail"

        # Platform-specific node limits
        unit = "chars"
        measured_len = len(text)
        limit_len = 1000
        media_limit = 4
        aspect_ok = True

        if norm_site == "x.com":
            unit = "x_weighted_v3"
            measured_len = x_weighted_length(text)
            limit_len = 100000 if is_article else (4000 if is_premium else int(guardrails.get("max_body_len", 280)))
            media_limit = 4
            if measured_len > limit_len:
                _block(
                    seq,
                    "x_weighted_length_exceeded",
                    f"X 节点 #{seq} 加权长度 {measured_len}/{limit_len}（URL 计 23，中日韩/Emoji 计 2）",
                    measured=measured_len,
                    limit=limit_len,
                )
            if (videos or gifs) and images:
                _block(seq, "x_mixed_media_forbidden", f"X 节点 #{seq} 严禁图片与视频/GIF 混装")
            if len(videos) > 1 or len(gifs) > 1:
                _block(seq, "x_video_count_exceeded", f"X 节点 #{seq} 最多 1 个视频或 GIF")
            if len(images) > 4:
                _block(seq, "x_image_count_exceeded", f"X 节点 #{seq} 最多 4 张图片")
            for im in images:
                w, h = float(im.get("width") or 0), float(im.get("height") or 0)
                if w > 0 and h > 0:
                    ratio = w / h
                    if ratio < 0.75 or ratio > 2.0:
                        aspect_ok = False
                        _warn(seq, "x_image_aspect_crop_warning", f"图片比例 {ratio:.2f} 超出 X 推荐免裁切窗 3:4–2:1")
            for vd in videos:
                w, h = float(vd.get("width") or 0), float(vd.get("height") or 0)
                dur = float(vd.get("duration_s") or 0)
                if w > 0 and h > 0:
                    ratio = w / h
                    if ratio < 1.0 / 3.0 or ratio > 3.0:
                        aspect_ok = False
                        _block(seq, "x_video_aspect_invalid", f"视频比例 {ratio:.2f} 超出 X 允许窗 1:3–3:1")
                if dur > 140.0:
                    _block(seq, "x_video_duration_exceeded", f"视频时长 {dur:.1f}s 超过 X 140s 上限")

            if seq == 0 and not is_article:
                root_urls = extract_urls(text, include_bare_domains=False)
                if root_urls:
                    if auto_split_outlinks:
                        auto_split_preview = split_outlinks_to_self_reply(nodes, delay_s=int(guardrails.get("self_reply_delay_s", 60)))
                    msg = "X 主帖含外链会导致 50%–90% 曝光腰斩，建议一键移入 +60s 溯源首评"
                    if enforce_main_outlink_block and not settings.get("acknowledge_outlink_warning"):
                        _block(
                            seq,
                            "main_post_outlink_blocked",
                            msg,
                            detected_urls=root_urls,
                            auto_fix_action="move_url_to_delayed_self_reply",
                            suggested_delay_s=60,
                        )
                    else:
                        _warn(
                            seq,
                            "main_post_outlink_reach_penalty",
                            msg,
                            detected_urls=root_urls,
                            auto_fix_action="move_url_to_delayed_self_reply",
                            suggested_delay_s=60,
                        )
            tags = extract_hashtags(text)
            if len(tags) >= 5:
                _block(seq, "x_hashtag_stuffing", f"X 节点 #{seq} 含 {len(tags)} 个话题标签，触发垃圾堆砌拦截")
                spam_ok = "fail"
            elif len(tags) >= 2:
                _warn(seq, "x_hashtag_limit_hint", f"X 节点 #{seq} 含 {len(tags)} 个话题，建议 <=1 个防降权")
            cashtags = _CASHTAG_RE.findall(text)
            if len(cashtags) > 1:
                _warn(seq, "x_cashtag_limit_hint", f"X 节点 #{seq} 含 {len(cashtags)} 个 Cashtag，建议 <=1 个")

        elif norm_site == "xiaohongshu.com":
            limit_len = int(guardrails.get("max_body_len", 1000))
            media_limit = int(guardrails.get("max_images", 18))
            if measured_len > limit_len:
                _block(seq, "xhs_body_length", f"小红书正文上限 {limit_len} 字（当前 {measured_len}）", measured=measured_len, limit=limit_len)
            if seq == 0 and not media:
                _block(seq, "xhs_media_required", "小红书主帖必须包含至少 1 张图片或 1 个视频")
            if len(images) > media_limit:
                _block(seq, "xhs_image_count", f"小红书最多 {media_limit} 张图（当前 {len(images)}）")
            if extract_urls(text) or _CN_DIVERSION_RE.search(text):
                _block(seq, "cn_diversion_or_outlink_forbidden", f"小红书节点 #{seq} 严禁包含外链或微信号导流")
            if len(extract_hashtags(text)) > int(guardrails.get("max_hashtags", 10)):
                _block(seq, "xhs_hashtag_limit", "小红书话题数量上限 10 个")

        elif norm_site == "douyin.com":
            limit_len = int(guardrails.get("max_body_len", 1000))
            media_limit = int(guardrails.get("max_note_images", 35))
            if measured_len > limit_len:
                _block(seq, "douyin_body_length", f"抖音正文上限 {limit_len} 字（当前 {measured_len}）", measured=measured_len, limit=limit_len)
            if seq == 0 and not media:
                _block(seq, "douyin_media_required", "抖音作品必须包含视频或图文")
            if videos and images:
                _block(seq, "douyin_mixed_media_forbidden", "抖音严禁视频与图片混传")
            if len(images) > media_limit:
                _block(seq, "douyin_image_count", f"抖音图文最多 {media_limit} 张（当前 {len(images)}）")
            if extract_urls(text) or _CN_DIVERSION_RE.search(text):
                _block(seq, "cn_diversion_or_outlink_forbidden", f"抖音节点 #{seq} 严禁包含站外导流链接或联系方式")

        elif norm_site == "channels.weixin.qq.com":
            limit_len = int(guardrails.get("max_body_len", 1000))
            media_limit = 1
            if measured_len > limit_len:
                _block(seq, "weixin_body_length", f"视频号正文上限 {limit_len} 字（当前 {measured_len}）")
            if seq == 0 and not videos:
                _block(seq, "weixin_video_required", "视频号主帖必须包含 1 个原生视频")
            if extract_urls(text) or _CN_DIVERSION_RE.search(text):
                _block(seq, "cn_diversion_or_outlink_forbidden", f"视频号节点 #{seq} 严禁包含站外外链或导流词")

        elif norm_site == "bilibili.com":
            limit_len = int(guardrails.get("max_body_len", 249))
            media_limit = 1
            if measured_len > limit_len:
                _warn(seq, "bilibili_body_length", f"B 站简介建议 <={limit_len} 字（当前 {measured_len}）")
            if seq == 0 and not videos:
                _block(seq, "bilibili_video_required", "B 站视频稿件必须包含视频文件")

        elif norm_site == "tiktok.com":
            limit_len = int(guardrails.get("max_body_len", 2200))
            media_limit = 1
            if measured_len > limit_len:
                _block(seq, "tiktok_body_length", f"TikTok 文案上限 {limit_len} 字符（当前 {measured_len}）")
            if seq == 0 and not media:
                _block(seq, "tiktok_media_required", "TikTok 主帖必须包含视频或图片")

        elif norm_site == "youtube.com":
            limit_len = int(guardrails.get("max_body_len", 5000))
            media_limit = 1
            if measured_len > limit_len:
                _block(seq, "youtube_body_length", f"YouTube 描述上限 {limit_len} 字符（当前 {measured_len}）")
            if seq == 0 and not videos:
                _block(seq, "youtube_video_required", "YouTube 主帖必须包含视频")

        elif norm_site == "kuaishou.com":
            limit_len = int(guardrails.get("max_body_len", 500))
            media_limit = 1
            if measured_len > limit_len:
                _block(seq, "kuaishou_body_length", f"快手正文上限 {limit_len} 字（当前 {measured_len}）")
            if len(extract_hashtags(text)) > int(guardrails.get("max_hashtags", 3)):
                _block(seq, "kuaishou_hashtag_limit", "快手最多 3 个话题")
            if seq == 0 and not media:
                _block(seq, "kuaishou_media_required", "快手主帖必须包含视频或图片")
            if extract_urls(text) or _CN_DIVERSION_RE.search(text):
                _block(seq, "cn_diversion_or_outlink_forbidden", f"快手节点 #{seq} 严禁包含外链或导流词")

        elif norm_site == "linkedin.com":
            limit_len = 3000 if seq == 0 else 1250
            media_limit = 9 if seq == 0 else 0
            if measured_len > limit_len:
                _block(seq, "linkedin_body_length", f"LinkedIn 节点 #{seq} 上限 {limit_len} 字符（当前 {measured_len}）")
            if seq > 0 and media:
                _block(seq, "linkedin_reply_media_forbidden", "LinkedIn 首评不支持带图或视频，请保持纯文本")
            if seq == 0 and extract_urls(text):
                _warn(seq, "linkedin_outlink_hint", "LinkedIn 主帖含外链可能降低自然触达，建议移入 +60s 首评")

        elif norm_site == "reddit.com":
            limit_len = 10000
            media_limit = 1
            if measured_len > limit_len:
                _block(seq, "reddit_body_length", f"Reddit 节点 #{seq} 超出安全上限 {limit_len} 字符")

        node_metrics.append({
            "seq_index": seq,
            "node_kind": kind,
            "unit": unit,
            "length": measured_len,
            "limit": limit_len,
            "media_count": len(media),
            "media_limit": media_limit,
            "aspect_ok": aspect_ok,
        })

    quota_info = (
        dict(daily_quota_preview)
        if daily_quota_preview is not None
        else _compute_daily_quota_preview(
            store,
            tenant_id=tenant_id,
            profile=profile,
            site=norm_site,
            tz_id=tz_id,
            now_ts=ts_now,
        )
    )
    if int(quota_info.get("limit", 1)) > 0 and int(quota_info.get("used", 0)) >= int(quota_info["limit"]):
        _warn(
            0,
            "daily_post_quota_reached",
            f"账号 {profile} 今日主帖配额已达 {quota_info['used']}/{quota_info['limit']}（{quota_info.get('stage', 'cold_start')}）",
        )

    return {
        "publishable": len(hard_blockers) == 0,
        "site": norm_site,
        "profile": profile,
        "hard_blockers": hard_blockers,
        "warnings": warnings,
        "node_metrics": node_metrics,
        "policy_checks": {
            "language_purity": lang_ok,
            "zero_stray_fragment": stray_ok,
            "zero_leaks": leaks_ok,
            "anti_spam_banlist": spam_ok,
            "same_platform_video_lock": video_lock_ok,
            "daily_velocity_quota": quota_info,
        },
        "auto_split_preview": auto_split_preview,
    }


# ---------------------------------------------------------------------------
# Route Resolution, Task Goal Compiler & Zero-Double-Post Execution
# ---------------------------------------------------------------------------

def resolve_publisher_route(
    store: Any,
    *,
    tenant_id: str,
    profile: str,
    site: str,
    group_route: str = "auto",
    has_oauth_token: bool = False,
    youtube_audited: bool = False,
) -> str:
    """Select `'direct_api'` or `'browser'`, guaranteeing CN walled gardens and unaudited YouTube use `'browser'`."""
    norm_site = normalize_site_domain(site) or str(site or "").strip().lower()
    if classify_platform_region(norm_site) == "CN":
        return "browser"
    if norm_site not in GLOBAL_API_CAPABLE_SITES:
        return "browser"
    roster = store.get_roster_account(tenant_id, profile) if hasattr(store, "get_roster_account") else None
    acct_mode = str((roster or {}).get("publisher_mode") or "auto").strip().lower()

    eff_req = str(group_route or "auto").strip().lower()
    if eff_req == "browser" or acct_mode == "browser":
        return "browser"
    if norm_site == "youtube.com" and not youtube_audited and eff_req == "auto":
        # Unaudited Google Data API OAuth apps force all uploads to `private`.
        return "browser"
    if has_oauth_token:
        return "direct_api"
    return "browser"


def _render_deferred_placeholders(
    text: str,
    *,
    parent_release_url: str = "",
    root_release_url: str = "",
) -> str:
    out = str(text or "")
    eff_parent = parent_release_url or root_release_url
    eff_root = root_release_url or parent_release_url
    if eff_parent:
        out = re.sub(r"\{\{\s*parent\.release_url\s*\}\}", eff_parent, out)
    if eff_root:
        out = re.sub(r"\{\{\s*root\.release_url\s*\}\}", eff_root, out)
    return out


def build_publish_node_task_goal(
    group: dict[str, Any],
    node: dict[str, Any],
    parent_release_url: str = "",
    root_release_url: str = "",
    *,
    site_pack_registry: SitePackRegistry | None = None,
) -> dict[str, Any]:
    """Compile a deterministic browser execution goal & `params_json` for one `publish_nodes` item."""
    norm_site = normalize_site_domain(str(group.get("site") or "")) or str(group.get("site") or "").strip().lower()
    reg = site_pack_registry or SitePackRegistry()
    pack = reg.load_pack(norm_site) or {}
    guardrails = pack.get("guardrails") if isinstance(pack.get("guardrails"), dict) else {}

    seq = int(node.get("seq_index") or 0)
    raw_kind = str(node.get("node_kind") or ("root" if seq == 0 else "thread_part")).strip()
    node_kind = "delayed_self_reply" if raw_kind == "self_reply" else raw_kind
    rendered = _render_deferred_placeholders(
        str(node.get("content_text") or ""),
        parent_release_url=parent_release_url,
        root_release_url=root_release_url,
    )
    topics: list[str] = list(group.get("topics") or [])
    if guardrails.get("native_topic_field"):
        found_tags, rendered = split_topics_from_body(rendered)
        for t in found_tags:
            if t not in topics:
                topics.append(t)

    home_url = str(guardrails.get("home_url") or f"https://{norm_site}")
    if seq > 0 and parent_release_url:
        start_url = str(parent_release_url).strip()
    elif seq > 0 and root_release_url:
        start_url = str(root_release_url).strip()
    else:
        start_url = home_url

    media_paths = list(node.get("media_paths") or [])
    title = str(group.get("title") or "").strip()
    delay_s = int(node.get("delay_s") or 0)
    delay_mode = "warm_reuse" if (seq > 0 and delay_s <= WARM_LEASE_DELAY_THRESHOLD_S) else ("cold_wake" if seq > 0 else "root")

    if seq > 0 and node_kind in ("delayed_self_reply", "self_reply", "thread_part"):
        goal = (
            f"Open {start_url} on {norm_site}. Reply directly to that post with this exact text: "
            f"{json.dumps(rendered, ensure_ascii=False)}. Submit once (max_attempts=1), verify it is posted, "
            f"copy the live permalink URL via clipboard and return release_url."
        )
    else:
        title_clause = f" Title: {json.dumps(title, ensure_ascii=False)}." if title else ""
        media_clause = f" Attach {len(media_paths)} prepared media file(s)." if media_paths else ""
        topics_clause = f" Add native tags: {', '.join(topics)}." if (topics and guardrails.get("native_topic_field")) else ""
        goal = (
            f"On {norm_site}, publish one post.{title_clause}{media_clause}{topics_clause} "
            f"Exact copy: {json.dumps(rendered, ensure_ascii=False)}. "
            f"Submit once (max_attempts=1); never double-post. After publishing, copy the real post URL via clipboard "
            f"and return it in release_url."
        )

    task_params = {
        "publish_group_id": str(group.get("group_id") or ""),
        "publish_node_id": str(node.get("node_id") or ""),
        "seq_index": seq,
        "node_kind": node_kind,
        "reply_anchor": str(node.get("reply_anchor") or ("none" if seq == 0 else "root")),
        "start_url": start_url,
        "exact_copy": rendered,
        "title": title,
        "topics": topics,
        "media_paths": media_paths,
        "parent_release_url": str(parent_release_url or ""),
        "root_release_url": str(root_release_url or ""),
        "content_fingerprint": str(node.get("content_fingerprint") or ""),
        "armed_at_ts": node.get("armed_at_ts"),
        "max_attempts": 1,  # Zero-Double-Post Law #1
        "delay_mode": delay_mode,
        "playbook_intent_sig": f"pub:{norm_site}:{node_kind}:m{1 if media_paths else 0}",
        "platform_settings": dict(group.get("platform_settings") or {}),
    }
    return {
        "goal": goal,
        "start_url": start_url,
        "rendered_text": rendered,
        "topics": topics,
        "delay_mode": delay_mode,
        "task_params": task_params,
    }


def enqueue_node_verification_jobs(
    store: Any,
    *,
    tenant_id: str,
    interaction_id: int,
    profile: str,
    site: str,
    target_url: str = "",
    publish_group_id: str = "",
    publish_node_id: str = "",
    role: str = "follower",
    published_ts: float | None = None,
    inline_t0_completed: bool = False,
) -> list[dict[str, Any]]:
    """Schedule verification jobs via `media_router.plan_verification_schedule`."""
    sched = plan_verification_schedule(site, role=role, published_ts=published_ts)
    created: list[dict[str, Any]] = []
    for chk in sched.get("checks") or []:
        stage_str = str(chk["stage"])
        job = store.enqueue_verification_job(
            tenant_id=tenant_id,
            interaction_id=int(interaction_id),
            publish_group_id=publish_group_id,
            publish_node_id=publish_node_id,
            profile=profile,
            site=site,
            target_url=target_url,
            stage=stage_str,
            mode=str(chk.get("mode") or "creator_manage_ocr"),
            due_ts=float(chk["run_at"]),
        )
        if inline_t0_completed and stage_str == "T+0_inline" and hasattr(store, "finish_verification_job"):
            done_job = store.finish_verification_job(
                job["id"],
                tenant_id=tenant_id,
                status="done",
                result={"mode": "inline_at_publish"},
            )
            if done_job is not None:
                job = done_job
        created.append(job)
    return created


def _extract_release_info(payload: Any, site: str) -> tuple[str, str]:
    """Extract `(release_id, release_url)` from task result or DirectPlatformPublisher response."""
    if isinstance(payload, str):
        raw_s = payload.strip()
        if not raw_s:
            return "", ""
        if raw_s.startswith("{"):
            try:
                parsed = json.loads(raw_s)
                if isinstance(parsed, dict):
                    payload = parsed
            except Exception:  # noqa: BLE001
                pass
        if isinstance(payload, str):
            urls = extract_urls(raw_s, include_bare_domains=False)
            return "", urls[0] if urls else ""

    if not isinstance(payload, dict):
        return "", ""
    rel_id = str(payload.get("release_id") or payload.get("post_id") or payload.get("id") or "")
    rel_url = str(
        payload.get("release_url")
        or payload.get("url")
        or payload.get("permalink")
        or payload.get("target_url")
        or ""
    )
    resp = payload.get("response")
    if isinstance(resp, dict):
        data = resp.get("data") if isinstance(resp.get("data"), dict) else resp
        if not rel_id:
            rel_id = str(data.get("id") or data.get("publish_id") or data.get("urn") or "")
        if not rel_url:
            rel_url = str(
                data.get("url")
                or data.get("release_url")
                or data.get("permalink")
                or data.get("target_url")
                or ""
            )
            if not rel_url and rel_id and normalize_site_domain(site) == "x.com":
                rel_url = f"https://x.com/i/web/status/{rel_id}"
    if not rel_url:
        nested = payload.get("result")
        if nested is not None and nested is not payload:
            sub_id, sub_url = _extract_release_info(nested, site)
            if not rel_id and sub_id:
                rel_id = sub_id
            if sub_url:
                rel_url = sub_url
    if not rel_url:
        for ck in ("clipboard_url", "clipboard"):
            cv = str(payload.get(ck) or "").strip()
            if cv.startswith(("http://", "https://")):
                rel_url = cv
                break
    if rel_url and not rel_url.strip().startswith(("http://", "https://")):
        urls = extract_urls(rel_url, include_bare_domains=False)
        if urls:
            rel_url = urls[0]
    return rel_id.strip(), rel_url.strip()


def _record_published_node_telemetry(
    store: Any,
    group: dict[str, Any],
    node: dict[str, Any],
    *,
    release_id: str,
    release_url: str,
    task_id: int | None,
    published_ts: float,
    next_delay_jitter_s: float = 0.0,
    inline_t0_completed: bool = False,
) -> dict[str, Any]:
    tid = str(group.get("tenant_id") or "default")
    gid = str(group["group_id"])
    nid = str(node["node_id"])
    norm_site = normalize_site_domain(str(group.get("site") or "")) or str(group.get("site") or "").lower()
    seq = int(node.get("seq_index") or 0)

    parent_interaction_id: int | None = None
    if seq > 0:
        for pn in (group.get("nodes") or []):
            if pn.get("node_id") == node.get("parent_node_id") and pn.get("interaction_id"):
                parent_interaction_id = int(pn["interaction_id"])
                break

    first_sha = ""
    for m in (node.get("media_paths") or []):
        if isinstance(m, dict) and m.get("sha256"):
            first_sha = str(m["sha256"]).lower()
            break

    interaction_id = store.record_interaction(
        tenant_id=tid,
        profile=str(group["profile"]),
        site=norm_site,
        action_kind="post" if seq == 0 else "reply",
        target_key=release_url or f"node:{nid}",
        target_url=release_url,
        reply_text=str(node.get("content_text") or "")[:1000],
        task_id=task_id,
        post_group_id=gid,
        publish_group_id=gid,
        publish_node_id=nid,
        parent_id=parent_interaction_id,
        delay_s=int(node.get("delay_s") or 0),
        live_status="published",
        media_sha256=first_sha,
        verify_stage="T+0_done" if inline_t0_completed else "T+0_pending",
    )
    if hasattr(store, "record_rate_event"):
        store.record_rate_event(
            tenant_id=tid,
            profile=str(group["profile"]),
            site=norm_site,
            action_kind="post" if seq == 0 else "reply",
            target_key=release_url or f"node:{nid}",
            task_id=task_id,
            created_ts=published_ts,
        )
    updated_node = store.complete_publish_node(
        nid,
        tenant_id=tid,
        release_id=release_id,
        release_url=release_url,
        interaction_id=interaction_id,
        published_at_ts=published_ts,
        next_delay_jitter_s=next_delay_jitter_s,
    )
    # Schedule verification jobs on root posts (and optionally replies)
    if seq == 0:
        role = str((group.get("platform_settings") or {}).get("verify_role") or "follower")
        enqueue_node_verification_jobs(
            store,
            tenant_id=tid,
            interaction_id=interaction_id,
            profile=str(group["profile"]),
            site=norm_site,
            target_url=release_url,
            publish_group_id=gid,
            publish_node_id=nid,
            role=role,
            published_ts=published_ts,
            inline_t0_completed=inline_t0_completed,
        )
    return updated_node or node


def _reconcile_inflight_nodes(engine: Any, store: Any, ts_now: float) -> list[dict[str, Any]]:
    reconciled: list[dict[str, Any]] = []
    # Query nodes currently bound to a browser task in `armed` / `publishing` / `awaiting_rescue`
    with store._read_ctx() as rc:
        rows = rc.execute(
            "SELECT * FROM publish_nodes WHERE status IN ('armed','publishing','awaiting_rescue') "
            "AND task_id IS NOT NULL ORDER BY updated_at ASC LIMIT 100"
        ).fetchall()
    nodes = [store._hydrate_publish_node(r) for r in rows]
    for node in nodes:
        tid = str(node["tenant_id"])
        gid = str(node["group_id"])
        nid = str(node["node_id"])
        task_id = int(node["task_id"])
        task = store.get(task_id, tenant_id=tid)
        if not task:
            continue
        t_status = str(task.get("status") or "")
        if t_status == "waiting_rescue":
            if node["status"] != "awaiting_rescue":
                store.fail_publish_node(
                    nid,
                    tenant_id=tid,
                    status="awaiting_rescue",
                    error_kind="captcha_rescue",
                    error_message="awaiting_human_rescue",
                )
            continue
        if t_status == "done":
            group = store.get_publish_group(gid, tenant_id=tid)
            if not group:
                continue
            rel_id, rel_url = _extract_release_info(task.get("result"), str(group["site"]))
            # Compute delay jitter for next child respecting <=45s warm reuse threshold
            jitter = 0.0
            nxt_nodes = [n for n in group["nodes"] if int(n["seq_index"]) > int(node["seq_index"])]
            if nxt_nodes:
                nd = int(nxt_nodes[0].get("delay_s") or 0)
                nj = float(nxt_nodes[0].get("delay_jitter_s") or 0)
                if nd > WARM_LEASE_DELAY_THRESHOLD_S and nj > 0:
                    jitter = random.uniform(-nj, nj)
            task_res = task.get("result")
            t0_verified = bool(isinstance(task_res, dict) and task_res.get("t0_verified"))
            _record_published_node_telemetry(
                store,
                group,
                node,
                release_id=rel_id,
                release_url=rel_url,
                task_id=task_id,
                published_ts=ts_now,
                next_delay_jitter_s=jitter,
                inline_t0_completed=t0_verified,
            )
            store.append_publish_attempt(
                tenant_id=tid,
                group_id=gid,
                node_id=nid,
                attempt_no=int(node.get("attempts") or 1),
                route="browser",
                task_id=task_id,
                outcome="published",
            )
            reconciled.append({"node_id": nid, "group_id": gid, "status": "published", "release_url": rel_url})
            continue
        if t_status in ("failed", "blocked", "denied", "cancelled"):
            report_str = str(task.get("report") or "")
            steps = store.list_steps(task_id) if hasattr(store, "list_steps") else []
            had_click = _has_submit_like_step(steps)
            ambiguous = bool(
                node.get("armed_at_ts")
                and (
                    had_click
                    or any(tok in report_str.lower() for tok in ("timeout", "crash", "unknown", "unconfirmed", "oom", "stale", "disconnected"))
                )
            )
            # Zero-Double-Post Law #3: never blind auto-retry after potential irreversible submit!
            new_st = "unconfirmed" if ambiguous else "failed"
            err_kind = "timeout_unconfirmed" if ambiguous else (
                "auth_expired" if "login" in report_str.lower() else (
                    "rate_limited" if "rate" in report_str.lower() or "429" in report_str else "server_error"
                )
            )
            store.fail_publish_node(
                nid,
                tenant_id=tid,
                status=new_st,
                error_kind=err_kind,
                error_message=report_str or f"task_{t_status}",
                skip_descendants=True,
            )
            store.append_publish_attempt(
                tenant_id=tid,
                group_id=gid,
                node_id=nid,
                attempt_no=int(node.get("attempts") or 1),
                route="browser",
                task_id=task_id,
                outcome=new_st,
                error_kind=err_kind,
                error_message=report_str or f"task_{t_status}",
            )
            reconciled.append({"node_id": nid, "group_id": gid, "status": new_st, "error_kind": err_kind})
    return reconciled


def _dispatch_one_ready_node(
    engine: Any,
    store: Any,
    node: dict[str, Any],
    ts_now: float,
    *,
    site_pack_registry: SitePackRegistry,
) -> dict[str, Any] | None:
    tid = str(node["tenant_id"])
    gid = str(node["group_id"])
    nid = str(node["node_id"])
    group = store.get_publish_group(gid, tenant_id=tid)
    if not group:
        return None
    seq = int(node.get("seq_index") or 0)
    parent_url = ""
    root_url = ""
    for n in group.get("nodes") or []:
        if int(n["seq_index"]) == 0:
            root_url = str(n.get("release_url") or "")
        if n.get("node_id") == node.get("parent_node_id"):
            if str(n.get("status")) != "published":
                store.fail_publish_node(
                    nid,
                    tenant_id=tid,
                    status="skipped",
                    error_kind="parent_not_published",
                    error_message=f"parent node {n['node_id']} is {n.get('status')}",
                    skip_descendants=True,
                )
                return {"node_id": nid, "group_id": gid, "status": "skipped"}
            parent_url = str(n.get("release_url") or "")
    if seq > 0 and str(node.get("reply_anchor") or "root") == "root":
        parent_url = root_url or parent_url

    # Hard block child reply/thread dispatch when parent completed without a verified release_url
    # (prevents falling back to home_url and replying to a random stranger on the feed).
    if seq > 0 and not parent_url.strip():
        store.fail_publish_node(
            nid,
            tenant_id=tid,
            status="failed",
            error_kind="parent_release_url_missing",
            error_message="parent post completed without a verified release_url; refusing to reply on home feed",
            skip_descendants=True,
        )
        return {
            "node_id": nid,
            "group_id": gid,
            "status": "failed",
            "error_kind": "parent_release_url_missing",
        }

    # Daily post velocity guardrail for roster-managed accounts before arming root post (reserve=False
    # because `_record_published_node_telemetry` records the rate event upon confirmed publish).
    if seq == 0 and hasattr(store, "get_roster_account"):
        roster = store.get_roster_account(tid, str(group["profile"]))
        if roster is not None:
            from . import radar
            q_chk = radar.check_and_reserve_daily_quota(
                store,
                tid,
                str(group["profile"]),
                str(group["site"]),
                "post",
                tz_id=str(group.get("timezone_id") or ""),
                reserve=False,
                now_ts=ts_now,
            )
            if not q_chk.get("allowed", True):
                now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
                defer_ts = ts_now + 3600.0
                reason = str(q_chk.get("reason") or "daily_post_quota_reached")
                with store._lock:
                    store.conn.execute(
                        "UPDATE publish_nodes SET status='retry_wait', not_before_ts=?, "
                        "error_kind='daily_post_quota_reached', error_message=?, updated_at=? "
                        "WHERE node_id=? AND status IN ('queued','waiting_delay','retry_wait')",
                        (defer_ts, reason[:500], now_iso, nid),
                    )
                    store.conn.commit()
                store.update_publish_group(gid, tenant_id=tid, last_error="daily_post_quota_reached")
                return {
                    "node_id": nid,
                    "group_id": gid,
                    "status": "quota_deferred",
                    "reason": reason,
                }

    # Zero-Double-Post Law #2: Atomic CAS arms node (`armed_at_ts`) BEFORE any side effect!
    claimed = store.claim_publish_node_cas(
        nid,
        expected_statuses=("queued", "waiting_delay", "retry_wait"),
        expected_attempts=int(node.get("attempts") or 0),
        new_status="armed",
        armed_at_ts=ts_now,
        tenant_id=tid,
    )
    if not claimed:
        return None

    direct_pub = getattr(engine, "direct_publisher", None)
    token_resolver = getattr(engine, "oauth_token_resolver", None)
    has_token = False
    if direct_pub is not None and token_resolver is not None:
        try:
            has_token = bool(token_resolver(tid, str(group["site"]), str(group["profile"])))
        except Exception:  # noqa: BLE001
            has_token = False
    elif direct_pub is not None and getattr(direct_pub, "token_resolver", None) is not None:
        try:
            has_token = bool(direct_pub.token_resolver(tid, str(group["site"]), str(group["profile"])))
        except Exception:  # noqa: BLE001
            has_token = False

    yt_audited = bool((group.get("platform_settings") or {}).get("youtube_api_audited"))
    route = resolve_publisher_route(
        store,
        tenant_id=tid,
        profile=str(group["profile"]),
        site=str(group["site"]),
        group_route=str(group.get("publisher_route") or "auto"),
        has_oauth_token=has_token,
        youtube_audited=yt_audited,
    )

    compiled = build_publish_node_task_goal(
        group,
        claimed,
        parent_release_url=parent_url,
        root_release_url=root_url,
        site_pack_registry=site_pack_registry,
    )

    if route == "direct_api" and direct_pub is not None:
        first_media_url = ""
        for m in claimed.get("media_paths") or []:
            if isinstance(m, dict) and m.get("url"):
                first_media_url = str(m["url"])
                break
        extra = dict(group.get("platform_settings") or {})
        if seq > 0 and parent_url:
            extra["reply_to_url"] = parent_url
        try:
            # Zero-Double-Post Law #1: exactly 1 direct submit attempt!
            resp = direct_pub.publish(
                tenant_id=tid,
                site=str(group["site"]),
                media_url=first_media_url,
                account_id=str(group["profile"]),
                title=str(group.get("title") or ""),
                caption=compiled["rendered_text"],
                extra=extra,
            )
            rel_id, rel_url = _extract_release_info(resp, str(group["site"]))
            jitter = 0.0
            nxt_nodes = [n for n in group["nodes"] if int(n["seq_index"]) > seq]
            if nxt_nodes:
                nd = int(nxt_nodes[0].get("delay_s") or 0)
                nj = float(nxt_nodes[0].get("delay_jitter_s") or 0)
                if nd > WARM_LEASE_DELAY_THRESHOLD_S and nj > 0:
                    jitter = random.uniform(-nj, nj)
            _record_published_node_telemetry(
                store,
                group,
                claimed,
                release_id=rel_id,
                release_url=rel_url,
                task_id=None,
                published_ts=ts_now,
                next_delay_jitter_s=jitter,
            )
            store.append_publish_attempt(
                tenant_id=tid,
                group_id=gid,
                node_id=nid,
                attempt_no=int(claimed["attempts"]),
                route="direct_api",
                outcome="published",
            )
            return {"node_id": nid, "group_id": gid, "route": "direct_api", "status": "published", "release_url": rel_url}
        except PermissionError as exc:
            msg = str(exc)
            store.fail_publish_node(
                nid,
                tenant_id=tid,
                status="failed",
                error_kind="auth_expired",
                error_message=msg,
                skip_descendants=True,
            )
            store.append_publish_attempt(
                tenant_id=tid,
                group_id=gid,
                node_id=nid,
                attempt_no=int(claimed["attempts"]),
                route="direct_api",
                outcome="failed",
                error_kind="auth_expired",
                error_message=msg,
            )
            return {"node_id": nid, "group_id": gid, "route": "direct_api", "status": "failed", "error_kind": "auth_expired"}
        except Exception as exc:  # noqa: BLE001
            # Zero-Double-Post Law #3: unknown outcome / timeout MUST transition to `unconfirmed`!
            msg = str(exc)
            store.fail_publish_node(
                nid,
                tenant_id=tid,
                status="unconfirmed",
                error_kind="timeout_unconfirmed",
                error_message=msg,
                skip_descendants=True,
            )
            store.append_publish_attempt(
                tenant_id=tid,
                group_id=gid,
                node_id=nid,
                attempt_no=int(claimed["attempts"]),
                route="direct_api",
                outcome="unconfirmed",
                error_kind="timeout_unconfirmed",
                error_message=msg,
            )
            return {"node_id": nid, "group_id": gid, "route": "direct_api", "status": "unconfirmed"}

    # Browser track (zero-CDP Camoufox via TaskStore queue)
    task_id = store.enqueue(
        compiled["goal"],
        str(group["profile"]),
        planner="auto",
        site=str(group["site"]),
        tenant_id=tid,
        result_schema={
            "type": "object",
            "properties": {
                "release_url": {"type": "string"},
            },
        },
        intent_key=f"pub:{gid}:{nid}",
        task_params=compiled["task_params"],
    )
    store.mark_publish_node_armed(
        nid,
        tenant_id=tid,
        armed_at_ts=ts_now,
        task_id=task_id,
        status="publishing",
        provider_pending={"delay_mode": compiled["delay_mode"], "start_url": compiled["start_url"]},
    )
    store.update_publish_group(gid, tenant_id=tid, status="publishing")
    store.append_publish_attempt(
        tenant_id=tid,
        group_id=gid,
        node_id=nid,
        attempt_no=int(claimed["attempts"]),
        route="browser",
        task_id=task_id,
        outcome="dispatched",
    )
    return {
        "node_id": nid,
        "group_id": gid,
        "route": "browser",
        "status": "publishing",
        "task_id": task_id,
        "delay_mode": compiled["delay_mode"],
        "start_url": compiled["start_url"],
    }


def execute_due_publish_tick(engine: Any, now_ts: float | None = None) -> dict[str, Any]:
    """Single maintenance tick called from `SkyServiceEngine._dispatch_loop()` every ~2s."""
    store = engine.store
    ts_now = time.time() if now_ts is None else float(now_ts)
    reg = getattr(engine, "site_pack_registry", None) or SitePackRegistry()

    reconciled = _reconcile_inflight_nodes(engine, store, ts_now)
    missed_groups: list[str] = []
    reanchored_groups: list[str] = []
    blocked_groups: list[str] = []
    dispatched: list[dict[str, Any]] = []

    for grp in store.list_due_publish_groups(ts_now):
        gid = str(grp["group_id"])
        tid = str(grp["tenant_id"])
        sched_ts = float(grp["scheduled_at_ts"])
        if ts_now - sched_ts > REANCHOR_GRACE_S:
            rep_days = grp.get("repeat_interval_days")
            if rep_days and int(rep_days) > 0:
                step_s = float(int(rep_days)) * 86400.0
                anchor = float(grp.get("repeat_anchor_ts") or sched_ts)
                nxt_ts = anchor
                while nxt_ts <= ts_now + 60.0:
                    nxt_ts += step_s
                store.update_publish_group(
                    gid,
                    tenant_id=tid,
                    scheduled_at_ts=nxt_ts,
                    repeat_anchor_ts=nxt_ts,
                    slot_key="",
                )
                reanchored_groups.append(gid)
                continue
            store.update_publish_group(
                gid,
                tenant_id=tid,
                status="missed",
                last_error=f"missed_schedule_window>{int(REANCHOR_GRACE_S)}s",
            )
            missed_groups.append(gid)
            continue

        report = preflight_publish_group(
            store,
            tenant_id=tid,
            profile=str(grp["profile"]),
            site=str(grp["site"]),
            title=str(grp.get("title") or ""),
            nodes=grp.get("nodes") or [],
            platform_settings=grp.get("platform_settings") or {},
            auto_split_outlinks=bool(grp.get("auto_split_outlinks", True)),
            tz_id=str(grp.get("timezone_id") or "UTC"),
            now_ts=ts_now,
            site_pack_registry=reg,
        )
        if not report["publishable"]:
            first_err = (report["hard_blockers"][0] or {}).get("message") or "preflight_blocked"
            store.update_publish_group(gid, tenant_id=tid, status="failed", preflight=report, last_error=first_err)
            if grp.get("nodes"):
                store.fail_publish_node(
                    str(grp["nodes"][0]["node_id"]),
                    tenant_id=tid,
                    status="failed",
                    error_kind="validation",
                    error_message=first_err,
                    skip_descendants=True,
                )
            blocked_groups.append(gid)
            continue

        store.update_publish_group(gid, tenant_id=tid, status="publishing", preflight=report, last_error="")
        if grp.get("nodes"):
            root = grp["nodes"][0]
            if str(root.get("status")) in ("pending", "waiting_parent"):
                with store._lock:
                    store.conn.execute(
                        "UPDATE publish_nodes SET status='queued', not_before_ts=0, updated_at=? "
                        "WHERE node_id=? AND status IN ('pending','waiting_parent')",
                        (datetime.now(timezone.utc).isoformat(timespec="seconds"), str(root["node_id"])),
                    )
                    store.conn.commit()

    for node in store.list_ready_publish_nodes(ts_now):
        res = _dispatch_one_ready_node(engine, store, node, ts_now, site_pack_registry=reg)
        if res is not None:
            dispatched.append(res)

    return {
        "reconciled": reconciled,
        "dispatched": dispatched,
        "missed_groups": missed_groups,
        "reanchored_groups": reanchored_groups,
        "blocked_groups": blocked_groups,
    }


def run_publish_group_action(
    engine: Any,
    tenant_id: str,
    group_id: str,
    action: str,
    *,
    scheduled_at_ts: float | None = None,
    release_url: str = "",
    release_id: str = "",
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Execute control actions on a `publish_group` while strictly enforcing Zero-Double-Post invariants."""
    store = engine.store
    tid = (tenant_id or "default").strip()
    ts_now = time.time() if now_ts is None else float(now_ts)
    reg = getattr(engine, "site_pack_registry", None) or SitePackRegistry()
    grp = store.get_publish_group(group_id, tenant_id=tid)
    if not grp:
        return {"ok": False, "error": "publish_group_not_found"}

    act = str(action or "").strip().lower()
    nodes = grp.get("nodes") or []

    if act == "cancel":
        deleted = store.soft_delete_publish_group(group_id, tenant_id=tid, reason="cancelled_by_user")
        return {"ok": True, "action": act, "group": deleted}

    if act == "reschedule":
        if scheduled_at_ts is None:
            return {"ok": False, "error": "scheduled_at_ts_required"}
        updated = store.update_publish_group(
            group_id,
            tenant_id=tid,
            status="scheduled" if grp["status"] in ("draft", "missed", "scheduled") else grp["status"],
            scheduled_at_ts=float(scheduled_at_ts),
            slot_key="",
        )
        return {"ok": True, "action": act, "group": updated}

    if act == "mark_confirmed_published":
        target = next((n for n in nodes if n["status"] == "unconfirmed"), None)
        if not target:
            return {"ok": False, "error": "no_unconfirmed_node"}
        _record_published_node_telemetry(
            store,
            grp,
            target,
            release_id=release_id,
            release_url=release_url,
            task_id=target.get("task_id"),
            published_ts=ts_now,
        )
        return {"ok": True, "action": act, "group": store.get_publish_group(group_id, tenant_id=tid)}

    if act == "force_republish_after_check":
        target = next((n for n in nodes if n["status"] in ("unconfirmed", "failed", "missed")), None)
        if not target:
            return {"ok": False, "error": "no_republishable_node"}
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with store._lock:
            store.conn.execute(
                "UPDATE publish_nodes SET status='queued', armed_at_ts=NULL, not_before_ts=0, "
                "error_kind='', error_message='', updated_at=? WHERE node_id=? AND status!='published'",
                (now_iso, target["node_id"]),
            )
            store.conn.commit()
        store.update_publish_group(group_id, tenant_id=tid, status="publishing", last_error="")
        dispatched = _dispatch_one_ready_node(
            engine,
            store,
            {**target, "status": "queued", "armed_at_ts": None},
            ts_now,
            site_pack_registry=reg,
        )
        return {
            "ok": True,
            "action": act,
            "dispatched": dispatched,
            "task_id": (dispatched or {}).get("task_id"),
            "stage": "publishing",
            "group": store.get_publish_group(group_id, tenant_id=tid),
        }

    if act == "resume_failed":
        if any(n["status"] == "unconfirmed" for n in nodes):
            return {
                "ok": False,
                "error": "unconfirmed_requires_explicit_check",
                "message": "存在状态未确认（unconfirmed）节点，请先核查平台主页后再选择标记已发布或强制重发",
            }
        # STRICTLY skip every `published` node! Resume only first failed/skipped node whose parent is published (or root).
        target = next((n for n in nodes if n["status"] in ("failed", "skipped")), None)
        if not target:
            return {"ok": False, "error": "no_failed_node_to_resume"}
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with store._lock:
            store.conn.execute(
                "UPDATE publish_nodes SET status='queued', not_before_ts=0, error_kind='', error_message='', updated_at=? "
                "WHERE node_id=? AND status!='published'",
                (now_iso, target["node_id"]),
            )
            store.conn.commit()
        store.update_publish_group(group_id, tenant_id=tid, status="publishing", last_error="")
        refreshed = store.get_publish_group(group_id, tenant_id=tid)
        target_fresh = next(n for n in (refreshed or grp)["nodes"] if n["node_id"] == target["node_id"])
        dispatched = _dispatch_one_ready_node(engine, store, target_fresh, ts_now, site_pack_registry=reg)
        return {
            "ok": True,
            "action": act,
            "resumed_node_id": target["node_id"],
            "skipped_published_nodes": [n["node_id"] for n in nodes if n["status"] == "published"],
            "dispatched": dispatched,
            "task_id": (dispatched or {}).get("task_id"),
            "stage": "publishing",
            "group": store.get_publish_group(group_id, tenant_id=tid),
        }

    if act == "publish_now":
        if any(n["status"] == "unconfirmed" for n in nodes):
            return {"ok": False, "error": "unconfirmed_requires_explicit_check", "group": grp}
        target = next((n for n in nodes if n["status"] != "published"), None)
        if not target:
            return {"ok": False, "error": "already_published", "group": grp}
        if target["status"] in ("armed", "publishing", "awaiting_rescue") and target.get("task_id"):
            return {
                "ok": True,
                "action": act,
                "already_inflight": True,
                "task_id": target["task_id"],
                "stage": str(target["status"]),
                "group": store.get_publish_group(group_id, tenant_id=tid),
            }
        if target["status"] in ("armed", "publishing", "awaiting_rescue"):
            return {
                "ok": True,
                "action": act,
                "already_inflight": True,
                "task_id": target.get("task_id"),
                "stage": str(target["status"]),
                "group": store.get_publish_group(group_id, tenant_id=tid),
            }
        report = preflight_publish_group(
            store,
            tenant_id=tid,
            profile=str(grp["profile"]),
            site=str(grp["site"]),
            title=str(grp.get("title") or ""),
            nodes=nodes,
            platform_settings=grp.get("platform_settings") or {},
            auto_split_outlinks=bool(grp.get("auto_split_outlinks", True)),
            tz_id=str(grp.get("timezone_id") or "UTC"),
            now_ts=ts_now,
            site_pack_registry=reg,
        )
        if not report["publishable"]:
            store.update_publish_group(group_id, tenant_id=tid, preflight=report)
            return {"ok": False, "error": "preflight_failed", "preflight": report, "group": grp}
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with store._lock:
            cur = store.conn.execute(
                "UPDATE publish_nodes SET status='queued', not_before_ts=0, updated_at=? "
                "WHERE node_id=? AND status NOT IN ('published','armed','publishing','awaiting_rescue','unconfirmed')",
                (now_iso, target["node_id"]),
            )
            store.conn.commit()
            updated_rows = cur.rowcount
        if updated_rows == 0:
            fresh_grp = store.get_publish_group(group_id, tenant_id=tid)
            fresh_node = next((n for n in (fresh_grp or grp)["nodes"] if n["node_id"] == target["node_id"]), target)
            return {
                "ok": True,
                "action": act,
                "already_inflight": True,
                "task_id": fresh_node.get("task_id"),
                "stage": str(fresh_node.get("status") or "publishing"),
                "group": fresh_grp,
            }
        store.update_publish_group(group_id, tenant_id=tid, status="publishing", preflight=report, last_error="")
        refreshed = store.get_publish_group(group_id, tenant_id=tid)
        target_fresh = next(n for n in (refreshed or grp)["nodes"] if n["node_id"] == target["node_id"])
        dispatched = _dispatch_one_ready_node(engine, store, target_fresh, ts_now, site_pack_registry=reg)
        return {
            "ok": True,
            "action": act,
            "preflight": report,
            "dispatched": dispatched,
            "task_id": (dispatched or {}).get("task_id"),
            "stage": (dispatched or {}).get("status") or "publishing",
            "group": store.get_publish_group(group_id, tenant_id=tid),
        }

    return {"ok": False, "error": f"unsupported_action:{act}"}


def list_platform_capabilities(site_pack_registry: SitePackRegistry | None = None) -> list[dict[str, Any]]:
    """Return dynamic platform capability matrix sourced from `src/sky/site_packs/*.json`."""
    reg = site_pack_registry or SitePackRegistry()
    out: list[dict[str, Any]] = []
    for site in reg.list_sites():
        pack = reg.load_pack(site)
        if not pack:
            continue
        caps = pack.get("capabilities") if isinstance(pack.get("capabilities"), dict) else {}
        guardrails = pack.get("guardrails") if isinstance(pack.get("guardrails"), dict) else {}
        out.append({
            "site": pack.get("site") or site,
            "version": pack.get("version") or "1.0.0",
            "display_name": caps.get("display_name") or site,
            "region": caps.get("region") or classify_platform_region(site),
            "unit": caps.get("unit") or "chars",
            "max_title_len": int(caps.get("max_title_len", guardrails.get("max_title_len", 0)) or 0),
            "max_body_len": int(caps.get("max_body_len", guardrails.get("max_body_len", 1000)) or 1000),
            "require_media": bool(caps.get("require_media", guardrails.get("require_media", False))),
            "supports_thread": bool(caps.get("supports_thread", False)),
            "supports_delayed_self_reply": bool(caps.get("supports_delayed_self_reply", True)),
            "supports_direct_api": bool(caps.get("supports_direct_api", False)),
            "unaudited_api_locks_private": bool(
                caps.get("unaudited_api_locks_private", guardrails.get("unaudited_api_locks_private", False))
            ),
            "recommended_publisher_mode": str(
                caps.get("recommended_publisher_mode", guardrails.get("recommended_publisher_mode", "browser"))
            ),
            "no_external_link_in_main_post": bool(
                caps.get("no_external_link_in_main_post", guardrails.get("no_external_link_in_main_post", False))
            ),
            "home_url": str(caps.get("home_url") or guardrails.get("home_url") or f"https://{site}"),
            "guardrails": guardrails,
        })
    return out
