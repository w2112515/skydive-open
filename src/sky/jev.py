"""TypeSafe JEV (System One) client: LTSafe `jev-1.16.0` (262K Long-Context, Box, Score, Choice, Noul)."""
from __future__ import annotations

import ipaddress
import json
import os
from typing import Any
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API = "https://api.typesafe.ai/v1/systemone"
DEFAULT_JEV_LTS_MODEL = "jev-1.16.0"
_LONG_CONTEXT_AUTO_CHARS = 24_000


def _validate_endpoint_url(endpoint_url: str) -> str:
    clean = str(endpoint_url or "").strip()
    u = urlparse(clean)
    host_lower = (u.hostname or "").lower().strip("[]")
    if u.scheme not in ("https", "http") or not host_lower:
        raise ValueError(f"invalid TypeSafe JEV endpoint_url: {clean!r}")
    if host_lower in ("169.254.169.254", "metadata.google.internal", "100.100.100.200", "fd00:ec2::254"):
        raise ValueError("cloud metadata endpoint_url rejected")
    try:
        ip_obj = ipaddress.ip_address(host_lower)
        chk_ip = ip_obj.ipv4_mapped if getattr(ip_obj, "ipv4_mapped", None) is not None else ip_obj
        if chk_ip.is_link_local or str(chk_ip).lower() in ("100.100.100.200", "fd00:ec2::254"):
            raise ValueError("cloud metadata / link-local endpoint_url rejected")
    except ValueError as exc:
        if "metadata" in str(exc) or "link-local" in str(exc):
            raise
    if u.scheme == "http" and host_lower not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("insecure non-HTTPS TypeSafe JEV endpoint_url rejected")
    return clean


def _session() -> requests.Session:
    s = requests.Session()
    retry = Retry(total=3, backoff_factor=0.5, status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=("POST", "GET"))
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.mount("http://", HTTPAdapter(max_retries=retry))
    return s


class Jev:
    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float = 60.0,
        *,
        endpoint_url: str | None = None,
        long_context: bool = False,
    ):
        self.api_key = api_key or os.environ.get("TYPESAFE_API_KEY")
        if not self.api_key:
            raise RuntimeError("TYPESAFE_API_KEY not set")
        self.model = (model or os.environ.get("SKY_JEV_MODEL") or DEFAULT_JEV_LTS_MODEL).strip()
        self.endpoint_url = _validate_endpoint_url(
            endpoint_url or os.environ.get("SKY_TYPESAFE_API_URL") or API
        )
        self.long_context = bool(long_context)
        self.timeout = timeout
        self.session = _session()
        self.usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0}

    def ask(
        self,
        image: bytes | None,
        questions: dict,
        *,
        part: str = "frame",
        text_context: str = "",
        long_context: bool | None = None,
    ) -> dict:
        ctx_clean = str(text_context or "").strip()
        use_long_ctx = self.long_context if long_context is None else bool(long_context)
        if len(ctx_clean) >= _LONG_CONTEXT_AUTO_CHARS:
            use_long_ctx = True

        headers: dict[str, str] = {"Authorization": f"Bearer {self.api_key}"}
        if use_long_ctx:
            headers["TypeSafe-Danger-Zone-Long-Context"] = "true"

        if image is not None:
            is_jpeg = len(image) >= 3 and image[:3] == b"\xff\xd8\xff"
            fname, fmime = ("frame.jpg", "image/jpeg") if is_jpeg else ("frame.png", "image/png")
            state_obj: dict[str, Any] = {"shot": "frame-1"}
            if ctx_clean:
                state_obj["context"] = ctx_clean
            request = {
                "model": self.model,
                "state": state_obj,
                "assets": {"frame-1": {"type": "image", "part": part}},
                "questions": questions,
            }
            headers["TypeSafe-Danger-Zone-Images"] = "true"
            r = self.session.post(
                self.endpoint_url,
                headers=headers,
                files={
                    "request": (None, json.dumps(request), "application/json"),
                    part: (fname, image, fmime),
                },
                timeout=self.timeout,
            )
        else:
            if not ctx_clean:
                raise ValueError("Jev.ask requires either an image or non-empty text_context")
            request = {
                "model": self.model,
                "state": ctx_clean,
                "questions": questions,
            }
            r = self.session.post(
                self.endpoint_url,
                headers=headers,
                json=request,
                timeout=self.timeout,
            )
        r.raise_for_status()
        data = r.json()
        u = data.get("usage") or {}
        self.usage["input_tokens"] += int(u.get("input_tokens", 0) or 0)
        self.usage["output_tokens"] += int(u.get("output_tokens", 0) or 0)
        self.usage["calls"] += 1
        return data

    def box(self, image: bytes, instructions: str, *, text_context: str = "") -> dict:
        """Find an element: returns {'box': {top,bottom,left,right}, 'confidence': float}."""
        data = self.ask(
            image,
            {"target": {"type": "box", "instructions": instructions}},
            text_context=text_context,
        )
        return data["answers"]["target"]

    def noul(self, image: bytes | None, instructions: str, *, text_context: str = "") -> float:
        """Yes/no probability for a statement."""
        data = self.ask(
            image,
            {"q": {"type": "noul", "instructions": instructions}},
            text_context=text_context,
        )
        return float(data["answers"]["q"]["noul"])

    def choice(
        self,
        image: bytes | None,
        instructions: str,
        criteria: dict,
        *,
        text_context: str = "",
    ) -> dict:
        data = self.ask(
            image,
            {"q": {"type": "choice", "instructions": instructions, "criteria": criteria}},
            text_context=text_context,
        )
        return data["answers"]["q"]

    def score(
        self,
        image: bytes | None,
        instructions: str,
        levels: list[str],
        *,
        text_context: str = "",
    ) -> dict:
        data = self.ask(
            image,
            {"q": {"type": "score", "instructions": instructions, "levels": list(levels)}},
            text_context=text_context,
        )
        return data["answers"]["q"]
