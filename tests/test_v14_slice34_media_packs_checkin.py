"""Unit tests for v1.4 Slice 3 & 4: Media Router, Site Packs, and Morning Checkin / Cookie Guard."""
from __future__ import annotations

import io
import json
import sqlite3
import struct
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.checkin import (  # noqa: E402
    DEFAULT_EMPIRICAL_SESSION_TTL_S,
    PLATFORM_EMPIRICAL_SESSION_TTL_S,
    WEBKIT_EPOCH_OFFSET_S,
    MorningCheckinCoordinator,
    TeamPinGuard,
    render_checkin_html,
    resolve_rescue_base_url,
    scan_profile_cookie_expiry,
)
from sky.media_router import (  # noqa: E402
    CN_WALLED_GARDEN_SITES,
    DEFAULT_MAX_MEDIA_BYTES,
    GLOBAL_API_CAPABLE_SITES,
    DirectPlatformPublisher,
    DuplicateSamePlatformVideoError,
    EphemeralBrowserPipe,
    classify_creator_manage_ocr,
    classify_platform_region,
    classify_public_forum_probe,
    plan_verification_schedule,
    strip_media_metadata_lossless,
)
from sky.site_packs import SitePackRegistry  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers for synthetic JPEG/MP4 and SQLite cookie databases
# ---------------------------------------------------------------------------

def _make_jpeg_with_exif_and_com(path: Path) -> tuple[Image.Image, bytes]:
    img = Image.new("RGB", (64, 64), (240, 240, 240))
    dr = ImageDraw.Draw(img)
    dr.rectangle((8, 8, 56, 56), fill=(25, 110, 210))
    dr.ellipse((20, 20, 44, 44), fill=(235, 175, 30))

    exif = img.getexif()
    exif[0x010F] = "SecretPhoneMaker"
    exif[0x0110] = "SecretCameraModel-X99"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95, exif=exif.tobytes())
    raw = buf.getvalue()

    # Also inject a JPEG COM (0xFFFE) comment marker right after SOI (0xFFD8)
    comment = b"SensitiveGPSLocation=31.23,121.47"
    com_seg = b"\xff\xfe" + struct.pack(">H", len(comment) + 2) + comment
    with_meta = raw[:2] + com_seg + raw[2:]
    path.write_bytes(with_meta)
    return Image.open(io.BytesIO(raw)).convert("RGB"), with_meta


def _mp4_box(btype: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), btype) + payload


def _make_mp4_with_udta_meta(path: Path) -> tuple[bytes, int]:
    """Build a valid fast-start MP4 (`ftyp` + `moov` [with `udta`, `meta`, `stco`, `co64`] + top `udta` + `mdat`)."""
    ftyp = _mp4_box(b"ftyp", b"isom\x00\x00\x02\x00isommp41")
    udta_inner = _mp4_box(b"udta", b"\x00\x00\x00\x14\xa9tooSecretEncoder")
    meta_inner = _mp4_box(b"meta", b"\x00\x00\x00\x00SecretMetaPayload123")
    mdat_payload = b"\xaa\xbb\xcc\xdd" * 32
    mdat = _mp4_box(b"mdat", mdat_payload)

    # First pass with placeholder offsets to calculate exact mdat offset before stripping
    def _build_moov(stco_offset: int) -> bytes:
        stco = _mp4_box(b"stco", struct.pack(">IIII", 0, 1, stco_offset, 0)[:12])
        co64 = _mp4_box(b"co64", struct.pack(">IIQ", 0, 1, stco_offset))
        stbl = _mp4_box(b"stbl", stco + co64)
        minf = _mp4_box(b"minf", stbl)
        mdia = _mp4_box(b"mdia", minf)
        trak = _mp4_box(b"trak", mdia)
        return _mp4_box(b"moov", trak + udta_inner + meta_inner)

    probe_moov = _build_moov(0)
    top_udta = _mp4_box(b"udta", b"TopLevelSecretCameraTag")
    orig_mdat_data_offset = len(ftyp) + len(probe_moov) + len(top_udta) + 8
    real_moov = _build_moov(orig_mdat_data_offset)
    full = ftyp + real_moov + top_udta + mdat
    path.write_bytes(full)
    return mdat_payload, orig_mdat_data_offset


