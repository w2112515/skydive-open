"""Link-preview-safe One-Time Remote Rescue Bridge with smooth slider-trace replay & escape-key firewall.

Security & UX invariants:
1. `GET /rescue/<token>` NEVER consumes or activates the one-time token—it renders a read-only
   confirmation shell so Feishu / WeCom / Slack / Telegram / Discord link-preview bots cannot burn it!
2. Clicking "Activate Live Screen" calls `POST /api/rescue/<token>/activate`, thawing the `cgroup.freeze`
   slot on demand and issuing a short-lived stream session nonce.
3. Server-side keystroke firewall rejects `F12`, `Ctrl+L`, `Ctrl+O`, `Ctrl+T`, `Ctrl+N`, `Ctrl+W`, `Ctrl+U`,
   `Ctrl+Shift+I/J/C`, `Alt+F4`, etc., preventing browser sandbox escapes.
4. Slider drags collected on the client as `[{x, y, dt_ms, ev}, ...]` are replayed smoothly via XTEST.
"""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

_FORBIDDEN_KEY_COMBOS = frozenset({
    "f12", "f11", "f5", "f1", "f3", "f6", "f7", "f10",
    "ctrl+l", "control+l", "meta+l", "alt+d",
    "ctrl+o", "control+o", "meta+o",
    "ctrl+s", "control+s", "meta+s",
    "ctrl+p", "control+p", "meta+p",
    "ctrl+u", "control+u", "meta+u",
    "ctrl+t", "control+t", "meta+t",
    "ctrl+n", "control+n", "meta+n",
    "ctrl+w", "control+w", "meta+w",
    "ctrl+r", "control+r", "meta+r",
    "ctrl+h", "control+h", "ctrl+j", "control+j",
    "ctrl+shift+i", "control+shift+i", "meta+alt+i",
    "ctrl+shift+j", "control+shift+j", "meta+alt+j",
    "ctrl+shift+c", "control+shift+c",
    "ctrl+shift+n", "control+shift+p", "ctrl+shift+delete",
    "alt+f4", "ctrl+q", "meta+q",
})


def is_forbidden_rescue_key(key: str) -> bool:
    norm = "+".join(p.strip().lower() for p in (key or "").split("+") if p.strip())
    if not norm:
        return True
    if norm in _FORBIDDEN_KEY_COMBOS:
        return True
    # Block arbitrary multi-modifier system shortcuts except safe editing chords
    safe_chords = {"ctrl+a", "ctrl+c", "ctrl+v", "ctrl+x", "ctrl+z", "shift+tab"}
    if "+" in norm and norm not in safe_chords and not (norm.startswith("shift+") and len(norm) == 7):
        return True
    return False


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


@dataclass
class RescueSession:
    token_hash: str
    task_id: int
    tenant_id: str
    profile_name: str
    reason: str
    expires_at: float
    lease: Any  # DesktopSlotLease
    slot_manager: Any  # DualTierSlotManager
    status: str = "frozen_pending"  # "frozen_pending" | "active_stream" | "handed_back" | "cancelled" | "expired"
    stream_nonce: str | None = None
    resolution_event: threading.Event = field(default_factory=threading.Event)
    outcome: str = "pending"  # "pending" | "resumed" | "cancelled" | "timeout"
    blocked_keys_count: int = 0
    created_at: float = field(default_factory=time.time)

    @property
    def remaining_seconds(self) -> int:
        return max(0, int(round(self.expires_at - time.time())))

    @property
    def is_expired(self) -> bool:
        return time.time() >= self.expires_at or self.status in ("handed_back", "cancelled", "expired")


