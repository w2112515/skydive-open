"""v1.6.1 Worker A — Storage & Runtime Hardening Regression Suite.

Covers:
  1. `TaskStore` bounded read-only SQLite connection pool (`LifoQueue(maxsize=16)`),
     `PRAGMA journal_size_limit=64MB`, and `checkpoint_wal()`.
  2. `TaskStore.requeue_stale()` zero double-publish floor (`pub:*`, `publish_node_id`,
     `max_attempts=1` -> `failed` + `stale_lease_unconfirmed`, ordinary tasks -> `queued`).
  3. `ProfileStore.prune_volatile_caches()` Camoufox cache cleanup preserving persistent
     SQLite/identity files, `DualTierSlotManager` Camoufox `--tmpfs` (`cache2` & `startupCache`)
     non-root ownership alignment, and `shutdown()` active/frozen orphan lease teardown.
  4. `RescueCoordinator.sweep_expired()` vs `complete(action='resume')` / `wait_for_human()`
     handback race, and `MorningCheckinCoordinator.start_next_account()` tail-account release
     plus `reap_expired_batches()`.
"""
from __future__ import annotations

import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from sky.checkin import MorningCheckinCoordinator
from sky.profiles import (
    CAMOUFOX_VOLATILE_CACHE_DIRS,
    CHROMIUM_VOLATILE_CACHE_DIRS,
    VOLATILE_CACHE_DIRS,
    Profile,
    ProfileStore,
)
from sky.rescue import RescueCoordinator, hash_token
from sky.slot_executor import DualTierSlotManager
from sky.tasks import TaskStore


# ---------------------------------------------------------------------------
# 1. Bounded Read-Only SQLite Connection Pool + WAL Limit + `checkpoint_wal`
# ---------------------------------------------------------------------------


def test_taskstore_bounded_ro_pool_wal_limit_and_checkpoint(tmp_path: Path):
    db_path = tmp_path / "bounded_pool.db"
    store = TaskStore(db_path)
    store.create_tenant("PoolCo", tenant_id="t_pool")
    tid = store.enqueue("Check pool", "p1", site="x.com", tenant_id="t_pool")

    # Verify WAL journal_size_limit is configured to 64MB (67108864 bytes)
    limit_row = store.conn.execute("PRAGMA journal_size_limit").fetchone()
    assert limit_row is not None and int(limit_row[0]) == 67108864

    # Direct `_ro_conn()` enforces `PRAGMA query_only=ON` and never leaks unboundedly across threads
    ro = store._ro_conn()
    assert ro is not store.conn
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("INSERT INTO events(tenant_id, type, created_at) VALUES ('t_pool', 'mut', 'now')")

    direct_ids: set[int] = set()
    direct_lock = threading.Lock()

    def _direct_worker():
        c = store._ro_conn()
        with direct_lock:
            direct_ids.add(id(c))

    d_threads = [threading.Thread(target=_direct_worker) for _ in range(25)]
    for th in d_threads:
        th.start()
    for th in d_threads:
        th.join(timeout=4.0)
    assert len(direct_ids) == 1

    # 60 worker threads executing `_read_ctx()` concurrently while main holds `store._lock`
    errors: list[BaseException] = []
    ok_count = 0
    ok_lock = threading.Lock()

    def _pool_reader(idx: int):
        nonlocal ok_count
        try:
            for _ in range(3):
                with store._read_ctx() as rc:
                    row = rc.execute("SELECT id, goal FROM tasks WHERE id=?", (tid,)).fetchone()
                    assert row is not None and int(row["id"]) == tid
            got = store.get(tid, tenant_id="t_pool")
            assert got is not None and got["id"] == tid
            with ok_lock:
                ok_count += 1
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    with store._lock:
        # Run 60 threads in 3 bursts of 20 to exercise both concurrency and pool reuse
        for batch_start in range(0, 60, 20):
            batch = [threading.Thread(target=_pool_reader, args=(i,)) for i in range(batch_start, batch_start + 20)]
            for th in batch:
                th.start()
            for th in batch:
                th.join(timeout=5.0)

    assert not errors, f"Concurrent _read_ctx readers failed: {errors}"
    assert ok_count == 60
    # Pool size MUST stay bounded at <= 16 (plus at most 1 direct `_ro_conn()`)
    assert store._read_pool.qsize() <= 16
    assert len(store._read_conns) <= 17  # <=16 pooled + 1 direct `_ro_conn()`

    # `checkpoint_wal()` supports PASSIVE & TRUNCATE and rejects unknown modes
    res_passive = store.checkpoint_wal("PASSIVE")
    assert isinstance(res_passive, tuple) and len(res_passive) == 3
    assert all(isinstance(v, int) for v in res_passive)
    res_trunc = store.checkpoint_wal("TRUNCATE")
    assert isinstance(res_trunc, tuple) and len(res_trunc) == 3
    with pytest.raises(ValueError):
        store.checkpoint_wal("BOGUS")

    # `close()` drains pool, closes all RO conns, and rejects further access
    store.close()
    assert store._read_conns == []
    assert store._read_pool.qsize() == 0
    with pytest.raises(RuntimeError):
        store._ro_conn()
    with pytest.raises(RuntimeError):
        with store._read_ctx():
            pass
    with pytest.raises(RuntimeError):
        store.checkpoint_wal()

    # Pure `_read_ctx()` workload (no direct `_ro_conn()`) stays strictly <= 16 total connections
    store2 = TaskStore(tmp_path / "bounded_pool_pure.db")
    t2 = store2.enqueue("Pure ctx", "p2", site="x.com")
    errs2: list[BaseException] = []

    def _pure_worker():
        try:
            assert store2.get(t2)["id"] == t2
        except BaseException as exc:  # noqa: BLE001
            errs2.append(exc)

    ts = [threading.Thread(target=_pure_worker) for _ in range(60)]
    for th in ts:
        th.start()
    for th in ts:
        th.join(timeout=5.0)
    assert not errs2
    assert len(store2._read_conns) <= 16
    assert store2._read_pool.qsize() <= 16
    store2.close()
    assert store2._read_conns == []

    # `:memory:` fallback
    mem = TaskStore(":memory:")
    assert mem.checkpoint_wal("PASSIVE") == (0, 0, 0)
    assert mem._ro_conn() is mem.conn
    mem.close()


