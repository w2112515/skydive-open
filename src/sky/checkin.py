"""Dual-Engine Cookie + Empirical Session Expiry Scanner, Morning Device-Grouped Checkin, and Team PIN Guard.

Architecture rules (v1.4 Slice 4):
  1. **Dual-Engine Read-Only Cookie & Empirical TTL Scanner**:
     - Safely reads Chromium (`Default/Cookies`, `Default/Network/Cookies`) `expires_utc`
       (WebKit microseconds -> `(val / 1_000_000) - 11644473600`) and Camoufox/Firefox
       (`cookies.sqlite`, `moz_cookies.expiry` Unix seconds) strictly in read-only mode.
     - Overlays `PLATFORM_EMPIRICAL_SESSION_TTL_S` (`channels.weixin.qq.com`: 96h,
       `douyin.com`: 120h, `xiaohongshu.com`: 168h, default 14d) with `last_login_verified_at`
       and takes `min(cookie_expiry, empirical_expiry)` to trigger staggered 24..36h renewal
       whenever `remaining <= 36h`.
  2. **Isolated Rescue Domain + 30-Day Team PIN Device Binding (`sky_team_pin_bind`)**:
     - `resolve_rescue_base_url` prioritizes `SKY_RESCUE_BASE_URL` to isolate rescue/checkin
       links from the main product domain.
     - `TeamPinGuard` issues & verifies 30-day `HttpOnly; SameSite=Strict` HMAC cookies bound
       to tenant + device fingerprint so no-login links cannot leak into public captcha groups.
  3. **Zero-Overnight-Thread Morning Checkin Desk (`MorningCheckinCoordinator`)**:
     - Aggregates accounts needing re-login by physical `device_label` into `/checkin/<batch_token>`.
     - Holds 0 containers/threads overnight; activates and hot-refreshes live QR codes strictly
       when the operator clicks "开始连扫下一号".
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from .media_router import normalize_site_domain
from .rescue import hash_token, normalize_public_base_url

WEBKIT_EPOCH_OFFSET_S = 11644473600
DEFAULT_EMPIRICAL_SESSION_TTL_S = 14 * 86400
PREEMPTIVE_REFRESH_WINDOW_S = 36 * 3600
STAGGER_MIN_LEAD_S = 24 * 3600

PLATFORM_EMPIRICAL_SESSION_TTL_S: dict[str, int] = {
    "channels.weixin.qq.com": 96 * 3600,
    "douyin.com": 120 * 3600,
    "xiaohongshu.com": 168 * 3600,
}


def webkit_us_to_unix_s(expires_utc: int | float) -> float:
    """Convert Chromium WebKit microseconds since 1601-01-01 to Unix seconds."""
    return (float(expires_utc) / 1_000_000.0) - WEBKIT_EPOCH_OFFSET_S


def _host_matches_site(cookie_host: str, norm_site: str) -> bool:
    if not norm_site:
        return True
    ch = (cookie_host or "").strip().lower().lstrip(".")
    if not ch:
        return False
    return ch == norm_site or ch.endswith("." + norm_site) or norm_site.endswith("." + ch)


def _find_cookie_db(browser_data_dir: Path, browser_engine: str) -> Path | None:
    if not browser_data_dir.exists():
        return None
    engine = (browser_engine or "chromium").strip().lower()
    if engine in ("camoufox", "firefox"):
        direct = (
            browser_data_dir / "cookies.sqlite",
            browser_data_dir / "default" / "cookies.sqlite",
        )
        for cand in direct:
            if cand.is_file():
                return cand
        for cand in sorted(browser_data_dir.glob("**/cookies.sqlite")):
            if cand.is_file():
                return cand
        return None

    chromium_cands = (
        browser_data_dir / "Default" / "Network" / "Cookies",
        browser_data_dir / "Default" / "Cookies",
        browser_data_dir / "Network" / "Cookies",
        browser_data_dir / "Cookies",
    )
    for cand in chromium_cands:
        if cand.is_file():
            return cand
    return None


def _query_cookie_rows_readonly(db_path: Path, sql: str) -> list[tuple[Any, ...]]:
    """Query SQLite strictly read-only (`?mode=ro`), falling back to a temporary snapshot if locked."""
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=1.0)
        try:
            conn.execute("PRAGMA query_only = ON")
            return conn.execute(sql).fetchall()
        finally:
            conn.close()
    except sqlite3.OperationalError:
        tmp_dir = Path(tempfile.mkdtemp(prefix="sky_cookie_ro_"))
        try:
            snap = tmp_dir / db_path.name
            shutil.copy2(db_path, snap)
            for suffix in ("-wal", "-shm"):
                sidecar = Path(str(db_path) + suffix)
                if sidecar.is_file():
                    shutil.copy2(sidecar, Path(str(snap) + suffix))
            snap_uri = f"file:{snap.resolve().as_posix()}?mode=ro"
            conn = sqlite3.connect(snap_uri, uri=True, timeout=1.0)
            try:
                conn.execute("PRAGMA query_only = ON")
                return conn.execute(sql).fetchall()
            finally:
                conn.close()
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _is_auth_cookie_name(name: str) -> bool:
    low = (name or "").strip().lower()
    if not low:
        return False
    return any(
        tok in low
        for tok in (
            "session", "websession", "web_session", "sid", "token", "auth",
            "uid", "userid", "user_id", "passport", "bduss", "sessdata",
            "wx_", "c_user", "li_at", "ct0", "a1", "ttwid", "login",
        )
    )


def _select_relevant_cookie_expiries(entries: list[tuple[str, float]], now: float) -> list[float]:
    """Ignore short-lived (`<48h`) non-auth WAF/analytics cookies when long-lived or auth cookies exist."""
    if not entries:
        return []
    auth_exps = [exp for cname, exp in entries if _is_auth_cookie_name(cname)]
    if auth_exps:
        return auth_exps
    long_or_non_ephemeral = [exp for cname, exp in entries if (exp - now) >= (48 * 3600) or exp <= now]
    # If long-lived cookies exist alongside short-lived (<48h) tracking cookies, keep the long-lived ones;
    # wait: if some cookies are >48h AND some are 1h..47h, drop the non-auth <48h tracking cookies!
    long_future = [exp for _c, exp in entries if (exp - now) >= (48 * 3600)]
    if long_future:
        return long_future
    del long_or_non_ephemeral
    return [exp for _c, exp in entries]


def scan_profile_cookie_expiry(
    browser_data_dir: Path | str,
    *,
    browser_engine: str = "chromium",
    site: str = "",
    last_login_verified_at: float | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Read-only scan of Chromium/Camoufox cookie expiry overlaid with platform empirical session TTL."""
    bdir = Path(browser_data_dir)
    engine = (browser_engine or "chromium").strip().lower()
    if engine not in ("chromium", "camoufox", "firefox"):
        raise ValueError(f"unsupported browser_engine: {browser_engine!r}")

    norm_site = normalize_site_domain(site)
    now = float(now_ts if now_ts is not None else time.time())
    db_path = _find_cookie_db(bdir, engine)

    cookie_entries: list[tuple[str, float]] = []
    db_found = db_path is not None
    if db_path is not None:
        if engine in ("camoufox", "firefox"):
            rows = _query_cookie_rows_readonly(
                db_path,
                "SELECT host, name, expiry FROM moz_cookies WHERE expiry > 0",
            )
            for host, cname, exp in rows:
                if _host_matches_site(str(host or ""), norm_site):
                    cookie_entries.append((str(cname or ""), float(exp)))
        else:
            rows = _query_cookie_rows_readonly(
                db_path,
                "SELECT host_key, name, expires_utc FROM cookies WHERE expires_utc > 0",
            )
            for host_key, cname, exp_utc in rows:
                if _host_matches_site(str(host_key or ""), norm_site):
                    cookie_entries.append((str(cname or ""), webkit_us_to_unix_s(exp_utc)))

    expiries = _select_relevant_cookie_expiries(cookie_entries, now)
    cookie_expires_at = min(expiries) if expiries else None
    empirical_ttl_s = PLATFORM_EMPIRICAL_SESSION_TTL_S.get(norm_site, DEFAULT_EMPIRICAL_SESSION_TTL_S)
    empirical_expires_at = (
        float(last_login_verified_at) + float(empirical_ttl_s)
        if last_login_verified_at is not None
        else None
    )

    candidates = [v for v in (cookie_expires_at, empirical_expires_at) if v is not None]
    effective_expires_at = min(candidates) if candidates else None

    if effective_expires_at is not None:
        remaining_seconds: float | None = effective_expires_at - now
        is_expired = remaining_seconds <= 0.0
        needs_preemptive_refresh = remaining_seconds <= PREEMPTIVE_REFRESH_WINDOW_S
        # Deterministic staggered schedule inside the 24..36h pre-expiry window
        if needs_preemptive_refresh:
            seed_bytes = hashlib.sha1(f"{bdir.name}:{norm_site}".encode("utf-8")).digest()
            jitter_frac = int.from_bytes(seed_bytes[:2], "big") / 65535.0
            window_start = effective_expires_at - PREEMPTIVE_REFRESH_WINDOW_S
            window_end = effective_expires_at - STAGGER_MIN_LEAD_S
            stagger_target = window_start + jitter_frac * max(0.0, window_end - window_start)
            recommended_refresh_at: float | None = max(now, stagger_target)
        else:
            recommended_refresh_at = effective_expires_at - PREEMPTIVE_REFRESH_WINDOW_S
    else:
        remaining_seconds = None
        is_expired = False
        needs_preemptive_refresh = False
        recommended_refresh_at = None

    return {
        "browser_engine": engine,
        "site": norm_site,
        "db_found": db_found,
        "cookie_count": len(expiries),
        "cookie_expires_at": cookie_expires_at,
        "empirical_ttl_s": empirical_ttl_s,
        "empirical_expires_at": empirical_expires_at,
        "effective_expires_at": effective_expires_at,
        "remaining_seconds": remaining_seconds,
        "is_expired": is_expired,
        "needs_preemptive_refresh": needs_preemptive_refresh,
        "recommended_refresh_at": recommended_refresh_at,
    }