def normalize_public_base_url(base_url: str | None, *, fallback_port: int = 8770) -> str:
    """Resolve externally clickable base URL (`SKY_PUBLIC_BASE_URL` first; never emit `0.0.0.0` or `[::]`)."""
    import os as _os
    from urllib.parse import urlparse as _urlparse

    env_pub = (_os.environ.get("SKY_PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if env_pub.startswith(("http://", "https://")):
        return env_pub

    raw = (base_url or f"http://127.0.0.1:{fallback_port}").strip().rstrip("/")
    if not raw.startswith(("http://", "https://")):
        raw = f"http://{raw}"
    u = _urlparse(raw)
    host = (u.hostname or "127.0.0.1").strip()
    port = u.port
    if host in ("0.0.0.0", "::", "[::]", ""):
        host = "127.0.0.1"
    host_fmt = f"[{host}]" if (":" in host and not host.startswith("[")) else host
    port_fmt = f":{port}" if port else ""
    return f"{u.scheme or 'http'}://{host_fmt}{port_fmt}"


class RescueCoordinator:
    """Thread-safe coordinator managing one-time rescue links, freeze/thaw lifecycle, and remote input."""

    def __init__(self, *, store: Any = None, default_ttl_seconds: float = 900.0, base_url: str = "http://127.0.0.1:8770"):
        self.store = store
        self.default_ttl_seconds = float(default_ttl_seconds)
        self._base_url = normalize_public_base_url(base_url)
        self._lock = threading.Lock()
        self._by_hash: dict[str, RescueSession] = {}
        self._by_task: dict[int, tuple[str, str]] = {}  # task_id -> (raw_token, token_hash)

    @property
    def base_url(self) -> str:
        return normalize_public_base_url(self._base_url)

    @base_url.setter
    def base_url(self, val: str) -> None:
        self._base_url = normalize_public_base_url(val)

    def create_rescue(
        self,
        *,
        task_id: int,
        tenant_id: str,
        profile_name: str,
        reason: str,
        lease: Any,
        slot_manager: Any,
        ttl_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Freeze `lease` to release active slot, issue single-use `tk_...` rescue link, and persist metadata."""
        ttl = float(ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds)
        raw_token = f"tk_{secrets.token_urlsafe(22)}"
        th = hash_token(raw_token)
        expires_at = time.time() + max(5.0, ttl)

        # Immediately freeze container/process (0% CPU) so queued healthy tasks take over the active slot!
        if slot_manager is not None and lease is not None:
            try:
                slot_manager.freeze_for_rescue(lease, reason=str(reason)[:120])
            except TypeError:
                slot_manager.freeze_for_rescue(lease)

        sess = RescueSession(
            token_hash=th,
            task_id=int(task_id),
            tenant_id=tenant_id,
            profile_name=profile_name,
            reason=str(reason)[:240],
            expires_at=expires_at,
            lease=lease,
            slot_manager=slot_manager,
        )
        with self._lock:
            self._by_hash[th] = sess
            self._by_task[int(task_id)] = (raw_token, th)

        if self.store is not None and hasattr(self.store, "save_rescue_token"):
            self.store.save_rescue_token(
                token_hash=th,
                task_id=int(task_id),
                tenant_id=tenant_id,
                reason=sess.reason,
                expires_at=expires_at,
            )

        return {
            "token": raw_token,
            "rescue_url": f"{self.base_url}/rescue/{raw_token}",
            "expires_at": expires_at,
            "ttl_seconds": int(ttl),
        }

    def rescue_url_for_task(self, task_id: int) -> str | None:
        with self._lock:
            pair = self._by_task.get(int(task_id))
            if not pair:
                return None
            raw_tok, th = pair
            sess = self._by_hash.get(th)
            if sess is None or sess.is_expired:
                return None
            return f"{self.base_url}/rescue/{raw_tok}"

    def inspect_shell(self, raw_token: str) -> dict[str, Any] | None:
        """Read-only metadata for `GET /rescue/<token>` (safe against IM link-preview crawlers!)."""
        th = hash_token(raw_token)
        with self._lock:
            sess = self._by_hash.get(th)
            if sess is None:
                return None
            if time.time() >= sess.expires_at and sess.status not in ("handed_back", "cancelled"):
                sess.status = "expired"
                sess.outcome = "timeout"
                sess.resolution_event.set()
            return {
                "task_id": sess.task_id,
                "tenant_id": sess.tenant_id,
                "profile": sess.profile_name,
                "reason": sess.reason,
                "status": sess.status,
                "remaining_seconds": sess.remaining_seconds,
                "usable": not sess.is_expired,
                "width": getattr(sess.lease, "width", 1366),
                "height": getattr(sess.lease, "height", 768),
            }

    def activate_stream(self, raw_token: str) -> dict[str, Any]:
        """Explicit user activation (`POST /api/rescue/<token>/activate`): thaws slot `<5ms` & issues nonce."""
        th = hash_token(raw_token)
        with self._lock:
            sess = self._by_hash.get(th)
            if sess is None or sess.is_expired:
                raise PermissionError("Rescue link has expired or already been completed")
            if sess.stream_nonce is None:
                sess.stream_nonce = secrets.token_urlsafe(16)
            sess.status = "active_stream"
            nonce = sess.stream_nonce
            lease = sess.lease
            sm = sess.slot_manager

        if sm is not None and lease is not None:
            sm.thaw_for_live_rescue(lease)

        return {
            "ok": True,
            "stream_nonce": nonce,
            "remaining_seconds": sess.remaining_seconds,
            "width": getattr(lease, "width", 1366),
            "height": getattr(lease, "height", 768),
        }

    def grab_live_frame(self, raw_token: str, nonce: str) -> bytes:
        sess = self._require_active(raw_token, nonce)
        desk = getattr(sess.lease, "desk", None)
        if desk is None:
            raise RuntimeError("Desktop slot unavailable")
        return desk.get_frame(fmt="jpeg", quality=76, max_width=1280)

    def send_input(self, raw_token: str, nonce: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Forward verified human pointer/drag/text/safe-key into the thawed container XTEST."""
        sess = self._require_active(raw_token, nonce)
        desk = getattr(sess.lease, "desk", None)
        if desk is None:
            raise RuntimeError("Desktop slot unavailable")

        kind = str(payload.get("kind") or "")
        if kind == "click":
            desk.click(float(payload["x"]), float(payload["y"]), button=int(payload.get("button", 1)))
            return {"ok": True}
        if kind == "trace":
            trace = payload.get("points")
            if not isinstance(trace, list):
                raise ValueError("trace requires points list")
            desk.replay_pointer_trace(trace, button=int(payload.get("button", 1)))
            return {"ok": True, "replayed": len(trace)}
        if kind == "scroll":
            desk.scroll(float(payload.get("dy", 240)), x=payload.get("x"), y=payload.get("y"))
            return {"ok": True}
        if kind == "text":
            txt = str(payload.get("text") or "")[:240]
            if txt:
                desk.type_text(txt)
            return {"ok": True}
        if kind == "key":
            key = str(payload.get("key") or "")
            if is_forbidden_rescue_key(key):
                sess.blocked_keys_count += 1
                raise PermissionError(f"Shortcut {key!r} is blocked by sandbox security policy")
            desk.press(key)
            return {"ok": True}
        raise ValueError(f"unknown rescue input kind: {kind!r}")

    def complete(self, raw_token: str, *, action: str = "resume") -> dict[str, Any]:
        """Burn the single-use rescue token permanently and wake the paused AI worker."""
        th = hash_token(raw_token)
        with self._lock:
            sess = self._by_hash.get(th)
            if sess is None:
                raise PermissionError("Invalid rescue token")
            if sess.status in ("handed_back", "cancelled", "expired"):
                raise PermissionError("Rescue token was already consumed")
            if action == "resume":
                sess.status = "handed_back"
                sess.outcome = "resumed"
            else:
                sess.status = "cancelled"
                sess.outcome = "cancelled"
            sess.stream_nonce = None
            self._by_task.pop(sess.task_id, None)
            sess.resolution_event.set()

        if self.store is not None:
            if hasattr(self.store, "consume_rescue_token"):
                self.store.consume_rescue_token(th, status=sess.status)
            if hasattr(self.store, "set_task_status"):
                next_task_st = "running" if action == "resume" else "cancelled"
                self.store.set_task_status(sess.task_id, next_task_st)
        return {"ok": True, "status": sess.status}

    def wait_for_human(self, raw_token: str) -> str:
        """Block the paused task coroutine/thread (while slot is frozen at 0% CPU!) until resolved or TTL expires."""
        th = hash_token(raw_token)
        with self._lock:
            sess = self._by_hash.get(th)
            if sess is None:
                return "timeout"

        while True:
            rem = sess.expires_at - time.time()
            if rem <= 0:
                break
            if sess.resolution_event.wait(timeout=min(rem, 0.5)):
                break

        with self._lock:
            if sess.outcome == "pending":
                sess.status = "expired"
                sess.outcome = "timeout"
                sess.stream_nonce = None
                self._by_task.pop(sess.task_id, None)
            outcome = sess.outcome
            sm = sess.slot_manager
            lease = sess.lease
            sess.lease = None
            sess.slot_manager = None

        if outcome == "resumed" and sm is not None and lease is not None:
            sm.resume_to_active(lease)
        elif outcome == "timeout" and self.store is not None and hasattr(self.store, "consume_rescue_token"):
            self.store.consume_rescue_token(th, status="expired")
        return outcome

    def sweep_expired(self, *, retention_seconds: float = 300.0) -> int:
        now = time.time()
        expired = 0
        with self._lock:
            for th, sess in list(self._by_hash.items()):
                if sess.outcome == "pending" and now >= sess.expires_at:
                    sess.status = "expired"
                    sess.outcome = "timeout"
                    sess.stream_nonce = None
                    sess.lease = None
                    sess.slot_manager = None
                    self._by_task.pop(sess.task_id, None)
                    sess.resolution_event.set()
                    expired += 1
                elif sess.status in ("handed_back", "cancelled", "expired"):
                    sess.lease = None
                    sess.slot_manager = None
                    if now - sess.expires_at >= retention_seconds or len(self._by_hash) > 256:
                        self._by_hash.pop(th, None)
        return expired

    def _require_active(self, raw_token: str, nonce: str) -> RescueSession:
        th = hash_token(raw_token)
        with self._lock:
            sess = self._by_hash.get(th)
            if sess is None or sess.is_expired:
                raise PermissionError("Rescue token expired or already consumed")
            if sess.status != "active_stream" or not nonce or sess.stream_nonce != nonce:
                raise PermissionError("Rescue stream not activated")
            return sess
