"""Pre-flight HTTPS proxy egress verification, 30-minute TTL cache, and anti-leak hard circuit breaker.

Runs BEFORE launching any browser window so broken proxies or timezone mismatches never expose host datacenter IPs.
"""
from __future__ import annotations

from contextlib import contextmanager
import threading
import time
from typing import Any, Iterator

import requests

# Encrypted HTTPS endpoints (eliminates plaintext http://ip-api.com sniffing & 45 req/min bottleneck)
HTTPS_PROVIDERS = (
    "https://ipwho.is/",
    "https://ipinfo.io/json",
)

_COUNTRY_TO_LOCALE = {
    "US": "en-US", "GB": "en-GB", "CA": "en-CA", "AU": "en-AU",
    "CN": "zh-CN", "HK": "zh-HK", "TW": "zh-TW", "SG": "en-SG",
    "JP": "ja-JP", "KR": "ko-KR", "DE": "de-DE", "FR": "fr-FR",
}

_EGRESS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()


class EgressMeltdownError(RuntimeError):
    """Raised when a profile's proxy fails pre-flight check, preventing raw IP leaks."""


def _normalize_payload(raw: dict[str, Any]) -> dict[str, Any]:
    # Unify `ipwho.is`, `ipinfo.io`, and legacy `ip-api.com` schemas
    if "ip" in raw and ("timezone" in raw or "country_code" in raw):
        tz_val = raw.get("timezone")
        if isinstance(tz_val, dict):
            tz_id = tz_val.get("id")
        else:
            tz_id = tz_val
        conn = raw.get("connection") if isinstance(raw.get("connection"), dict) else {}
        return {
            "status": "success" if raw.get("success", True) else "fail",
            "message": raw.get("message") or "",
            "query": raw.get("ip"),
            "country": raw.get("country") or raw.get("country_code"),
            "countryCode": (raw.get("country_code") or raw.get("country") or "")[:2].upper(),
            "city": raw.get("city"),
            "timezone": tz_id,
            "isp": conn.get("isp") or raw.get("org"),
            "as": str(conn.get("asn") or raw.get("org") or ""),
        }
    return raw


@contextmanager
def bridged_requests_proxies(proxy: str | None) -> Iterator[dict[str, str] | None]:
    """Bridge `socks5://` / `socks5h://` upstreams via `LocalProxyBridge` so `requests` needs zero PySocks."""
    if not proxy:
        yield None
        return
    if proxy.lower().startswith(("socks5://", "socks5h://")):
        from .proxy import LocalProxyBridge
        with LocalProxyBridge(proxy) as bridge:
            yield {"http": bridge.url, "https": bridge.url}
        return
    yield {"http": proxy, "https": proxy}


def check_egress(
    proxy: str | None,
    *,
    url: str | None = None,
    timeout: float = 8.0,
    cache_ttl: float = 1800.0,
) -> dict:
    """Fetch exit IP & timezone through `proxy` over HTTPS with a 30-minute per-proxy cache."""
    cache_key = f"{proxy or 'DIRECT'}|{url or 'AUTO'}"
    now = time.time()
    if cache_ttl > 0:
        with _CACHE_LOCK:
            hit = _EGRESS_CACHE.get(cache_key)
            if hit and now - hit[0] < cache_ttl:
                return dict(hit[1])

    urls = (url,) if url else HTTPS_PROVIDERS
    last_err: Exception | None = None
    try:
        with bridged_requests_proxies(proxy) as proxies:
            for candidate_url in urls:
                try:
                    r = requests.get(
                        candidate_url,
                        proxies=proxies,
                        headers={"Accept": "application/json", "User-Agent": "curl/8.5.0"},
                        timeout=timeout,
                    )
                    r.raise_for_status()
                    norm = _normalize_payload(r.json() or {})
                    if norm.get("status") == "fail":
                        raise RuntimeError(f"egress lookup failed: {norm.get('message')}")
                    with _CACHE_LOCK:
                        _EGRESS_CACHE[cache_key] = (now, norm)
                    return dict(norm)
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    continue
    except Exception as exc:  # noqa: BLE001
        last_err = exc
    raise EgressMeltdownError(f"Proxy egress unreachable ({proxy or 'direct'}): {last_err}")


def summarize_egress(info: dict, *, expected_timezone: str | None = None) -> dict:
    norm = _normalize_payload(info)
    out = {
        "ip": norm.get("query"),
        "country": norm.get("country"),
        "country_code": norm.get("countryCode"),
        "city": norm.get("city"),
        "timezone": norm.get("timezone"),
        "isp": norm.get("isp"),
        "as": norm.get("as"),
        "warnings": [],
    }
    if norm.get("status") not in (None, "success"):
        out["warnings"].append(f"egress status: {norm.get('status')} {norm.get('message', '')}".strip())
    if expected_timezone and norm.get("timezone") and norm["timezone"] != expected_timezone:
        out["warnings"].append(f"timezone mismatch: proxy={norm['timezone']} profile={expected_timezone}")
    return out


