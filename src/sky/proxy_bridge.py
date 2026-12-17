"""Out-of-band epoll/kqueue proxy bridge with `HOST_FACTS` domain provenance & byte telemetry.

Canonical re-export module for `LocalProxyBridge` (`src/sky/proxy.py`).
"""
from __future__ import annotations

from .proxy import (
    MAX_OBSERVED_DOMAINS,
    LocalProxyBridge,
    _open_socks5_tunnel,
    _parse_upstream,
    _pipe_stream,
)

__all__ = [
    "MAX_OBSERVED_DOMAINS",
    "LocalProxyBridge",
    "_open_socks5_tunnel",
    "_parse_upstream",
    "_pipe_stream",
]