def _read_mp4_boxes_map(data: bytes) -> dict[bytes, bytes]:
    out: dict[bytes, bytes] = {}
    pos = 0
    while pos + 8 <= len(data):
        sz, bt = struct.unpack(">I4s", data[pos:pos + 8])
        out[bt] = data[pos + 8:pos + sz]
        pos += sz
    return out


# ---------------------------------------------------------------------------
# 1. Media Router: Classification & DirectPlatformPublisher
# ---------------------------------------------------------------------------

def test_platform_region_classification() -> None:
    expected_cn = {
        "xiaohongshu.com",
        "douyin.com",
        "channels.weixin.qq.com",
        "bilibili.com",
        "kuaishou.com",
        "weibo.com",
        "zhihu.com",
    }
    expected_global = {
        "tiktok.com",
        "youtube.com",
        "instagram.com",
        "x.com",
        "linkedin.com",
    }
    assert CN_WALLED_GARDEN_SITES == expected_cn
    assert GLOBAL_API_CAPABLE_SITES == expected_global

    for s in expected_cn:
        assert classify_platform_region(s) == "CN"
        assert classify_platform_region(f"https://www.{s}/upload") == "CN"
    assert classify_platform_region("creator.xiaohongshu.com") == "CN"

    for s in expected_global:
        assert classify_platform_region(s) == "GLOBAL"
        assert classify_platform_region(f"https://www.{s}/post") == "GLOBAL"
    assert classify_platform_region("studio.youtube.com") == "GLOBAL"
    assert classify_platform_region("reddit.com") == "GLOBAL"


def test_direct_platform_publisher_blocks_cn_and_ssrf_and_relays_zero_bytes() -> None:
    captured: list[dict[str, Any]] = []

    def fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float) -> Any:
        captured.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return SimpleNamespace(status_code=200, json=lambda: {"publish_id": "pub_123"})

    pub = DirectPlatformPublisher(
        token_resolver=lambda tenant, site, acct: f"tok_{tenant}_{site}_{acct}",
        http_post=fake_post,
    )

    for cn_site in ("xiaohongshu.com", "douyin.com", "channels.weixin.qq.com", "bilibili.com"):
        with pytest.raises(PermissionError, match="domestic_platform_has_no_open_direct_api"):
            pub.publish(
                tenant_id="t1",
                account_id="acc1",
                site=cn_site,
                media_url="https://93.184.216.34/video.mp4",
            )

    for bad_url in (
        "http://127.0.0.1/video.mp4",
        "http://169.254.169.254/latest/meta-data",
        "http://localhost/video.mp4",
        "https://metadata.internal/a.mp4",
        "file:///etc/passwd",
    ):
        with pytest.raises(PermissionError):
            pub.publish(
                tenant_id="t1",
                account_id="acc1",
                site="tiktok.com",
                media_url=bad_url,
            )

    res = pub.publish(
        tenant_id="t1",
        account_id="tt_01",
        site="tiktok.com",
        media_url="https://93.184.216.34/assets/clip.mp4",
        title="Product Demo",
        caption="Hello world",
    )
    assert res["ok"] is True
    assert res["bytes_relayed"] == 0
    assert res["containers_started"] == 0
    assert len(captured) == 1
    assert captured[0]["headers"]["Authorization"] == "Bearer tok_t1_tiktok.com_tt_01"
    assert captured[0]["json"]["source_info"]["source"] == "PULL_FROM_URL"
    assert captured[0]["json"]["source_info"]["video_url"] == "https://93.184.216.34/assets/clip.mp4"

    yt_res = pub.publish(
        tenant_id="t1",
        account_id="yt_01",
        site="youtube.com",
        media_url="https://93.184.216.34/assets/clip.mp4",
        title="YT Demo",
    )
    assert yt_res["bytes_relayed"] == 0
    assert captured[1]["json"]["video_url"] == "https://93.184.216.34/assets/clip.mp4"