# ---------------------------------------------------------------------------
# 2. `requeue_stale` Zero Double-Publish Floor Protection
# ---------------------------------------------------------------------------


def test_requeue_stale_blocks_double_publish_and_requeues_normal_tasks(tmp_path: Path):
    store = TaskStore(tmp_path / "requeue_stale.db")

    # 1) `pub:` intent_key task
    t_pub = store.enqueue(
        "Publish main post",
        "acct_pub1",
        site="x.com",
        intent_key="pub:x.com:post:grp1:n0",
    )
    # 2) `publish_node_id` in params_json (even without `pub:` intent_key)
    t_node = store.enqueue(
        "Publish child reply",
        "acct_pub2",
        site="x.com",
        task_params={"publish_node_id": "node_abc_123"},
    )
    # 3) `max_attempts == 1` in params_json
    t_once = store.enqueue(
        "Single-attempt sniper reply",
        "acct_once",
        site="reddit.com",
        task_params={"max_attempts": 1},
    )
    # 4) Ordinary idempotent task (MUST still be requeued to `queued`)
    t_norm = store.enqueue(
        "Scout trending posts",
        "acct_scout",
        site="x.com",
        task_params={"mission_mode": "radar_scout", "max_attempts": 3},
    )

    claimed_ids = []
    for w_idx in range(4):
        c = store.claim_next(f"worker_{w_idx}")
        assert c is not None
        claimed_ids.append(c["id"])
    assert set(claimed_ids) == {t_pub, t_node, t_once, t_norm}

    # Backdate all running assignment heartbeats beyond max_age_seconds
    stale_ts = time.time() - 900.0
    with store._lock:
        store.conn.execute("UPDATE assignments SET heartbeat_at=? WHERE status='running'", (stale_ts,))
        store.conn.commit()

    swept = store.requeue_stale(max_age_seconds=300.0)
    assert swept == 4

    for non_requeue_id in (t_pub, t_node, t_once):
        row = store.get(non_requeue_id)
        assert row is not None
        assert row["status"] == "failed", f"Task {non_requeue_id} must NOT be requeued!"
        assert row["report"] == "stale_lease_unconfirmed"
        a_row = store.conn.execute(
            "SELECT status, report FROM assignments WHERE task_id=? ORDER BY id DESC LIMIT 1",
            (non_requeue_id,),
        ).fetchone()
        assert a_row is not None
        assert a_row["status"] == "ended"
        assert a_row["report"] == "stale lease unconfirmed"

    norm_row = store.get(t_norm)
    assert norm_row is not None
    assert norm_row["status"] == "queued"
    assert norm_row["report"] == "requeued after stale lease"
    norm_a = store.conn.execute(
        "SELECT status, report FROM assignments WHERE task_id=? ORDER BY id DESC LIMIT 1",
        (t_norm,),
    ).fetchone()
    assert norm_a is not None
    assert norm_a["status"] == "ended"
    assert norm_a["report"] == "stale lease requeued"

    store.close()


