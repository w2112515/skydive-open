"""v1.2 TR-CSA Micro-Skill Engine & Linux Live-Fire Hardening Regression Suite (#14 #15 #16 #17).

Covers:
  1. #14 — All 5 real Linux/DSH live-fire blockers:
     - Explicit `chmod 0755` / `0644` in `Dockerfile`, `Dockerfile.slot`, `Dockerfile.camoufox` (no `0711` non-root EACCES).
     - `docker/camoufox-launcher.py` discovering nested `browsers/official/<ver>/camoucat-bin`, rewriting `HOME=/tmp` -> `/tmp/skyhome`, seeding Gecko `profiles.ini`/`times.json`/`prefs.js`, normalizing `-no-remote -profile`, and emitting dual `CAMOU_CONFIG_1..N` + `CAMOUFOX_CONFIG_1..N`.
     - `DualTierSlotManager` `--tmpfs /tmp:...,mode=1777` + Chromium-only `VOLATILE_CACHE_DIRS` + `ensure_chromium_clean_prefs` disabling `Save password?` bubble.
     - Fresh browser first-frame `abrupt_overlay_detected` latch cleared in `wait_until_ready()` and ignored on initial `ReflexRunner` frame while mid-run modal darkening still triggers hot-handoff.
     - Causal trajectory pruning stripping 5 repeated `"Never button in Save password popup"` clicks & `Back` detours so Followers execute in 0 DeepSeek Tokens.
  2. #15 — `CSSV` Tri-Modal Verification + CSS Landmark-Relative Cross-Viewport & Teleo-Reactive Micro-Skills:
     - Grayed-out disabled `"Post"` adjacent to red `"Discard Draft"` / neutral `"Save Draft"` with identical capsule borders (`ZNCC >= 0.84`): CSSV vetoes destructive antonym & chroma mismatch 100%.
     - Skill/playbook recorded on `1440x900` (`macos`) projects via `CENTER_COL` & `TOP_RIGHT` landmarks onto `1920x1080` (`windows`) in 0 LLM Tokens without mutating profile resolution.
     - Already-logged-in Follower skips Canary's 5-step `auth_login` prefix in 0 LLM Tokens.
  3. #16 — `SiteAtlas` Cross-Task KV-Cache Prefix, Anthropic Total Input Token Fix, `call_skill` OSR, `CooldownSentinel` & `ErrorToastSentinel`:
     - Heterogeneous goals on `reddit.com` share 100% identical leading `SITE ATLAS` + `TENANT MEMORY` prefix bytes before `TASK:`, while intra-task steps `0..8` stay append-only byte-invariant.
     - `_record_usage_anthropic({"input_tokens": 14603, "cache_read_input_tokens": 12160})` records `input_tokens == 26763`, `uncached_input_tokens == 14603`, `cache_read_input_tokens == 12160`.
     - Dynamic feed-hunting `call_skill("share_copy_permalink", anchor_box=...)` vetoes `Promoted` ad cards (`Guardrail A1`), vetoes duplicate 3-gram replies (`Guardrail A3`), and executes valid organic cards in 0 Tokens.
     - `ErrorToastSentinel` (`"Select a flair is required"` / `"Draft saved"`) blocks false `done` even when `result_schema=None`; `CooldownSentinel` (`"Try again in 4 minutes"` / `"请等待 3 分钟后再试"`) defers tasks to `queued` with `not_before_ts` in 0 extra Tokens; degraded playbooks (`runs >= 3`, `fallbacks/runs >= 0.60`) auto-heal to `version + 1`.
  4. #17 — Native Profile Resolution Preservation, OS-Consistent Mac/Win Resolutions & Biometric Motor Entropy:
     - `macos` profiles never receive `1366x768`; `dispatch_campaign` never mutates existing profiles' `window`; per-account `derive_biometric_persona`, `shuffle_commutative_input_pairs`, and shifted Log-Normal pacing break cross-account motor isomorphism.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import random
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from sky.campaign import TenantMemoryStore, compute_poisson_schedule, plan_and_enqueue_campaign
from sky.desktop import (
    Desktop,
    configure_camoufox_profile_dir,
    derive_biometric_persona,
    ensure_chromium_clean_prefs,
    sample_box_point,
)
from sky.grounding import extract_label_keywords
from sky.orchestrator import run_task
from sky.planner_deepseek import DeepSeekPlanner, build_append_only_blocks
from sky.playbook import (
    ReflexRunner,
    canonical_positional_intent_sig,
    compile_playbook_from_run,
    extract_intent_and_params,
    match_edge_patch_ncc,
)
from sky.profiles import MACOS_REALISTIC_RESOLUTIONS, Profile, ProfileStore
from sky.scheduler import SkyServiceEngine
from sky.skills import (
    check_chroma_compatible,
    check_lexical_antonym_and_label,
    compute_lab_chroma_signature,
    detect_cooldown_seconds,
    format_site_atlas_block,
    shuffle_commutative_input_pairs,
    wilson_lower_bound,
)
from sky.slot_executor import DualTierSlotManager
from sky.tasks import TaskStore

ROOT = Path(__file__).resolve().parents[1]


def _load_camoufox_launcher_module():
    spec = importlib.util.spec_from_file_location(
        "camoufox_launcher_test",
        ROOT / "docker" / "camoufox-launcher.py",
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. Issue #14: All 5 Real Linux / DSH Live-Fire Blockers
# ---------------------------------------------------------------------------


def test_issue14_dockerfiles_enforce_0755_and_camoucat_launcher_seeds_gecko_profile(
    tmp_path: Path, monkeypatch
):
    # Blocker 1: `chmod +x` on a `0600` checkout yields `0711` (unreadable by non-root `skyuser` -> exit 2).
    for df_name in ("Dockerfile", "Dockerfile.slot", "Dockerfile.camoufox"):
        df_text = (ROOT / df_name).read_text(encoding="utf-8")
        assert "chmod +x /usr/local/bin/slot-entrypoint.sh" not in df_text, f"{df_name} still uses unsafe chmod +x"
        assert "0755" in df_text and "/usr/local/bin/slot-entrypoint.sh" in df_text

    lockdown = json.loads((ROOT / "docker" / "chromium-lockdown.json").read_text(encoding="utf-8"))
    assert lockdown.get("PasswordManagerEnabled") is False
    assert lockdown.get("AutofillAddressEnabled") is False

    # Blocker 2 & 3: Camoucat `browsers/official/<ver>/camoucat-bin` + `CAMOU_CONFIG_1` + `Profile Missing`
    launcher = _load_camoufox_launcher_module()
    fake_opt = tmp_path / "opt_camoufox"
    nested_bin_dir = fake_opt / "browsers" / "official" / "135.0.1"
    nested_bin_dir.mkdir(parents=True)
    fake_bin = nested_bin_dir / "camoucat-bin"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_bin.chmod(0o755)

    bare_profile = tmp_path / "bare_browser_data"
    cfg_str, env_map = configure_camoufox_profile_dir(
        bare_profile,
        width=1440,
        height=900,
        os_fingerprint="macos",
        proxy_url="http://127.0.0.1:31280",
    )
    assert "CAMOU_CONFIG_1" in env_map and "CAMOUFOX_CONFIG_1" in env_map
    assert (bare_profile / "times.json").exists()
    assert (bare_profile / "prefs.js").exists()

    # Simulate pre-existing bare profile missing `times.json` & `prefs.js` + `HOME=/tmp`
    (bare_profile / "times.json").unlink()
    (bare_profile / "prefs.js").unlink()
    (bare_profile / ".parentlock").write_text("stale", encoding="utf-8")

    fake_home_redirect = tmp_path / "skyhome"
    captured_exec: dict[str, Any] = {}

    orig_glob = launcher.glob.glob
    monkeypatch.setattr(
        launcher.glob,
        "glob",
        lambda pat, recursive=False: orig_glob(
            pat.replace("/opt/camoufox", str(fake_opt)), recursive=recursive
        ),
    )
    monkeypatch.setenv("HOME", str(fake_home_redirect))
    monkeypatch.delenv("CAMOU_CONFIG", raising=False)
    monkeypatch.delenv("CAMOUFOX_CONFIG", raising=False)
    monkeypatch.delenv("CAMOU_CONFIG_1", raising=False)
    monkeypatch.delenv("CAMOUFOX_CONFIG_1", raising=False)
    monkeypatch.setattr(
        launcher.sys,
        "argv",
        ["camoufox-browser", "--profile", str(bare_profile), "https://example.com"],
    )
    monkeypatch.setattr(
        launcher.os,
        "execv",
        lambda exe, argv: captured_exec.update({"exe": exe, "argv": argv}),
    )

    launcher.main()

    assert Path(captured_exec["exe"]).resolve() == fake_bin.resolve()
    assert captured_exec["argv"][1] == "-no-remote"
    assert "-profile" in captured_exec["argv"]
    assert "--profile" not in captured_exec["argv"]
    assert not (bare_profile / ".parentlock").exists()
    assert (bare_profile / "times.json").exists()
    assert (bare_profile / "prefs.js").exists()
    for rel in (".mozilla/firefox/profiles.ini", ".camoucat/profiles.ini", ".camoufox/profiles.ini"):
        ini_p = fake_home_redirect / rel
        assert ini_p.exists()
        assert str(bare_profile.resolve()) in ini_p.read_text(encoding="utf-8")
    assert os.environ.get("CAMOU_CONFIG_1") == cfg_str[:2047]
    assert os.environ.get("CAMOUFOX_CONFIG_1") == cfg_str[:2047]


def test_issue14_docker_slot_mounts_1777_tmp_skips_chromium_cache_on_camoufox_and_cleans_password_prefs(
    tmp_path: Path, monkeypatch
):
    pstore = ProfileStore(tmp_path / "profiles")
    cam_prof = Profile(name="cam_mac", tenant_id="t1", browser_engine="camoufox", os_fingerprint="macos")
    chr_prof = Profile(name="chr_win", tenant_id="t1", browser_engine="chromium", os_fingerprint="windows")
    pstore.save(cam_prof, tenant_id="t1")
    pstore.save(chr_prof, tenant_id="t1")

    docker_cmds: list[list[str]] = []

    def _fake_docker_run(cmd, **kw):
        docker_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    class _StubLiveDesk:
        def __init__(self, w, h, **kw):
            self.width, self.height = w, h

        def start(self):
            return self

        def wait_until_ready(self, timeout=4.0):
            return b"jpg"

        def abrupt_overlay_detected(self, clear=False):
            return False

        def stop(self):
            pass

    monkeypatch.setattr("sky.slot_executor.subprocess.run", _fake_docker_run)
    monkeypatch.setattr("sky.slot_executor.Desktop", _StubLiveDesk)

    mgr = DualTierSlotManager(
        pstore,
        backend="docker",
        runtime_dir=tmp_path / "rt",
        host_x11_dir=tmp_path / "x11",
    )
    lease_cam = mgr.acquire(cam_prof, url="https://example.com")
    cam_run = next(c for c in docker_cmds if "run" in c and "sky-" in " ".join(c))
    cam_joined = " ".join(cam_run)
    assert "mode=1777" in cam_joined
    assert "HOME=/tmp/skyhome" in cam_joined
    assert "CAMOU_CONFIG_1=" in cam_joined and "CAMOUFOX_CONFIG_1=" in cam_joined
    assert "/workspace/browser_data/Default/Cache" not in cam_joined  # Must NEVER pollute Gecko profile!
    assert "-no-remote -profile /workspace/browser_data" in cam_joined
    mgr.release(lease_cam)

    docker_cmds.clear()
    lease_chr = mgr.acquire(chr_prof, url="https://example.com")
    chr_run = next(c for c in docker_cmds if "run" in c and "sky-" in " ".join(c))
    chr_joined = " ".join(chr_run)
    assert "/workspace/browser_data/Default/Cache" in chr_joined
    chr_bdir = pstore.browser_data_dir("chr_win", tenant_id="t1")
    prefs = json.loads((chr_bdir / "Default" / "Preferences").read_text(encoding="utf-8"))
    assert prefs["credentials_enable_service"] is False
    assert prefs["profile"]["password_manager_enabled"] is False
    assert prefs["profile"]["password_manager_leak_detection"] is False
    mgr.release(lease_chr)


def test_issue14_first_frame_overlay_latch_and_5x_save_password_canary_pollution_fixed(tmp_path: Path):
    # Blocker 4 & 5:
    #   - Canary #1 clicks Login -> types email/password -> clicks Sign In -> clicks 5x "Never button in Save password popup"
    #     + 1x accidental "Settings" -> "Alt+Left" detour -> clicks "Generate link" -> clicks "Copy link".
    #   - Follower #2 starts with `abrupt_overlay_detected == True` latched from browser window creation!
    #   - Compiled playbook MUST have 0 "Save password" steps and 0 detour steps, and Follower #2 MUST
    #     complete in ZERO DeepSeek calls!
    assert "link" in extract_label_keywords("Copy link button")

    def _draw_form_screen(stage: str) -> Image.Image:
        img = Image.new("RGB", (1366, 768), (247, 248, 251))
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, 1366, 54), fill=(25, 31, 44))
        # Distinct high-contrast buttons
        # Email field (420..820, 180..224)
        d.rounded_rectangle((420, 180, 820, 224), radius=6, fill=(255, 255, 255), outline=(90, 102, 125), width=2)
        # Generate link button (420..610, 310..356)
        d.rounded_rectangle((420, 310, 610, 356), radius=8, fill=(22, 104, 220), outline=(12, 58, 140), width=2)
        d.line((445, 333, 585, 333), fill=(255, 255, 255), width=3)
        d.ellipse((505, 323, 525, 343), outline=(255, 230, 120), width=2)
        if stage in ("generated", "copied"):
            # Copy link button (640..810, 310..356)
            d.rounded_rectangle((640, 310, 810, 356), radius=8, fill=(18, 148, 96), outline=(10, 90, 56), width=2)
            d.rectangle((668, 324, 692, 344), outline=(255, 255, 255), width=2)
            d.rectangle((676, 319, 700, 339), outline=(220, 255, 235), width=2)
        return img

    class _LiveFireAppDesk:
        def __init__(self, *, latched_startup_overlay: bool = False):
            self.width, self.height = 1366, 768
            self.stage = "init"
            self._seq = 1
            self._overlay_latched = latched_startup_overlay
            self.typed: list[str] = []
            self.clipboard = ""
            self.clicks: list[tuple[float, float]] = []

        def capture_change_seq(self):
            return self._seq

        def get_pil_image(self):
            return _draw_form_screen(self.stage)

        def get_frame(self, **kw):
            buf = io.BytesIO()
            self.get_pil_image().save(buf, format="JPEG")
            return buf.getvalue()

        def window_titles(self):
            return ["Partner Link Portal"]

        def human_moved(self):
            return False

        def abrupt_overlay_detected(self, clear=False):
            val = self._overlay_latched
            if clear:
                self._overlay_latched = False
            return val

        def expect_visual_jump(self, s=0.8):
            pass

        def read_clipboard(self):
            return self.clipboard

        def click_box(self, box):
            px, py = sample_box_point(box, self.width, self.height)
            self.click(px, py)
            return px, py

        def click(self, x, y, **kw):
            self.clicks.append((x, y))
            self._seq += 1
            if 420 <= x <= 610 and 310 <= y <= 356:
                self.stage = "generated"
            elif 640 <= x <= 810 and 310 <= y <= 356 and self.stage == "generated":
                self.stage = "copied"
                slug = (self.typed[-1] if self.typed else "user").split("@")[0]
                self.clipboard = f"https://portal.example.com/invite/{slug}"

        def type_text(self, text):
            self.typed.append(text)
            self._seq += 1

        def press(self, key):
            self._seq += 1

        def wait_for_change(self, **kw):
            return self.get_frame(), True, 0.01

    class _NoisyCanaryPlanner:
        def __init__(self):
            self.calls = 0

        def plan_batch(self, goal, frame, history, n=3, **kw):
            self.calls += 1
            if self.calls == 1:
                return [
                    {"type": "click", "target": "Email input", "approx_box": [310, 236, 598, 291], "is_text_input": True},
                    {"type": "type", "text": "canary01@sky.test"},
                ]
            if self.calls == 2:
                # 5 repeated "Never button in Save password popup" clicks + 1 Back detour!
                return [
                    {"type": "click", "target": "Never button in Save password popup", "approx_box": [720, 90, 810, 125]},
                    {"type": "click", "target": "Never button in Save password popup", "approx_box": [720, 90, 810, 125]},
                    {"type": "click", "target": "Never button in Save password popup", "approx_box": [720, 90, 810, 125]},
                ]
            if self.calls == 3:
                return [
                    {"type": "click", "target": "Settings sidebar tab", "approx_box": [40, 220, 140, 252]},
                    {"type": "press", "key": "Alt+Left"},
                    {"type": "click", "target": "Generate link button", "approx_box": [308, 404, 446, 463]},
                ]
            if self.calls == 4:
                return [
                    {"type": "click", "target": "Copy link button", "approx_box": [469, 404, 592, 463]},
                ]
            return [{"type": "done"}]

        def verify_goal(self, goal, frame, *, result=None):
            return {"done": True, "confidence": 0.96, "reason": "copied"}

    store = TaskStore(tmp_path / "linux_fix.db")
    desk1 = _LiveFireAppDesk(latched_startup_overlay=False)
    p1 = _NoisyCanaryPlanner()
    _, st1 = run_task(
        desk1,
        p1,
        None,
        "Create invite link for 'canary01@sky.test'",
        store=store,
        tenant_id="dsh",
        site="portal.example.com",
    )
    assert st1 == "done"

    _, sig, _ = extract_intent_and_params("portal.example.com", "Create invite link for 'canary01@sky.test'")
    pb = store.get_playbook("portal.example.com", sig, tenant_id="dsh", viewport_bucket="1366x768")
    assert pb is not None
    targets = [str(s.get("target_template") or "") for s in pb["steps"]]
    assert not any("save password" in t.lower() or "never" in t.lower() for t in targets)
    assert not any("settings" in t.lower() for t in targets)
    assert len(pb["steps"]) == 4  # Email click -> type {p0} -> Generate link -> Copy link!
    # Also verify `share_copy_permalink`-style / clean SOP distillation
    assert "Save password" not in pb["semantic_sop"]

    # Follower #2 WITH latched startup `abrupt_overlay_detected=True` must run in 0 DeepSeek calls!
    desk2 = _LiveFireAppDesk(latched_startup_overlay=True)
    p2 = _NoisyCanaryPlanner()
    res2: dict[str, Any] = {}
    _, st2 = run_task(
        desk2,
        p2,
        None,
        "Create invite link for 'follower02@sky.test'",
        store=store,
        tenant_id="dsh",
        site="portal.example.com",
        result_out=res2,
    )
    assert st2 == "done"
    assert p2.calls == 0, f"Expected 0 DeepSeek calls on Follower #2, got {p2.calls}"
    assert res2["playbook_hit"] is True
    assert desk2.clipboard == "https://portal.example.com/invite/follower02"


# ---------------------------------------------------------------------------
# 2. Issue #15: CSSV Tri-Modal Anti-Misclick, Cross-Resolution Landmarks & Auth Skip
# ---------------------------------------------------------------------------


def test_issue15_cssv_tri_modal_vetoes_disabled_post_and_adjacent_discard_button():
    # Build two screens at 1440x900:
    #   Screen A (Canary recorded): bright orange-red active `Post` pill at (920..1030, 560..604).
    #   Screen B (Follower missing Flair): `Post` pill at (920..1030, 560..604) is GRAYED-OUT disabled (#D1D5DB),
    #     while 130px left at (770..895, 560..604) sits a bright red `Discard` pill (#DC2626) with IDENTICAL
    #     capsule Sobel outline!
    # Pure Sobel Edge-ZNCC would lock onto `Discard` or grayed-out `Post`; CSSV MUST veto BOTH!
    def _make_composer(*, post_enabled: bool) -> Image.Image:
        img = Image.new("RGB", (1440, 900), (250, 251, 253))
        d = ImageDraw.Draw(img)
        # Discard pill (left)
        d.rounded_rectangle((770, 560, 895, 604), radius=20, fill=(215, 38, 56), outline=(140, 20, 30), width=2)
        # Post pill (right)
        post_fill = (255, 69, 0) if post_enabled else (209, 213, 219)
        post_out = (180, 45, 0) if post_enabled else (175, 180, 188)
        d.rounded_rectangle((920, 560, 1030, 604), radius=20, fill=post_fill, outline=post_out, width=2)
        return img

    img_canary = _make_composer(post_enabled=True)
    img_disabled = _make_composer(post_enabled=False)

    post_box = {"left": 920 / 1440, "top": 560 / 900, "right": 1030 / 1440, "bottom": 604 / 900}
    discard_box = {"left": 770 / 1440, "top": 560 / 900, "right": 895 / 1440, "bottom": 604 / 900}

    # 1. Chromatic check: active orange-red template vs grayed-out disabled Post MUST be vetoed!
    tpl_chroma = compute_lab_chroma_signature(img_canary, post_box)
    gray_chroma = compute_lab_chroma_signature(img_disabled, post_box)
    ok_gray, reason_gray = check_chroma_compatible(tpl_chroma, gray_chroma)
    assert ok_gray is False and "disabled_desaturated" in reason_gray

    # 2. Lexical antonym check: OCR returning "Discard" when target is "Post button" MUST be hard-vetoed!
    def _mock_ocr(crop: Image.Image) -> str:
        # Distinguish red Discard pill vs gray Post pill by mean R-G channel
        px = crop.resize((8, 8)).getdata()
        avg_r = sum(p[0] for p in px) / 64.0
        avg_g = sum(p[1] for p in px) / 64.0
        return "Discard" if (avg_r - avg_g) > 60 else "Post"

    ok_lex, reason_lex = check_lexical_antonym_and_label(
        img_disabled, discard_box, "Post button", ocr_fn=_mock_ocr
    )
    assert ok_lex is False and "destructive_antonym" in reason_lex

    # 3. Full ReflexRunner integration: compiling Canary click on active `Post` MUST handoff (0 misclicks!)
    #    on `img_disabled` instead of clicking `Discard` or grayed-out `Post`!
    hist_canary = [
        {
            "step": 0,
            "action": {"type": "click", "target": "Post button", "is_text_input": False},
            "grounded": {"box": post_box, "x": 975, "y": 582, "confidence": 0.95},
            "outcome": {"changed": True},
        }
    ]
    pb = compile_playbook_from_run(
        "reddit.com", "Publish post", hist_canary, step_images={0: img_canary}, viewport=(1440, 900)
    )
    assert pb is not None

    class _DisabledCheckDesk:
        width, height = 1440, 900
        clicks: list[tuple[float, float]] = []

        def get_pil_image(self):
            return img_disabled

        def window_titles(self):
            return ["Submit to Reddit"]

        def abrupt_overlay_detected(self, clear=False):
            return False

        def capture_change_seq(self):
            return 1

        def read_clipboard(self):
            return ""

        def click_box(self, b):
            self.clicks.append((b["left"], b["top"]))
            return 0.0, 0.0

    ddesk = _DisabledCheckDesk()
    runner = ReflexRunner(ocr_fn=_mock_ocr)
    status, r_hist, meta = runner.run(ddesk, pb, {})
    assert status == "handoff"
    assert len(ddesk.clicks) == 0, "CSSV failed to block misclick on Discard / disabled Post!"
    assert "visual_anchor_miss" in meta["reason"]


def test_issue15_landmark_cross_viewport_1440x900_to_1920x1080_and_auth_login_skip(tmp_path: Path):
    # Canary #1 (`1440x900` macOS, logged-out):
    #   Steps 0..3: `auth_login` prefix (Email input -> type email -> Password input -> type pwd -> Sign in button)
    #   Step 4..5: `TOP_RIGHT` "+ Create" button (88px from right edge, y=32) -> centered modal input (dx=0 from center, y=240) -> type post title!
    # Follower #2 (`1920x1080` Windows, ALREADY LOGGED IN):
    #   Must skip `auth_login` prefix AND project `TOP_RIGHT` + `CENTER_COL` landmarks from `1440x900` onto `1920x1080`
    #   to complete in ZERO LLM calls without resizing `1920x1080`!
    def _draw_responsive_site(w: int, h: int, *, logged_in: bool, modal_open: bool = False) -> Image.Image:
        img = Image.new("RGB", (w, h), (245, 247, 250))
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, w, 60), fill=(20, 24, 33))
        if not logged_in:
            # Centered login card
            cx = w // 2
            d.rounded_rectangle((cx - 160, 180, cx + 160, 222), radius=6, fill=(255, 255, 255), outline=(80, 90, 110), width=2)
            d.rounded_rectangle((cx - 160, 246, cx + 160, 288), radius=6, fill=(255, 255, 255), outline=(80, 90, 110), width=2)
            d.rounded_rectangle((cx - 100, 316, cx + 100, 358), radius=18, fill=(35, 98, 220), outline=(16, 56, 150), width=2)
            d.line((cx - 40, 337, cx + 40, 337), fill=(255, 255, 255), width=3)
        else:
            # TOP_RIGHT "+ Create" button pinned 92px from right edge, y=30 (shifts by +480px in X on 1920x1080!)
            bx = w - 92
            by = 30
            d.rounded_rectangle((bx - 42, by - 16, bx + 42, by + 16), radius=14, fill=(255, 69, 0), outline=(255, 210, 180), width=2)
            d.line((bx - 18, by, bx - 2, by), fill=(255, 255, 255), width=3)
            d.line((bx - 10, by - 8, bx - 10, by + 8), fill=(255, 255, 255), width=3)
            d.ellipse((bx + 8, by - 7, bx + 22, by + 7), outline=(255, 255, 255), width=2)
            if modal_open:
                # CENTER_COL composer title input centered at w/2, y=240
                cx = w // 2
                d.rounded_rectangle((cx - 210, 218, cx + 210, 264), radius=8, fill=(255, 255, 255), outline=(35, 98, 220), width=3)
                d.line((cx - 190, 241, cx - 190, 253), fill=(35, 98, 220), width=2)
        return img

    class _ResponsiveSiteDesk:
        def __init__(self, w: int, h: int, *, logged_in: bool):
            self.width, self.height = w, h
            self.logged_in = logged_in
            self.modal_open = False
            self._seq = 1
            self.typed: list[str] = []

        def capture_change_seq(self):
            return self._seq

        def get_pil_image(self):
            return _draw_responsive_site(self.width, self.height, logged_in=self.logged_in, modal_open=self.modal_open)

        def get_frame(self, **kw):
            buf = io.BytesIO()
            self.get_pil_image().save(buf, format="JPEG")
            return buf.getvalue()

        def window_titles(self):
            return ["Reddit Home"]

        def human_moved(self):
            return False

        def abrupt_overlay_detected(self, clear=False):
            return False

        def expect_visual_jump(self, s=0.8):
            pass

        def read_clipboard(self):
            return ""

        def click_box(self, box):
            px, py = sample_box_point(box, self.width, self.height)
            self.click(px, py)
            return px, py

        def click(self, x, y, **kw):
            self._seq += 1
            cx = self.width / 2.0
            if not self.logged_in and (cx - 105) <= x <= (cx + 105) and 312 <= y <= 362:
                self.logged_in = True
            elif self.logged_in and (self.width - 140) <= x <= (self.width - 44) and 10 <= y <= 52:
                self.modal_open = True

        def type_text(self, text):
            self.typed.append(text)
            self._seq += 1

        def press(self, key):
            self._seq += 1

        def wait_for_change(self, **kw):
            return self.get_frame(), True, 0.01

    class _Canary1440Planner:
        def __init__(self):
            self.calls = 0

        def plan_batch(self, goal, frame, history, n=3, **kw):
            self.calls += 1
            w, h = 1440, 900
            cx = w // 2
            if self.calls == 1:
                return [
                    {"type": "click", "target": "Login email input", "approx_box": [int((cx - 160) / w * 1000), int(180 / h * 1000), int((cx + 160) / w * 1000), int(222 / h * 1000)], "is_text_input": True},
                    {"type": "type", "text": "mac01@alan.dev"},
                ]
            if self.calls == 2:
                return [
                    {"type": "click", "target": "Password input", "approx_box": [int((cx - 160) / w * 1000), int(246 / h * 1000), int((cx + 160) / w * 1000), int(288 / h * 1000)], "is_text_input": True},
                    {"type": "type", "text": "S3cretPass!"},
                    {"type": "click", "target": "Log in button", "approx_box": [int((cx - 100) / w * 1000), int(316 / h * 1000), int((cx + 100) / w * 1000), int(358 / h * 1000)]},
                ]
            if self.calls == 3:
                bx = w - 92
                return [
                    {"type": "click", "target": "Create post button", "approx_box": [int((bx - 42) / w * 1000), int(14 / h * 1000), int((bx + 42) / w * 1000), int(46 / h * 1000)]},
                ]
            if self.calls == 4:
                return [
                    {"type": "click", "target": "Post title input", "approx_box": [int((cx - 210) / w * 1000), int(218 / h * 1000), int((cx + 210) / w * 1000), int(264 / h * 1000)], "is_text_input": True},
                    {"type": "type", "text": "Hello from Canary"},
                    {"type": "press", "key": "Enter"},
                ]
            return [{"type": "done"}]

        def verify_goal(self, goal, frame, *, result=None):
            return {"done": True, "confidence": 0.96, "reason": "ok"}

    store = TaskStore(tmp_path / "cross_vp.db")
    desk_mac = _ResponsiveSiteDesk(1440, 900, logged_in=False)
    p_mac = _Canary1440Planner()
    _, st_mac = run_task(
        desk_mac,
        p_mac,
        None,
        "Publish Reddit thread titled 'Hello from Canary'",
        store=store,
        tenant_id="alan",
        site="reddit.com",
        task_params={"title": "Hello from Canary"},
        intent_override="publish reddit thread titled {title}",
    )
    assert st_mac == "done"

    # Now run Follower #2 on `1920x1080` ALREADY LOGGED IN, using single-dispatch positional goal (testing bidirectional slot bridging too!)
    desk_win = _ResponsiveSiteDesk(1920, 1080, logged_in=True)
    p_win = _Canary1440Planner()
    res_win: dict[str, Any] = {}
    _, st_win = run_task(
        desk_win,
        p_win,
        None,
        "Publish Reddit thread titled 'Cross-Viewport Zero Token Win11'",
        store=store,
        tenant_id="alan",
        site="reddit.com",
        result_out=res_win,
    )
    assert st_win == "done"
    assert p_win.calls == 0, f"Expected 0 DeepSeek calls across 1440x900->1920x1080 + auth skip, got {p_win.calls}"
    assert res_win["playbook_hit"] is True
    assert desk_win.modal_open is True
    assert desk_win.typed == ["Cross-Viewport Zero Token Win11"]


# ---------------------------------------------------------------------------
# 3. Issue #16: SiteAtlas KV-Cache Prefix, Anthropic Token Accounting, `call_skill`, Cooldown & ErrorToast
# ---------------------------------------------------------------------------


def test_issue16_site_atlas_cross_task_prefix_invariance_and_anthropic_usage_accounting():
    skills = [
        {"skill_name": "submit_reply", "params": ["reply_text"], "postcondition_kind": "screen_changed"},
        {"skill_name": "share_copy_permalink", "params": [], "postcondition_kind": "clipboard_url"},
    ]
    atlas = format_site_atlas_block("reddit.com", skills)
    tenant_mem = "Brand Persona: Friendly developer advocate. Never insult competitors."

    # Task A (Feed Reply) vs Task B (Competitor Scrape) on `reddit.com`
    anchor_a, _, _ = build_append_only_blocks(
        "Find a Python thread on r/LocalLLaMA and reply thoughtfully",
        [],
        tenant_context=tenant_mem,
        site_atlas=atlas,
    )
    anchor_b, _, _ = build_append_only_blocks(
        "Search r/devops for 'browser automation' and collect top 3 post URLs",
        [],
        tenant_context=tenant_mem,
        site_atlas=atlas,
    )
    idx_task_a = anchor_a.index("TASK:")
    idx_task_b = anchor_b.index("TASK:")
    assert idx_task_a > 250  # Substantial shared SITE ATLAS + TENANT MEMORY prefix before `TASK:`!
    assert anchor_a[:idx_task_a] == anchor_b[:idx_task_b]

    # Intra-task steps 0..6 keep `anchor_block` 100% byte-identical
    buf = io.BytesIO()
    Image.new("RGB", (1280, 800), (240, 240, 240)).save(buf, format="PNG")
    png = buf.getvalue()
    planner = DeepSeekPlanner(api_key="sk-test", protocol="anthropic")
    m0 = planner.build_messages_payload("Goal A", png, [], tenant_context=tenant_mem, site_atlas=atlas)
    hist6 = [
        {"step": i, "action": {"type": "call_skill", "skill": "share_copy_permalink"}, "outcome": {"changed": True, "reflex_ops": 2}}
        for i in range(6)
    ]
    m6 = planner.build_messages_payload("Goal A", png, hist6, tenant_context=tenant_mem, site_atlas=atlas)
    assert m0[0]["content"][0]["text"] == m6[0]["content"][0]["text"]
    assert m6[0]["content"][-1]["type"] == "image"

    # Exact Linux live-fire Anthropic token numbers: 14,603 uncached + 12,160 cache_read = 26,763 total!
    planner._record_usage_anthropic(
        {"input_tokens": 14603, "cache_read_input_tokens": 12160, "output_tokens": 812}
    )
    assert planner.usage["input_tokens"] == 26763
    assert planner.usage["uncached_input_tokens"] == 14603
    assert planner.usage["cache_read_input_tokens"] == 12160
    assert planner.usage["cache_read_input_tokens"] <= planner.usage["input_tokens"]


def test_issue16_call_skill_promoted_ad_veto_3gram_dedup_and_0_token_permalink_extraction(tmp_path: Path):
    # Dynamic feed-hunting scenario:
    #   Card 1 (top, y=100..250): `Promoted` ad card -> `call_skill` MUST veto (`Guardrail A1`) without clicking!
    #   Card 2 (bottom, y=300..470): Organic thread card ->
    #     1) `call_skill("submit_reply", args={"reply_text": ...})` succeeds in 0 extra LLM calls;
    #     2) Duplicate reply attempt with >0.35 3-gram Jaccard overlap is vetoed (`Guardrail A3`);
    #     3) `call_skill("share_copy_permalink", anchor_box=[...])` clicks Share -> Copy link inside Card 2
    #        and captures verified clipboard URL!
    def _draw_feed(*, menu_card_y: int | None = None) -> Image.Image:
        img = Image.new("RGB", (1440, 900), (244, 246, 249))
        d = ImageDraw.Draw(img)
        for cy in (100, 300):
            d.rounded_rectangle((260, cy, 1140, cy + 165), radius=10, fill=(255, 255, 255), outline=(210, 215, 224), width=2)
            # Share button inside card at (960..1055, cy+115..cy+150)
            d.rounded_rectangle((960, cy + 115, 1055, cy + 150), radius=12, fill=(28, 100, 218), outline=(14, 58, 140), width=2)
            d.line((982, cy + 132, 1032, cy + 132), fill=(255, 255, 255), width=3)
            d.ellipse((1000, cy + 124, 1014, cy + 138), outline=(255, 232, 130), width=2)
        if menu_card_y is not None:
            # Copy link dropdown item right below Share button
            my = menu_card_y + 152
            d.rounded_rectangle((955, my, 1085, my + 34), radius=6, fill=(20, 146, 94), outline=(10, 90, 55), width=2)
            d.rectangle((972, my + 9, 992, my + 25), outline=(255, 255, 255), width=2)
        return img

    class _FeedSkillDesk:
        def __init__(self):
            self.width, self.height = 1440, 900
            self.menu_card_y: int | None = None
            self._seq = 1
            self.clipboard = ""
            self.ad_clicks = 0
            self.organic_clicks = 0

        def capture_change_seq(self):
            return self._seq

        def get_pil_image(self):
            return _draw_feed(menu_card_y=self.menu_card_y)

        def get_frame(self, **kw):
            buf = io.BytesIO()
            self.get_pil_image().save(buf, format="JPEG")
            return buf.getvalue()

        def window_titles(self):
            return ["r/LocalLLaMA - Reddit"]

        def human_moved(self):
            return False

        def abrupt_overlay_detected(self, clear=False):
            return False

        def expect_visual_jump(self, s=0.8):
            pass

        def read_clipboard(self):
            return self.clipboard

        def click_box(self, box):
            px, py = sample_box_point(box, self.width, self.height)
            self.click(px, py)
            return px, py

        def click(self, x, y, **kw):
            self._seq += 1
            if 100 <= y <= 265:
                self.ad_clicks += 1
            elif 300 <= y <= 495:
                self.organic_clicks += 1
                if 955 <= x <= 1060 and 410 <= y <= 454:
                    self.menu_card_y = 300
                elif self.menu_card_y == 300 and 950 <= x <= 1090 and 450 <= y <= 492:
                    self.clipboard = "https://reddit.com/r/LocalLLaMA/comments/abc123/pure_vision_agents/"
                    self.menu_card_y = None

        def type_text(self, text):
            self._seq += 1

        def press(self, key):
            self._seq += 1

        def wait_for_change(self, **kw):
            return self.get_frame(), True, 0.01

    store = TaskStore(tmp_path / "skills.db")
    # Mine & register `share_copy_permalink` from a 2-step recorded sub-trajectory on Card 2
    img_closed = _draw_feed(menu_card_y=None)
    img_open = _draw_feed(menu_card_y=300)
    card2_box = {"left": 260 / 1440, "top": 300 / 900, "right": 1140 / 1440, "bottom": 465 / 900}
    share_box = {"left": 960 / 1440, "top": 415 / 900, "right": 1055 / 1440, "bottom": 450 / 900}
    copy_box = {"left": 955 / 1440, "top": 452 / 900, "right": 1085 / 1440, "bottom": 486 / 900}

    pb_seed = compile_playbook_from_run(
        "reddit.com",
        "Copy thread permalink",
        [
            {"step": 0, "action": {"type": "click", "target": "Share button"}, "grounded": {"box": share_box}, "outcome": {"changed": True}},
            {"step": 1, "action": {"type": "click", "target": "Copy link"}, "grounded": {"box": copy_box}, "outcome": {"changed": True, "clipboard": "https://reddit.com/r/x"}},
        ],
        step_images={0: img_closed, 1: img_open},
        viewport=(1440, 900),
    )
    assert pb_seed is not None and any(s["skill_name"] == "share_copy_permalink" for s in pb_seed["mined_skills"])
    mined_sk = next(s for s in pb_seed["mined_skills"] if s["skill_name"] == "share_copy_permalink")
    # Register directly WITH ITS DEFAULT `CENTER_COL` LANDMARK (zero manual `CONTAINER_BOX` override!)
    store.upsert_visual_skill("alan", "reddit.com", mined_sk, viewport=(1440, 900))
    assert wilson_lower_bound(1, 1) < wilson_lower_bound(18, 20)

    def _card_ocr(crop: Image.Image) -> str:
        # Top card (y=100..265) has "Promoted" badge; bottom card is organic
        return ""

    # Test Guardrail A1 & A3 directly on `ReflexRunner.execute_skill`
    fdesk = _FeedSkillDesk()
    sk_rec = store.get_visual_skill("reddit.com", "share_copy_permalink", tenant_id="alan")
    assert sk_rec is not None

    runner_ad = ReflexRunner(ocr_fn=lambda _c: "Promoted · u/SaaSAds")
    ad_box = {"left": 260 / 1440, "top": 100 / 900, "right": 1140 / 1440, "bottom": 265 / 900}
    st_ad, _, meta_ad = runner_ad.execute_skill(fdesk, sk_rec, {}, anchor_box_01=ad_box)
    assert st_ad == "vetoed" and "vetoed_promoted_card" in meta_ad["reason"]
    assert fdesk.ad_clicks == 0

    st_dup, _, meta_dup = ReflexRunner(ocr_fn=_card_ocr).execute_skill(
        fdesk,
        sk_rec,
        {"reply_text": "We built a pure vision Linux agent with zero CDP!"},
        prior_replies=["We built a pure vision Linux agent with zero CDP today!"],
    )
    assert st_dup == "vetoed" and "duplicate_reply_3gram_veto" in meta_dup["reason"]

    # Now run end-to-end `run_task` using `call_skill` on Organic Card 2 + verified `result` URL extraction!
    class _SkillCallerPlanner:
        def __init__(self):
            self.calls = 0
            self.seen_atlas = ""

        def plan_batch(self, goal, frame, history, n=3, **kw):
            self.calls += 1
            self.seen_atlas = kw.get("site_atlas") or ""
            if not history:
                return [
                    {
                        "type": "call_skill",
                        "skill": "share_copy_permalink",
                        "args": {},
                        "anchor_box": [181, 333, 792, 517],
                    }
                ]
            return [
                {
                    "type": "done",
                    "result": {"permalink": "https://reddit.com/r/LocalLLaMA/comments/abc123/pure_vision_agents/"},
                }
            ]

        def verify_goal(self, goal, frame, *, result=None):
            return {"done": True, "confidence": 0.96, "reason": "url_copied"}

    splanner = _SkillCallerPlanner()
    res_out: dict[str, Any] = {}
    _, st_run = run_task(
        fdesk,
        splanner,
        None,
        "Extract permalink of top organic LocalLLaMA discussion",
        store=store,
        tenant_id="alan",
        site="reddit.com",
        result_schema={"type": "object", "required": ["permalink"]},
        result_out=res_out,
        enable_playbooks=True,
    )
    assert st_run == "done"
    assert "share_copy_permalink() -> clipboard_url" in splanner.seen_atlas
    assert res_out["reflex_steps"] == 2
    assert res_out["result"]["permalink"] == "https://reddit.com/r/LocalLLaMA/comments/abc123/pure_vision_agents/"
    # 🔴2 verification: `enable_playbooks=True` MUST compile & persist a flattened VisualPlaybook even after `call_skill`!
    compiled_pbs = store.list_playbooks(tenant_id="alan")
    assert len(compiled_pbs) == 1
    pb_full = store.find_compatible_playbook(
        "reddit.com", "extract permalink of top organic localllama discussion", tenant_id="alan"
    )
    assert pb_full is not None and len(pb_full["steps"]) == 2
    assert all(s.get("op") == "visual_click" and s["locator"].get("edge_patch_b64") for s in pb_full["steps"])


def test_issue16_error_toast_blocks_false_done_and_cooldown_defers_task_in_scheduler(
    tmp_path: Path, monkeypatch
):
    # Verify English & Chinese cooldown parsing (`\b` CJK boundary regression included!)
    assert detect_cooldown_seconds("You are doing that too much. Try again in 4 minutes.") == 240
    assert detect_cooldown_seconds("操作太频繁，请等待 3 分钟后再试") == 180

    # 1. `ErrorToastSentinel` MUST reject false `done` when `"Select a flair is required"` or `"Draft saved"` is visible!
    toast_state = {"banner": "Select a flair is required"}
    monkeypatch.setattr(
        "sky.skills._run_crop_ocr",
        lambda _img, _box, **kw: toast_state["banner"],
    )

    class _ToastDesk:
        width, height = 1366, 768

        def get_pil_image(self):
            return Image.new("RGB", (1366, 768), (245, 245, 245))

        def get_frame(self, **kw):
            buf = io.BytesIO()
            self.get_pil_image().save(buf, format="JPEG")
            return buf.getvalue()

        def capture_change_seq(self):
            return 1

        def read_clipboard(self):
            return ""

        def click_box(self, box):
            toast_state["banner"] = ""  # Selecting flair clears error toast!
            return 500.0, 400.0

        def wait_for_change(self, **kw):
            return self.get_frame(), True, 0.01

    class _PrematureDonePlanner:
        def __init__(self):
            self.calls = 0
            self.hints: list[str] = []

        def plan_batch(self, goal, frame, history, n=3, **kw):
            self.calls += 1
            self.hints.append(kw.get("hint") or "")
            if self.calls == 1:
                return [{"type": "done"}]  # False done while error toast is on screen!
            if self.calls == 2:
                return [{"type": "click", "target": "Discussion flair pill", "approx_box": [400, 380, 520, 420]}]
            return [{"type": "done"}]

        def verify_goal(self, goal, frame, *, result=None):
            return {"done": True, "confidence": 0.95, "reason": "looks_good"}

    tp = _PrematureDonePlanner()
    _, st_toast = run_task(
        _ToastDesk(),
        tp,
        None,
        "Publish post to r/python",
        enable_playbooks=False,
    )
    assert st_toast == "done"
    assert tp.calls == 3  # Call 1 false-done vetoed -> Call 2 fixed Flair -> Call 3 verified done!
    assert any("error_toast_detected" in h for h in tp.hints)

    # 2. `CooldownSentinel` in `SkyServiceEngine`: task hitting `"Try again in 4 minutes"` returns to `queued`
    #    with `not_before_ts >= now + 240s` and releases active slot immediately!
    toast_state["banner"] = "You are doing that too much. Try again in 4 minutes."
    db_path = tmp_path / "sched_cd.db"
    store = TaskStore(db_path)
    pstore = ProfileStore(tmp_path / "profs")
    pstore.save(Profile(name="acc_cd", tenant_id="alan"), tenant_id="alan")
    tid = store.enqueue("Publish Reddit post", "acc_cd", site="reddit.com", tenant_id="alan", planner="auto")

    class _CooldownEmitPlanner:
        usage = {"input_tokens": 900, "cache_read_input_tokens": 600, "output_tokens": 40, "calls": 1}

        def plan_batch(self, *a, **kw):
            return [{"type": "done"}]

        def verify_goal(self, *a, **kw):
            return {"done": True, "confidence": 0.95}

    engine = SkyServiceEngine(
        store,
        pstore,
        backend="mock",
        max_active_slots=2,
        planner_factory=lambda: _CooldownEmitPlanner(),
    )
    claimed = store.claim_next("test-worker")
    assert claimed is not None
    t_before = time.time()
    engine._execute_claimed_task(claimed)

    row_after = store.get(tid, tenant_id="alan")
    assert row_after is not None
    assert row_after["status"] == "queued"
    assert float(row_after["not_before_ts"]) >= t_before + 240.0
    assert store.claim_next("test-worker") is None  # Still cooling down; slot is 100% free for other accounts!


def test_issue16_degraded_playbook_auto_heals_after_repeated_reentry_fallbacks(tmp_path: Path):
    # Verify:
    #   - 1 single popup fallback + partial re-entry keeps `version == 1` (preserving `test_slice3` stability).
    #   - 3+ runs with `fallbacks / runs >= 0.60` even WITH partial re-entry triggers self-healing recompile
    #     (`version == 2` and reset counters `runs == 0, fallbacks == 0`)!
    def _draw_two_step_screen(shifted_step0: bool) -> Image.Image:
        img = Image.new("RGB", (1366, 768), (246, 248, 250))
        d = ImageDraw.Draw(img)
        if not shifted_step0:
            # Step 0 icon at (300, 220)
            d.rounded_rectangle((276, 202, 324, 238), radius=6, fill=(20, 95, 210), outline=(10, 45, 120), width=2)
            d.line((288, 220, 312, 220), fill=(255, 255, 255), width=3)
        else:
            # UI redesign moved Step 0 far right to (920, 220) outside original ROI!
            d.rounded_rectangle((896, 202, 944, 238), radius=6, fill=(20, 95, 210), outline=(10, 45, 120), width=2)
            d.line((908, 220, 932, 220), fill=(255, 255, 255), width=3)
        # Step 1 Submit button stays at (520, 420) so `find_reentry_step` WILL re-enter after Step 0 recovery!
        d.rounded_rectangle((480, 400, 560, 440), radius=8, fill=(22, 150, 92), outline=(10, 88, 52), width=2)
        d.ellipse((512, 412, 528, 428), outline=(255, 255, 255), width=2)
        return img

    class _RedesignDesk:
        def __init__(self, *, shifted: bool):
            self.width, self.height = 1366, 768
            self.shifted = shifted
            self._seq = 1

        def capture_change_seq(self):
            return self._seq

        def get_pil_image(self):
            return _draw_two_step_screen(self.shifted)

        def get_frame(self, **kw):
            buf = io.BytesIO()
            self.get_pil_image().save(buf, format="JPEG")
            return buf.getvalue()

        def window_titles(self):
            return ["Portal"]

        def human_moved(self):
            return False

        def abrupt_overlay_detected(self, clear=False):
            return False

        def expect_visual_jump(self, s=0.8):
            pass

        def read_clipboard(self):
            return ""

        def click_box(self, box):
            px, py = sample_box_point(box, self.width, self.height)
            self._seq += 1
            return px, py

        def wait_for_change(self, **kw):
            return self.get_frame(), True, 0.01

    class _HealPlanner:
        def __init__(self, *, shifted: bool):
            self.shifted = shifted
            self.calls = 0

        def plan_batch(self, goal, frame, history, n=3, **kw):
            self.calls += 1
            x_c = 920 if self.shifted else 300
            if not history:
                return [
                    {"type": "click", "target": "Open drawer icon", "approx_box": [int((x_c - 24) / 1366 * 1000), int(202 / 768 * 1000), int((x_c + 24) / 1366 * 1000), int(238 / 768 * 1000)]},
                    {"type": "click", "target": "Confirm green button", "approx_box": [int(480 / 1366 * 1000), int(400 / 768 * 1000), int(560 / 1366 * 1000), int(440 / 768 * 1000)]},
                ]
            return [{"type": "done"}]

        def verify_goal(self, goal, frame, *, result=None):
            return {"done": True, "confidence": 0.96, "reason": "ok"}

    store = TaskStore(tmp_path / "heal.db")
    # Canary compiles v1 at old Step 0 location (300, 220)
    _, st0 = run_task(_RedesignDesk(shifted=False), _HealPlanner(shifted=False), None, "Run daily sync", store=store, site="app.test")
    assert st0 == "done"
    assert store.list_playbooks()[0]["version"] == 1

    # Now UI permanently moved Step 0 to (920, 220) WITHOUT `result_schema`:
    #   Run 1 (`fallbacks=1/1`) & Run 2 (`fallbacks=2/2`): partial re-entry finishes Step 1; `runs < 3` keeps `version == 1`.
    #   Run 3 (`runs=3, fallbacks=3`, `1.0 >= 0.60`): triggers self-healing recompile -> `version == 2`,
    #   preserving `edge_patch_b64` on BOTH steps so Run 4 completes in ZERO LLM calls!
    for i in range(3):
        hp = _HealPlanner(shifted=True)
        _, sti = run_task(
            _RedesignDesk(shifted=True),
            hp,
            None,
            "Run daily sync",
            store=store,
            site="app.test",
        )
        assert sti == "done"
        if i < 2:
            assert store.list_playbooks()[0]["version"] == 1

    healed = store.list_playbooks()[0]
    assert healed["version"] == 2
    assert healed["fallbacks"] == 0

    # Run 4 on the redesigned UI MUST now execute in 0 LLM calls!
    hp4 = _HealPlanner(shifted=True)
    _, st4 = run_task(_RedesignDesk(shifted=True), hp4, None, "Run daily sync", store=store, site="app.test")
    assert st4 == "done"
    assert hp4.calls == 0


# ---------------------------------------------------------------------------
# 4. Issue #17: Native Profile Resolution Preservation, macOS Realism & Biometric Entropy
# ---------------------------------------------------------------------------


def test_issue17_macos_resolutions_preserved_in_campaign_and_biometric_entropy_diverse(tmp_path: Path):
    # 1. `macos` profiles NEVER receive `1366x768` across 60 seeds
    for i in range(60):
        prof = Profile(name=f"mac_seed_{i}", tenant_id="alan", os_fingerprint="macos")
        assert prof.window in MACOS_REALISTIC_RESOLUTIONS
        assert prof.window != (1366, 768)

    # 2. `dispatch_campaign` MUST NOT overwrite existing accounts' native `window` (`1440x900` vs `1920x1080`)!
    store = TaskStore(tmp_path / "camp17.db")
    pstore = ProfileStore(tmp_path / "camp_profs")
    mstore = TenantMemoryStore(tmp_path / "camp_mem")

    p_mac = Profile(name="acc_mac", tenant_id="alan", os_fingerprint="macos", window=(1440, 900))
    p_win = Profile(name="acc_win", tenant_id="alan", os_fingerprint="windows", window=(1920, 1080))
    pstore.save(p_mac, tenant_id="alan")
    pstore.save(p_win, tenant_id="alan")

    res = plan_and_enqueue_campaign(
        store,
        pstore,
        mstore,
        tenant_id="alan",
        name="Mixed-OS Fleet Wave",
        site="reddit.com",
        goal_template="Create thread '{title}'",
        targets=[
            {"profile": "acc_mac", "params": {"title": "From MacBook"}},
            {"profile": "acc_win", "params": {"title": "From ThinkPad"}},
        ],
        viewport=(1280, 800),  # Fallback for newly created profiles ONLY
        stagger_min_s=30.0,
        stagger_max_s=90.0,
    )
    assert res["campaign"]["total_targets"] == 2
    assert len(res["task_ids"]) == 2
    assert pstore.load("acc_mac", tenant_id="alan").window == (1440, 900)
    assert pstore.load("acc_win", tenant_id="alan").window == (1920, 1080)

    # 3. Shifted Log-Normal pacing guarantees `gap >= stagger_min_s` with right-skewed human variance
    offs = compute_poisson_schedule(
        ["ipv4:198.51.100.0/24"] * 12,
        base_ts=1000.0,
        stagger_min_s=40.0,
        stagger_max_s=100.0,
        rng=random.Random(7),
    )
    gaps = [offs[i] - offs[i - 1] for i in range(1, len(offs))]
    assert offs[0] == 1000.0
    assert all(g >= 39.999 for g in gaps)
    assert len(set(round(g, 1) for g in gaps)) >= 8

    # 4. Per-account biometric persona & commutative input-pair shuffling
    b1 = derive_biometric_persona("alan:acc_mac")
    b2 = derive_biometric_persona("alan:acc_win")
    assert b1 == derive_biometric_persona("alan:acc_mac")  # Lifelong account consistency
    assert b1 != b2  # Distinct motor cadence across accounts
    assert b1["ascii_type_limit"] == 280.0

    form_steps = [
        {"op": "visual_click", "target_template": "Title input", "is_text_input": True},
        {"op": "type", "text_template": "{title}"},
        {"op": "visual_click", "target_template": "Body textarea", "is_text_input": True},
        {"op": "type", "text_template": "{body}"},
        {"op": "visual_click", "target_template": "Post button", "is_text_input": False},
    ]
    orderings = set()
    for seed in range(20):
        sh = shuffle_commutative_input_pairs(form_steps, rng=random.Random(seed))
        assert sh[-1]["target_template"] == "Post button"  # Terminal submit CTA NEVER reordered!
        orderings.add((sh[0]["target_template"], sh[2]["target_template"]))
    assert ("Title input", "Body textarea") in orderings
    assert ("Body textarea", "Title input") in orderings


# ---------------------------------------------------------------------------
# 5. Supervisor Round 1 Red-Team Regressions (🔴1..2 & 🟠1..6)
# ---------------------------------------------------------------------------


def test_supervisor_round1_redteam_all_eight_probes(tmp_path: Path, monkeypatch):
    from sky.desktop import find_browser, is_natural_prose_for_typo
    from sky.skills import inspect_post_action_banners

    # ---- Probe 🔴1 + 🟠2: Campaign `shuffle_inputs=True` + mid-run popup `Partial-Step Re-entry` + 600x180 large textarea!
    #   Title input (380..980, 140..186) + HUGE 600x180 pure-white Body textarea (380..980, 220..400, 0 center texture!)
    #   + Post button (860..980, 440..484).
    #   Across ALL 16 random seeds, when a popup interrupts at step 2 (`after first field typed`), Partial-Step Re-entry
    #   MUST fill BOTH `title` and `body` exactly once (`TITLE_X` & `BODY_X`) and NEVER double-type or leave a field blank!
    def _draw_composer_with_huge_textarea(*, popup: bool = False) -> Image.Image:
        img = Image.new("RGB", (1366, 768), (245, 247, 250))
        d = ImageDraw.Draw(img)
        # Title input
        d.rounded_rectangle((380, 140, 980, 186), radius=6, fill=(255, 255, 255), outline=(70, 82, 106), width=2)
        # Huge 600x180 pure-white Body textarea (center 112x56 is 100% solid white!)
        d.rounded_rectangle((380, 220, 980, 400), radius=6, fill=(255, 255, 255), outline=(70, 82, 106), width=2)
        # Post button
        d.rounded_rectangle((860, 440, 980, 484), radius=18, fill=(255, 69, 0), outline=(185, 45, 0), width=2)
        d.line((895, 462, 945, 462), fill=(255, 255, 255), width=3)
        if popup:
            # Transient promo modal covering middle/bottom
            d.rounded_rectangle((330, 120, 1030, 500), radius=12, fill=(30, 34, 45), outline=(220, 225, 235), width=3)
            d.rounded_rectangle((965, 134, 1012, 170), radius=6, fill=(210, 52, 68), outline=(255, 255, 255), width=2)
        return img

    class _HugeTextareaPopupDesk:
        def __init__(self, *, trigger_popup_after_first_type: bool):
            self.width, self.height = 1366, 768
            self.trigger_popup = trigger_popup_after_first_type
            self.popup_open = False
            self.focused: str | None = None
            self.fields = {"title": "", "body": ""}
            self.submitted = False
            self._seq = 1

        def capture_change_seq(self):
            return self._seq

        def get_pil_image(self):
            return _draw_composer_with_huge_textarea(popup=self.popup_open)

        def get_frame(self, **kw):
            buf = io.BytesIO()
            self.get_pil_image().save(buf, format="JPEG")
            return buf.getvalue()

        def window_titles(self):
            return ["Create Post"]

        def human_moved(self):
            return False

        def abrupt_overlay_detected(self, clear=False):
            return False

        def expect_visual_jump(self, s=0.8):
            pass

        def read_clipboard(self):
            return ""

        def click_box(self, box):
            px, py = sample_box_point(box, self.width, self.height)
            self.click(px, py)
            return px, py

        def click(self, x, y, **kw):
            self._seq += 1
            if self.popup_open:
                if 955 <= x <= 1020 and 128 <= y <= 178:
                    self.popup_open = False
                return
            if 375 <= x <= 985 and 136 <= y <= 190:
                self.focused = "title"
            elif 375 <= x <= 985 and 216 <= y <= 404:
                self.focused = "body"
            elif 855 <= x <= 985 and 436 <= y <= 488:
                self.submitted = True

        def type_text(self, text, **kw):
            self._seq += 1
            if self.focused in self.fields:
                self.fields[self.focused] += text
            if self.trigger_popup:
                self.trigger_popup = False
                self.popup_open = True

        def press(self, key):
            self._seq += 1

        def wait_for_change(self, **kw):
            return self.get_frame(), True, 0.01

    class _CanaryAndPopupClosePlanner:
        def __init__(self):
            self.calls = 0

        def plan_batch(self, goal, frame, history, n=3, **kw):
            self.calls += 1
            if not history:
                return [
                    {"type": "click", "target": "Title input", "approx_box": [278, 182, 717, 242], "is_text_input": True},
                    {"type": "type", "text": "CANARY_T"},
                    {"type": "click", "target": "Body textarea", "approx_box": [278, 286, 717, 521], "is_text_input": True},
                ]
            if self.calls == 2 and any("CANARY_T" in str((e.get("action") or {}).get("text") or "") for e in history):
                return [
                    {"type": "type", "text": "CANARY_B"},
                    {"type": "click", "target": "Post button", "approx_box": [630, 573, 717, 630]},
                ]
            if any("playbook paused" in (kw.get("hint") or "").lower() for _ in [0]):
                return [{"type": "click", "target": "Close promo popup X", "approx_box": [706, 174, 741, 221]}]
            return [{"type": "done"}]

        def verify_goal(self, *a, **kw):
            return {"done": True, "confidence": 0.97, "reason": "posted"}

    store_r1 = TaskStore(tmp_path / "r1.db")
    cdesk = _HugeTextareaPopupDesk(trigger_popup_after_first_type=False)
    cplan = _CanaryAndPopupClosePlanner()
    _, cst = run_task(
        cdesk,
        cplan,
        None,
        "Submit post '{title}' with body '{body}'",
        store=store_r1,
        tenant_id="alan",
        site="forum.test",
        task_params={"title": "CANARY_T", "body": "CANARY_B"},
        intent_override="submit post {title} with body {body}",
    )
    assert cst == "done" and cdesk.fields == {"title": "CANARY_T", "body": "CANARY_B"}

    # Verify 🟠2: 600x180 Body textarea got a real corner `edge_patch_b64` + non-zero `anchor_offset_px`!
    pb_r1 = store_r1.get_playbook(
        "forum.test", "submit post {title} with body {body}", tenant_id="alan", viewport_bucket="1366x768"
    )
    assert pb_r1 is not None
    body_step = next(s for s in pb_r1["steps"] if s.get("target_template") == "Body textarea")
    assert body_step["locator"]["edge_patch_b64"] is not None
    assert body_step["locator"]["anchor_offset_px"] != [0.0, 0.0]

    # Verify 🔴1: Across ALL 16 seeds with popup mid-run + `task_params` shuffling, Partial-Step Re-entry
    # fills BOTH fields once (resetting fallback count so all 16 seeds exercise Partial-Step Re-entry on `v1`)!
    for seed in range(16):
        with store_r1._lock:
            store_r1.conn.execute("UPDATE visual_playbooks SET runs=0, fallbacks=0")
            store_r1.conn.commit()
        random.seed(seed)
        fdesk = _HugeTextareaPopupDesk(trigger_popup_after_first_type=True)
        fplan = _CanaryAndPopupClosePlanner()
        _, fst = run_task(
            fdesk,
            fplan,
            None,
            f"Submit post 'T_{seed}' with body 'B_{seed}'",
            store=store_r1,
            tenant_id="alan",
            site="forum.test",
            task_params={"title": f"T_{seed}", "body": f"B_{seed}"},
            intent_override="submit post {title} with body {body}",
        )
        assert fst == "done"
        assert fplan.calls == 1, f"Seed {seed} expected 1 popup-close call, got {fplan.calls}"
        assert fdesk.fields == {"title": f"T_{seed}", "body": f"B_{seed}"}, f"Seed {seed} corrupted fields: {fdesk.fields}"
        assert fdesk.submitted is True

    # ---- Probe 🟠1: `_tag_auth_login_prefix` with leading Cookie banner + top-bar `Log in` modal opener!
    from sky.playbook import _tag_auth_login_prefix

    modal_login_steps = [
        {"op": "visual_click", "target_template": "Accept all cookies", "is_text_input": False, "optional": True},
        {"op": "visual_click", "target_template": "Log in button", "is_text_input": False},
        {"op": "visual_click", "target_template": "Username input", "is_text_input": True},
        {"op": "type", "text_template": "{user}"},
        {"op": "visual_click", "target_template": "Password input", "is_text_input": True},
        {"op": "type", "text_template": "{pass}"},
        {"op": "visual_click", "target_template": "Sign in submit", "is_text_input": False},
        {"op": "visual_click", "target_template": "Create post button", "is_text_input": False},
    ]
    _tag_auth_login_prefix(modal_login_steps)
    assert [s.get("block") for s in modal_login_steps[:7]] == ["auth_login"] * 7
    assert modal_login_steps[7].get("block") is None

    # ---- Probe 🟠3: Mid-viewport (`y=0.48`) banner detection, user-prose exclusion, & "Save draft" goal exemption!
    mid_img = Image.new("RGB", (1440, 900), (250, 250, 250))
    b_cd = inspect_post_action_banners(
        mid_img,
        ocr_fn=lambda _c: "Normal form\nYou are doing that too much. Try again in 4 minutes.",
    )
    assert b_cd["kind"] == "cooldown" and b_cd["retry_after_s"] == 240

    # User's own typed post body containing "something went wrong" must NOT false-trigger ErrorToastSentinel!
    b_self = inspect_post_action_banners(
        mid_img,
        ocr_fn=lambda _c: "Today something went wrong with our CI pipeline and here is how we fixed it",
        exclude_texts=["Today something went wrong with our CI pipeline and here is how we fixed it"],
    )
    assert b_self["kind"] == "ok"

    # ReflexRunner with `goal="Save draft of post"` must treat `"Draft saved"` toast as `"done"`, not `"handoff"`!
    draft_runner = ReflexRunner(ocr_fn=lambda _c: "Draft saved")
    st_draft, _, _ = draft_runner.run(
        _HugeTextareaPopupDesk(trigger_popup_after_first_type=False),
        {"playbook_id": "pb_draft", "steps": []},
        {},
        goal="Save draft of post for tomorrow",
    )
    assert st_draft == "done"

    # ---- Probe 🟠4: Strict prose-only typo filter + Python CLI `camoufox` wrapper skip!
    assert is_natural_prose_for_typo("/workspace/media/My Launch Video Final.mp4") is False
    assert is_natural_prose_for_typo("correct horse battery staple") is False
    assert is_natural_prose_for_typo("pip install --upgrade skydive-open") is False
    assert is_natural_prose_for_typo('{"title": "Pure Vision Agent"}') is False
    assert is_natural_prose_for_typo("Great writeup, thanks for sharing this benchmark!") is True

    if os.name != "nt":
        fake_bin_dir = tmp_path / "fake_bins"
        fake_bin_dir.mkdir()
        cli_wrapper = fake_bin_dir / "camoufox"
        cli_wrapper.write_text("#!/usr/bin/env python3\nfrom camoufox.cli import cli\ncli()\n", encoding="utf-8")
        cli_wrapper.chmod(0o755)
        real_cam = fake_bin_dir / "camoucat-bin"
        real_cam.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        real_cam.chmod(0o755)
        monkeypatch.setenv("PATH", f"{fake_bin_dir}:{os.environ.get('PATH', '')}")
        assert Path(find_browser("camoufox")).name == "camoucat-bin"

    # Partial clipboard paste failure on chunk #1 must ONLY physically type `chunks[1:]` (never duplicate chunk #0)!
    pasted_chunks: list[str] = []
    tapped_chars: list[str] = []
    d_paste = Desktop(1280, 800, manage_xvfb=False)
    d_paste.xd = object()  # Enable physical/paste routing branch
    monkeypatch.setattr("sky.desktop.shutil.which", lambda name: "/usr/bin/xclip" if name == "xclip" else None)

    def _fail_second_write(txt: str) -> bool:
        if not pasted_chunks:
            pasted_chunks.append(txt)
            return True
        return False

    monkeypatch.setattr(d_paste, "write_clipboard", _fail_second_write)
    monkeypatch.setattr(d_paste, "press", lambda _k: None)
    monkeypatch.setattr(d_paste, "_sleep", lambda _s: None)
    monkeypatch.setattr(d_paste, "_unicode_keysym", lambda ch: ord(ch))
    monkeypatch.setattr(d_paste, "_keycode_for", lambda ks: (ks, False))
    monkeypatch.setattr(d_paste, "_tap", lambda kc, shift=False: tapped_chars.append(chr(kc)))

    long_ascii = ("AlphaSegment " * 12) + ("OmegaRemainder " * 12)  # >280 chars -> multi-chunk paste
    d_paste.type_text(long_ascii, allow_typo=False)
    assert len(pasted_chunks) == 1
    assert pasted_chunks[0] + "".join(tapped_chars) == long_ascii

    # ---- Probe 🟠5: Auto-mined skill Wilson promotion (`1/1` unpromoted -> `2/2` promoted into `SITE ATLAS`)
    sk_auto = {"skill_name": "search_submit", "params": ["query"], "postcondition_kind": "screen_changed", "steps": []}
    store_r1.upsert_visual_skill("alan", "x.com", sk_auto, mined=True)
    assert store_r1.list_visual_skills("x.com", tenant_id="alan", promoted_only=True) == []
    store_r1.upsert_visual_skill("alan", "x.com", sk_auto, mined=True)
    promoted = store_r1.list_visual_skills("x.com", tenant_id="alan", promoted_only=True)
    assert len(promoted) == 1 and promoted[0]["runs"] == 2 and promoted[0]["hits"] == 2

    # ---- Probe 🟠6: `list_active_epoch_steps` isolates post-cooldown retries from pre-cooldown stale steps!
    tid_ep = store_r1.enqueue("Post thread", "acc_ep", site="reddit.com", tenant_id="alan")
    c1 = store_r1.claim_next("w1")
    assert c1 is not None
    store_r1.add_step(tid_ep, 0, {"type": "click", "target": "old_pre_cooldown"}, assignment_id=c1["assignment_id"])
    assert store_r1.defer_task_for_cooldown(tid_ep, 10.0, assignment_id=c1["assignment_id"], reason="rate_limit") is True
    assert store_r1.list_active_epoch_steps(tid_ep) == []
    # Fast-forward `not_before_ts` to simulate cooldown expiry, run 1 step, then simulate crash/stale resume
    with store_r1._lock:
        store_r1.conn.execute("UPDATE tasks SET not_before_ts=0 WHERE id=?", (tid_ep,))
        store_r1.conn.commit()
    c2 = store_r1.claim_next("w1")
    assert c2 is not None
    store_r1.add_step(tid_ep, 0, {"type": "click", "target": "fresh_post_cooldown"}, assignment_id=c2["assignment_id"])
    epoch_steps = store_r1.list_active_epoch_steps(tid_ep)
    assert len(epoch_steps) == 1
    assert json.loads(epoch_steps[0]["action"])["target"] == "fresh_post_cooldown"

    # ---- Round 2 Regressions:
    #   (a) Wide 380x46 button ("Proceed To Checkout") keeps full-control `search_roi` so `local_ocr_snap` sees centered text!
    wide_btn_img = Image.new("RGB", (1440, 900), (248, 249, 251))
    ImageDraw.Draw(wide_btn_img).rounded_rectangle(
        (530, 420, 910, 466), radius=10, fill=(22, 108, 222), outline=(12, 60, 140), width=2
    )
    wb_pb = compile_playbook_from_run(
        "shop.test",
        "Click checkout",
        [{
            "step": 0,
            "action": {"type": "click", "target": "Proceed To Checkout", "is_text_input": False},
            "grounded": {"box": {"left": 530 / 1440, "top": 420 / 900, "right": 910 / 1440, "bottom": 466 / 900}},
            "outcome": {"changed": True},
        }],
        step_images={0: wide_btn_img},
        viewport=(1440, 900),
    )
    assert wb_pb is not None
    wb_roi = wb_pb["steps"][0]["locator"]["search_roi"]
    # Centered text at x=640..800 (`0.444..0.556`) MUST be 100% inside `search_roi`!
    assert wb_roi["left"] <= 530 / 1440 and wb_roi["right"] >= 910 / 1440

    #   (b) Responsive 50%-width `<textarea>` (`720x180` at `1440x900` -> `960x180` at `1920x1080`) matches via scaled caliper!
    def _draw_fluid_textarea(vw: int, vh: int) -> Image.Image:
        im = Image.new("RGB", (vw, vh), (246, 248, 250))
        x0, x1 = int(vw * 0.25), int(vw * 0.75)
        ImageDraw.Draw(im).rounded_rectangle((x0, 310, x1, 490), radius=6, fill=(255, 255, 255), outline=(72, 85, 110), width=2)
        return im

    im_1440 = _draw_fluid_textarea(1440, 900)
    im_1920 = _draw_fluid_textarea(1920, 1080)
    fluid_pb = compile_playbook_from_run(
        "forum.test",
        "Focus body",
        [{
            "step": 0,
            "action": {"type": "click", "target": "Fluid body textarea", "is_text_input": True},
            "grounded": {"box": {"left": 0.25, "top": 310 / 900, "right": 0.75, "bottom": 490 / 900}},
            "outcome": {"changed": True},
        }],
        step_images={0: im_1440},
        viewport=(1440, 900),
    )
    assert fluid_pb is not None
    hit_fluid, src_fluid, score_fluid, _ = ReflexRunner()._match_visual_click(
        im_1920, fluid_pb["steps"][0], {}, recorded_viewport=fluid_pb["viewport"]
    )
    assert hit_fluid is not None and src_fluid == "reflex_edge_ncc" and score_fluid >= 0.78
    cx_hit_1920 = (hit_fluid["left"] + hit_fluid["right"]) * 0.5 * 1920
    assert abs(cx_hit_1920 - 960.0) <= 16.0

    #   (c) Line-wrapped `\n` inside `<textarea>` OCR output MUST still match `exclude_texts` without self-triggering ErrorToast!
    typed_single_line = "In our benchmark yesterday something went wrong when the proxy disconnected unexpectedly."
    ocr_wrapped = "In our benchmark yesterday something\nwent wrong when the proxy disconnected\nunexpectedly."
    b_wrapped = inspect_post_action_banners(
        mid_img,
        ocr_fn=lambda _c: ocr_wrapped,
        exclude_texts=[typed_single_line],
    )
    assert b_wrapped["kind"] == "ok"

