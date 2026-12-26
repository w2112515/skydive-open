"""Dual-Tier Active & `cgroup.freeze` Rescue Slot Pool + Pure-Graphics Dumb Sandbox Executor.

Prevents head-of-line deadlocks: when a slot enters `waiting_rescue` (QR login / CAPTCHA) and no human
currently has the rescue stream open, the slot is immediately frozen (`docker pause` / `cgroup.freeze`
or `SIGSTOP`, 0% CPU) and moved to the independent `frozen_rescue_slots` tier—instantly releasing its
active compute quota so queued healthy accounts keep running without stalling!
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .desktop import (
    _FORBIDDEN_BROWSER_FLAGS,
    Desktop,
    clean_singleton_locks,
    configure_camoufox_profile_dir,
    ensure_chromium_clean_prefs,
)
from .profiles import (
    CHROMIUM_VOLATILE_CACHE_DIRS,
    VOLATILE_CACHE_DIRS,
    Profile,
    ProfileStore,
    quarantine_dangerous_downloads,
)
from .proxy import LocalProxyBridge


class SlotBusyError(RuntimeError):
    """Raised when a profile already holds an exclusive active or frozen lease."""


class RescueSlotsExhaustedError(RuntimeError):
    """Raised when `max_frozen_rescue_slots` (or per-tenant rescue quota) is full."""


@dataclass
class DesktopSlotLease:
    slot_id: str
    tenant_id: str
    profile_name: str
    backend: str  # "docker" | "process" | "mock"
    width: int = 1366
    height: int = 768
    state: str = "active"  # "active" | "frozen_rescue" | "hibernated_rescue" | "live_rescue" | "closed"
    desk: Any = None
    container_name: str | None = None
    display_num: int | None = None
    host_xsock_link: Path | None = None
    staged_workspace: Path | None = None
    persistent_browser_dir: Path | None = None
    persistent_media_dir: Path | None = None
    warm_claimed: bool = False
    proxy_bridge: LocalProxyBridge | None = None
    socket_root: Path | None = None
    hibernated_profile: Profile | None = None
    hibernated_url: str | None = None
    rescue_reason: str = ""
    created_at: float = field(default_factory=time.time)
    frozen_at: float | None = None

    @property
    def profile_key(self) -> str:
        return f"{self.tenant_id}:{self.profile_name}"


class DualTierSlotManager:
    """Manages `max_active_slots` compute slots + `max_frozen_rescue_slots` zero-CPU frozen slots.

    Also enforces strict `per-profile` mutual exclusion so `pulse_24x7` and `on_demand` can never
    corrupt a profile's SQLite `Cookies` by opening two browsers on the same `browser_data/` folder.
    """

    def __init__(
        self,
        profile_store: ProfileStore,
        *,
        max_active_slots: int = 2,
        max_frozen_rescue_slots: int = 8,
        max_rescue_per_tenant: int = 4,
        warm_pool_size: int | None = None,
        backend: str | None = None,
        docker_image: str = "skydive-slot:latest",
        camoufox_docker_image: str | None = None,
        runtime_dir: str | Path | None = None,
        host_x11_dir: str | Path = "/tmp/.X11-unix",
    ):
        self.profile_store = profile_store
        self.max_active_slots = max(1, int(max_active_slots))
        self.max_frozen_rescue_slots = max(1, int(max_frozen_rescue_slots))
        self.max_rescue_per_tenant = max(1, int(max_rescue_per_tenant))
        self.backend = (backend or os.environ.get("SKY_EXECUTOR") or self._auto_backend()).lower()
        self.docker_image = docker_image
        self.camoufox_docker_image = (
            camoufox_docker_image
            or os.environ.get("SKY_CAMOUFOX_DOCKER_IMAGE")
            or ("skydive-slot:camoufox" if docker_image == "skydive-slot:latest" else docker_image)
        )
        self.runtime_dir = Path(runtime_dir or (profile_store.root / ".runtime_slots"))
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.host_x11_dir = Path(host_x11_dir)
        if warm_pool_size is None:
            warm_pool_size = int(os.environ.get("SKY_WARM_POOL_SIZE", "0"))
        self.warm_pool_size = max(0, int(warm_pool_size))

        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._active: dict[str, DesktopSlotLease] = {}
        self._frozen: dict[str, DesktopSlotLease] = {}
        self._profile_leases: dict[str, str] = {}  # "tenant:profile" -> slot_id
        self._allocated_displays: set[int] = set()
        self._resuming_waiters: int = 0
        self._warm_standby: list[dict[str, Any]] = []
        self._closed = False
        if self.backend == "docker" and self.warm_pool_size > 0:
            threading.Thread(target=self.replenish_warm_pool, name="sky-warm-pool", daemon=True).start()

    @staticmethod
    def _auto_backend() -> str:
        if shutil.which("docker"):
            return "docker"
        if shutil.which("Xvfb"):
            return "process"
        return "mock"

    def snapshot_stats(self, *, tenant_id: str | None = None, include_profiles: bool = False) -> dict[str, Any]:
        with self._lock:
            hib_cnt = sum(1 for s in self._frozen.values() if s.state == "hibernated_rescue")
            stats: dict[str, Any] = {
                "backend": self.backend,
                "active_slots": len(self._active),
                "max_active_slots": self.max_active_slots,
                "frozen_rescue_slots": len(self._frozen),
                "hibernated_rescue_slots": hib_cnt,
                "max_frozen_rescue_slots": self.max_frozen_rescue_slots,
                "warm_standby_slots": len(self._warm_standby),
                "resuming_waiters": self._resuming_waiters,
            }
            if include_profiles:
                if tenant_id is not None:
                    prefix = f"{tenant_id}:"
                    stats["leased_profiles"] = sorted(
                        k[len(prefix):] for k in self._profile_leases if k.startswith(prefix)
                    )
                else:
                    stats["leased_profiles"] = sorted(self._profile_leases.keys())
            return stats

    def has_resuming_waiters(self) -> bool:
        with self._lock:
            return self._resuming_waiters > 0

    def _alloc_display_num(self) -> int:
        """Allocate a collision-free X11 display number `:110`..`:899` compatible with `python-xlib`."""
        with self._lock:
            for num in range(110, 900):
                if num in self._allocated_displays:
                    continue
                cand_sock = self.host_x11_dir / f"X{num}"
                cand_lock = Path(f"/tmp/.X{num}-lock")
                if cand_sock.exists() or cand_sock.is_symlink() or cand_lock.exists():
                    continue
                self._allocated_displays.add(num)
                return num
        raise RuntimeError("No free X11 display numbers available in range 110..899")

    def _release_display_num(self, num: int | None, link_path: Path | None) -> None:
        if link_path is not None:
            try:
                if link_path.is_symlink():
                    link_path.unlink(missing_ok=True)
            except OSError:
                pass
        if num is not None:
            with self._lock:
                self._allocated_displays.discard(num)

    def is_profile_busy(self, tenant_id: str, profile_name: str) -> bool:
        with self._lock:
            return f"{tenant_id}:{profile_name}" in self._profile_leases

    def acquire(
        self,
        profile: Profile,
        *,
        url: str | None = None,
        timeout: float = 30.0,
    ) -> DesktopSlotLease:
        """Wait for an available `active_slot` and exclusive `per-profile` lock, then boot the sandbox."""
        pkey = f"{profile.tenant_id}:{profile.name}"
        deadline = time.time() + max(0.05, timeout)
        slot_id = f"slot-{secrets.token_hex(4)}"

        with self._cond:
            if pkey in self._profile_leases:
                raise SlotBusyError(f"Profile {pkey!r} is already running or awaiting rescue")
            # Yield priority to human-rescued slots waiting in `resume_to_active()`!
            while len(self._active) >= self.max_active_slots or self._resuming_waiters > 0:
                rem = deadline - time.time()
                if rem <= 0:
                    raise TimeoutError("Timed out waiting for an available active desktop slot")
                self._cond.wait(min(rem, 0.5))
                if pkey in self._profile_leases:
                    raise SlotBusyError(f"Profile {pkey!r} became leased while queued")

            w, h = profile.window or (1366, 768)
            lease = DesktopSlotLease(
                slot_id=slot_id,
                tenant_id=profile.tenant_id,
                profile_name=profile.name,
                backend=self.backend,
                width=int(w),
                height=int(h),
                state="active",
            )
            self._active[slot_id] = lease
            self._profile_leases[pkey] = slot_id

        try:
            self._boot_sandbox(lease, profile, url=url or profile.start_url)
            return lease
        except BaseException:
            self.release(lease)
            raise

    def freeze_for_rescue(
        self,
        lease: DesktopSlotLease,
        *,
        reason: str = "",
        last_url: str | None = None,
    ) -> None:
        """Freeze container/process (0% CPU) and move out of `active_slots` so queued tasks proceed immediately!"""
        if last_url and str(last_url).startswith(("http://", "https://")):
            lease.hibernated_url = str(last_url)
        elif not lease.hibernated_url and lease.desk is not None and hasattr(lease.desk, "read_clipboard"):
            try:
                clip_u = str(lease.desk.read_clipboard() or "").strip()
                if clip_u.startswith(("http://", "https://")):
                    lease.hibernated_url = clip_u
            except Exception:  # noqa: BLE001
                pass
        with self._cond:
            if reason:
                lease.rescue_reason = str(reason)
            if lease.state in ("frozen_rescue", "hibernated_rescue"):
                return
            active_frozen = [s for s in self._frozen.values() if s.state == "frozen_rescue"]
            tenant_frozen = sum(1 for s in active_frozen if s.tenant_id == lease.tenant_id)
            if len(active_frozen) >= self.max_frozen_rescue_slots or tenant_frozen >= self.max_rescue_per_tenant:
                raise RescueSlotsExhaustedError("Frozen rescue slot pool quota reached")

            self._suspend_compute(lease)
            self._active.pop(lease.slot_id, None)
            lease.state = "frozen_rescue"
            lease.frozen_at = time.time()
            self._frozen[lease.slot_id] = lease
            # Wake queued healthy accounts waiting in `acquire()`!
            self._cond.notify_all()

    @staticmethod
    def _is_dynamic_challenge_reason(reason: str) -> bool:
        low = (reason or "").lower()
        return any(k in low for k in ("captcha", "2fa", "slider", "challenge", "qr"))

    def hibernate_idle_rescues(
        self,
        *,
        idle_seconds: float = 180.0,
        protect_live_challenges: bool = True,
        challenge_idle_seconds: float | None = None,
    ) -> int:
        """Flush Cookies to disk and destroy containers frozen >= `idle_seconds` (reclaiming 100% physical RAM!).

        When `protect_live_challenges=True` and the frozen pool is not full, dynamic CAPTCHA/2FA challenge
        containers retain their live DOM nonce up to `challenge_idle_seconds` (default 720s) so human clicks
        don't hit a dead challenge session.
        """
        now = time.time()
        eff_challenge_idle = (
            float(challenge_idle_seconds)
            if challenge_idle_seconds is not None
            else max(float(idle_seconds), float(os.environ.get("SKY_CHALLENGE_HIBERNATE_SECONDS", "720.0")))
        )
        targets: list[DesktopSlotLease] = []
        with self._cond:
            pool_pressured = len(self._frozen) >= self.max_frozen_rescue_slots
            for lease in self._frozen.values():
                if lease.state != "frozen_rescue" or lease.frozen_at is None:
                    continue
                threshold = (
                    eff_challenge_idle
                    if (
                        protect_live_challenges
                        and not pool_pressured
                        and self._is_dynamic_challenge_reason(lease.rescue_reason)
                    )
                    else float(idle_seconds)
                )
                if (now - lease.frozen_at) >= threshold:
                    lease.state = "hibernating"
                    targets.append(lease)

        hibernated = 0
        for lease in targets:
            try:
                self._resume_compute(lease)
                self._teardown_sandbox(lease)
                self.profile_store.prune_volatile_caches(lease.profile_name, tenant_id=lease.tenant_id)
            finally:
                with self._cond:
                    if lease.state == "hibernating" and lease.slot_id in self._frozen:
                        lease.state = "hibernated_rescue"
                        hibernated += 1
                    self._cond.notify_all()
        return hibernated

    def thaw_for_live_rescue(self, lease: DesktopSlotLease) -> None:
        """Unfreeze `<5ms` (or hot-remount hibernated profile `<1.2s`) when human activates `/rescue/<token>`."""
        need_reboot = False
        with self._cond:
            while lease.state in ("hibernating", "thawing"):
                self._cond.wait(0.2)
            if lease.state == "closed":
                raise RuntimeError("Slot has already been closed")
            if lease.state == "live_rescue" and lease.desk is not None:
                return
            if lease.state == "hibernated_rescue" or lease.desk is None:
                need_reboot = True
                lease.state = "thawing"
            else:
                self._resume_compute(lease)
                lease.state = "live_rescue"
                self._cond.notify_all()
                return

        if need_reboot:
            try:
                prof = lease.hibernated_profile or self.profile_store.load(lease.profile_name, tenant_id=lease.tenant_id)
                self._boot_sandbox(
                    lease,
                    prof,
                    url=lease.hibernated_url or prof.start_url,
                    restore_session=True,
                )
            except BaseException:
                with self._cond:
                    if lease.state == "thawing":
                        lease.state = "hibernated_rescue"
                    self._cond.notify_all()
                raise
            with self._cond:
                if lease.state == "closed":
                    self._cond.notify_all()
                    self._teardown_sandbox(lease)
                    raise RuntimeError("Slot closed during thaw")
                lease.state = "live_rescue"
                self._cond.notify_all()

    def resume_to_active(self, lease: DesktopSlotLease, *, timeout: float = 900.0) -> None:
        """Re-claim an `active_slot` with strict priority over queued tasks after human clicks 'Hand back to AI'."""
        deadline = time.time() + max(0.1, timeout)
        need_reboot = False
        with self._cond:
            while lease.state in ("hibernating", "thawing"):
                rem = deadline - time.time()
                if rem <= 0:
                    raise TimeoutError("Timed out waiting for slot transition before resume")
                self._cond.wait(min(rem, 0.2))
            if lease.slot_id in self._active:
                self._resume_compute(lease)
                lease.state = "active"
                return
            self._resuming_waiters += 1
            try:
                while len(self._active) >= self.max_active_slots or lease.state in ("hibernating", "thawing"):
                    rem = deadline - time.time()
                    if rem <= 0:
                        raise TimeoutError("Timed out reclaiming active compute slot after rescue")
                    self._cond.wait(min(rem, 0.4))
                self._frozen.pop(lease.slot_id, None)
                if lease.state == "hibernated_rescue" or lease.desk is None:
                    need_reboot = True
                    lease.state = "thawing"
                else:
                    self._resume_compute(lease)
                    lease.state = "active"
                lease.frozen_at = None
                self._active[lease.slot_id] = lease
            finally:
                self._resuming_waiters = max(0, self._resuming_waiters - 1)
                self._cond.notify_all()
        if need_reboot:
            try:
                prof = lease.hibernated_profile or self.profile_store.load(lease.profile_name, tenant_id=lease.tenant_id)
                self._boot_sandbox(
                    lease,
                    prof,
                    url=lease.hibernated_url or prof.start_url,
                    restore_session=True,
                )
            except BaseException:
                with self._cond:
                    self._active.pop(lease.slot_id, None)
                    lease.state = "closed"
                    self._cond.notify_all()
                raise
            with self._cond:
                lease.state = "active"
                self._cond.notify_all()

    def release(self, lease: DesktopSlotLease) -> None:
        """Gracefully flush browser cookies, destroy sandbox, prune caches, and THEN wake next queued task."""
        with self._cond:
            while lease.state in ("hibernating", "thawing"):
                self._cond.wait(0.2)
            if lease.state in ("closing", "closed"):
                return
            was_frozen = lease.state == "frozen_rescue"
            lease.state = "closing"

        try:
            if was_frozen:
                # Must unfreeze briefly so Chromium/Camoufox can handle SIGTERM & flush SQLite WAL cleanly!
                self._resume_compute(lease)
            self._teardown_sandbox(lease)
            quarantine_dangerous_downloads(
                self.profile_store.media_dir(lease.profile_name, tenant_id=lease.tenant_id)
            )
            self.profile_store.prune_volatile_caches(lease.profile_name, tenant_id=lease.tenant_id)
        finally:
            with self._cond:
                lease.state = "closed"
                self._active.pop(lease.slot_id, None)
                self._frozen.pop(lease.slot_id, None)
                if self._profile_leases.get(lease.profile_key) == lease.slot_id:
                    self._profile_leases.pop(lease.profile_key, None)
                self._cond.notify_all()

        if self.backend == "docker" and self.warm_pool_size > 0 and not self._closed:
            threading.Thread(target=self.replenish_warm_pool, name="sky-warm-replenish", daemon=True).start()

    def shutdown(self) -> None:
        """Destroy idle warm standby containers and safely tear down any remaining active/frozen leases."""
        with self._cond:
            self._closed = True
            warm_list = list(self._warm_standby)
            self._warm_standby.clear()
            remaining_leases: list[tuple[DesktopSlotLease, bool]] = []
            for lease in list(self._active.values()):
                if lease.state not in ("closing", "closed"):
                    lease.state = "closing"
                    remaining_leases.append((lease, False))
            for lease in list(self._frozen.values()):
                if lease.state not in ("closing", "closed"):
                    was_frozen = lease.state == "frozen_rescue"
                    lease.state = "closing"
                    remaining_leases.append((lease, was_frozen))
            self._active.clear()
            self._frozen.clear()
            self._profile_leases.clear()
            self._cond.notify_all()

        for lease, was_frozen in remaining_leases:
            try:
                if was_frozen:
                    try:
                        self._resume_compute(lease)
                    except Exception:  # noqa: BLE001
                        pass
                self._teardown_sandbox(lease)
                try:
                    quarantine_dangerous_downloads(
                        self.profile_store.media_dir(lease.profile_name, tenant_id=lease.tenant_id)
                    )
                except Exception:  # noqa: BLE001
                    pass
                try:
                    self.profile_store.prune_volatile_caches(lease.profile_name, tenant_id=lease.tenant_id)
                except Exception:  # noqa: BLE001
                    pass
            except Exception:  # noqa: BLE001
                pass
            finally:
                with self._cond:
                    lease.state = "closed"
                    self._cond.notify_all()

        for item in warm_list:
            try:
                subprocess.run(["docker", "rm", "-f", item["container_name"]],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            except OSError:
                pass
            self._release_display_num(item.get("display_num"), item.get("host_xsock_link"))
            shutil.rmtree(item["slot_dir"], ignore_errors=True)

    # -- warm standby container pool (`CMD ["standby"]`) --------------------
    def replenish_warm_pool(self, *, width: int = 1366, height: int = 768) -> int:
        """Pre-boot pure-graphics `--network=none` standby containers (~22MB RAM, 0% CPU, 0 tenant data)."""
        if self.backend != "docker" or self.warm_pool_size <= 0 or self._closed:
            return 0
        spawned = 0
        while not self._closed:
            with self._lock:
                if len(self._warm_standby) >= self.warm_pool_size:
                    break
            try:
                item = self._spawn_one_warm_standby(width=width, height=height)
            except Exception:  # noqa: BLE001
                break
            with self._lock:
                if self._closed or len(self._warm_standby) >= self.warm_pool_size:
                    try:
                        subprocess.run(["docker", "rm", "-f", item["container_name"]],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                    except OSError:
                        pass
                    self._release_display_num(item["display_num"], item["host_xsock_link"])
                    shutil.rmtree(item["slot_dir"], ignore_errors=True)
                    break
                self._warm_standby.append(item)
                spawned += 1
        return spawned

    @staticmethod
    def _resolve_container_user_and_chown(*paths: Path) -> str:
        """Keep Docker slots non-root (`10001:10001` `skyuser`) even when the host daemon runs as `root` (`0:0`)."""
        if not hasattr(os, "getuid") or not hasattr(os, "getgid"):
            return "10001:10001"
        uid = os.getuid()
        gid = os.getgid()
        if uid != 0:
            return f"{uid}:{gid}"
        target_uid, target_gid = 10001, 10001
        for p in paths:
            if p is None or not p.exists():
                continue
            try:
                os.chown(p, target_uid, target_gid)
            except OSError:
                pass
            if p.is_dir():
                for cur_r, dirs, files in os.walk(p):
                    try:
                        os.chown(cur_r, target_uid, target_gid)
                    except OSError:
                        pass
                    for d in dirs:
                        try:
                            os.chown(os.path.join(cur_r, d), target_uid, target_gid)
                        except OSError:
                            pass
                    for f in files:
                        try:
                            os.chown(os.path.join(cur_r, f), target_uid, target_gid)
                        except OSError:
                            pass
        return f"{target_uid}:{target_gid}"

    def _spawn_one_warm_standby(self, *, width: int = 1366, height: int = 768) -> dict[str, Any]:
        warm_id = f"warm-{secrets.token_hex(4)}"
        disp_num = self._alloc_display_num()
        slot_dir = (self.runtime_dir / warm_id).resolve()
        x11_dir = slot_dir / "x11"
        proxy_dir = slot_dir / "proxy"
        ws_dir = slot_dir / "workspace"
        (ws_dir / "browser_data").mkdir(parents=True, exist_ok=True)
        (ws_dir / "media").mkdir(parents=True, exist_ok=True)
        x11_dir.mkdir(parents=True, exist_ok=True)
        proxy_dir.mkdir(parents=True, exist_ok=True)

        self.host_x11_dir.mkdir(parents=True, exist_ok=True)
        host_link = self.host_x11_dir / f"X{disp_num}"
        xsock = x11_dir / f"X{disp_num}"
        cname = f"sky-{warm_id}"
        uid_gid = self._resolve_container_user_and_chown(x11_dir, ws_dir)
        try:
            os.chmod(proxy_dir, 0o755)
        except OSError:
            pass
        mem_limit = os.environ.get("SKY_SLOT_MEMORY_LIMIT", "1536m")
        swap_limit = os.environ.get("SKY_SLOT_SWAP_LIMIT", "2048m")
        tmpfs_size = os.environ.get("SKY_SLOT_TMPFS_SIZE", "384m")
        warm_engine = (os.environ.get("SKY_WARM_POOL_ENGINE") or "chromium").strip().lower()
        warm_image = self.camoufox_docker_image if warm_engine == "camoufox" else self.docker_image
        cmd = [
            "docker", "run", "-d", "--rm",
            "--name", cname,
            "--hostname", "sky-slot",
            "--user", uid_gid,
            "--network", "none",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--shm-size", "256m",
            "--memory", mem_limit,
            "--memory-swap", swap_limit,
            "-e", "HOME=/tmp/skyhome",
            "-e", "XDG_CACHE_HOME=/tmp/skyhome/.cache",
            "-e", "XDG_CONFIG_HOME=/tmp/skyhome/.config",
            "-e", "XDG_DOWNLOAD_DIR=/workspace/media",
            "-e", f"SKY_WIDTH={width}",
            "-e", f"SKY_HEIGHT={height}",
            "-e", f"SKY_DISPLAY_NUM={disp_num}",
            "-v", f"{x11_dir}:/tmp/.X11-unix:rw",
            "-v", f"{ws_dir}:/workspace:rw",
            "-v", f"{proxy_dir}:/run/sky-proxy:ro",
            "--tmpfs", f"/tmp:rw,nosuid,nodev,mode=1777,size={tmpfs_size}",
            warm_image,
            "standby",
        ]
        try:
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15.0)
            for _ in range(120):
                if xsock.exists():
                    break
                time.sleep(0.03)
            host_link.unlink(missing_ok=True)
            try:
                host_link.symlink_to(xsock)
            except OSError:
                if os.name != "nt":
                    raise
                host_link.write_text(str(xsock), encoding="utf-8")
            return {
                "warm_id": warm_id,
                "image": warm_image,
                "container_name": cname,
                "display_num": disp_num,
                "slot_dir": slot_dir,
                "x11_dir": x11_dir,
                "proxy_dir": proxy_dir,
                "ws_dir": ws_dir,
                "host_xsock_link": host_link,
                "width": width,
                "height": height,
            }
        except BaseException:
            subprocess.run(["docker", "rm", "-f", cname],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            self._release_display_num(disp_num, host_link)
            shutil.rmtree(slot_dir, ignore_errors=True)
            raise

    @staticmethod
    def _sync_tree(src: Path, dst: Path, *, exclude_top: frozenset[str] = frozenset()) -> None:
        dst.mkdir(parents=True, exist_ok=True)
        if not src.exists():
            return
        src_root = src.resolve()
        skip_locks = frozenset({"SingletonLock", "SingletonCookie", "SingletonSocket", ".parentlock", "lock"})

        def _ignore(cur_dir: str, names: list[str]) -> set[str]:
            rel_base = Path(cur_dir).resolve().relative_to(src_root)
            ignored: set[str] = set()
            for nm in names:
                if nm in skip_locks:
                    ignored.add(nm)
                    continue
                rel_p = (rel_base / nm).as_posix()
                if rel_p in exclude_top or nm in exclude_top:
                    ignored.add(nm)
            return ignored

        for item in src_root.iterdir():
            if item.name in exclude_top or item.name in skip_locks:
                continue
            target = dst / item.name
            if item.is_dir():
                if target.exists():
                    shutil.rmtree(target, ignore_errors=True)
                shutil.copytree(item, target, symlinks=True, ignore=_ignore, ignore_dangling_symlinks=True)
            elif item.is_file():
                shutil.copy2(item, target)

    def _image_for_profile(self, profile: Profile) -> str:
        if (profile.browser_engine or "chromium").lower() == "camoufox":
            return self.camoufox_docker_image
        return self.docker_image

    @staticmethod
    def _camoufox_env_flags(cam_cfg: str | None, os_fp: str | None) -> list[str]:
        if not cam_cfg:
            return []
        flags = [
            "-e", f"CAMOU_CONFIG={cam_cfg}",
            "-e", f"CAMOUFOX_CONFIG={cam_cfg}",
            "-e", f"SKY_OS_FINGERPRINT={os_fp or 'macos'}",
            "-e", "MOZ_LEGACY_PROFILES=1",
        ]
        step = 2047
        for idx, off in enumerate(range(0, len(cam_cfg), step), 1):
            chunk = cam_cfg[off:off + step]
            flags += [
                "-e", f"CAMOU_CONFIG_{idx}={chunk}",
                "-e", f"CAMOUFOX_CONFIG_{idx}={chunk}",
            ]
        return flags

    # -- low-level sandbox boot / freeze / teardown -------------------------
    def _boot_sandbox(
        self,
        lease: DesktopSlotLease,
        profile: Profile,
        *,
        url: str | None,
        restore_session: bool = False,
    ) -> None:
        lease.hibernated_profile = profile
        if url or profile.start_url:
            lease.hibernated_url = url or profile.start_url
        bdir = self.profile_store.browser_data_dir(profile.name, tenant_id=profile.tenant_id).resolve()
        mdir = self.profile_store.media_dir(profile.name, tenant_id=profile.tenant_id).resolve()
        lease.persistent_browser_dir = bdir
        lease.persistent_media_dir = mdir
        clean_singleton_locks(bdir)

        if lease.backend == "mock":
            lease.desk = _MockDesktop(lease.width, lease.height, media_dir=mdir)
            return

        if lease.backend == "docker":
            target_image = self._image_for_profile(profile)
            # Fast path 1: claim a pre-warmed standby container ONLY if resolution AND engine image match!
            warm_item = None
            with self._lock:
                for idx, cand in enumerate(self._warm_standby):
                    if (
                        cand["width"] == lease.width
                        and cand["height"] == lease.height
                        and cand.get("image", self.docker_image) == target_image
                    ):
                        warm_item = self._warm_standby.pop(idx)
                        break

            if warm_item is not None:
                lease.socket_root = warm_item["slot_dir"]
                lease.container_name = warm_item["container_name"]
                lease.display_num = warm_item["display_num"]
                lease.host_xsock_link = warm_item["host_xsock_link"]
                lease.staged_workspace = warm_item["ws_dir"]
                lease.persistent_browser_dir = bdir
                lease.warm_claimed = True

                proxy_sock = warm_item["proxy_dir"] / "proxy.sock"
                in_container_proxy = None
                eff_proxy = profile.proxy or ("direct://" if os.environ.get("SKY_ALLOW_DIRECT_DOCKER_EGRESS") == "1" else None)
                if eff_proxy:
                    lease.proxy_bridge = LocalProxyBridge(eff_proxy, unix_socket_path=proxy_sock).start()
                    in_container_proxy = "http://127.0.0.1:31280"

                staged_bdir = warm_item["ws_dir"] / "browser_data"
                staged_mdir = warm_item["ws_dir"] / "media"
                self._sync_tree(bdir, staged_bdir, exclude_top=VOLATILE_CACHE_DIRS)
                self._sync_tree(mdir, staged_mdir)
                if (profile.browser_engine or "chromium").lower() == "chromium":
                    ensure_chromium_clean_prefs(staged_bdir)
                cam_cfg = self._prepare_camoufox_prefs(staged_bdir, profile, in_container_proxy)
                self._resolve_container_user_and_chown(warm_item["x11_dir"], staged_bdir, staged_mdir)

                browser_cmd = self._container_browser_cmd(
                    profile, in_container_proxy, url, restore_session=restore_session
                )
                exec_env = [
                    "-e", "HOME=/tmp/skyhome",
                    "-e", "XDG_CACHE_HOME=/tmp/skyhome/.cache",
                    "-e", "XDG_CONFIG_HOME=/tmp/skyhome/.config",
                    "-e", "XDG_DOWNLOAD_DIR=/workspace/media",
                    "-e", f"DISPLAY=:{lease.display_num}",
                    "-e", f"TZ={profile.timezone_id or 'UTC'}",
                ]
                exec_env += self._camoufox_env_flags(cam_cfg, profile.os_fingerprint)
                if in_container_proxy:
                    exec_env += [
                        "-e", f"HTTP_PROXY={in_container_proxy}",
                        "-e", f"HTTPS_PROXY={in_container_proxy}",
                        "-e", f"ALL_PROXY={in_container_proxy}",
                        "-e", "NO_PROXY=localhost,127.0.0.1",
                    ]
                subprocess.run(
                    ["docker", "exec", "-d", *exec_env, lease.container_name, *browser_cmd],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=10.0,
                )
                desk = Desktop(
                    lease.width, lease.height,
                    display=f":{lease.display_num}",
                    speed=profile.speed,
                    allowed_apps=profile.allowed_apps,
                    socket_dir=self.host_x11_dir,
                    manage_xvfb=False,
                    persona_seed=f"{profile.tenant_id}:{profile.name}",
                ).start()
                desk.media_dir = staged_mdir
                desk.container_media_dir = "/workspace/media"
                desk.wait_until_ready(timeout=4.0)
                desk.abrupt_overlay_detected(clear=True)
                lease.desk = desk
                return

            # Standard cold-boot path: unique `DISPLAY=:{disp_num}` with isolated X11 symlink in `/tmp/.X11-unix`
            disp_num = self._alloc_display_num()
            slot_dir = (self.runtime_dir / lease.slot_id).resolve()
            x11_dir = slot_dir / "x11"
            proxy_dir = slot_dir / "proxy"
            x11_dir.mkdir(parents=True, exist_ok=True)
            proxy_dir.mkdir(parents=True, exist_ok=True)
            self.host_x11_dir.mkdir(parents=True, exist_ok=True)
            host_link = self.host_x11_dir / f"X{disp_num}"
            lease.socket_root = slot_dir
            lease.display_num = disp_num
            lease.host_xsock_link = host_link

            proxy_sock = proxy_dir / "proxy.sock"
            in_container_proxy = None
            eff_proxy = profile.proxy or ("direct://" if os.environ.get("SKY_ALLOW_DIRECT_DOCKER_EGRESS") == "1" else None)
            if eff_proxy:
                lease.proxy_bridge = LocalProxyBridge(eff_proxy, unix_socket_path=proxy_sock).start()
                in_container_proxy = "http://127.0.0.1:31280"

            is_chromium = (profile.browser_engine or "chromium").lower() == "chromium"
            if is_chromium:
                ensure_chromium_clean_prefs(bdir)
            cam_cfg = self._prepare_camoufox_prefs(bdir, profile, in_container_proxy)
            cname = f"sky-{lease.slot_id}"
            lease.container_name = cname
            browser_cmd = self._container_browser_cmd(
                profile, in_container_proxy, url, restore_session=restore_session
            )

            if is_chromium:
                for rel in CHROMIUM_VOLATILE_CACHE_DIRS:
                    (bdir / rel).mkdir(parents=True, exist_ok=True)
            else:
                for rel in ("cache2", "startupCache"):
                    (bdir / rel).mkdir(parents=True, exist_ok=True)

            uid_gid = self._resolve_container_user_and_chown(x11_dir, bdir, mdir)
            tmpfs_size = os.environ.get("SKY_SLOT_TMPFS_SIZE", "384m")
            tmpfs_mounts = ["--tmpfs", f"/tmp:rw,nosuid,nodev,mode=1777,size={tmpfs_size}"]
            if is_chromium:
                for rel in CHROMIUM_VOLATILE_CACHE_DIRS:
                    tmpfs_mounts.extend(["--tmpfs", f"/workspace/browser_data/{rel}:rw,noexec,nosuid,mode=1777,size=32m"])
            else:
                c_uid, c_gid = uid_gid.split(":", 1) if ":" in uid_gid else ("1000", "1000")
                for rel in ("cache2", "startupCache"):
                    tmpfs_mounts.extend([
                        "--tmpfs",
                        f"/workspace/browser_data/{rel}:rw,noexec,nosuid,size=64m,uid={c_uid},gid={c_gid},mode=0755",
                    ])

            env_flags = [
                "-e", "HOME=/tmp/skyhome",
                "-e", "XDG_CACHE_HOME=/tmp/skyhome/.cache",
                "-e", "XDG_CONFIG_HOME=/tmp/skyhome/.config",
                "-e", "XDG_DOWNLOAD_DIR=/workspace/media",
                "-e", f"SKY_WIDTH={lease.width}",
                "-e", f"SKY_HEIGHT={lease.height}",
                "-e", f"SKY_DISPLAY_NUM={disp_num}",
                "-e", f"TZ={profile.timezone_id or 'UTC'}",
            ]
            env_flags += self._camoufox_env_flags(cam_cfg, profile.os_fingerprint)
            if in_container_proxy:
                env_flags += [
                    "-e", f"HTTP_PROXY={in_container_proxy}",
                    "-e", f"HTTPS_PROXY={in_container_proxy}",
                    "-e", f"ALL_PROXY={in_container_proxy}",
                    "-e", "NO_PROXY=localhost,127.0.0.1",
                ]

            try:
                os.chmod(proxy_dir, 0o755)
            except OSError:
                pass
            mem_limit = os.environ.get("SKY_SLOT_MEMORY_LIMIT", "1536m")
            swap_limit = os.environ.get("SKY_SLOT_SWAP_LIMIT", "2048m")
            cmd = [
                "docker", "run", "-d", "--rm",
                "--name", cname,
                "--hostname", "sky-slot",
                "--user", uid_gid,
                "--network", "none",
                "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges",
                "--shm-size", "256m",
                "--memory", mem_limit,
                "--memory-swap", swap_limit,
                *env_flags,
                "-v", f"{x11_dir}:/tmp/.X11-unix:rw",
                "-v", f"{bdir}:/workspace/browser_data:rw",
                "-v", f"{mdir}:/workspace/media:rw",
                "-v", f"{proxy_dir}:/run/sky-proxy:ro",
                *tmpfs_mounts,
                target_image,
                *browser_cmd,
            ]
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15.0)
            xsock = x11_dir / f"X{disp_num}"
            for _ in range(120):
                if xsock.exists():
                    break
                time.sleep(0.03)
            host_link.unlink(missing_ok=True)
            try:
                host_link.symlink_to(xsock)
            except OSError:
                if os.name != "nt":
                    raise
                host_link.write_text(str(xsock), encoding="utf-8")
            # Connect host Desktop via standard `:{disp_num}` (100% compatible with python-xlib, mss & xclip!)
            desk = Desktop(
                lease.width, lease.height,
                display=f":{disp_num}",
                speed=profile.speed,
                allowed_apps=profile.allowed_apps,
                socket_dir=self.host_x11_dir,
                manage_xvfb=False,
                persona_seed=f"{profile.tenant_id}:{profile.name}",
            ).start()
            desk.media_dir = mdir
            desk.container_media_dir = "/workspace/media"
            desk.wait_until_ready(timeout=4.0)
            desk.abrupt_overlay_detected(clear=True)
            lease.desk = desk
            return

        # `process` backend (Linux host with Xvfb, no Docker) — includes full Camoufox fingerprint & user.js parity!
        desk = Desktop(
            lease.width, lease.height,
            speed=profile.speed,
            allowed_apps=profile.allowed_apps,
            persona_seed=f"{profile.tenant_id}:{profile.name}",
        ).start()
        extra_proc_args = list(profile.args or [])
        if restore_session and not url and (profile.browser_engine or "chromium").lower() == "chromium":
            if "--restore-last-session" not in extra_proc_args:
                extra_proc_args.append("--restore-last-session")
        desk.launch_browser(
            str(bdir),
            url=url,
            engine=profile.browser_engine,
            os_fingerprint=profile.os_fingerprint,
            proxy=profile.proxy,
            locale=profile.locale,
            timezone_id=profile.timezone_id,
            download_dir=str(mdir),
            extra_args=extra_proc_args,
        )
        desk.wait_until_ready(timeout=4.0)
        desk.abrupt_overlay_detected(clear=True)
        lease.desk = desk

    @staticmethod
    def _prepare_camoufox_prefs(bdir: Path, profile: Profile, proxy_url: str | None) -> str | None:
        """Configure Camoufox engine-level OS/WebGL fingerprint (`macos` | `windows`) & proxy inside Linux slot."""
        if (profile.browser_engine or "chromium").lower() != "camoufox":
            return None
        w, h = profile.window or (1440, 900)
        cfg_json, _ = configure_camoufox_profile_dir(
            bdir,
            width=int(w),
            height=int(h),
            os_fingerprint=profile.os_fingerprint,
            locale=profile.locale,
            timezone_id=profile.timezone_id,
            proxy_url=proxy_url,
            persona_seed=f"{profile.tenant_id}:{profile.name}",
        )
        return cfg_json

    @staticmethod
    def _container_browser_cmd(
        profile: Profile,
        proxy_url: str | None,
        url: str | None,
        *,
        restore_session: bool = False,
    ) -> list[str]:
        extra = list(profile.args or [])
        for a in extra:
            if any(a.startswith(bad) for bad in _FORBIDDEN_BROWSER_FLAGS):
                raise ValueError(f"Forbidden automation flag rejected by zero-CDP redline: {a!r}")

        if (profile.browser_engine or "chromium").lower() == "camoufox":
            cmd = [
                "camoufox",
                "-no-remote",
                "-profile", "/workspace/browser_data",
                "--width", str(profile.window[0]),
                "--height", str(profile.window[1]),
                *extra,
            ]
            if url:
                cmd.append(url)
            return cmd

        cmd = [
            "chromium",
            "--user-data-dir=/workspace/browser_data",
            "--password-store=basic",
            "--no-first-run",
            "--no-default-browser-check",
            "--hide-crash-restore-bubble",
            f"--window-size={profile.window[0]},{profile.window[1]}",
            "--window-position=0,0",
            f"--lang={profile.locale or 'en-US'}",
            "--renderer-process-limit=2",
            "--process-per-site",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-sync",
            "--mute-audio",
            "--disk-cache-size=33554432",
            "--media-cache-size=16777216",
            "--disable-features=SpareRendererForSitePerProcess,BackForwardCache,OptimizationHints,MediaRouter,Translate,CalculateNativeWinOcclusion",
        ]
        if restore_session and not url and "--restore-last-session" not in extra:
            cmd.append("--restore-last-session")
        # Inside `--cap-drop ALL --security-opt no-new-privileges` container, disable nested userns zygote crash
        if os.environ.get("SKY_CONTAINER_CHROMIUM_SANDBOX") != "1":
            if "--no-sandbox" not in extra:
                cmd.append("--no-sandbox")
            if "--test-type" not in extra:
                cmd.append("--test-type")
        if proxy_url:
            cmd += [
                f"--proxy-server={proxy_url}",
                "--proxy-bypass-list=<-loopback>",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            ]
        cmd.extend(extra)
        if url:
            cmd.append(url)
        return cmd

    def _suspend_compute(self, lease: DesktopSlotLease) -> None:
        if lease.desk is not None and hasattr(lease.desk, "stop_capture"):
            try:
                lease.desk.stop_capture()
            except Exception:  # noqa: BLE001
                pass
        if lease.backend == "docker" and lease.container_name:
            subprocess.run(["docker", "pause", lease.container_name],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        elif lease.backend == "process" and lease.desk is not None:
            for p in getattr(lease.desk, "_procs", []):
                if p.poll() is None:
                    try:
                        os.killpg(p.pid, signal.SIGSTOP)
                    except OSError:
                        pass

    def _resume_compute(self, lease: DesktopSlotLease) -> None:
        if lease.backend == "docker" and lease.container_name:
            subprocess.run(["docker", "unpause", lease.container_name],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        elif lease.backend == "process" and lease.desk is not None:
            for p in getattr(lease.desk, "_procs", []):
                if p.poll() is None:
                    try:
                        os.killpg(p.pid, signal.SIGCONT)
                    except OSError:
                        pass
        if lease.desk is not None and hasattr(lease.desk, "start_capture"):
            try:
                lease.desk.start_capture()
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _wait_downloads_settled(media_dir: Path | None, *, timeout_s: float = 2.5) -> None:
        """Wait for browser `.crdownload` / `.part` partial downloads to finish renaming before teardown."""
        if media_dir is None or not media_dir.exists():
            return
        deadline = time.time() + max(0.0, float(timeout_s))
        while time.time() < deadline:
            partials = [
                f for f in media_dir.iterdir()
                if f.is_file()
                and not f.name.startswith(".stage_")
                and f.name.endswith((".crdownload", ".part"))
            ]
            if not partials:
                return
            time.sleep(0.12)

    @staticmethod
    def _wait_sqlite_wal_settled(browser_dir: Path | None, *, timeout_s: float = 2.0) -> None:
        """Wait until Chromium/Firefox Cookie SQLite `-wal` journals flush or stabilize after SIGTERM."""
        if browser_dir is None or not browser_dir.exists():
            return
        wal_candidates = (
            browser_dir / "Default" / "Network" / "Cookies-wal",
            browser_dir / "Default" / "Cookies-wal",
            browser_dir / "cookies.sqlite-wal",
        )
        deadline = time.time() + max(0.1, float(timeout_s))
        prev_sig: tuple[tuple[str, int, int], ...] | None = None
        stable_hits = 0
        while time.time() < deadline:
            cur_list: list[tuple[str, int, int]] = []
            for wp in wal_candidates:
                if wp.exists():
                    try:
                        st = wp.stat()
                        if st.st_size > 0:
                            cur_list.append((wp.name, st.st_size, st.st_mtime_ns))
                    except OSError:
                        pass
            if not cur_list:
                return
            cur_sig = tuple(cur_list)
            if cur_sig == prev_sig:
                stable_hits += 1
                if stable_hits >= 2:
                    return
            else:
                prev_sig = cur_sig
                stable_hits = 0
            time.sleep(0.08)

    def flush_media_downloads(self, lease: DesktopSlotLease) -> None:
        """Settle partial downloads, enforce dangerous-extension firewall, and sync warm-standby `media/` back to host."""
        active_mdir = (
            (lease.staged_workspace / "media")
            if (lease.warm_claimed and lease.staged_workspace)
            else lease.persistent_media_dir
        )
        self._wait_downloads_settled(active_mdir, timeout_s=2.5)
        if active_mdir is not None and active_mdir.exists():
            shutil.rmtree(active_mdir / "_batch_pick", ignore_errors=True)
            quarantine_dangerous_downloads(active_mdir)
        if (
            lease.warm_claimed
            and lease.staged_workspace is not None
            and lease.persistent_media_dir is not None
        ):
            staged_mdir = lease.staged_workspace / "media"
            if staged_mdir.exists():
                lease.persistent_media_dir.mkdir(parents=True, exist_ok=True)
                for item in staged_mdir.iterdir():
                    if not item.is_file():
                        continue
                    if item.name.startswith(".") or item.name.endswith((".crdownload", ".part")):
                        continue
                    dst = lease.persistent_media_dir / item.name
                    if not dst.exists() or item.stat().st_mtime_ns > dst.stat().st_mtime_ns or item.stat().st_size != dst.stat().st_size:
                        shutil.copy2(item, dst)
                quarantine_dangerous_downloads(lease.persistent_media_dir)
        elif lease.persistent_media_dir is not None and lease.persistent_media_dir.exists():
            shutil.rmtree(lease.persistent_media_dir / "_batch_pick", ignore_errors=True)
            quarantine_dangerous_downloads(lease.persistent_media_dir)

    def _teardown_sandbox(self, lease: DesktopSlotLease) -> None:
        self.flush_media_downloads(lease)
        if lease.desk is not None:
            try:
                lease.desk.stop()
            except Exception:  # noqa: BLE001
                pass
            lease.desk = None
        active_bdir = (
            (lease.staged_workspace / "browser_data")
            if (lease.warm_claimed and lease.staged_workspace)
            else lease.persistent_browser_dir
        )
        if lease.container_name:
            # Always SIGTERM browser cleanly inside container (direct OR warm-standby) so Firefox/Camoufox & Chromium flush SQLite WAL cookies!
            try:
                subprocess.run(
                    [
                        "docker", "exec", lease.container_name,
                        "sh", "-c",
                        "pkill -TERM -f 'chromium|camou' 2>/dev/null || true",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3.0,
                    check=False,
                )
            except Exception:  # noqa: BLE001
                pass
            self._wait_sqlite_wal_settled(active_bdir, timeout_s=3.0)
            subprocess.run(["docker", "stop", "-t", "4", lease.container_name],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            self._wait_sqlite_wal_settled(active_bdir, timeout_s=1.5)
            subprocess.run(["docker", "rm", "-f", lease.container_name],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            lease.container_name = None
        if lease.warm_claimed and lease.staged_workspace and lease.persistent_browser_dir:
            staged_bdir = lease.staged_workspace / "browser_data"
            if staged_bdir.exists():
                self._sync_tree(staged_bdir, lease.persistent_browser_dir, exclude_top=VOLATILE_CACHE_DIRS)
        if lease.proxy_bridge is not None:
            try:
                lease.proxy_bridge.stop()
            except Exception:  # noqa: BLE001
                pass
            lease.proxy_bridge = None
        self._release_display_num(lease.display_num, lease.host_xsock_link)
        lease.display_num = None
        lease.host_xsock_link = None
        if lease.socket_root and lease.socket_root.exists():
            shutil.rmtree(lease.socket_root, ignore_errors=True)


class _MockDesktop:
    """In-memory synthetic X11 desktop used on macOS / headless CI without Xvfb/Docker."""

    def __init__(self, width: int = 1366, height: int = 768, *, media_dir: Path | None = None):
        from io import BytesIO
        from PIL import Image, ImageDraw
        self.width = width
        self.height = height
        self.media_dir = media_dir
        self.container_media_dir = "/workspace/media"
        self._clip = ""
        self._seq = 1
        self._actions: list[dict] = []
        self._titles = ["Sky Synthetic Browser"]
        self._cursor_shape = "arrow"
        self.cursor_focus_verify = False
        self._secret_type_count = 0
        self._img = Image.new("RGB", (width, height), (244, 246, 249))
        d = ImageDraw.Draw(self._img)
        d.rectangle((0, 0, width, 44), fill=(26, 31, 39))
        d.text((18, 14), "skydive-open isolated slot // ready", fill=(230, 236, 245))
        d.rounded_rectangle((120, 120, width - 120, height - 120), radius=8, fill=(255, 255, 255), outline=(210, 216, 224))
        self._BytesIO = BytesIO

    def start_capture(self) -> None:
        pass

    def stop_capture(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def capture_change_seq(self) -> int:
        return self._seq

    def human_moved(self) -> bool:
        return False

    def abrupt_overlay_detected(self, *, clear: bool = False) -> bool:
        del clear
        return False

    def expect_visual_jump(self, grace_seconds: float = 0.8) -> None:
        del grace_seconds

    def window_titles(self) -> list[str]:
        return list(self._titles)

    def cursor_shape(self) -> str:
        return self._cursor_shape

    def get_pil_image(self):
        return self._img.copy()

    def get_frame(self, *, fmt: str = "jpeg", quality: int = 78, max_width: int | None = None) -> bytes:
        from .pixels import prepare_planner_jpeg
        if fmt == "jpeg":
            return prepare_planner_jpeg(self._img, max_width=max_width or self.width, quality=quality)
        buf = self._BytesIO()
        self._img.save(buf, format="PNG")
        return buf.getvalue()

    def grab(self, *, fmt: str = "jpeg", quality: int = 78, max_width: int | None = None) -> bytes:
        return self.get_frame(fmt=fmt, quality=quality, max_width=max_width)

    def wait_for_change(self, **kwargs):
        del kwargs
        return self.get_frame(fmt="jpeg"), True, 0.05

    def move_to(self, x: float, y: float, duration: float | None = None):
        del duration
        self._actions.append({"op": "move", "x": round(x, 1), "y": round(y, 1)})
        self._seq += 1

    def hover(self, x: float, y: float):
        self.move_to(x, y)
        self._actions.append({"op": "hover", "x": round(x, 1), "y": round(y, 1)})
        self._seq += 1

    def hover_box(self, box_01):
        from .desktop import sample_box_point
        px, py = sample_box_point(box_01, self.width, self.height)
        self.hover(px, py)
        return px, py

    def click(self, x: float, y: float, *, button: int = 1, clicks: int = 1):
        from PIL import ImageDraw
        self._actions.append({"op": "click", "x": round(x, 1), "y": round(y, 1), "button": button, "clicks": clicks})
        if 120 <= x <= self.width - 120 and 180 <= y <= 340:
            self._cursor_shape = "ibeam"
        else:
            self._cursor_shape = "arrow"
        d = ImageDraw.Draw(self._img)
        col = (220, 38, 38) if button == 3 else (37, 99, 235)
        d.ellipse((x - 5, y - 5, x + 5, y + 5), outline=col, width=2)
        self._seq += 1

    def click_box(self, box, *, button: int = 1, clicks: int = 1):
        from .desktop import sample_box_point
        px, py = sample_box_point(box, self.width, self.height)
        self.click(px, py, button=button, clicks=clicks)
        return px, py

    def double_click(self, x: float, y: float, *, button: int = 1):
        self.click(x, y, button=button, clicks=2)

    def double_click_box(self, box_01, *, button: int = 1):
        from .desktop import sample_box_point
        px, py = sample_box_point(box_01, self.width, self.height)
        self.double_click(px, py, button=button)
        return px, py

    def right_click(self, x: float, y: float):
        self.click(x, y, button=3, clicks=1)

    def right_click_box(self, box_01):
        from .desktop import sample_box_point
        px, py = sample_box_point(box_01, self.width, self.height)
        self.right_click(px, py)
        return px, py

    def drag(self, x1: float, y1: float, x2: float, y2: float, *, duration: float | None = None, button: int = 1):
        from PIL import ImageDraw
        del duration
        self.move_to(x1, y1)
        self.move_to(x2, y2)
        self._actions.append({
            "op": "drag",
            "x1": round(x1, 1),
            "y1": round(y1, 1),
            "x2": round(x2, 1),
            "y2": round(y2, 1),
            "button": button,
        })
        d = ImageDraw.Draw(self._img)
        d.line([(x1, y1), (x2, y2)], fill=(16, 185, 129), width=2)
        self._seq += 1

    def drag_box_to_box(self, from_box, to_box, *, duration: float | None = None):
        from .desktop import sample_box_point
        x1, y1 = sample_box_point(from_box, self.width, self.height)
        x2, y2 = sample_box_point(to_box, self.width, self.height)
        self.drag(x1, y1, x2, y2, duration=duration)
        return (x1, y1), (x2, y2)

    def replay_pointer_trace(self, trace: list[dict], *, button: int = 1):
        self._actions.append({"op": "trace", "points": len(trace), "button": button})
        if trace:
            last = trace[-1]
            self.click(float(last.get("x", 100)), float(last.get("y", 100)))

    def scroll(self, dy: float = 0.0, *, dx: float = 0.0, x: float | None = None, y: float | None = None):
        if x is not None and y is not None:
            self.move_to(float(x), float(y))
        self._actions.append({
            "op": "scroll",
            "dy": dy,
            "dx": dx,
            "x": round(float(x), 1) if x is not None else None,
            "y": round(float(y), 1) if y is not None else None,
        })
        self._seq += 1

    def press(self, key: str):
        self._actions.append({"op": "press", "key": key})
        self._seq += 1

    def clear_focused_input(self):
        from PIL import ImageDraw
        self.press("ctrl+a")
        self.press("BackSpace")
        d = ImageDraw.Draw(self._img)
        d.rectangle((140, 220, self.width - 140, 256), fill=(255, 255, 255))
        self._seq += 1

    def type_text(self, text: str, *, allow_typo: bool = True, clear_first: bool = False):
        from PIL import ImageDraw, ImageFont
        del allow_typo
        if clear_first:
            self.clear_focused_input()
        self._actions.append({"op": "type", "text": text, "clear_first": clear_first})
        d = ImageDraw.Draw(self._img)
        d.rectangle((140, 220, self.width - 140, 256), fill=(248, 250, 252))
        font = None
        for fp in (
            "C:/Windows/Fonts/msyh.ttc",
            "C:/Windows/Fonts/simhei.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "/System/Library/Fonts/PingFang.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ):
            if Path(fp).exists():
                try:
                    font = ImageFont.truetype(fp, 15)
                    break
                except Exception:  # noqa: BLE001
                    pass
        d.text((148, 228), text[:60], fill=(17, 24, 39), font=font)
        self._seq += 1

    def type_secret_physical(self, secret: str, *, clear_first: bool = False) -> int:
        from PIL import ImageDraw
        if clear_first:
            self.clear_focused_input()
        if not secret:
            return 0
        self._secret_type_count += 1
        # Record ONLY length metadata — never store raw secret in `_actions`, `_clip`, or pixels!
        self._actions.append({"op": "type_secret", "length": len(secret), "clear_first": clear_first})
        d = ImageDraw.Draw(self._img)
        d.rectangle((140, 220, self.width - 140, 256), fill=(248, 250, 252))
        masked = "*" * min(12, max(4, len(secret)))
        d.text((148, 228), masked, fill=(17, 24, 39))
        self._seq += 1
        return len(secret)

    def write_clipboard(self, text: str) -> bool:
        self._clip = str(text)
        return True

    def read_clipboard(self) -> str:
        return self._clip

    def render_browser_scene(
        self,
        url: str = "",
        title: str = "",
        stage_hint: str = "",
        *,
        mode: str = "ready",
        lines: list[str] | None = None,
    ) -> None:
        """Render a crisp, high-craft simulated browser viewport onto `_MockDesktop._img` (opt-in only)."""
        from PIL import Image, ImageDraw, ImageFont

        w, h = self.width, self.height
        self._titles = [title or "skydive-open"]
        img = Image.new("RGB", (w, h), (247, 248, 250))
        d = ImageDraw.Draw(img)

        def _load_font(sz: int):
            for fp in (
                "C:/Windows/Fonts/msyh.ttc",
                "C:/Windows/Fonts/simhei.ttf",
                "C:/Windows/Fonts/segoeui.ttf",
                "/System/Library/Fonts/PingFang.ttc",
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            ):
                if Path(fp).exists():
                    try:
                        return ImageFont.truetype(fp, sz)
                    except Exception:  # noqa: BLE001
                        continue
            return ImageFont.load_default()

        f_sm = _load_font(26)
        f_md = _load_font(30)
        f_lg = _load_font(44)
        f_xs = _load_font(22)

        # Clean browser chrome bar
        bar_h = 68
        d.rectangle((0, 0, w, bar_h), fill=(241, 243, 246))
        d.line((0, bar_h, w, bar_h), fill=(214, 219, 226), width=2)
        for i, col in enumerate(((239, 98, 92), (242, 189, 73), (92, 198, 108))):
            cx = 28 + i * 24
            d.ellipse((cx - 7, 27, cx + 7, 41), fill=col)

        # URL omnibox
        d.rounded_rectangle((116, 14, w - 186, 54), radius=10, fill=(255, 255, 255), outline=(210, 216, 224), width=2)
        display_url = (url or "https://app.skydive-open.local").strip()[:68]
        d.text((138, 21), display_url, fill=(52, 60, 74), font=f_sm)

        # Stealth badge
        d.rounded_rectangle((w - 170, 15, w - 20, 53), radius=9, fill=(224, 243, 232), outline=(176, 224, 196), width=1)
        d.text((w - 150, 21), "Camoufox", fill=(18, 107, 58), font=f_xs)

        # Content surface
        pad_x = max(48, int(w * 0.05))
        card_top = 104
        card_bot = h - 72
        d.rounded_rectangle(
            (pad_x, card_top, w - pad_x, card_bot),
            radius=18,
            fill=(255, 255, 255),
            outline=(214, 220, 228),
            width=2,
        )

        accent = (24, 24, 27)
        if mode == "login":
            d.text((pad_x + 56, card_top + 48), title or "账号安全登录", fill=(18, 22, 29), font=f_lg)
            d.text((pad_x + 56, card_top + 104), (stage_hint or "扫码或输入一次凭据后，Cookie 将安全托管于独立云工位。")[:56], fill=(92, 100, 114), font=f_sm)
            # Crisp QR pattern on left
            qr_x, qr_y, qr_sz = pad_x + 56, card_top + 178, 260
            d.rounded_rectangle((qr_x, qr_y, qr_x + qr_sz, qr_y + qr_sz), radius=14, fill=(248, 249, 251), outline=(210, 216, 224), width=2)
            cell = 19
            seed_val = sum(ord(c) for c in (display_url + (title or "")))
            for r in range(11):
                for c in range(11):
                    in_finder = (r < 3 and c < 3) or (r < 3 and c >= 8) or (r >= 8 and c < 3)
                    on = in_finder or (((r * 17 + c * 31 + seed_val) % 7) in (0, 2, 4))
                    if on:
                        px0 = qr_x + 26 + c * cell
                        py0 = qr_y + 26 + r * cell
                        d.rectangle((px0, py0, px0 + cell - 3, py0 + cell - 3), fill=(24, 28, 36))
            d.text((qr_x + 22, qr_y + qr_sz + 20), "手机 App 扫一扫确认登录", fill=(82, 90, 104), font=f_xs)

            # Password input fields on right
            fx = qr_x + qr_sz + 76
            fw = max(280, w - pad_x - 56 - fx)
            d.text((fx, card_top + 180), "账号 / 邮箱", fill=(50, 58, 70), font=f_sm)
            d.rounded_rectangle((fx, card_top + 220, fx + fw, card_top + 286), radius=10, fill=(250, 251, 252), outline=(196, 203, 214), width=2)
            d.text((fx + 20, card_top + 239), "仅存本机密库 · 不经模型", fill=(138, 146, 160), font=f_sm)
            d.text((fx, card_top + 314), "密码 / 二次验证码", fill=(50, 58, 70), font=f_sm)
            d.rounded_rectangle((fx, card_top + 354, fx + fw, card_top + 420), radius=10, fill=(250, 251, 252), outline=(196, 203, 214), width=2)
            d.rounded_rectangle((fx, card_top + 456, fx + min(260, fw), card_top + 522), radius=10, fill=accent)
            d.text((fx + 62, card_top + 474), "登录并托管", fill=(255, 255, 255), font=f_md)
        else:
            d.text((pad_x + 56, card_top + 48), title or "隔离云端浏览器 · 零 CDP 物理渲染", fill=(18, 22, 28), font=f_lg)
            d.text((pad_x + 56, card_top + 106), (stage_hint or "纯视觉像素感知 + XTEST 拟人键鼠 · 无自动化调试协议注入")[:62], fill=(95, 103, 118), font=f_sm)
            d.line((pad_x + 56, card_top + 158, w - pad_x - 56, card_top + 158), fill=(228, 232, 238), width=2)

            body_lines = lines or [
                "当前站点处于安全隔离视窗，可随时点击「我来接管」直接点击、滚轮或拖动滑块。",
                "高风险动作（发帖、回复、发私信、发邮件）执行前自动挂起等待对话内安全审批。",
            ]
            yy = card_top + 194
            for idx_ln, ln in enumerate(body_lines[:4]):
                fill_bg = (254, 248, 236) if idx_ln == 2 else (246, 247, 250)
                out_bg = (239, 208, 148) if idx_ln == 2 else (222, 227, 235)
                txt_fg = (138, 82, 8) if idx_ln == 2 else (36, 42, 52)
                d.rounded_rectangle((pad_x + 56, yy, w - pad_x - 56, yy + 96), radius=12, fill=fill_bg, outline=out_bg, width=2)
                d.text((pad_x + 84, yy + 31), ln[:50], fill=txt_fg, font=f_md)
                yy += 118

            # Realistic interactive publish / verification bar at bottom
            if mode == "verify":
                sx0, sy0, sx1 = pad_x + 56, min(card_bot - 120, yy + 24), min(w - pad_x - 56, pad_x + 680)
                d.rounded_rectangle((sx0, sy0, sx1, sy0 + 72), radius=12, fill=(242, 244, 247), outline=(196, 203, 214), width=2)
                d.rounded_rectangle((sx0 + 8, sy0 + 8, sx0 + 96, sy0 + 64), radius=9, fill=(255, 255, 255), outline=(136, 145, 162), width=2)
                d.text((sx0 + 124, sy0 + 21), "请按住滑块拖动至右侧完成验证", fill=(86, 95, 110), font=f_md)
            else:
                bx1 = w - pad_x - 56
                by0 = min(card_bot - 118, yy + 20)
                d.rounded_rectangle((bx1 - 240, by0, bx1, by0 + 68), radius=12, fill=(24, 24, 27))
                d.text((bx1 - 190, by0 + 19), "等待审批后发布", fill=(255, 255, 255), font=f_sm)

        # Clean status footer
        d.text((pad_x, h - 46), f"Zero-CDP X11 Display · {w}x{h} · Host-Only Vault", fill=(116, 124, 138), font=f_xs)
        self._img = img
        self._seq += 1
