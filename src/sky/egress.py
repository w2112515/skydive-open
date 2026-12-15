"""Verify a profile's proxy exit IP/country/timezone before running tasks through it."""
from __future__ import annotations

import requests

DEFAULT_URL = ("http://ip-api.com/json/?fields=status,message,country,countryCode,regionName,city,"
               "timezone,isp,org,as,query")


def check_egress(proxy: str | None, *, url: str = DEFAULT_URL, timeout: float = 15.0) -> dict:
    """Fetch IP info through `proxy` (http://[user:pass@]host:port). Returns parsed JSON."""
    proxies = {"http": proxy, "https": proxy} if proxy else None
    r = requests.get(url, proxies=proxies, timeout=timeout)
    r.raise_for_status()
    return r.json()


def summarize_egress(info: dict, *, expected_timezone: str | None = None) -> dict:
    out = {
        "ip": info.get("query"),
        "country": info.get("country"),
        "city": info.get("city"),
        "timezone": info.get("timezone"),
        "isp": info.get("isp"),
        "as": info.get("as"),
        "warnings": [],
    }
    if info.get("status") not in (None, "success"):
        out["warnings"].append(f"ip-api status: {info.get('status')} {info.get('message', '')}".strip())
    if expected_timezone and info.get("timezone") and info["timezone"] != expected_timezone:
        out["warnings"].append(f"timezone mismatch: proxy={info['timezone']} profile={expected_timezone}")
    return out
