"""TypeSafe JEV (System One) client: Box grounding + Noul/Choice decisions over a screenshot."""
from __future__ import annotations

import json
import os

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API = "https://api.typesafe.ai/v1/systemone"


def _session() -> requests.Session:
    s = requests.Session()
    retry = Retry(total=3, backoff_factor=0.5, status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=("POST", "GET"))
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.mount("http://", HTTPAdapter(max_retries=retry))
    return s


class Jev:
    def __init__(self, api_key: str | None = None, model: str = "jev-latest", timeout: float = 60.0):
        self.api_key = api_key or os.environ.get("TYPESAFE_API_KEY")
        if not self.api_key:
            raise RuntimeError("TYPESAFE_API_KEY not set")
        self.model = model
        self.timeout = timeout
        self.session = _session()
        self.usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0}

    def ask(self, image: bytes, questions: dict, *, part: str = "frame") -> dict:
        request = {
            "model": self.model,
            "state": {"shot": "frame-1"},
            "assets": {"frame-1": {"type": "image", "part": part}},
            "questions": questions,
        }
        r = self.session.post(
            API,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "TypeSafe-Danger-Zone-Images": "true",
            },
            files={
                "request": (None, json.dumps(request), "application/json"),
                part: ("frame.png", image, "image/png"),
            },
            timeout=self.timeout,
        )
        r.raise_for_status()
        data = r.json()
        u = data.get("usage") or {}
        self.usage["input_tokens"] += int(u.get("input_tokens", 0) or 0)
        self.usage["output_tokens"] += int(u.get("output_tokens", 0) or 0)
        self.usage["calls"] += 1
        return data

    def box(self, image: bytes, instructions: str) -> dict:
        """Find an element: returns {'box': {top,bottom,left,right}, 'confidence': float}."""
        data = self.ask(image, {"target": {"type": "box", "instructions": instructions}})
        return data["answers"]["target"]

    def noul(self, image: bytes, instructions: str) -> float:
        """Yes/no probability for a statement."""
        data = self.ask(image, {"q": {"type": "noul", "instructions": instructions}})
        return float(data["answers"]["q"]["noul"])

    def choice(self, image: bytes, instructions: str, criteria: dict) -> dict:
        data = self.ask(image, {"q": {"type": "choice", "instructions": instructions, "criteria": criteria}})
        return data["answers"]["q"]
