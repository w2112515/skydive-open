"""Human-attention notifications: append local JSONL and optionally POST to a webhook."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import requests


def notify(text: str, *, kind: str = "attention", log_path: str | Path | None = None,
           webhook: str | None = None) -> None:
    entry = {"ts": time.time(), "kind": kind, "text": text}
    path = Path(log_path or os.environ.get("SKY_NOTIFY_LOG", ".state/attention.jsonl"))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
    hook = webhook or os.environ.get("SKY_NOTIFY_WEBHOOK")
    if hook:
        try:
            requests.post(hook, json={"text": text, "kind": kind}, timeout=5)
        except Exception:  # noqa: BLE001
            pass