# ---------------------------------------------------------------------------
# 3. Camoufox Volatile Cache Cleanup, Docker `--tmpfs` & `shutdown()` Cleanup
# ---------------------------------------------------------------------------


def test_camoufox_volatile_cache_pruning_preserves_identity_and_sqlite(tmp_path: Path):
    pstore = ProfileStore(tmp_path / "profiles")
    prof = Profile(name="cam_acct", tenant_id="t1", browser_engine="camoufox", os_fingerprint="macos")
    pstore.save(prof, tenant_id="t1")
    bdir = pstore.browser_data_dir("cam_acct", tenant_id="t1")

    expected_camoufox_dirs = (
        "cache2",
        "startupCache",
        "safebrowsing",
        "shader-cache",
        "minidumps",
        "datareporting",
        "thumbnails",
    )
    for d in expected_camoufox_dirs:
        assert d in CAMOUFOX_VOLATILE_CACHE_DIRS
        assert d in VOLATILE_CACHE_DIRS
        target = bdir / d
        target.mkdir(parents=True, exist_ok=True)
        (target / "junk.bin").write_bytes(b"X" * 4096)

    # Also ensure Chromium volatile dirs remain included
    for d in CHROMIUM_VOLATILE_CACHE_DIRS:
        assert d in VOLATILE_CACHE_DIRS

    # Persistent Gecko identity & cookie files that MUST NEVER be deleted
    protected_files = (
        "cookies.sqlite",
        "places.sqlite",
        "webappsstore.sqlite",
        "prefs.js",
        "user.js",
        "camoufox_fingerprint.json",
    )
    for fname in protected_files:
        (bdir / fname).write_text(f"KEEP:{fname}", encoding="utf-8")

    removed = pstore.prune_volatile_caches("cam_acct", tenant_id="t1")
    assert removed == len(expected_camoufox_dirs)

    for d in expected_camoufox_dirs:
        assert not (bdir / d).exists(), f"Volatile dir {d} should have been pruned"
    for fname in protected_files:
        fp = bdir / fname
        assert fp.exists() and fp.read_text(encoding="utf-8") == f"KEEP:{fname}"