from datetime import datetime, timezone

HIGH_RISK_GLOBAL_SITES: frozenset[str] = frozenset({
    "x.com",
    "reddit.com",
    "tiktok.com",
    "linkedin.com",
    "instagram.com",
})

_CN_REGION_SITES: frozenset[str] = frozenset({
    "xiaohongshu.com",
    "douyin.com",
    "channels.weixin.qq.com",
    "bilibili.com",
    "kuaishou.com",
    "weibo.com",
    "zhihu.com",
})

_TZ_OFFSET_FALLBACK: dict[str, float] = {
    "UTC": 0.0,
    "GMT": 0.0,
    "America/New_York": -5.0,
    "America/Chicago": -6.0,
    "America/Denver": -7.0,
    "America/Los_Angeles": -8.0,
    "Europe/London": 0.0,
    "Europe/Amsterdam": 1.0,
    "Europe/Berlin": 1.0,
    "Europe/Paris": 1.0,
    "Asia/Shanghai": 8.0,
    "Asia/Hong_Kong": 8.0,
    "Asia/Singapore": 8.0,
    "Asia/Taipei": 8.0,
    "Asia/Tokyo": 9.0,
}


def _tz_utc_offset_hours(tz_id: str) -> float | None:
    raw = str(tz_id or "").strip()
    if not raw:
        return None
    if raw.upper() in ("UTC", "ETC/UTC", "GMT"):
        return 0.0
    try:
        from zoneinfo import ZoneInfo
        off = datetime.now(ZoneInfo(raw)).utcoffset()
        if off is not None:
            return off.total_seconds() / 3600.0
    except Exception:  # noqa: BLE001
        pass
    try:
        from .publish_engine import _resolve_tz
        tz_obj, _ = _resolve_tz(raw)
        if tz_obj is not timezone.utc:
            off = datetime.now(tz_obj).utcoffset()
            if off is not None:
                return off.total_seconds() / 3600.0
    except Exception:  # noqa: BLE001
        pass
    return _TZ_OFFSET_FALLBACK.get(raw)