# ---------------------------------------------------------------------------
# 2. EphemeralBrowserPipe, Same-Platform Lock, Lossless Strip, 0 MB Retention
# ---------------------------------------------------------------------------

def test_ephemeral_browser_pipe_ssrf_cap_and_cleanup(tmp_path: Path) -> None:
    pipe = EphemeralBrowserPipe(work_dir=tmp_path)
    assert pipe.max_bytes == DEFAULT_MAX_MEDIA_BYTES == 150 * 1024 * 1024

    # SSRF block
    with pytest.raises(PermissionError):
        pipe.lease(tenant_id="t1", site="xiaohongshu.com", media_url="http://127.0.0.1:8080/a.mp4")
    assert list(tmp_path.iterdir()) == []

    # Redirect SSRF block
    def fake_redirect(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(status_code=302, headers={"Location": "http://127.0.0.1/x"})

    pipe_redir = EphemeralBrowserPipe(work_dir=tmp_path, http_get=fake_redirect)
    with pytest.raises(PermissionError, match="redirects"):
        pipe_redir.lease(tenant_id="t1", site="xiaohongshu.com", media_url="https://93.184.216.34/v.mp4")
    assert list(tmp_path.iterdir()) == []

    # Size limit enforcement + zero temp retention
    def fake_oversize(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(
            status_code=200,
            headers={},
            iter_content=lambda chunk_size=65536: [b"A" * 600, b"B" * 600],
        )

    pipe_small = EphemeralBrowserPipe(max_bytes=1000, work_dir=tmp_path, http_get=fake_oversize)
    with pytest.raises(ValueError, match="exceeds"):
        pipe_small.lease(tenant_id="t1", site="douyin.com", media_url="https://93.184.216.34/big.mp4")
    assert list(tmp_path.iterdir()) == []


def test_ephemeral_pipe_same_platform_lock_allows_cross_platform_and_cleans_up_on_exception(
    tmp_path: Path,
) -> None:
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    src_dir.mkdir()
    work_dir.mkdir()

    src_jpg = src_dir / "original.jpg"
    orig_img, _ = _make_jpeg_with_exif_and_com(src_jpg)

    seen: set[tuple[str, str, str]] = set()

    def ledger_checker(tenant_id: str, site: str, sha256: str) -> bool:
        key = (tenant_id, site, sha256)
        if key in seen:
            return False
        seen.add(key)
        return True

    pipe = EphemeralBrowserPipe(
        ledger_checker=ledger_checker,
        work_dir=work_dir,
        force_python_strip=True,
    )

    # First account on xiaohongshu.com succeeds; temp files deleted on __exit__
    with pipe.lease(
        tenant_id="t1",
        site="xiaohongshu.com",
        local_source_path=src_jpg,
        trusted_local_roots=[src_dir],
    ) as lease1:
        assert lease1.path.is_file()
        assert lease1.strip_info["reencoded"] is False
        # Verify stripped JPEG pixels remain 100% identical to original
        stripped_img = Image.open(lease1.path).convert("RGB")
        assert stripped_img.size == orig_img.size
        assert stripped_img.tobytes() == orig_img.tobytes()
        saved_temp_path = lease1.path
        saved_temp_dir = lease1.temp_dir

    assert not saved_temp_path.exists()
    assert not saved_temp_dir.exists()
    assert list(work_dir.iterdir()) == []

    # Cross-platform 1:M (douyin.com with same video/image) is ALLOWED
    with pytest.raises(RuntimeError, match="simulated_upload_abort"):
        with pipe.lease(
            tenant_id="t1",
            site="douyin.com",
            local_source_path=src_jpg,
            trusted_local_roots=[src_dir],
        ) as lease_dy:
            assert lease_dy.path.is_file()
            raise RuntimeError("simulated_upload_abort")
    # Even on exception inside `with`, 100% cleanup occurs
    assert list(work_dir.iterdir()) == []

    # Same-platform 2nd account on xiaohongshu.com MUST raise DuplicateSamePlatformVideoError
    with pytest.raises(DuplicateSamePlatformVideoError):
        pipe.lease(
            tenant_id="t1",
            site="creator.xiaohongshu.com",
            local_source_path=src_jpg,
            trusted_local_roots=[src_dir],
        )
    assert list(work_dir.iterdir()) == []


def test_lossless_strip_jpeg_and_mp4_and_ffmpeg_invocation(tmp_path: Path, monkeypatch: Any) -> None:
    # 1. Pure Python JPEG lossless strip
    jpg = tmp_path / "photo.jpg"
    orig_rgb, orig_bytes = _make_jpeg_with_exif_and_com(jpg)
    assert b"SecretPhoneMaker" in orig_bytes
    assert b"SensitiveGPSLocation" in orig_bytes

    info_jpg = strip_media_metadata_lossless(jpg, force_python=True)
    assert info_jpg["method"] == "python"
    assert info_jpg["reencoded"] is False
    cleaned_jpg_bytes = jpg.read_bytes()
    assert b"SecretPhoneMaker" not in cleaned_jpg_bytes
    assert b"SensitiveGPSLocation" not in cleaned_jpg_bytes
    assert len(cleaned_jpg_bytes) < len(orig_bytes)
    reopened = Image.open(jpg).convert("RGB")
    assert reopened.size == orig_rgb.size
    assert reopened.tobytes() == orig_rgb.tobytes()

    # 2. Pure Python MP4 udta/meta lossless strip + stco/co64 offset patching
    mp4 = tmp_path / "clip.mp4"
    mdat_payload, orig_mdat_offset = _make_mp4_with_udta_meta(mp4)
    raw_mp4 = mp4.read_bytes()
    assert b"udta" in raw_mp4
    assert b"meta" in raw_mp4
    assert b"SecretEncoder" in raw_mp4

    info_mp4 = strip_media_metadata_lossless(mp4, force_python=True)
    assert info_mp4["method"] == "python"
    assert info_mp4["reencoded"] is False
    cleaned_mp4 = mp4.read_bytes()
    assert b"udta" not in cleaned_mp4
    assert b"meta" not in cleaned_mp4
    assert b"SecretEncoder" not in cleaned_mp4
    assert b"SecretMetaPayload123" not in cleaned_mp4

    # Verify stco/co64 offsets were patched to point to the exact new mdat payload location
    top_boxes = _read_mp4_boxes_map(cleaned_mp4)
    assert set(top_boxes.keys()) == {b"ftyp", b"moov", b"mdat"}
    assert top_boxes[b"mdat"] == mdat_payload
    new_mdat_data_offset = cleaned_mp4.index(mdat_payload)
    assert new_mdat_data_offset < orig_mdat_offset

    # Extract stco/co64 from moov -> trak -> mdia -> minf -> stbl
    moov_children = _read_mp4_boxes_map(top_boxes[b"moov"])
    stbl_bytes = _read_mp4_boxes_map(
        _read_mp4_boxes_map(_read_mp4_boxes_map(moov_children[b"trak"])[b"mdia"])[b"minf"]
    )[b"stbl"]
    stbl_children = _read_mp4_boxes_map(stbl_bytes)
    patched_stco = struct.unpack(">I", stbl_children[b"stco"][8:12])[0]
    patched_co64 = struct.unpack(">Q", stbl_children[b"co64"][8:16])[0]
    assert patched_stco == new_mdat_data_offset
    assert patched_co64 == new_mdat_data_offset

    # 3. Verify ffmpeg fast path uses `-map_metadata -1 -c copy`
    mp4_ff = tmp_path / "ff.mp4"
    mp4_ff.write_bytes(raw_mp4)
    cmds: list[list[str]] = []

    def fake_which(name: str) -> str | None:
        return "/usr/bin/ffmpeg" if name == "ffmpeg" else None

    def fake_run(cmd: list[str], **_kwargs: Any) -> Any:
        cmds.append(cmd)
        Path(cmd[-1]).write_bytes(cleaned_mp4)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr("sky.media_router.shutil.which", fake_which)
    monkeypatch.setattr("sky.media_router.subprocess.run", fake_run)
    info_ff = strip_media_metadata_lossless(mp4_ff)
    assert info_ff["method"] == "ffmpeg"
    assert "-map_metadata" in cmds[0]
    assert "-1" in cmds[0]
    assert "-c" in cmds[0]
    assert "copy" in cmds[0]


# ---------------------------------------------------------------------------
# 3. Two-Track Native Verification
# ---------------------------------------------------------------------------

def test_two_track_verification_schedule_and_classifiers() -> None:
    # Creator manage canary/ab_probe -> T+0_inline + T+2.5h_early_screen
    c_sched = plan_verification_schedule("xiaohongshu.com", role="canary", published_ts=1000.0)
    assert c_sched["stages"] == ["T+0_inline", "T+2.5h_early_screen"]
    assert c_sched["checks"][1]["run_at"] == 1000.0 + 9000.0
    assert c_sched["cross_tenant_probe_pool"] is False

    ab_sched = plan_verification_schedule("douyin.com", role="ab_probe", published_ts=2000.0)
    assert ab_sched["stages"] == ["T+0_inline", "T+2.5h_early_screen"]

    # Creator manage follower -> T+0_inline + T+24h_piggyback_pulse (0 extra cold starts)
    f_sched = plan_verification_schedule("channels.weixin.qq.com", role="follower", published_ts=3000.0)
    assert f_sched["stages"] == ["T+0_inline", "T+24h_piggyback_pulse"]
    assert f_sched["extra_cold_starts"] == 0
    assert f_sched["checks"][1]["piggyback"] is True

    # Public forum -> same_tenant_alt_proxy
    r_sched = plan_verification_schedule("reddit.com", role="follower", published_ts=4000.0)
    assert r_sched["proxy_isolation"] == "same_tenant_alt_proxy"
    assert r_sched["cross_tenant_probe_pool"] is False

    # OCR parser
    live = classify_creator_manage_ocr("已发布 播放 1.2万 点赞 345 收藏 89 评论 12")
    assert live["status"] == "live_confirmed"
    assert live["metrics"] == {"views": 12000, "likes": 345, "bookmarks": 89, "comments": 12}

    live_en = classify_creator_manage_ocr("Published Views: 2.5k Likes: 90 Bookmarks: 15 Comments: 4")
    assert live_en["status"] == "live_confirmed"
    assert live_en["metrics"] == {"views": 2500, "likes": 90, "bookmarks": 15, "comments": 4}

    assert classify_creator_manage_ocr("正在审核中，请耐心等待")["status"] == "under_review"
    assert classify_creator_manage_ocr("已存草稿箱 上传失败")["status"] == "draft_or_failed"
    assert classify_creator_manage_ocr("审核未通过：仅自己可见 违规限流")["status"] == "shadow_or_rejected"

    # Public forum 3-state probe
    assert classify_public_forum_probe(403, "Forbidden") == "inconclusive"
    assert classify_public_forum_probe(429, "Too Many Requests") == "inconclusive"
    assert classify_public_forum_probe(200, "请先登录后查看完整内容") == "inconclusive"
    assert classify_public_forum_probe(404, "请先登录查看") == "inconclusive"
    assert classify_public_forum_probe(200, "[removed] This post was deleted") == "removed"
    assert classify_public_forum_probe(404, "帖子不存在") == "removed"
    assert classify_public_forum_probe(200, "Here is our genuine workflow review.") == "live_confirmed"


# ---------------------------------------------------------------------------
# 4. Site Packs (7 JSON files + Quarantine Self-Healing Registry)
# ---------------------------------------------------------------------------

def test_seven_site_packs_and_quarantine_self_healing(tmp_path: Path) -> None:
    reg = SitePackRegistry(tmp_path)
    expected_sites = {
        "channels.weixin.qq.com",
        "douyin.com",
        "xiaohongshu.com",
        "tiktok.com",
        "youtube.com",
        "bilibili.com",
        "kuaishou.com",
        "x.com",
    }
    assert set(reg.list_sites()) == expected_sites

    for site in expected_sites:
        pack = reg.load_pack(site)
        assert pack is not None
        assert pack["site"] == site
        assert isinstance(pack["version"], str) and pack["version"]
        assert isinstance(pack["rules"], list) and len(pack["rules"]) >= 3
        assert isinstance(pack["guardrails"], dict) and len(pack["guardrails"]) >= 2

    # Spot-check key pitfalls from Section 3.2
    wx_block = reg.get_prompt_block("t1", "channels.weixin.qq.com")
    assert "/platform/post/create" in wx_block
    assert "7~15" in wx_block

    dy_block = reg.get_prompt_block("t1", "douyin.com")
    assert "mention-wrapper" in dy_block
    assert "重新上传" in dy_block

    xhs_block = reg.get_prompt_block("t1", "creator.xiaohongshu.com")
    assert "定时发布" in xhs_block
    assert "10" in xhs_block

    ver = reg.load_pack("xiaohongshu.com")["version"]

    # 1st canary failure -> NOT quarantined yet; success resets count
    r1 = reg.record_canary_outcome("t1", "xiaohongshu.com", success=False, pack_version=ver)
    assert r1["consecutive_failures"] == 1
    assert r1["quarantined"] is False
    assert reg.get_prompt_block("t1", "xiaohongshu.com") != ""

    r_ok = reg.record_canary_outcome("t1", "xiaohongshu.com", success=True, pack_version=ver)
    assert r_ok["consecutive_failures"] == 0
    assert r_ok["quarantined"] is False

    # 2 consecutive canary failures -> quarantined & get_prompt_block returns "" (need_guide=False)
    reg.record_canary_outcome("t1", "xiaohongshu.com", success=False, pack_version=ver)
    r2 = reg.record_canary_outcome("t1", "xiaohongshu.com", success=False, pack_version=ver)
    assert r2["consecutive_failures"] == 2
    assert r2["quarantined"] is True
    assert r2["need_guide"] is False
    assert reg.get_prompt_block("t1", "xiaohongshu.com") == ""
    assert reg.resolve_pack_run("t1", "xiaohongshu.com")["need_guide"] is False

    # Tenant isolation: t2 is still unaffected
    assert reg.get_prompt_block("t2", "xiaohongshu.com") != ""


# ---------------------------------------------------------------------------
# 5. Checkin: Dual-Engine Cookie + Empirical TTL, Isolated Rescue Base, PIN & Morning Desk
# ---------------------------------------------------------------------------

def test_scan_profile_cookie_expiry_chromium_and_camoufox_and_empirical_ttl(tmp_path: Path) -> None:
    now = 1_760_000_000.0
    assert PLATFORM_EMPIRICAL_SESSION_TTL_S["channels.weixin.qq.com"] == 96 * 3600
    assert PLATFORM_EMPIRICAL_SESSION_TTL_S["douyin.com"] == 120 * 3600
    assert PLATFORM_EMPIRICAL_SESSION_TTL_S["xiaohongshu.com"] == 168 * 3600

    # 1. Chromium Default/Network/Cookies (WebKit microseconds)
    chrome_dir = tmp_path / "chrome_prof"
    net_dir = chrome_dir / "Default" / "Network"
    net_dir.mkdir(parents=True)
    c_db = net_dir / "Cookies"
    conn = sqlite3.connect(c_db)
    conn.execute("CREATE TABLE cookies (host_key TEXT, name TEXT, expires_utc INTEGER)")
    exp_unix_20h = now + 20 * 3600
    webkit_us_20h = int((exp_unix_20h + WEBKIT_EPOCH_OFFSET_S) * 1_000_000)
    conn.execute("INSERT INTO cookies VALUES (?, ?, ?)", (".xiaohongshu.com", "web_session", webkit_us_20h))
    conn.execute("INSERT INTO cookies VALUES (?, ?, ?)", (".other.com", "ignored", 10))
    conn.commit()
    conn.close()

    res_cr = scan_profile_cookie_expiry(
        chrome_dir,
        browser_engine="chromium",
        site="xiaohongshu.com",
        last_login_verified_at=now - 24 * 3600,  # empirical expires at now + 144h
        now_ts=now,
    )
    assert res_cr["db_found"] is True
    assert abs(res_cr["cookie_expires_at"] - exp_unix_20h) < 1.0
    assert res_cr["effective_expires_at"] == res_cr["cookie_expires_at"]
    assert res_cr["needs_preemptive_refresh"] is True

    # 2. Camoufox cookies.sqlite (Unix seconds) where cookie says +180d,
    #    but channels.weixin.qq.com empirical 96h TTL triggers <=36h refresh!
    fox_dir = tmp_path / "fox_prof"
    fox_dir.mkdir()
    f_db = fox_dir / "cookies.sqlite"
    fconn = sqlite3.connect(f_db)
    fconn.execute("CREATE TABLE moz_cookies (host TEXT, name TEXT, expiry INTEGER)")
    fconn.execute(
        "INSERT INTO moz_cookies VALUES (?, ?, ?)",
        (".channels.weixin.qq.com", "wx_auth", int(now + 180 * 86400)),
    )
    fconn.commit()
    fconn.close()

    res_fx = scan_profile_cookie_expiry(
        fox_dir,
        browser_engine="camoufox",
        site="channels.weixin.qq.com",
        last_login_verified_at=now - 70 * 3600,  # 96h - 70h = 26h remaining (<= 36h!)
        now_ts=now,
    )
    assert res_fx["db_found"] is True
    assert res_fx["empirical_expires_at"] == (now - 70 * 3600) + 96 * 3600
    assert res_fx["effective_expires_at"] == res_fx["empirical_expires_at"]
    assert abs(res_fx["remaining_seconds"] - 26 * 3600) < 1.0
    assert res_fx["needs_preemptive_refresh"] is True

    # Default 14-day empirical TTL for unlisted platforms
    res_def = scan_profile_cookie_expiry(
        tmp_path / "empty_prof",
        browser_engine="chromium",
        site="reddit.com",
        last_login_verified_at=now - 2 * 86400,
        now_ts=now,
    )
    assert res_def["empirical_ttl_s"] == DEFAULT_EMPIRICAL_SESSION_TTL_S
    assert res_def["needs_preemptive_refresh"] is False


def test_resolve_rescue_base_url_and_team_pin_guard(monkeypatch: Any) -> None:
    monkeypatch.setenv("SKY_PUBLIC_BASE_URL", "https://app.example.com")
    monkeypatch.setenv("SKY_RESCUE_BASE_URL", "https://rescue-iso.example.net/")
    assert resolve_rescue_base_url("http://127.0.0.1:8770") == "https://rescue-iso.example.net"

    monkeypatch.delenv("SKY_RESCUE_BASE_URL", raising=False)
    assert resolve_rescue_base_url("http://127.0.0.1:8770") == "https://app.example.com"

    # TeamPinGuard 30-day HttpOnly; SameSite=Strict HMAC device binding
    guard = TeamPinGuard(pin_code="246810", secret_key="unit-test-secret")
    with pytest.raises(PermissionError, match="invalid_team_pin"):
        guard.issue_for_pin("000000", tenant_id="t1", device_fingerprint="ua-phone-1")

    t0 = 1_760_000_000.0
    issued = guard.issue_for_pin(
        "246810",
        tenant_id="t1",
        device_fingerprint="ua-phone-1",
        issued_at=t0,
    )
    hdr = issued["set_cookie"]
    assert "sky_team_pin_bind=" in hdr
    assert "HttpOnly" in hdr
    assert "SameSite=Strict" in hdr
    assert f"Max-Age={30 * 86400}" in hdr

    ok = guard.verify_cookie(
        f"other=1; sky_team_pin_bind={issued['cookie_value']}",
        tenant_id="t1",
        device_fingerprint="ua-phone-1",
        now_ts=t0 + 100,
    )
    assert ok["valid"] is True

    # Tampered signature / wrong device / wrong tenant / expired after 30d
    assert guard.verify_cookie(issued["cookie_value"] + "x", now_ts=t0 + 100)["valid"] is False
    assert (
        guard.verify_cookie(issued["cookie_value"], tenant_id="t1", device_fingerprint="other-phone", now_ts=t0 + 100)[
            "valid"
        ]
        is False
    )
    assert guard.verify_cookie(issued["cookie_value"], tenant_id="t2", now_ts=t0 + 100)["valid"] is False
    assert guard.verify_cookie(issued["cookie_value"], now_ts=t0 + 30 * 86400 + 1)["valid"] is False


def test_morning_checkin_coordinator_groups_by_device_zero_overnight_and_html(monkeypatch: Any) -> None:
    monkeypatch.setenv("SKY_RESCUE_BASE_URL", "https://checkin-iso.example.org")
    activated_calls: list[str] = []
    deactivated_calls: list[tuple[str, bool]] = []
    qr_counter = {"n": 0}

    def activator(tenant_id: str, item: Any) -> bytes:
        del tenant_id
        activated_calls.append(item.profile_name)
        qr_counter["n"] += 1
        return f"QR_INIT_{item.profile_name}_{qr_counter['n']}".encode("utf-8")

    def qr_fetcher(tenant_id: str, item: Any) -> bytes:
        del tenant_id
        qr_counter["n"] += 1
        return f"QR_HOT_{item.profile_name}_{qr_counter['n']}".encode("utf-8")

    def deactivator(tenant_id: str, item: Any, success: bool) -> None:
        del tenant_id
        deactivated_calls.append((item.profile_name, success))

    coord = MorningCheckinCoordinator(
        activator=activator,
        qr_fetcher=qr_fetcher,
        deactivator=deactivator,
    )
    batches = coord.create_batches_by_device(
        tenant_id="t1",
        accounts=[
            {"profile_name": "xhs_01", "site": "xiaohongshu.com", "device_label": "1号机·8841"},
            {"profile_name": "dy_01", "site": "douyin.com", "device_label": "2号机·9902"},
            {"profile_name": "wx_01", "site": "channels.weixin.qq.com", "device_label": "1号机·8841"},
        ],
    )
    assert len(batches) == 2
    assert coord.active_threads == 0
    assert all(b["active_containers"] == 0 for b in batches)
    assert all(b["checkin_url"].startswith("https://checkin-iso.example.org/checkin/") for b in batches)

    # Link-preview GET / inspect does NOT activate any container
    b1_tok = next(b["batch_token"] for b in batches if b["device_label"] == "1号机·8841")
    info = coord.inspect_batch(b1_tok)
    assert info is not None
    assert info["active_containers"] == 0
    assert info["pending_count"] == 2
    assert activated_calls == []

    # Render PIN gate vs active workbench HTML
    pin_html = render_checkin_html(b1_tok, info, require_pin=True, pin_verified=False)
    assert "团队安全 PIN" in pin_html
    assert "开始连扫下一号" not in pin_html

    desk_html = render_checkin_html(b1_tok, info, require_pin=True, pin_verified=True)
    assert "1号机·8841" in desk_html
    assert "开始连扫下一号" in desk_html
    assert "xhs_01" in desk_html and "wx_01" in desk_html

    # Operator clicks "开始连扫下一号" -> activates 1st account & produces QR
    step1 = coord.start_next_account(b1_tok)
    assert step1["item"]["profile_name"] == "xhs_01"
    assert step1["active_containers"] == 1
    assert activated_calls == ["xhs_01"]

    # Hot-refresh QR
    hot = coord.refresh_active_qr(b1_tok)
    assert hot["qr_seq"] == 2
    assert hot["qr_frame_b64"] is not None

    # Complete 1st account -> releases container
    done1 = coord.complete_current(b1_tok, success=True)
    assert done1["active_containers"] == 0
    assert done1["completed_count"] == 1
    assert done1["all_done"] is False
    assert deactivated_calls == [("xhs_01", True)]

    # Start & complete 2nd account
    step2 = coord.start_next_account(b1_tok)
    assert step2["item"]["profile_name"] == "wx_01"
    done2 = coord.complete_current(b1_tok, success=True)
    assert done2["all_done"] is True
    assert coord.start_next_account(b1_tok)["done"] is True
