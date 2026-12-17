"""Human-attention & rescue card notifications: WeCom, Feishu/Lark, Telegram, and Generic JSON Webhooks."""
from __future__ import annotations

import html
import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests


def format_webhook_payload(
    hook_url: str,
    text: str,
    *,
    kind: str = "attention",
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build native rich-card payloads for WeCom, Feishu/Lark, Telegram, or generic JSON endpoints."""
    meta = meta or {}
    u = urlparse(hook_url)
    host = (u.hostname or "").lower()
    rescue_url = meta.get("rescue_url")
    task_id = meta.get("task_id")
    profile = meta.get("profile")
    reason = meta.get("reason")
    ttl_s = meta.get("ttl_seconds")

    # 1. Enterprise WeChat (企业微信机器人)
    if "qyapi.weixin.qq.com" in host:
        if rescue_url:
            md = (
                f"### skydive-open 待人工 10s 解封提醒\n"
                f"> **任务与工位**：`#{task_id}` · `{profile}`\n"
                f"> **拦截原因**：{reason or text}\n"
                f"> **保活有效期**：{ttl_s or 900} 秒（已冰封 0% CPU 保活）\n\n"
                f"[点击打开一次性远程解封台]({rescue_url})"
            )
        else:
            md = f"**[skydive-open · {kind}]**\n{text}"
        return {"msgtype": "markdown", "markdown": {"content": md}}

    # 2. Feishu / Lark (飞书群机器人交互卡片)
    if "feishu.cn" in host or "larksuite.com" in host:
        elements: list[dict[str, Any]] = [
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": (
                        f"**工位**：`{profile}` (任务 `#{task_id}`)\n**原因**：{reason or text}"
                        if rescue_url else text
                    ),
                },
            }
        ]
        if rescue_url:
            elements.append({
                "tag": "action",
                "actions": [{
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "打开一次性解封画面"},
                    "type": "primary",
                    "url": str(rescue_url),
                }],
            })
        return {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {"tag": "plain_text", "content": f"skydive-open · {'待人工解封' if rescue_url else kind}"},
                    "template": "orange" if rescue_url else "blue",
                },
                "elements": elements,
            },
        }

    # 3. Telegram Bot (`https://api.telegram.org/bot<TOKEN>/sendMessage?chat_id=...`)
    if "api.telegram.org" in host:
        qs = parse_qs(u.query)
        chat_id = (qs.get("chat_id") or [os.environ.get("SKY_TELEGRAM_CHAT_ID", "")])[0]
        if rescue_url:
            msg = (
                f"<b>skydive-open 待人工解封</b> <code>#{html.escape(str(task_id or ''))}</code> "
                f"(<code>{html.escape(str(profile or ''))}</code>)\n"
                f"原因：{html.escape(str(reason or text))}\n"
                f"{html.escape(str(rescue_url))}"
            )
        else:
            msg = f"<b>[skydive-open]</b> {html.escape(str(text))}"
        return {"chat_id": chat_id, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": True}

    # 4. Generic structured JSON webhook
    return {"ts": time.time(), "kind": kind, "text": text, "meta": meta}


def notify(
    text: str,
    *,
    kind: str = "attention",
    meta: dict[str, Any] | None = None,
    log_path: str | Path | None = None,
    webhook: str | None = None,
) -> dict[str, Any] | None:
    entry = {"ts": time.time(), "kind": kind, "text": text, "meta": meta or {}}
    path = Path(log_path or os.environ.get("SKY_NOTIFY_LOG", ".state/attention.jsonl"))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass

    hook = webhook or os.environ.get("SKY_NOTIFY_WEBHOOK")
    if not hook:
        return None
    payload = format_webhook_payload(hook, text, kind=kind, meta=meta)
    try:
        requests.post(hook, json=payload, timeout=5)
    except Exception:  # noqa: BLE001
        pass
    return payload


def notify_rescue_card(
    *,
    task_id: int,
    tenant_id: str,
    profile: str,
    reason: str,
    rescue_url: str,
    ttl_seconds: int = 900,
    webhook: str | None = None,
    log_path: str | Path | None = None,
) -> dict[str, Any] | None:
    meta = {
        "task_id": int(task_id),
        "tenant_id": tenant_id,
        "profile": profile,
        "reason": reason,
        "rescue_url": rescue_url,
        "ttl_seconds": int(ttl_seconds),
    }
    summary = f"[{tenant_id}] 任务 #{task_id} ({profile}) 需人工验证 ({reason}): {rescue_url}"
    return notify(summary, kind="waiting_rescue", meta=meta, log_path=log_path, webhook=webhook)
