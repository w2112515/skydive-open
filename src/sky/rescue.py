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
import math
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

MAX_TELEMETRY_PER_RESCUE_SESSION = 32


def extract_pointer_kinematics(points: list[dict[str, Any]] | None) -> dict[str, float]:
    """Compute zero-PII physical kinematics (distance, duration, speed, signed chord curvature) from trace points."""
    if not isinstance(points, list) or len(points) < 2:
        return {
            "distance_px": 0.0,
            "duration_ms": 0.0,
            "mean_speed_px_s": 0.0,
            "peak_speed_px_s": 0.0,
            "arc_deviation": 0.0,
            "point_count": float(len(points) if isinstance(points, list) else 1),
        }

    clean_pts: list[tuple[float, float, float]] = []
    for raw in points[:600]:
        if not isinstance(raw, dict):
            continue
        try:
            px = float(raw.get("x", 0.0))
            py = float(raw.get("y", 0.0))
            dt = float(raw.get("dt_ms", 10.0))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(px) and math.isfinite(py) and math.isfinite(dt)):
            continue
        clean_pts.append((px, py, max(1.0, min(2000.0, dt))))

    if len(clean_pts) < 2:
        return {
            "distance_px": 0.0,
            "duration_ms": 0.0,
            "mean_speed_px_s": 0.0,
            "peak_speed_px_s": 0.0,
            "arc_deviation": 0.0,
            "point_count": float(max(1, len(clean_pts))),
        }

    dist = 0.0
    dur_ms = 0.0
    peak_v = 0.0
    for idx in range(1, len(clean_pts)):
        x0, y0, _ = clean_pts[idx - 1]
        x1, y1, dt_ms = clean_pts[idx]
        seg_d = math.hypot(x1 - x0, y1 - y0)
        dist += seg_d
        dur_ms += dt_ms
        seg_v = seg_d / max(0.002, dt_ms / 1000.0)
        if seg_v > peak_v:
            peak_v = seg_v

    mean_v = dist / max(0.005, dur_ms / 1000.0)
    sx, sy, _ = clean_pts[0]
    ex, ey, _ = clean_pts[-1]
    chord_dx = ex - sx
    chord_dy = ey - sy
    chord_len = math.hypot(chord_dx, chord_dy)
    signed_arc = 0.0
    if chord_len >= 24.0:
        nx, ny = -chord_dy / chord_len, chord_dx / chord_len
        max_abs_dev = 0.0
        for px, py, _ in clean_pts[1:-1]:
            lat = (px - sx) * nx + (py - sy) * ny
            if abs(lat) > max_abs_dev:
                max_abs_dev = abs(lat)
                signed_arc = lat / chord_len
    signed_arc = max(-0.65, min(0.65, signed_arc))
    return {
        "distance_px": round(dist, 2),
        "duration_ms": round(dur_ms, 2),
        "mean_speed_px_s": round(mean_v, 2),
        "peak_speed_px_s": round(peak_v, 2),
        "arc_deviation": round(signed_arc, 4),
        "point_count": float(len(clean_pts)),
    }


