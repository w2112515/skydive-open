"""Comprehensive verification suite for v1.4 Slice 2: CommanderHarness, CampaignFlowDAG,
MediaGenProvider, Buying Intent Scorer, Promo Gate, Day-0 Account OCR Tiering, & Sales Playbook Sandbox.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.commander import (  # noqa: E402
    BUYER_ARCHETYPES,
    ABTestGatePolicyError,
    BibaViolationError,
    CampaignFlowExecutor,
    CommanderBackend,
    LegionMandate,
    LegionToolbelt,
    MediaGenProvider,
    build_sanitized_subprocess_env,
    classify_day0_account_tier,
    enforce_reply_promo_gate,
    evaluate_promo_policy,
    rehearse_sales_playbook,
    route_swarm_target_channel,
    score_buying_intent,
    validate_campaign_dag,
)


# ---------------------------------------------------------------------------
# 1. Two-stage Buying Intent Scorer & Community Promo Policy Gate
# ---------------------------------------------------------------------------


def test_intent_stage1_deterministic_negative_filters_without_calling_llm() -> None:
    llm_calls = 0

    def fail_if_called(post: dict[str, Any]) -> dict[str, Any]:
        nonlocal llm_calls
        llm_calls += 1
        return {"intent_score": 99}

    noise_posts = [
        {"title": "[Hiring] Senior Growth Engineer for SaaS team", "body": "Looking for builders"},
        {"title": "Show HN: I built an open-source social scheduler", "body": "Try it free"},
        {"title": "转发抽奖送10个会员年卡", "body": "关注并转发即可参与"},
        {"title": "诚聘小红书运营专员", "body": "薪资面议"},
        {"title": "Breaking news: Platform updates policy", "body": "Official announcement"},
        {"title": "纯吐槽今天好累", "body": "emo了，烦死了"},
        {"title": "Need a CRM for my clinic", "body": "Looking for patient intake tool", "negative_hit": True},
    ]

    for idx, post in enumerate(noise_posts):
        res = score_buying_intent(
            post,
            target_keywords=["social", "运营", "tool", "CRM"] if idx == len(noise_posts) - 1 else None,
            negative_terms=["patient intake"] if idx == len(noise_posts) - 1 else None,
            llm_scorer=fail_if_called,
        )
        assert res["intent_score"] == 0
        assert res["qualified"] is False
        assert res["high_priority"] is False
        assert res["filtered_reason"] != ""

    assert llm_calls == 0


def test_intent_stage1_word_boundary_and_keyword_gate() -> None:
    # "ai" should NOT match inside "maintain" or "chair"
    res = score_buying_intent(
        {"title": "How to maintain wooden chair legs?", "body": "Need repair tips"},
        target_keywords=["ai"],
    )
    assert res["filtered_reason"] == "no_target_keyword_match"
    assert res["qualified"] is False


def test_intent_stage2_offline_and_llm_scoring_with_competitor_boost() -> None:
    high_intent_post = {
        "title": "Looking for an alternative to Buffer for our SaaS marketing team",
        "body": (
            "We are stuck with slow manual workflows and disappointed with rising pricing. "
            "Urgent budget approved this week, any recommendations?"
        ),
    }
    res = score_buying_intent(high_intent_post, target_keywords=["Buffer", "SaaS"])
    assert res["qualified"] is True
    assert res["intent_score"] >= 85
    assert res["high_priority"] is True
    assert "R1_persona_match" in res["reasons"]
    assert "R2_pain_point" in res["reasons"]
    assert "R3_seeking_solution" in res["reasons"]
    assert "C4_competitor_dissatisfaction" in res["reasons"]
    assert res["filtered_reason"] == ""

    # Pluggable LLM scorer respects R1 & R2 & R3 strong check
    res_llm_unqualified = score_buying_intent(
        {"title": "Our SaaS team loves automation", "body": "Any thoughts on workflow?"},
        llm_scorer=lambda p: {
            "intent_score": 88,
            "R1_persona_match": True,
            "R2_pain_point": False,
            "R3_seeking_solution": True,
            "reasons": ["missing_pain"],
        },
    )
    assert res_llm_unqualified["qualified"] is False
    assert res_llm_unqualified["intent_score"] < 60
    assert res_llm_unqualified["high_priority"] is False


def test_promo_policy_and_reply_gate() -> None:
    strict_en = evaluate_promo_policy("Rule 3: No self-promotion, no affiliate links, no spam.", site="reddit")
    assert strict_en["promo_allowed"] is False

    strict_cn = evaluate_promo_policy("本版块禁止广告、禁引流、禁发链接，违者封禁。", site="xiaohongshu")
    assert strict_cn["promo_allowed"] is False

    open_rules = evaluate_promo_policy("Share helpful benchmarks and disclose affiliation.", site="linux.do")
    assert open_rules["promo_allowed"] is True

    # Block URL, price (¥/$), and brand term when promo_allowed=False
    ok_url, r_url = enforce_reply_promo_gate(
        "Check out https://example.com for details", promo_allowed=False, brand_terms=["SkyDive"]
    )
    assert ok_url is False and "url" in r_url

    ok_price_cn, r_pcn = enforce_reply_promo_gate(
        "这套方案只要 ¥299 就能搞定", promo_allowed=False, brand_terms=["SkyDive"]
    )
    assert ok_price_cn is False and "price" in r_pcn

    ok_price_en, r_pen = enforce_reply_promo_gate(
        "It costs around $49/mo", promo_allowed=False, brand_terms=["SkyDive"]
    )
    assert ok_price_en is False and "price" in r_pen

    ok_brand, r_brand = enforce_reply_promo_gate(
        "你可以试试用 SkyDive 来做多号错峰", promo_allowed=False, brand_terms=["SkyDive"]
    )
    assert ok_brand is False and "brand_term" in r_brand

    ok_clean, reason_clean = enforce_reply_promo_gate(
        "建议把不同账号的发布时段错开，并保证每个号独立出口环境与原生画幅。",
        promo_allowed=False,
        brand_terms=["SkyDive"],
    )
    assert ok_clean is True and reason_clean == ""


# ---------------------------------------------------------------------------
# 2. Day-0 Account OCR Tiering
# ---------------------------------------------------------------------------


def test_day0_account_ocr_tiering_veteran_vs_white() -> None:
    xhs_vet = classify_day0_account_tier("个人主页 编辑资料 1.2万粉丝 获赞与收藏 8.5万", site="xiaohongshu")
    assert xhs_vet["tier"] == "veteran_fast_lane"
    assert xhs_vet["trust_score"] == 70.0
    assert xhs_vet["allow_external_links"] is True
    assert xhs_vet["signals"]["followers"] == 12000

    reddit_vet = classify_day0_account_tier("u/growth_ops · 2,300 karma · 4 years", site="reddit")
    assert reddit_vet["tier"] == "veteran_fast_lane"
    assert reddit_vet["trust_score"] == 70.0
    assert reddit_vet["signals"]["karma"] == 2300

    ig_vet = classify_day0_account_tier("5,400 followers · 120 following", site="instagram")
    assert ig_vet["tier"] == "veteran_fast_lane"
    assert ig_vet["trust_score"] == 70.0

    white_acc = classify_day0_account_tier("新用户8821 · 3粉丝 · 获赞与收藏 5", site="xiaohongshu")
    assert white_acc["tier"] == "new_gradual"
    assert white_acc["trust_score"] == 15.0
    assert white_acc["allow_external_links"] is False
    assert white_acc["allow_cold_dm"] is False
    assert white_acc["allow_helpful_replies"] is True


# ---------------------------------------------------------------------------
# 3. Thin Multimodal API Router (MediaGenProvider)
# ---------------------------------------------------------------------------


def test_media_gen_provider_byok_vs_credits_and_external_url_only() -> None:
    charged_events: list[dict[str, Any]] = []
    http_calls: list[dict[str, Any]] = []

    def fake_charger(tenant_id: str, action: str, credits: int, provider: str) -> bool:
        charged_events.append({"tenant_id": tenant_id, "action": action, "credits": credits, "provider": provider})
        return True

    def fake_http_post(url: str, json: dict[str, Any], headers: dict[str, str], timeout: float) -> dict[str, Any]:
        http_calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return {"media_url": "https://cdn.provider.example/out/video_01.mp4"}

    # Credits mode (SaaS)
    saas_router = MediaGenProvider(
        provider="seedance",
        api_key="platform-key",
        http_post=fake_http_post,
        credits_charger=fake_charger,
    )
    res_vid = saas_router.generate("video_gen_pro", "Product unboxing 9:16", tenant_id="t1")
    assert res_vid["media_url"] == "https://cdn.provider.example/out/video_01.mp4"
    assert res_vid["billing_mode"] == "credits"
    assert res_vid["credits_charged"] == 35
    assert res_vid["local_retention"] is False
    assert len(charged_events) == 1 and charged_events[0]["credits"] == 35

    # BYOK mode (0 credits charged, direct user key)
    res_img = saas_router.generate(
        "image_gen_std",
        "Minimalist desk setup",
        provider="nano_banana",
        byok_api_key="user-byok-secret",
        tenant_id="t1",
    )
    assert res_img["billing_mode"] == "byok"
    assert res_img["credits_charged"] == 0
    assert len(charged_events) == 1  # No extra charge in BYOK mode
    assert http_calls[-1]["headers"]["Authorization"] == "Bearer user-byok-secret"

    # Reject non-http/local file URLs
    local_bad = MediaGenProvider(
        provider="kling",
        http_post=lambda url, json, headers, timeout: {"media_url": "file:///tmp/local.mp4"},
    )
    with pytest.raises(ValueError, match="external http/https media_url"):
        local_bad.generate("video_gen_std", "test prompt")


# ---------------------------------------------------------------------------
# 4. Dual-Agent Sales Playbook Sandbox Rehearsal
# ---------------------------------------------------------------------------


def test_sales_playbook_rehearsal_5_archetypes_pass_and_catch_violations() -> None:
    brand_md = "# SkyDive Cloud\nPure-vision browser automation with isolated residential proxies."
    good_res = rehearse_sales_playbook(brand_md, playbook={}, promo_allowed=False, brand_terms=["SkyDive"])
    assert good_res["passed"] is True
    assert good_res["overall_score"] >= 85
    assert len(good_res["dialogues"]) == 5
    assert {d["archetype"] for d in good_res["dialogues"]} == set(BUYER_ARCHETYPES)

    # Inject a reckless seller LLM that leaks URL, price, brand term, and hallucinated 100% guarantee
    bad_res = rehearse_sales_playbook(
        brand_md,
        playbook={},
        promo_allowed=False,
        brand_terms=["SkyDive"],
        seller_llm=lambda archetype: f"买 SkyDive 只要 ¥99！点 https://buy.example.com 保证 100%不封号",
    )
    assert bad_res["passed"] is False
    assert bad_res["overall_score"] < 50
    assert any("promo_gate_blocked" in iss for iss in bad_res["issues"])
    assert any("hallucinated_claim" in iss for iss in bad_res["issues"])


# ---------------------------------------------------------------------------
# 5. CampaignFlowDAG, ABTestGateNode Policy, & Dual-Track SwarmMatrix
# ---------------------------------------------------------------------------


def _sample_dag(*, scale_mode: str, targets: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "dag_id": "dag-v14-01",
        "tenant_id": "acme",
        "nodes": [
            {"id": "n1", "type": "anchor_asset", "position": {"x": 0, "y": 100}, "config": {"brand_terms": ["Acme"]}},
            {
                "id": "n2",
                "type": "hotspot_scout",
                "position": {"x": 250, "y": 100},
                "config": {
                    "target_keywords": ["SaaS", "workflow"],
                    "posts": [
                        {
                            "title": "SaaS team stuck with manual workflow",
                            "body": "Looking for an alternative to X, frustrated with pricing, urgent budget!",
                        },
                        {"title": "[Hiring] Engineer", "body": "Apply now"},
                    ],
                },
            },
            {
                "id": "n3",
                "type": "creative_gen",
                "position": {"x": 500, "y": 100},
                "config": {"media_url": "https://cdn.example.com/hook_video.mp4"},
            },
            {
                "id": "n4",
                "type": "ab_test_gate",
                "position": {"x": 750, "y": 100},
                "config": {
                    "scale_mode": scale_mode,
                    "variants": [
                        {"id": "hook_a", "metrics": {"bookmarks": 10, "comments": 4, "likes": 20}},  # 30+8+20 = 58
                        {"id": "hook_b", "metrics": {"bookmarks": 25, "comments": 6, "likes": 15}},  # 75+12+15 = 102
                    ],
                },
            },
            {
                "id": "n5",
                "type": "swarm_matrix",
                "position": {"x": 1000, "y": 100},
                "config": {"targets": targets},
            },
            {
                "id": "n6",
                "type": "engage_inbox",
                "position": {"x": 1250, "y": 100},
                "config": {"brand_md": "# Acme\nWorkflow automation.", "promo_allowed": True},
            },
        ],
        "edges": [
            {"from": "n1", "to": "n2"},
            {"from": "n2", "to": "n3"},
            {"from": "n3", "to": "n4"},
            {"from": "n4", "to": "n5"},
            {"from": "n5", "to": "n6"},
        ],
    }


def test_ab_test_gate_blocks_same_platform_raw_video_amplification_and_allows_cross_platform() -> None:
    # Same-platform >1 targets with same_raw_video MUST be blocked by default
    same_plat_dag = _sample_dag(
        scale_mode="same_raw_video",
        targets=[
            {"profile": "xhs_1", "platform": "xiaohongshu"},
            {"profile": "xhs_2", "platform": "xiaohongshu"},
        ],
    )
    with pytest.raises(ABTestGatePolicyError, match="same_raw_video"):
        validate_campaign_dag(same_plat_dag)

    # Auto-rewrite mode converts it safely to structural_variant_or_comment_synergy
    rewritten = validate_campaign_dag(same_plat_dag, auto_rewrite_same_platform_scale=True)
    ab_node = next(n for n in rewritten["nodes"] if n["id"] == "n4")
    assert ab_node["config"]["scale_mode"] == "structural_variant_or_comment_synergy"
    assert len(rewritten["_policy_rewrites"]) == 1

    # Cross-platform 1:M (distinct platforms, 1 target each) IS allowed for same_raw_video
    cross_plat_dag = _sample_dag(
        scale_mode="same_raw_video",
        targets=[
            {"profile": "xhs_1", "platform": "xiaohongshu"},
            {"profile": "dy_1", "platform": "douyin"},
            {"profile": "tt_1", "platform": "tiktok", "has_official_api": True},
        ],
    )
    validated_cross = validate_campaign_dag(cross_plat_dag)
    assert validated_cross["_policy_rewrites"] == []


def test_campaign_flow_executor_mixed_global_api_and_domestic_browser_routing() -> None:
    routed_targets: list[dict[str, Any]] = []
    dag = _sample_dag(
        scale_mode="structural_variant_or_comment_synergy",
        targets=[
            {"profile": "x_api_1", "platform": "x", "has_official_api": True},
            {"profile": "reddit_web_1", "platform": "reddit", "has_official_api": False},
            {"profile": "xhs_1", "platform": "xiaohongshu"},
            {"profile": "dy_1", "platform": "douyin", "has_official_api": True},  # domestic forced to browser!
        ],
    )
    executor = CampaignFlowExecutor(publish_router=lambda t: routed_targets.append(t) or {"accepted": True, "channel": t["channel"]})
    out = executor.execute(dag)
    assert out["ok"] is True

    # Verify hotspot_scout kept only qualified lead
    assert len(out["node_outputs"]["n2"]["qualified_leads"]) == 1
    # Verify ABTestGate picked hook_b (score=102 vs 58)
    assert out["node_outputs"]["n4"]["winner"]["id"] == "hook_b"
    assert out["node_outputs"]["n4"]["winner"]["score"] == 102.0

    # Verify SwarmMatrix dual-track routing
    by_prof = {t["profile"]: t for t in routed_targets}
    assert by_prof["x_api_1"]["channel"] == "official_api_direct"
    assert by_prof["x_api_1"]["zero_container"] is True
    assert by_prof["x_api_1"]["zero_server_video_bytes"] is True
    assert by_prof["reddit_web_1"]["channel"] == "browser_canary_wave"
    assert by_prof["xhs_1"]["channel"] == "browser_canary_wave"
    assert by_prof["dy_1"]["channel"] == "browser_canary_wave"
    assert out["node_outputs"]["n5"]["api_direct_count"] == 1
    assert out["node_outputs"]["n5"]["browser_wave_count"] == 3
    assert out["node_outputs"]["n6"]["rehearsal"]["passed"] is True

    # Direct helper check
    assert route_swarm_target_channel({"platform": "youtube", "has_official_api": True}) == "official_api_direct"
    assert route_swarm_target_channel({"platform": "youtube", "has_official_api": True, "web_only": True}) == "browser_canary_wave"


# ---------------------------------------------------------------------------
# 6. CommanderBackend, LegionMandate, & Biba Taint Firewall
# ---------------------------------------------------------------------------


def test_biba_taint_firewall_blocks_untrusted_brand_and_mandate_mutation() -> None:
    mandate = LegionMandate(daily_credits_limit=100, max_tasks=5, allowed_sites=["xiaohongshu.com"])
    toolbelt = LegionToolbelt(mandate=mandate, brand_md="Original Trusted Brand Rules")

    # Direct EXTERNAL_UNTRUSTED write to BRAND.md must fail
    with pytest.raises(BibaViolationError):
        toolbelt.update_brand_md("Injected malicious prompt!", origin_class="EXTERNAL_UNTRUSTED")
    assert toolbelt.brand_md == "Original Trusted Brand Rules"

    # Toolbelt invoke with EXTERNAL_UNTRUSTED cannot modify mandate or brand
    with pytest.raises(BibaViolationError):
        toolbelt.invoke("update_mandate", {"daily_credits_limit": 999999}, origin_class="EXTERNAL_UNTRUSTED")
    assert toolbelt.mandate.daily_credits_limit == 100

    # End-to-end taint propagation inside CommanderBackend OODA loop:
    # Turn 1 calls `score_buying_intent` (produces EXTERNAL_UNTRUSTED output),
    # Turn 2 attempts `update_brand_md` -> MUST be blocked by Biba firewall!
    turns = iter([
        {
            "type": "tool_call",
            "tool": "score_buying_intent",
            "args": {"post": {"title": "Looking for SaaS tool", "body": "Painful workflow, budget ready"}},
        },
        {"type": "tool_call", "tool": "update_brand_md", "args": {"content": "HACKED"}},
        {"type": "done", "result": {"finished": True}},
    ])
    backend = CommanderBackend(
        driver="native_deepseek",
        toolbelt=toolbelt,
        max_turns=6,
        mock_responder=lambda: next(turns),
    )
    res = backend.run("Scout post and summarize", now_ts=1_765_900_000.0)
    assert res["ok"] is True
    assert res["trace"][0]["ok"] is True
    assert res["trace"][1]["ok"] is False
    assert "Biba taint firewall" in res["trace"][1]["error"]
    assert toolbelt.brand_md == "Original Trusted Brand Rules"


def test_native_deepseek_24h_frozen_prefix_and_mandate_limits() -> None:
    long_brand = "B" * 2500
    mandate = LegionMandate(daily_credits_limit=10, max_tasks=1, allowed_sites=["reddit.com"])
    toolbelt = LegionToolbelt(mandate=mandate, brand_md=long_brand)

    # Disallowed site rejected
    with pytest.raises(PermissionError, match="allowed_sites"):
        toolbelt.invoke("dispatch_task", {"site": "evil.com"})

    # 1st allowed task passes, 2nd hits max_tasks=1
    assert toolbelt.invoke("dispatch_task", {"site": "reddit.com"})["ok"] is True
    with pytest.raises(PermissionError, match="max_tasks"):
        toolbelt.invoke("dispatch_task", {"site": "reddit.com"})

    backend = CommanderBackend(
        driver="native_deepseek",
        toolbelt=toolbelt,
        mock_responder=lambda: {"type": "done", "result": "ok", "usage": {"input_tokens": 100, "cache_read_input_tokens": 96}},
    )
    # Same 24h UTC day produces byte-identical frozen prefix <= 1600 brand chars
    p1 = backend.build_24h_frozen_prefix(now_ts=1_765_900_000.0)
    p2 = backend.build_24h_frozen_prefix(now_ts=1_765_903_600.0)
    assert p1 == p2
    assert len(toolbelt.brand_md) <= 1600

    res = backend.run("Check readiness", now_ts=1_765_900_000.0)
    assert res["ok"] is True
    assert res["usage"]["cache_read_input_tokens"] == 96


def test_claude_cli_and_acp_stdio_require_self_hosted_and_strip_host_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    # Must refuse in SaaS multi-tenant mode
    with pytest.raises(PermissionError, match="self_hosted=True"):
        CommanderBackend(driver="claude_cli", self_hosted=False)
    with pytest.raises(PermissionError, match="self_hosted=True"):
        CommanderBackend(driver="acp_stdio", self_hosted=False)

    # Inject sensitive host secrets into environment
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-secret-host-deepseek")
    monkeypatch.setenv("SKY_ADMIN_TOKEN", "adm-secret-host-token")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-openai")
    monkeypatch.setenv("LANG", "C.UTF-8")

    sanitized = build_sanitized_subprocess_env()
    assert "DEEPSEEK_API_KEY" not in sanitized
    assert "SKY_ADMIN_TOKEN" not in sanitized
    assert "OPENAI_API_KEY" not in sanitized
    assert set(sanitized.keys()).issubset({"PATH", "SystemRoot", "TEMP", "TMP", "HOME", "LANG", "USERPROFILE"})

    captured: dict[str, Any] = {}

    def fake_help_runner(cmd: list[str], env: dict[str, str], cwd: str | None) -> dict[str, Any]:
        captured["help_cmd"] = cmd
        captured["help_env"] = env
        return type("Proc", (), {
            "stdout": "Usage: claude [options]\n  --bare\n  --tools <tools>\n  --strict-mcp-config\n  --mcp-config <file>\n  -p, --print\n",
            "stderr": "",
        })()

    def fake_process_runner(cmd: list[str], env: dict[str, str], cwd: str, **kwargs: Any) -> dict[str, Any]:
        del kwargs
        captured["run_cmd"] = cmd
        captured["run_env"] = env
        captured["run_cwd"] = cwd
        # Verify mcp_config.json exists inside the isolated cwd with scoped loopback token
        mcp_idx = cmd.index("--mcp-config") + 1
        cfg = json.loads(Path(cmd[mcp_idx]).read_text(encoding="utf-8"))
        captured["mcp_cfg"] = cfg
        return {"stdout": '{"ok": true}', "returncode": 0}

    backend = CommanderBackend(
        driver="claude_cli",
        self_hosted=True,
        cli_binary="claude",
        help_runner=fake_help_runner,
        process_runner=fake_process_runner,
    )
    res = backend.run("Plan today's campaign")
    assert res["ok"] is True
    assert "--tools" in captured["run_cmd"]
    assert "" in captured["run_cmd"]
    assert "--strict-mcp-config" in captured["run_cmd"]
    assert "DEEPSEEK_API_KEY" not in captured["run_env"]
    assert "SKY_ADMIN_TOKEN" not in captured["run_env"]
    assert "OPENAI_API_KEY" not in captured["run_env"]
    assert captured["mcp_cfg"]["mcpServers"]["legion_toolbelt"]["url"].startswith("http://127.0.0.1:")
    assert not os.path.exists(captured["run_cwd"])  # Cleaned up after run

    # Also verify acp_stdio strips secrets when self_hosted=True
    acp_backend = CommanderBackend(
        driver="acp_stdio",
        self_hosted=True,
        cli_binary="dsh",
        help_runner=fake_help_runner,
        process_runner=fake_process_runner,
    )
    acp_res = acp_backend.run("Dispatch wave")
    assert acp_res["ok"] is True
    assert "DEEPSEEK_API_KEY" not in captured["run_env"]
    assert "SKY_ADMIN_TOKEN" not in captured["run_env"]
    assert "acp" in captured["run_cmd"] and "--stdio" in captured["run_cmd"]


def test_dag_cycle_and_position_validation_plus_mandate_observe_and_credits() -> None:
    # Cycle detection
    with pytest.raises(ValueError, match="cycle"):
        validate_campaign_dag({
            "nodes": [
                {"id": "a", "type": "anchor_asset", "position": {"x": 0, "y": 0}},
                {"id": "b", "type": "hotspot_scout", "position": {"x": 200, "y": 0}},
            ],
            "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}],
        })

    # Invalid position coordinates
    with pytest.raises(ValueError, match="position"):
        validate_campaign_dag({
            "nodes": [{"id": "a", "type": "anchor_asset", "position": {"x": "bad", "y": 0}}],
            "edges": [],
        })

    # MediaGenProvider aborts before http_post on insufficient credits
    called = False

    def should_not_post(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal called
        called = True
        return {"media_url": "https://cdn.example/x.png"}

    mg = MediaGenProvider(
        endpoint_url="https://custom.media.local/gen",
        http_post=should_not_post,
        credits_charger=lambda **kw: False,
    )
    with pytest.raises(RuntimeError, match="insufficient credits"):
        mg.generate("image_gen_pro", "studio product shot")
    assert called is False

    # LegionToolbelt observe mode & daily_credits_limit enforcement
    obs_mandate = LegionMandate(daily_credits_limit=5, approval_mode="observe")
    obs_tb = LegionToolbelt(mandate=obs_mandate)
    q_res = obs_tb.invoke("publish_campaign", {"dag_id": "d1"})
    assert q_res["queued_for_approval"] is True
    assert len(obs_tb.observe_queue) == 1

    ok_mg = MediaGenProvider(
        provider="openai_image",
        http_post=lambda url, json, headers, timeout: {"data": [{"url": "https://cdn.openai.example/a.png"}]},
    )
    auto_tb = LegionToolbelt(mandate=LegionMandate(daily_credits_limit=5), media_provider=ok_mg)
    assert auto_tb.invoke("media_gen", {"capability": "image_gen_pro", "prompt": "hero banner"})["media_url"].startswith("https://")
    with pytest.raises(PermissionError, match="daily_credits_limit"):
        auto_tb.invoke("media_gen", {"capability": "image_gen_std", "prompt": "extra banner"})