def resolve_rescue_base_url(default_base_url: str | None = None, *, fallback_port: int = 8770) -> str:
    """Resolve isolated rescue/checkin domain (`SKY_RESCUE_BASE_URL` first, then `normalize_public_base_url`)."""
    env_rescue = (os.environ.get("SKY_RESCUE_BASE_URL") or "").strip().rstrip("/")
    if env_rescue:
        raw = env_rescue if env_rescue.startswith(("http://", "https://")) else f"http://{env_rescue}"
        u = urlparse(raw)
        host = (u.hostname or "127.0.0.1").strip()
        if host in ("0.0.0.0", "::", "[::]", ""):
            host = "127.0.0.1"
        host_fmt = f"[{host}]" if (":" in host and not host.startswith("[")) else host
        port_fmt = f":{u.port}" if u.port else ""
        return f"{u.scheme or 'http'}://{host_fmt}{port_fmt}"
    return normalize_public_base_url(default_base_url, fallback_port=fallback_port)


# ---------------------------------------------------------------------------
# 30-Day Device-Bound Team PIN Cookie (`sky_team_pin_bind`)
# ---------------------------------------------------------------------------

class TeamPinGuard:
    """Issues and verifies 30-day `HttpOnly; SameSite=Strict` HMAC device-bound cookies for rescue/checkin."""

    COOKIE_NAME = "sky_team_pin_bind"
    DEFAULT_TTL_S = 30 * 86400

    def __init__(
        self,
        *,
        pin_code: str,
        secret_key: str | bytes | None = None,
        ttl_seconds: int = DEFAULT_TTL_S,
        secure_cookie: bool = True,
        max_failed_attempts: int = 5,
        lockout_seconds: float = 900.0,
    ) -> None:
        clean_pin = str(pin_code or "").strip()
        if not clean_pin:
            raise ValueError("pin_code must not be empty")
        self._pin_bytes = clean_pin.encode("utf-8")

        if secret_key is None:
            env_sec = os.environ.get("SKY_TEAM_PIN_SECRET", "")
            if env_sec:
                self._secret = env_sec.encode("utf-8")
            else:
                self._secret = secrets.token_bytes(32)
        elif isinstance(secret_key, bytes):
            self._secret = secret_key
        else:
            self._secret = str(secret_key).encode("utf-8")

        self.ttl_seconds = max(60, int(ttl_seconds))
        self.secure_cookie = bool(secure_cookie)
        self.max_failed_attempts = max(1, int(max_failed_attempts))
        self.lockout_seconds = max(10.0, float(lockout_seconds))
        self._fail_lock = threading.Lock()
        self._failed_attempts: dict[str, list[float]] = {}

    def verify_pin(self, candidate_pin: str) -> bool:
        cand = str(candidate_pin or "").strip().encode("utf-8")
        return hmac.compare_digest(cand, self._pin_bytes)

    @staticmethod
    def _device_digest(device_fingerprint: str) -> str:
        return hashlib.sha256((device_fingerprint or "").encode("utf-8")).hexdigest()[:16]

    def _sign_payload(self, payload_b64: str) -> str:
        return hmac.new(self._secret, payload_b64.encode("ascii"), hashlib.sha256).hexdigest()

    def issue_cookie_value(
        self,
        *,
        tenant_id: str,
        device_fingerprint: str = "",
        issued_at: float | None = None,
    ) -> str:
        iat = int(issued_at if issued_at is not None else time.time())
        exp = iat + self.ttl_seconds
        payload_obj = {
            "t": tenant_id,
            "d": self._device_digest(device_fingerprint),
            "exp": exp,
            "n": secrets.token_hex(8),
        }
        raw_json = json.dumps(payload_obj, separators=(",", ":"), sort_keys=True).encode("utf-8")
        payload_b64 = base64.urlsafe_b64encode(raw_json).decode("ascii").rstrip("=")
        sig = self._sign_payload(payload_b64)
        return f"{payload_b64}.{sig}"

    def build_set_cookie_header(
        self,
        *,
        tenant_id: str,
        device_fingerprint: str = "",
        issued_at: float | None = None,
        secure: bool | None = None,
    ) -> str:
        val = self.issue_cookie_value(
            tenant_id=tenant_id,
            device_fingerprint=device_fingerprint,
            issued_at=issued_at,
        )
        use_secure = self.secure_cookie if secure is None else bool(secure)
        parts = [
            f"{self.COOKIE_NAME}={val}",
            f"Max-Age={self.ttl_seconds}",
            "Path=/",
            "HttpOnly",
            "SameSite=Strict",
        ]
        if use_secure:
            parts.append("Secure")
        return "; ".join(parts)

    def issue_for_pin(
        self,
        pin_attempt: str,
        *,
        tenant_id: str,
        device_fingerprint: str = "",
        issued_at: float | None = None,
        secure: bool | None = None,
        rate_limit_key: str = "",
    ) -> dict[str, Any]:
        rl_key = (rate_limit_key or f"{tenant_id}:{self._device_digest(device_fingerprint)}").strip()
        now = float(issued_at if issued_at is not None else time.time())
        with self._fail_lock:
            fails = [t for t in self._failed_attempts.get(rl_key, []) if (now - t) < self.lockout_seconds]
            if fails:
                self._failed_attempts[rl_key] = fails
            else:
                self._failed_attempts.pop(rl_key, None)
            if len(fails) >= self.max_failed_attempts:
                raise PermissionError("team_pin_locked_too_many_attempts")

        if not self.verify_pin(pin_attempt):
            with self._fail_lock:
                fails = [t for t in self._failed_attempts.get(rl_key, []) if (now - t) < self.lockout_seconds]
                fails.append(now)
                self._failed_attempts[rl_key] = fails
            raise PermissionError("invalid_team_pin")

        with self._fail_lock:
            self._failed_attempts.pop(rl_key, None)

        iat = int(now)
        val = self.issue_cookie_value(
            tenant_id=tenant_id,
            device_fingerprint=device_fingerprint,
            issued_at=iat,
        )
        use_secure = self.secure_cookie if secure is None else bool(secure)
        parts = [
            f"{self.COOKIE_NAME}={val}",
            f"Max-Age={self.ttl_seconds}",
            "Path=/",
            "HttpOnly",
            "SameSite=Strict",
        ]
        if use_secure:
            parts.append("Secure")
        return {
            "ok": True,
            "cookie_name": self.COOKIE_NAME,
            "cookie_value": val,
            "set_cookie": "; ".join(parts),
            "expires_at": iat + self.ttl_seconds,
            "ttl_seconds": self.ttl_seconds,
        }

    @classmethod
    def extract_cookie_from_header(cls, cookie_value_or_header: str) -> str:
        raw = (cookie_value_or_header or "").strip()
        if "=" not in raw:
            return raw
        for segment in raw.split(";"):
            k, _, v = segment.strip().partition("=")
            if k.strip() == cls.COOKIE_NAME:
                return v.strip()
        return ""

    def verify_cookie(
        self,
        cookie_value_or_header: str,
        *,
        tenant_id: str | None = None,
        device_fingerprint: str | None = None,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        tok = self.extract_cookie_from_header(cookie_value_or_header)
        if not tok or "." not in tok:
            return {"valid": False, "reason": "missing_or_malformed_cookie"}

        payload_b64, _, sig = tok.partition(".")
        expected_sig = self._sign_payload(payload_b64)
        if not hmac.compare_digest(sig, expected_sig):
            return {"valid": False, "reason": "invalid_signature"}

        try:
            pad = "=" * (-len(payload_b64) % 4)
            obj = json.loads(base64.urlsafe_b64decode(payload_b64 + pad).decode("utf-8"))
        except Exception:  # noqa: BLE001
            return {"valid": False, "reason": "corrupt_payload"}

        if not isinstance(obj, dict):
            return {"valid": False, "reason": "corrupt_payload"}

        now = float(now_ts if now_ts is not None else time.time())
        exp = float(obj.get("exp") or 0)
        if exp <= now:
            return {"valid": False, "reason": "expired"}

        tok_tenant = str(obj.get("t") or "")
        if tenant_id is not None and tok_tenant != tenant_id:
            return {"valid": False, "reason": "tenant_mismatch"}

        if device_fingerprint is not None:
            expected_dev = self._device_digest(device_fingerprint)
            if not hmac.compare_digest(str(obj.get("d") or ""), expected_dev):
                return {"valid": False, "reason": "device_mismatch"}

        return {
            "valid": True,
            "tenant_id": tok_tenant,
            "expires_at": int(exp),
            "remaining_seconds": int(max(0, exp - now)),
        }


# ---------------------------------------------------------------------------
# Device-Grouped Morning Checkin Desk (Zero Overnight Threads / Containers)
# ---------------------------------------------------------------------------

@dataclass
class CheckinAccountItem:
    profile_name: str
    site: str
    device_label: str
    reason: str = "needs_checkin"
    remaining_seconds: float | None = None
    status: str = "pending"  # "pending" | "active_qr" | "completed" | "failed"
    activated_at: float | None = None
    completed_at: float | None = None
    qr_seq: int = 0
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_name": self.profile_name,
            "site": self.site,
            "device_label": self.device_label,
            "reason": self.reason,
            "remaining_seconds": self.remaining_seconds,
            "status": self.status,
            "activated_at": self.activated_at,
            "completed_at": self.completed_at,
            "qr_seq": self.qr_seq,
            "note": self.note,
        }