def calibrate_biometric_persona(
    base_persona: dict[str, float],
    telemetry_summary: dict[str, Any] | None,
) -> dict[str, float]:
    """Idempotently blend 70% deterministic per-account persona with 30% human rescue motor prior.

    Preserves unique per-account behavioral diversity (preventing fleet fingerprint collapse even when a
    `Desktop` instance is reused across multiple tasks) while anchoring curvature, click dwell, pointer
    velocity, and hardware DPR to observed human operators.
    """
    out = dict(base_persona or {})
    if not isinstance(telemetry_summary, dict) or int(telemetry_summary.get("sample_count", 0)) < 3:
        return out
    base_arc = float(out.setdefault("_base_arc_bias", float(out.get("arc_bias", 0.0))))
    base_dwell = float(out.setdefault("_base_click_dwell_s", float(out.get("click_dwell_s", 0.082))))
    ikd_seed = float(out.get("ikd_mean_s", 0.068))
    default_speed = 650.0 + max(0.0, (0.105 - ikd_seed)) * 8500.0
    base_speed = float(out.setdefault("_base_pointer_speed_px_s", float(out.get("pointer_speed_px_s", default_speed))))

    med_arc = telemetry_summary.get("median_arc_bias")
    if med_arc is not None:
        clamped_arc = max(-0.35, min(0.35, float(med_arc)))
        out["arc_bias"] = round(0.70 * base_arc + 0.30 * clamped_arc, 4)
    med_dwell = telemetry_summary.get("median_dwell_s")
    if med_dwell is not None:
        clamped_dwell = max(0.045, min(0.180, float(med_dwell)))
        out["click_dwell_s"] = round(0.70 * base_dwell + 0.30 * clamped_dwell, 4)
    med_speed = telemetry_summary.get("median_speed_px_s")
    if med_speed is not None:
        clamped_speed = max(180.0, min(2600.0, float(med_speed)))
        out["pointer_speed_px_s"] = round(0.70 * base_speed + 0.30 * clamped_speed, 1)
    med_dpr = telemetry_summary.get("median_dpr")
    if med_dpr is not None:
        out["observed_dpr"] = round(max(1.0, min(4.0, float(med_dpr))), 3)
    return out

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
    telemetry_samples_recorded: int = 0
    site: str = ""
    created_at: float = field(default_factory=time.time)
    resumed_by_waiter: bool = False
    completed_at: float | None = None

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
        site: str = "",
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
            site=str(site or "")[:64],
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

        def _record_pointer_telemetry(gesture_kind: str, pts: list[dict[str, Any]] | None) -> None:
            if (
                self.store is None
                or not hasattr(self.store, "record_rescue_motor_sample")
                or sess.telemetry_samples_recorded >= MAX_TELEMETRY_PER_RESCUE_SESSION
            ):
                return
            try:
                kin = extract_pointer_kinematics(pts)
                raw_dpr = float(payload.get("dpr", 1.0) or 1.0)
                dpr_val = raw_dpr if math.isfinite(raw_dpr) else 1.0
                raw_dwell = float(payload.get("dwell_ms", 0.0) or 0.0)
                dwell_val = raw_dwell if math.isfinite(raw_dwell) else 0.0
                p_type = str(payload.get("pointer_type") or "mouse")[:16]
                w = int(getattr(sess.lease, "width", getattr(desk, "width", 1366)) or 1366)
                h = int(getattr(sess.lease, "height", getattr(desk, "height", 768)) or 768)
                self.store.record_rescue_motor_sample(
                    tenant_id=sess.tenant_id,
                    session_tag=sess.token_hash[:12],
                    site=sess.site,
                    gesture_kind=gesture_kind,
                    pointer_type=p_type,
                    dpr=dpr_val,
                    viewport_bucket=f"{w}x{h}",
                    distance_px=kin["distance_px"],
                    duration_ms=kin["duration_ms"],
                    mean_speed_px_s=kin["mean_speed_px_s"],
                    peak_speed_px_s=kin["peak_speed_px_s"],
                    arc_deviation=kin["arc_deviation"],
                    dwell_ms=dwell_val,
                    point_count=int(kin["point_count"]),
                )
                sess.telemetry_samples_recorded += 1
            except Exception:  # noqa: BLE001
                pass

        kind = str(payload.get("kind") or "")
        if kind == "click":
            desk.click(float(payload["x"]), float(payload["y"]), button=int(payload.get("button", 1)))
            approach = payload.get("approach") if isinstance(payload.get("approach"), list) else None
            _record_pointer_telemetry("click", approach)
            return {"ok": True}
        if kind == "trace":
            trace = payload.get("points")
            if not isinstance(trace, list):
                raise ValueError("trace requires points list")
            desk.replay_pointer_trace(trace, button=int(payload.get("button", 1)))
            _record_pointer_telemetry("drag_trace", trace)
            return {"ok": True, "replayed": len(trace)}
        if kind == "scroll":
            # Do NOT burn per-session telemetry quota on high-frequency trackpad/wheel scroll ticks!
            desk.scroll(float(payload.get("dy", 240)), x=payload.get("x"), y=payload.get("y"))
            return {"ok": True}
        if kind == "text":
            # PRIVACY INVARIANT: NEVER persist typed rescue text/passwords/SMS codes into telemetry!
            txt = str(payload.get("text") or "")[:240]
            if txt:
                desk.type_text(txt)
            return {"ok": True}
        if kind == "key":
            # PRIVACY INVARIANT: NEVER persist rescue keystrokes into motor telemetry!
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
            sess.completed_at = time.time()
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
            sess.resumed_by_waiter = True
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
                    completed_age = (
                        (now - sess.completed_at)
                        if sess.completed_at is not None
                        else 999999.0
                    )
                    awaiting_handback_resume = (
                        sess.status == "handed_back"
                        and not sess.resumed_by_waiter
                        and completed_age < 60.0
                        and retention_seconds > 0.0
                    )
                    if awaiting_handback_resume and len(self._by_hash) <= 256:
                        continue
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
