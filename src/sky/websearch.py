"""DeepSeek official Search/Fetch API clients with connection pooling and optional profile proxy support."""
from __future__ import annotations

import os
import re

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE = "https://api.deepseek.com"
_SESSION: requests.Session | None = None


def _session() -> requests.Session:
    global _SESSION
    if _SESSION is None:
        s = requests.Session()
        retry = Retry(total=2, backoff_factor=0.4, status_forcelist=(429, 500, 502, 503, 504),
                      allowed_methods=("POST", "GET"))
        s.mount("https://", HTTPAdapter(max_retries=retry))
        _SESSION = s
    return _SESSION


def _key() -> str | None:
    key = os.environ.get("DEEPSEEK_API_KEY")
    if key:
        return key
    try:
        with open(os.path.expanduser("~/.dsh/.credentials.yaml"), encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"\s*DEEPSEEK_API_KEY:\s*(\S+)", line)
                if m:
                    return m.group(1).strip("'\"")
    except OSError:
        pass
    return None


from .egress import bridged_requests_proxies


def search(query: str, *, timeout: float = 25.0, proxy: str | None = None) -> dict:
    key = _key()
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY not set")
    with bridged_requests_proxies(proxy) as proxies:
        r = _session().post(
            BASE + "/v1/tools/search",
            headers={"Authorization": "Bearer " + key},
            json={"query": query},
            proxies=proxies,
            timeout=timeout,
        )
    r.raise_for_status()
    return r.json()


def fetch(url: str, *, timeout: float = 40.0, proxy: str | None = None) -> dict:
    key = _key()
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY not set")
    with bridged_requests_proxies(proxy) as proxies:
        r = _session().post(
            BASE + "/v1/tools/fetch",
            headers={"Authorization": "Bearer " + key},
            json={"url": url},
            proxies=proxies,
            timeout=timeout,
        )
    r.raise_for_status()
    return r.json()