def test_slot_executor_camoufox_tmpfs_and_shutdown_tears_down_active_and_frozen(
    tmp_path: Path, monkeypatch
):
    pstore = ProfileStore(tmp_path / "profiles")
    cam_prof = Profile(name="cam_slot", tenant_id="t1", browser_engine="camoufox", os_fingerprint="macos")
    cam_prof2 = Profile(name="cam_frozen", tenant_id="t1", browser_engine="camoufox", os_fingerprint="windows")
    pstore.save(cam_prof, tenant_id="t1")
    pstore.save(cam_prof2, tenant_id="t1")

    docker_cmds: list[list[str]] = []

    def _fake_docker(cmd, **kw):
        docker_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    class _StubDesk:
        def __init__(self, w, h, **kw):
            self.width, self.height = w, h
            self.stopped = False

        def start(self):
            return self

        def wait_until_ready(self, timeout=4.0):
            return b"jpg"

        def abrupt_overlay_detected(self, clear=False):
            return False

        def stop(self):
            self.stopped = True

    monkeypatch.setattr("sky.slot_executor.subprocess.run", _fake_docker)
    monkeypatch.setattr("sky.slot_executor.Desktop", _StubDesk)
    # Simulate regular Linux uid=1000,gid=1000
    monkeypatch.setattr("os.getuid", lambda: 1000, raising=False)
    monkeypatch.setattr("os.getgid", lambda: 1000, raising=False)

    mgr = DualTierSlotManager(
        pstore,
        max_active_slots=2,
        max_frozen_rescue_slots=2,
        backend="docker",
        runtime_dir=tmp_path / "rt",
        host_x11_dir=tmp_path / "x11",
    )

    lease_active = mgr.acquire(cam_prof, url="https://x.com")
    run_cmd = next(c for c in docker_cmds if len(c) >= 2 and c[:2] == ["docker", "run"])
    joined = " ".join(run_cmd)
    assert (
        "/workspace/browser_data/cache2:rw,noexec,nosuid,size=64m,uid=1000,gid=1000,mode=0755"
        in joined
    )
    assert (
        "/workspace/browser_data/startupCache:rw,noexec,nosuid,size=64m,uid=1000,gid=1000,mode=0755"
        in joined
    )
    assert "/workspace/browser_data/Default/Cache" not in joined

    # Acquire a second lease and freeze it in rescue pool, then call `shutdown()` WITHOUT releasing either
    lease_frozen = mgr.acquire(cam_prof2, url="https://x.com")
    mgr.freeze_for_rescue(lease_frozen)
    assert len(mgr._active) == 1
    assert len(mgr._frozen) == 1

    active_cname = lease_active.container_name
    frozen_cname = lease_frozen.container_name
    assert active_cname and frozen_cname

    docker_cmds.clear()
    mgr.shutdown()

    assert len(mgr._active) == 0
    assert len(mgr._frozen) == 0
    assert len(mgr._profile_leases) == 0
    assert lease_active.state == "closed"
    assert lease_frozen.state == "closed"
    assert lease_active.container_name is None
    assert lease_frozen.container_name is None

    # Verify both active and frozen containers received docker rm -f during shutdown
    rm_targets = [c[-1] for c in docker_cmds if len(c) >= 4 and c[:3] == ["docker", "rm", "-f"]]
    assert active_cname in rm_targets
    assert frozen_cname in rm_targets
    # Frozen container should have been unpaused before teardown
    unpause_targets = [c[-1] for c in docker_cmds if len(c) >= 3 and c[:2] == ["docker", "unpause"]]
    assert frozen_cname in unpause_targets

    # Also verify non-root daemon hardening (host uid=0 -> uid=10001,gid=10001)
    monkeypatch.setattr("os.getuid", lambda: 0, raising=False)
    monkeypatch.setattr("os.getgid", lambda: 0, raising=False)
    monkeypatch.setattr("os.chown", lambda *_a, **_kw: None, raising=False)
    docker_cmds.clear()
    mgr_root = DualTierSlotManager(
        pstore,
        max_active_slots=1,
        backend="docker",
        runtime_dir=tmp_path / "rt_root",
        host_x11_dir=tmp_path / "x11_root",
    )
    lease_root = mgr_root.acquire(cam_prof, url="https://x.com")
    root_run = next(c for c in docker_cmds if len(c) >= 2 and c[:2] == ["docker", "run"])
    root_joined = " ".join(root_run)
    assert (
        "/workspace/browser_data/cache2:rw,noexec,nosuid,size=64m,uid=10001,gid=10001,mode=0755"
        in root_joined
    )
    mgr_root.shutdown()


# ---------------------------------------------------------------------------
# 4. `/rescue` Handback Race & `/checkin` Tail Account + Expired Batch Reaping
# ---------------------------------------------------------------------------