def _normalize_egress_site(site: str) -> str:
    raw = str(site or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        from urllib.parse import urlparse
        raw = (urlparse(raw).hostname or "").strip().lower()
    if raw.startswith("www."):
        raw = raw[4:]
    if raw == "twitter.com" or raw.endswith(".twitter.com"):
        return "x.com"
    for known in (*HIGH_RISK_GLOBAL_SITES, *_CN_REGION_SITES):
        if raw == known or raw.endswith("." + known):
            return known
    return raw


def assess_account_egress_risk(
    site: str,
    proxy_url: str = "",
    timezone_id: str = "",
    region_pool: str = "GLOBAL",
    egress_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assess direct-IP, timezone offset mismatch (>=2h), and CN/GLOBAL region-pool mismatch risks."""
    norm_site = _normalize_egress_site(site)
    proxy_clean = str(proxy_url or "").strip()
    tz_clean = str(timezone_id or "").strip()
    pool = str(region_pool or "GLOBAL").strip().upper()
    meta = dict(egress_meta) if isinstance(egress_meta, dict) else {}

    codes: list[str] = []
    messages: list[str] = []
    level = "ok"

    def _bump(new_level: str) -> None:
        nonlocal level
        order = {"ok": 0, "warn": 1, "high": 2}
        if order.get(new_level, 0) > order.get(level, 0):
            level = new_level

    # 1. Direct datacenter IP on high-risk global social sites
    if not proxy_clean and norm_site in HIGH_RISK_GLOBAL_SITES:
        codes.append("direct_datacenter_on_high_risk_global")
        messages.append(f"直连机房 IP 访问高风控站点 ({norm_site})，强烈建议绑定静态住宅代理")
        _bump("high")
    elif not proxy_clean and norm_site:
        codes.append("direct_no_proxy")
        messages.append("未配置代理（直连模式）")
        _bump("warn")

    # 2. Timezone offset mismatch (>= 2h) between configured timezone and observed egress timezone
    egress_tz = str(meta.get("timezone") or meta.get("egress_timezone") or "").strip()
    if egress_tz and tz_clean:
        off_a = _tz_utc_offset_hours(tz_clean)
        off_b = _tz_utc_offset_hours(egress_tz)
        if off_a is not None and off_b is not None:
            diff_h = abs(off_a - off_b)
            if diff_h >= 2.0:
                codes.append("timezone_egress_mismatch")
                messages.append(f"出口时区 ({egress_tz}) 与账号时区 ({tz_clean}) 相差 {diff_h:.0f} 小时")
                _bump("high")
        elif egress_tz != tz_clean:
            codes.append("timezone_egress_mismatch")
            messages.append(f"出口时区 ({egress_tz}) 与账号时区 ({tz_clean}) 不一致")
            _bump("warn")

    # 3. CN vs GLOBAL region pool mismatch
    is_cn_site = norm_site in _CN_REGION_SITES
    is_cn_tz = tz_clean in ("Asia/Shanghai", "Asia/Chongqing", "Asia/Harbin", "Asia/Urumqi")
    if is_cn_site and pool == "GLOBAL" and tz_clean and not is_cn_tz:
        codes.append("region_pool_mismatch")
        messages.append(f"国内站点 ({norm_site}) 使用海外区域池/时区 ({tz_clean})")
        _bump("high")
    elif (norm_site in HIGH_RISK_GLOBAL_SITES) and (pool == "CN" or is_cn_tz):
        codes.append("region_pool_mismatch")
        messages.append(f"海外站点 ({norm_site}) 与国内区域池/时区 ({pool}/{tz_clean}) 错配")
        _bump("high")

    summary = "；".join(messages) if messages else "出口与时区配置对齐"
    aligned = bool(level == "ok" and bool(proxy_clean or norm_site not in HIGH_RISK_GLOBAL_SITES))
    return {
        "level": level,
        "codes": codes,
        "summary": summary,
        "aligned": aligned,
        "site": norm_site,
        "has_proxy": bool(proxy_clean),
        "timezone_id": tz_clean,
        "egress_timezone": egress_tz,
    }


def preflight_egress_gate(
    profile: Any,
    *,
    auto_align_timezone: bool = True,
    checker=check_egress,
    site: str = "",
    enforce_high_risk_proxy: bool = False,
) -> dict[str, Any]:
    """Mandatory pre-launch gate: verifies proxy BEFORE browser starts and aligns timezone/locale.

    Raises `EgressMeltdownError` if `profile.proxy` is configured and unreachable (or mismatched when
    `auto_align_timezone=False` and `profile.strict_egress=True`), or when `enforce_high_risk_proxy=True`
    and a high-risk global social site lacks a proxy or has a CN/GLOBAL region-pool mismatch.
    """
    eff_site = str(site or getattr(profile, "start_url", "") or "").strip()
    if not getattr(profile, "proxy", None):
        risk = assess_account_egress_risk(
            eff_site,
            proxy_url="",
            timezone_id=str(getattr(profile, "timezone_id", "") or ""),
            region_pool="CN" if _normalize_egress_site(eff_site) in _CN_REGION_SITES else "GLOBAL",
        )
        if enforce_high_risk_proxy and (
            risk["level"] == "high"
            or "direct_datacenter_on_high_risk_global" in (risk.get("codes") or [])
            or "region_pool_mismatch" in (risk.get("codes") or [])
        ):
            raise EgressMeltdownError(risk["summary"])
        return {
            "mode": "direct",
            "aligned": risk["aligned"],
            "risk_level": risk["level"],
            "risk_codes": risk["codes"],
            "warnings": [risk["summary"]] if risk["level"] != "ok" else [],
            "timezone": profile.timezone_id,
            "locale": profile.locale,
        }

    info = checker(profile.proxy)
    summary = summarize_egress(info, expected_timezone=profile.timezone_id)
    if not summary.get("ip"):
        raise EgressMeltdownError("Proxy returned empty exit IP during pre-flight verification")

    detected_tz = summary.get("timezone")
    cc = (summary.get("country_code") or "").upper()
    if detected_tz and detected_tz != profile.timezone_id:
        if auto_align_timezone:
            profile.timezone_id = detected_tz
            if cc in _COUNTRY_TO_LOCALE:
                profile.locale = _COUNTRY_TO_LOCALE[cc]
            summary["warnings"] = [w for w in summary["warnings"] if not w.startswith("timezone mismatch")]
            summary["auto_aligned"] = True
        elif getattr(profile, "strict_egress", True):
            raise EgressMeltdownError(
                f"Proxy timezone {detected_tz!r} mismatches profile timezone {profile.timezone_id!r}"
            )
    risk = assess_account_egress_risk(
        eff_site,
        proxy_url=str(profile.proxy),
        timezone_id=str(getattr(profile, "timezone_id", "") or ""),
        region_pool="CN" if _normalize_egress_site(eff_site) in _CN_REGION_SITES else "GLOBAL",
        egress_meta=summary,
    )
    if enforce_high_risk_proxy and "region_pool_mismatch" in (risk.get("codes") or []):
        raise EgressMeltdownError(risk["summary"])
    summary["risk_level"] = risk["level"]
    summary["risk_codes"] = risk["codes"]
    summary["aligned"] = risk["aligned"]
    return summary