@dataclass
class CheckinBatch:
    token_hash: str
    batch_token: str
    tenant_id: str
    device_label: str
    expires_at: float
    items: list[CheckinAccountItem] = field(default_factory=list)
    active_index: int | None = None
    active_containers: int = 0
    created_at: float = field(default_factory=time.time)

    @property
    def is_expired(self) -> bool:
        return time.time() >= self.expires_at

    @property
    def remaining_seconds(self) -> int:
        return max(0, int(round(self.expires_at - time.time())))


class MorningCheckinCoordinator:
    """Device-grouped `/checkin/<batch_token>` coordinator holding 0 overnight threads or containers."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        default_ttl_seconds: float = 14400.0,
        activator: Callable[[str, CheckinAccountItem], bytes | dict[str, Any] | None] | None = None,
        qr_fetcher: Callable[[str, CheckinAccountItem], bytes] | None = None,
        deactivator: Callable[[str, CheckinAccountItem, bool], Any] | None = None,
    ) -> None:
        self._base_url = base_url
        self.default_ttl_seconds = float(default_ttl_seconds)
        self.activator = activator
        self.qr_fetcher = qr_fetcher
        self.deactivator = deactivator
        self._lock = threading.Lock()
        self._batches: dict[str, CheckinBatch] = {}
        self.active_threads: int = 0

    @property
    def base_url(self) -> str:
        return resolve_rescue_base_url(self._base_url)

    def create_batch(
        self,
        *,
        tenant_id: str,
        accounts: list[dict[str, Any]],
        device_label: str = "",
        ttl_seconds: float | None = None,
    ) -> dict[str, Any]:
        if not accounts:
            raise ValueError("accounts must not be empty")
        ttl = float(ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds)
        raw_tok = f"ck_{secrets.token_urlsafe(18)}"
        th = hash_token(raw_tok)
        label = (device_label or str(accounts[0].get("device_label") or "unassigned")).strip()
        items = [
            CheckinAccountItem(
                profile_name=str(acc.get("profile_name") or acc.get("account_id") or ""),
                site=normalize_site_domain(str(acc.get("site") or "")),
                device_label=str(acc.get("device_label") or label),
                reason=str(acc.get("reason") or "needs_checkin"),
                remaining_seconds=(
                    float(acc["remaining_seconds"]) if acc.get("remaining_seconds") is not None else None
                ),
            )
            for acc in accounts
        ]
        batch = CheckinBatch(
            token_hash=th,
            batch_token=raw_tok,
            tenant_id=tenant_id,
            device_label=label,
            expires_at=time.time() + max(60.0, ttl),
            items=items,
            active_containers=0,
        )
        with self._lock:
            self._batches[th] = batch
        return {
            "batch_token": raw_tok,
            "checkin_url": f"{self.base_url}/checkin/{raw_tok}",
            "tenant_id": tenant_id,
            "device_label": label,
            "count": len(items),
            "expires_at": batch.expires_at,
            "active_containers": 0,
            "active_threads": self.active_threads,
        }

    def create_batches_by_device(
        self,
        *,
        tenant_id: str,
        accounts: list[dict[str, Any]],
        ttl_seconds: float | None = None,
    ) -> list[dict[str, Any]]:
        """Group accounts needing re-login by `device_label` with 0 overnight threads or containers."""
        grouped: dict[str, list[dict[str, Any]]] = {}
        for acc in accounts:
            lbl = str(acc.get("device_label") or "unassigned").strip() or "unassigned"
            grouped.setdefault(lbl, []).append(acc)
        return [
            self.create_batch(
                tenant_id=tenant_id,
                accounts=group_items,
                device_label=lbl,
                ttl_seconds=ttl_seconds,
            )
            for lbl, group_items in sorted(grouped.items())
        ]

    def inspect_batch(self, batch_token: str) -> dict[str, Any] | None:
        """Read-only inspection for `GET /checkin/<batch_token>` (never activates containers)."""
        th = hash_token(batch_token)
        with self._lock:
            b = self._batches.get(th)
            if b is None:
                return None
            pending = sum(1 for it in b.items if it.status == "pending")
            completed = sum(1 for it in b.items if it.status == "completed")
            failed = sum(1 for it in b.items if it.status == "failed")
            active_item = (
                b.items[b.active_index].to_dict()
                if b.active_index is not None and 0 <= b.active_index < len(b.items)
                else None
            )
            return {
                "batch_token": b.batch_token,
                "tenant_id": b.tenant_id,
                "device_label": b.device_label,
                "usable": not b.is_expired,
                "remaining_seconds": b.remaining_seconds,
                "total": len(b.items),
                "pending_count": pending,
                "completed_count": completed,
                "failed_count": failed,
                "active_index": b.active_index,
                "active_item": active_item,
                "active_containers": b.active_containers,
                "active_threads": self.active_threads,
                "items": [it.to_dict() for it in b.items],
            }

    def start_next_account(self, batch_token: str) -> dict[str, Any]:
        """Activated ONLY when the operator clicks '开始连扫下一号'; launches 1 container & refreshes live QR."""
        th = hash_token(batch_token)
        prev_item: CheckinAccountItem | None = None
        done_payload: dict[str, Any] | None = None
        with self._lock:
            b = self._batches.get(th)
            if b is None or b.is_expired:
                raise PermissionError("Checkin batch expired or invalid")
            tenant_id = b.tenant_id
            if b.active_index is not None and 0 <= b.active_index < len(b.items):
                cur = b.items[b.active_index]
                if cur.status == "active_qr":
                    cur.status = "completed"
                    cur.completed_at = time.time()
                    prev_item = cur
                    b.active_containers = max(0, b.active_containers - 1)

            next_idx = next((i for i, it in enumerate(b.items) if it.status == "pending"), None)
            if next_idx is None:
                b.active_index = None
                done_payload = {
                    "ok": True,
                    "done": True,
                    "item": None,
                    "active_containers": b.active_containers,
                    "remaining_pending": 0,
                }
            else:
                target = b.items[next_idx]
                target.status = "active_qr"
                target.activated_at = time.time()
                target.qr_seq += 1
                b.active_index = next_idx
                b.active_containers = 1

        if done_payload is not None:
            if prev_item is not None and self.deactivator is not None:
                self.deactivator(tenant_id, prev_item, True)
            return done_payload

        qr_bytes: bytes | None = None
        try:
            if prev_item is not None and self.deactivator is not None:
                self.deactivator(tenant_id, prev_item, True)

            if self.activator is not None:
                act_res = self.activator(tenant_id, target)
                if isinstance(act_res, bytes):
                    qr_bytes = act_res
                elif isinstance(act_res, dict) and isinstance(act_res.get("qr_bytes"), bytes):
                    qr_bytes = act_res["qr_bytes"]
            elif self.qr_fetcher is not None:
                qr_bytes = self.qr_fetcher(tenant_id, target)
        except Exception:
            with self._lock:
                target.status = "pending"
                target.activated_at = None
                if b.active_index == next_idx:
                    b.active_index = None
                b.active_containers = 0
            raise

        with self._lock:
            rem_pending = sum(1 for it in b.items if it.status == "pending")
            active_containers = b.active_containers

        return {
            "ok": True,
            "done": False,
            "item": target.to_dict(),
            "qr_seq": target.qr_seq,
            "qr_frame_b64": base64.b64encode(qr_bytes).decode("ascii") if qr_bytes is not None else None,
            "active_containers": active_containers,
            "remaining_pending": rem_pending,
        }

    def refresh_active_qr(self, batch_token: str) -> dict[str, Any]:
        """Hot-refresh the live QR frame for the currently active account."""
        th = hash_token(batch_token)
        with self._lock:
            b = self._batches.get(th)
            if b is None or b.is_expired:
                raise PermissionError("Checkin batch expired or invalid")
            if b.active_index is None or not (0 <= b.active_index < len(b.items)):
                raise RuntimeError("No active account in checkin batch")
            target = b.items[b.active_index]
            if target.status != "active_qr":
                raise RuntimeError("Current account is not active for QR scanning")
            target.qr_seq += 1
            tenant_id = b.tenant_id
            seq = target.qr_seq

        qr_bytes = self.qr_fetcher(tenant_id, target) if self.qr_fetcher is not None else b""
        return {
            "ok": True,
            "profile_name": target.profile_name,
            "site": target.site,
            "qr_seq": seq,
            "qr_frame_b64": base64.b64encode(qr_bytes).decode("ascii") if qr_bytes else None,
        }

    def complete_current(
        self,
        batch_token: str,
        *,
        success: bool = True,
        note: str = "",
    ) -> dict[str, Any]:
        """Mark the active account finished and release its temporary container."""
        th = hash_token(batch_token)
        with self._lock:
            b = self._batches.get(th)
            if b is None or b.is_expired:
                raise PermissionError("Checkin batch expired or invalid")
            if b.active_index is None or not (0 <= b.active_index < len(b.items)):
                raise RuntimeError("No active account to complete")
            target = b.items[b.active_index]
            target.status = "completed" if success else "failed"
            target.completed_at = time.time()
            target.note = str(note or "")[:240]
            b.active_index = None
            b.active_containers = max(0, b.active_containers - 1)
            tenant_id = b.tenant_id
            pending = sum(1 for it in b.items if it.status == "pending")
            completed = sum(1 for it in b.items if it.status == "completed")

        if self.deactivator is not None:
            self.deactivator(tenant_id, target, success)

        return {
            "ok": True,
            "profile_name": target.profile_name,
            "status": target.status,
            "pending_count": pending,
            "completed_count": completed,
            "all_done": pending == 0,
            "active_containers": 0,
        }

    def reap_expired_batches(self) -> int:
        """Scan expired checkin batches holding active QR containers, mark them expired, and deactivate them."""
        to_deactivate: list[tuple[str, CheckinAccountItem]] = []
        with self._lock:
            for b in self._batches.values():
                if not b.is_expired:
                    continue
                if b.active_index is not None and 0 <= b.active_index < len(b.items):
                    cur = b.items[b.active_index]
                    if cur.status == "active_qr":
                        cur.status = "expired"
                        cur.completed_at = time.time()
                        b.active_containers = max(0, b.active_containers - 1)
                        b.active_index = None
                        to_deactivate.append((b.tenant_id, cur))
                else:
                    for it in b.items:
                        if it.status == "active_qr":
                            it.status = "expired"
                            it.completed_at = time.time()
                            b.active_containers = max(0, b.active_containers - 1)
                            to_deactivate.append((b.tenant_id, it))
        reaped = 0
        for tenant_id, item in to_deactivate:
            reaped += 1
            if self.deactivator is not None:
                try:
                    self.deactivator(tenant_id, item, False)
                except Exception:  # noqa: BLE001
                    pass
        return reaped


def render_checkin_html(
    batch_token: str,
    info: dict[str, Any] | None,
    *,
    require_pin: bool = False,
    pin_verified: bool = True,
) -> str:
    """Render link-preview-safe `/checkin/<batch_token>` device-grouped morning QR scan console."""
    if not info or not info.get("usable"):
        return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>早间连扫批次已失效 · skydive-open</title>
  <style>
    :root {{ color-scheme: light dark; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Segoe UI", sans-serif; }}
    body {{ margin: 0; padding: 24px; background: Canvas; color: CanvasText; }}
    .card {{ max-width: 520px; margin: 10vh auto; padding: 24px; border: 1px solid GrayText; border-radius: 8px; }}
  </style>
</head>
<body>
  <main class="card">
    <h1>该早间连扫签到链接已过期或无效</h1>
    <p>未激活任何容器，请在控制台重新生成对应设备的连扫批次。</p>
  </main>
</body>
</html>"""

    device_label = html.escape(str(info.get("device_label") or "未分配设备"))
    rem_s = int(info.get("remaining_seconds") or 0)
    total = int(info.get("total") or 0)
    completed = int(info.get("completed_count") or 0)
    pending = int(info.get("pending_count") or 0)
    items = list(info.get("items") or [])

    if require_pin and not pin_verified:
        return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>团队安全 PIN 验证 · {device_label}</title>
  <style>
    :root {{ color-scheme: light dark; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Segoe UI", sans-serif; }}
    body {{ margin: 0; padding: 24px; background: #f3f5f8; color: #101620; }}
    @media (prefers-color-scheme: dark) {{ body {{ background: #0c0f14; color: #edf1f7; }} }}
    .pin-card {{ max-width: 420px; margin: 12vh auto; padding: 24px; border: 1px solid #5c6b80; border-radius: 8px; }}
    .pin-card input, .pin-card button {{ width: 100%; min-height: 44px; margin-top: 12px; padding: 0 12px; border-radius: 6px; font: inherit; }}
    .btn-primary {{ background: #0f56b3; color: #fff; border: none; font-weight: 600; cursor: pointer; }}
  </style>
</head>
<body>
  <main class="pin-card">
    <h1>设备 {device_label} 早间连扫验证</h1>
    <p>为防止免登短链外泄到打码群，请输入团队安全 PIN 绑定本机浏览器（30 天免重复输入，Cookie 带 HttpOnly 与 SameSite=Strict）。</p>
    <form id="pin-form" method="post" action="/api/checkin/{html.escape(batch_token)}/pin">
      <input id="team-pin" name="pin" type="password" inputmode="numeric" autocomplete="one-time-code" placeholder="输入团队安全 PIN" required>
      <p id="pin-err" style="color:#c62828;font-size:13px;margin:8px 0 0;min-height:18px;"></p>
      <button type="submit" class="btn-primary">验证并绑定本机</button>
    </form>
  </main>
  <script>
    const f = document.getElementById('pin-form');
    const errEl = document.getElementById('pin-err');
    if (f) {{
      f.addEventListener('submit', async (ev) => {{
        ev.preventDefault();
        if (errEl) errEl.textContent = '';
        const pinVal = (document.getElementById('team-pin') || {{}}).value || '';
        const r = await fetch(f.action, {{
          method: 'POST',
          headers: {{'Content-Type': 'application/json'}},
          body: JSON.stringify({{pin: pinVal}}),
        }});
        if (r.ok) {{ window.location.reload(); return; }}
        const j = await r.json().catch(() => ({{}}));
        if (errEl) errEl.textContent = j.error || ('PIN 验证失败 (' + r.status + ')');
      }});
    }}
  </script>
</body>
</html>"""

    rows_html = []
    for idx, it in enumerate(items, start=1):
        pname = html.escape(str(it.get("profile_name") or ""))
        site = html.escape(str(it.get("site") or ""))
        st = html.escape(str(it.get("status") or "pending"))
        reason = html.escape(str(it.get("reason") or "needs_checkin"))
        rows_html.append(
            f"<tr><td class=\"num\">{idx}</td><td class=\"mono\">{pname}</td>"
            f"<td class=\"mono\">{site}</td><td>{reason}</td><td><span class=\"badge\">{st}</span></td></tr>"
        )
    table_body = "\n".join(rows_html)

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>早间分组连扫台 · {device_label} · skydive-open</title>
  <style>
    :root {{ color-scheme: light dark; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Segoe UI", sans-serif; }}
    body {{ margin: 0; background: #f3f5f8; color: #101620; }}
    @media (prefers-color-scheme: dark) {{ body {{ background: #0c0f14; color: #edf1f7; }} }}
    .wrap {{ max-width: 920px; margin: 0 auto; padding: 20px 16px; }}
    .bar {{ display: flex; flex-wrap: wrap; gap: 12px; justify-content: space-between; align-items: center; padding: 14px 16px; border: 1px solid #cfd7e3; border-radius: 8px; margin-bottom: 16px; }}
    .num, .mono {{ font-family: ui-monospace, Menlo, Consolas, monospace; font-variant-numeric: tabular-nums; }}
    .actions {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 16px; }}
    .btn {{ min-height: 44px; padding: 0 16px; border-radius: 6px; border: 1px solid #5c6b80; font: inherit; font-weight: 600; cursor: pointer; }}
    .btn-primary {{ background: #0f56b3; color: #fff; border-color: transparent; }}
    .qr-box {{ padding: 16px; border: 1px solid #cfd7e3; border-radius: 8px; margin-bottom: 16px; text-align: center; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
    th, td {{ text-align: left; padding: 10px 8px; border-bottom: 1px solid #cfd7e3; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 4px; border: 1px solid #5c6b80; font-size: 12px; }}
  </style>
</head>
<body>
  <main class="wrap">
    <header class="bar">
      <div>
        <strong>物理手机分组：{device_label}</strong>
        <div class="mono" style="font-size:13px;">已完成 {completed}/{total} · 待扫码 {pending} · 剩余 {rem_s}s</div>
      </div>
      <span class="badge">零隔夜挂起线程 · 按需点开即刷活码</span>
    </header>
    <section class="actions">
      <button type="button" id="btn-next-scan" class="btn btn-primary">开始连扫下一号</button>
      <button type="button" id="btn-refresh-qr" class="btn">热刷新二维码</button>
      <button type="button" id="btn-confirm-done" class="btn">已完成扫码，确认登录</button>
    </section>
    <section class="qr-box">
      <img id="qr-img" alt="实时刷新登录二维码" style="max-width:360px;max-height:360px;display:none;margin:0 auto;">
      <p id="scan-status">点击「开始连扫下一号」后才会拉起对应云工位并生成最新鲜活二维码。</p>
    </section>
    <table>
      <thead><tr><th class="num">#</th><th>账号</th><th>平台</th><th>原因</th><th>状态</th></tr></thead>
      <tbody>{table_body}</tbody>
    </table>
  </main>
  <script>
  (() => {{
    const TOKEN = {json.dumps(batch_token)};
    const imgEl = document.getElementById('qr-img');
    const stEl = document.getElementById('scan-status');
    document.getElementById('btn-next-scan').addEventListener('click', async () => {{
      const r = await fetch(`/api/checkin/${{encodeURIComponent(TOKEN)}}/next`, {{ method: 'POST' }});
      const d = await r.json().catch(() => ({{}}));
      if (d.done) {{ stEl.textContent = '本设备待连扫账号已全部完成！'; imgEl.style.display = 'none'; return; }}
      if (d.qr_frame_b64) {{ imgEl.src = 'data:image/jpeg;base64,' + d.qr_frame_b64; imgEl.style.display = 'block'; }}
      stEl.textContent = d.item ? `正在连扫：${{d.item.profile_name}} (${{d.item.site}})` : '已激活';
    }});
    document.getElementById('btn-refresh-qr').addEventListener('click', async () => {{
      const r = await fetch(`/api/checkin/${{encodeURIComponent(TOKEN)}}/refresh`, {{ method: 'POST' }});
      const d = await r.json().catch(() => ({{}}));
      if (d.qr_frame_b64) {{ imgEl.src = 'data:image/jpeg;base64,' + d.qr_frame_b64; imgEl.style.display = 'block'; }}
    }});
    document.getElementById('btn-confirm-done').addEventListener('click', async () => {{
      await fetch(`/api/checkin/${{encodeURIComponent(TOKEN)}}/complete`, {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: JSON.stringify({{success:true}}) }});
      location.reload();
    }});
  }})();
  </script>
</body>
</html>"""