def test_rescue_sweep_expired_does_not_steal_handed_back_lease_before_waiter_resumes():
    class _SpySlotManager:
        def __init__(self):
            self.frozen: list[Any] = []
            self.resumed: list[Any] = []

        def freeze_for_rescue(self, lease, *, reason: str = ""):
            self.frozen.append((lease, reason))

        def resume_to_active(self, lease):
            self.resumed.append(lease)

    sm = _SpySlotManager()
    lease = object()
    rc = RescueCoordinator(default_ttl_seconds=120.0)
    meta = rc.create_rescue(
        task_id=77,
        tenant_id="t1",
        profile_name="p_rescue",
        reason="2fa_sms",
        lease=lease,
        slot_manager=sm,
    )
    tok = meta["token"]

    # Human clicks "Hand back to AI"
    res = rc.complete(tok, action="resume")
    assert res["status"] == "handed_back"

    # Background sweeper fires BEFORE `wait_for_human()` wakes up!
    rc.sweep_expired(retention_seconds=300.0)
    rc.sweep_expired(retention_seconds=1.0)

    # Lease & slot_manager MUST still be intact for the waiter
    sess = rc._by_hash[hash_token(tok)]
    assert sess.lease is lease
    assert sess.slot_manager is sm
    assert sess.resumed_by_waiter is False

    # Now `wait_for_human()` wakes up and MUST invoke `sm.resume_to_active(lease)`
    outcome = rc.wait_for_human(tok)
    assert outcome == "resumed"
    assert sm.resumed == [lease]
    assert sess.resumed_by_waiter is True
    assert sess.lease is None and sess.slot_manager is None

    # Also test orphan handed_back session >60s old with no waiter still gets cleaned up
    meta2 = rc.create_rescue(
        task_id=78,
        tenant_id="t1",
        profile_name="p_orphan",
        reason="captcha",
        lease=object(),
        slot_manager=sm,
    )
    tok2 = meta2["token"]
    rc.complete(tok2, action="resume")
    sess2 = rc._by_hash[hash_token(tok2)]
    sess2.completed_at = time.time() - 120.0
    sess2.expires_at = time.time() - 120.0
    rc.sweep_expired(retention_seconds=60.0)
    assert hash_token(tok2) not in rc._by_hash


def test_checkin_tail_account_deactivates_and_reap_expired_batches():
    activated: list[tuple[str, str]] = []
    deactivated: list[tuple[str, str, bool]] = []

    coord = MorningCheckinCoordinator(
        base_url="https://checkin.example.com",
        default_ttl_seconds=3600.0,
        activator=lambda tid, item: (activated.append((tid, item.profile_name)) or b"QR_PNG"),
        deactivator=lambda tid, item, ok: deactivated.append((tid, item.profile_name, ok)),
    )

    batch = coord.create_batch(
        tenant_id="t_ck",
        device_label="Phone-A",
        accounts=[
            {"profile_name": "acct_1", "site": "x.com"},
            {"profile_name": "acct_2", "site": "xiaohongshu.com"},
        ],
    )
    tok = batch["batch_token"]

    # 1. Start 1st account
    r1 = coord.start_next_account(tok)
    assert r1["done"] is False and r1["item"]["profile_name"] == "acct_1"
    assert activated == [("t_ck", "acct_1")]
    assert deactivated == []

    # 2. Click next -> deactivates acct_1 (True) & starts acct_2
    r2 = coord.start_next_account(tok)
    assert r2["done"] is False and r2["item"]["profile_name"] == "acct_2"
    assert activated == [("t_ck", "acct_1"), ("t_ck", "acct_2")]
    assert deactivated == [("t_ck", "acct_1", True)]

    # 3. Click next when acct_2 (the tail account) was active -> MUST deactivate acct_2 before returning done=True!
    r3 = coord.start_next_account(tok)
    assert r3["done"] is True
    assert r3["active_containers"] == 0
    assert deactivated == [("t_ck", "acct_1", True), ("t_ck", "acct_2", True)]

    # 4. Calling start_next_account again is a clean no-op (no double deactivation)
    r4 = coord.start_next_account(tok)
    assert r4["done"] is True
    assert len(deactivated) == 2

    # 5. Expired batch with active QR container -> `reap_expired_batches()` marks expired & calls deactivator(..., False)
    deactivated.clear()
    exp_batch = coord.create_batch(
        tenant_id="t_exp",
        device_label="Phone-B",
        accounts=[{"profile_name": "acct_stale", "site": "douyin.com"}],
    )
    exp_tok = exp_batch["batch_token"]
    r_exp = coord.start_next_account(exp_tok)
    assert r_exp["done"] is False and r_exp["active_containers"] == 1

    # Force batch expiration
    b_obj = coord._batches[hash_token(exp_tok)]
    b_obj.expires_at = time.time() - 5.0

    reaped = coord.reap_expired_batches()
    assert reaped == 1
    assert b_obj.active_containers == 0
    assert b_obj.active_index is None
    assert b_obj.items[0].status == "expired"
    assert deactivated == [("t_exp", "acct_stale", False)]

    # Second reap is idempotent
    assert coord.reap_expired_batches() == 0
    assert len(deactivated) == 1
