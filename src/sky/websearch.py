"""DeepSeek official web Search/Fetch API clients (used by the search/fetch actions)."""
from __future__ import annotations

import os
import re

import requests

BASE = "https://api.deepseek.com"


def _key() -> str | None:
    key = os.environ.get("DEEPSEEK_API_KEY")
    if key:
        return key
    try:
        for line in open(os.path.expanduser("~/.dsh/.credentials.yaml"), encoding="utf-8"):
            m = re.match(r"\s*DEEPSEEK_API_KEY:\s*(\S+)", line)
            if m:
                return m.group(1)
    except OSError:
        pass
    return None


def search(query: str, timeout: float = 30.0) -> dict:
    key = _key()
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY not set")
    r = requests.post(BASE + "/v1/tools/search",
                      headers={"Authorization": "Bearer " + key},
                      json={"query": query}, timeout=timeout)
    r.raise_for_status()
    return r.json()


def fetch(url: str, timeout: float = 60.0) -> dict:
    key = _key()
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY not set")
    r = requests.post(BASE + "/v1/tools/fetch",
                      headers={"Authorization": "Bearer " + key},
                      json={"url": url}, timeout=timeout)
    r.raise_for_status()
    return r.json()
