"""Pluggable Open-Source & OpenAI-Compatible Specialist Visual Grounder (`MoG` Tier).

Supports SOTA 2025-2026 visual grounding models via OpenAI-compatible endpoints (vLLM, SGLang, TGI, OpenRouter):
  - `ui_tars` (`UI-TARS-1.5` / `UI-TARS-1.0`): `click(start_box='(x,y)')`, `point='(x,y)'`, `<point>x y</point>`, `[x1,y1,x2,y2]`
  - `qwen_vl` (`Qwen2.5-VL` / `Qwen3-VL`): JSON `bbox_2d` / `point_2d` (`0..1000` or `28px` `smart_resize` / image pixels)
  - `gta1` (`GTA1` / `Jedi` / `OS-Atlas`): `(x, y)` / `[x, y]` / `[x1, y1, x2, y2]` / `<tool_call>` `coordinate`
  - `openai_compat`: generic OpenAI-compatible vision endpoint returning any of the above formats

Architectural guarantees (`AGENTS.md` Rules #1, #2, #6):
  1. **Zero Mandatory Dependency**: Defaults to `SKY_GROUNDER_PROVIDER=none` (returns `None`, 100% standalone pure-DeepSeek + CPU vision).
  2. **Strict SSRF Guard**: Rejects cloud metadata endpoints (`169.254.169.254`, `100.100.100.200`, `fd00:ec2::254`, `metadata.google.internal`), link-local / unspecified IPs, integer-IP obfuscation, and non-loopback `http://` endpoints.
  3. **Graceful Timeout & Fallback**: Default `8.0s` timeout; any HTTP/parse failure returns `None` cleanly so `Grounder.ground(...)` falls through to Decision/DeepSeek Crop-and-Zoom without crashing.
"""
from __future__ import annotations

import base64
import io
import ipaddress
import json
import math
import os
import re
import threading
from typing import Any
from urllib.parse import urlparse

import requests
from PIL import Image
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DEFAULT_GROUNDER_TIMEOUT = 8.0
DEFAULT_SMART_FACTOR = 28
DEFAULT_MIN_PIXELS = 4 * 28 * 28       # 3,136
DEFAULT_MAX_PIXELS = 16384 * 28 * 28   # 12,845,056

_PROVIDER_ALIASES: dict[str, str] = {
    "ui_tars": "ui_tars",
    "uitars": "ui_tars",
    "ui-tars": "ui_tars",
    "ui-tars-1.5": "ui_tars",
    "ui_tars_1_5": "ui_tars",
    "qwen_vl": "qwen_vl",
    "qwen-vl": "qwen_vl",
    "qwenvl": "qwen_vl",
    "qwen2.5-vl": "qwen_vl",
    "qwen2.5_vl": "qwen_vl",
    "qwen3-vl": "qwen_vl",
    "qwen3_vl": "qwen_vl",
    "gta1": "gta1",
    "gta-1": "gta1",
    "jedi": "gta1",
    "os_atlas": "gta1",
    "os-atlas": "gta1",
    "openai_compat": "openai_compat",
    "openai": "openai_compat",
    "vllm": "openai_compat",
}

_DEFAULT_MODELS: dict[str, str] = {
    "ui_tars": "ByteDance-Seed/UI-TARS-1.5-7B",
    "qwen_vl": "Qwen/Qwen2.5-VL-7B-Instruct",
    "gta1": "HelloKKMe/GTA1-7B",
    "openai_compat": "specialist-grounder",
}

_BLOCKED_METADATA_HOSTS = frozenset({
    "169.254.169.254",
    "169.254.170.2",
    "metadata.google.internal",
    "metadata",
    "instance-data",
    "100.100.100.200",
    "fd00:ec2::254",
})

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# Wire-format regexes across UI-TARS-1.5, Qwen2.5/3-VL, GTA1, Jedi, and OS-Atlas
_NUM_PAT = r"[-+]?\d+(?:\.\d+)?"
_START_BOX_4_RE = re.compile(
    rf"(?:start_box|end_box|box)\s*=\s*['\"]?(?:<\|box_start\|>)?\s*[\(\[]\s*({_NUM_PAT})\s*[,\s]\s*({_NUM_PAT})\s*[,\s]\s*({_NUM_PAT})\s*[,\s]\s*({_NUM_PAT})\s*[\)\]]\s*(?:<\|box_end\|>)?['\"]?",
    re.IGNORECASE,
)
_START_BOX_2_RE = re.compile(
    rf"(?:start_box|end_box|point)\s*=\s*['\"]?(?:<\|box_start\|>|<point>)?\s*[\(\[]?\s*({_NUM_PAT})\s*[,\s]+\s*({_NUM_PAT})\s*[\)\]]?\s*(?:<\|box_end\|>|</point>)?['\"]?",
    re.IGNORECASE,
)
_BOX_TAG_PAIR_RE = re.compile(
    rf"<\|box_start\|>\s*\(\s*({_NUM_PAT})\s*,\s*({_NUM_PAT})\s*\)\s*,\s*\(\s*({_NUM_PAT})\s*,\s*({_NUM_PAT})\s*\)\s*<\|box_end\|>",
    re.IGNORECASE,
)
_POINT_TAG_RE = re.compile(
    rf"<point>\s*[\(\[]?\s*({_NUM_PAT})\s*[,\s]+\s*({_NUM_PAT})\s*[\)\]]?\s*</point>",
    re.IGNORECASE,
)
_BRACKET_4_RE = re.compile(
    rf"\[\s*({_NUM_PAT})\s*,\s*({_NUM_PAT})\s*,\s*({_NUM_PAT})\s*,\s*({_NUM_PAT})\s*\]"
)
_PAREN_4_RE = re.compile(
    rf"\(\s*({_NUM_PAT})\s*,\s*({_NUM_PAT})\s*,\s*({_NUM_PAT})\s*,\s*({_NUM_PAT})\s*\)"
)
_BRACKET_2_RE = re.compile(rf"\[\s*({_NUM_PAT})\s*,\s*({_NUM_PAT})\s*\]")
_PAREN_2_RE = re.compile(rf"\(\s*({_NUM_PAT})\s*,\s*({_NUM_PAT})\s*\)")


def validate_grounder_endpoint_url(endpoint_url: str, *, label: str = "SpecialistGrounder") -> str:
    """Validate grounder HTTP(S) URL with strict SSRF & plaintext non-loopback guards."""
    clean = str(endpoint_url or "").strip()
    if not clean or any(ch in clean for ch in ("\r", "\n", "\t", " ")):
        raise ValueError(f"invalid {label} endpoint_url: {endpoint_url!r}")
    u = urlparse(clean)
    if u.username or u.password:
        raise ValueError(f"credentials in {label} endpoint_url rejected")
    host_lower = (u.hostname or "").lower().strip("[]")
    if u.scheme not in ("https", "http") or not host_lower:
        raise ValueError(f"invalid {label} endpoint_url: {clean!r}")
    if host_lower in _BLOCKED_METADATA_HOSTS:
        raise ValueError("cloud metadata endpoint_url rejected")
    if host_lower.isdigit():
        raise ValueError("numeric-integer IP endpoint_url rejected")
    # Reject hex/octal/shortened IPv4 SSRF notations (e.g. `0xa9.0xfe.0xa9.0xfe`, `0251.0376.0251.0376`, `127.1`)
    if re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))+", host_lower):
        try:
            ipaddress.ip_address(host_lower)
        except ValueError as exc:
            raise ValueError("non-canonical numeric/hex/octal IP endpoint_url rejected") from exc

    is_loopback_ip = False
    try:
        ip_obj = ipaddress.ip_address(host_lower)
        chk_ip = ip_obj.ipv4_mapped if getattr(ip_obj, "ipv4_mapped", None) is not None else ip_obj
        chk_str = str(chk_ip).lower()
        if (
            chk_ip.is_link_local
            or chk_ip.is_unspecified
            or chk_ip.is_multicast
            or chk_str in _BLOCKED_METADATA_HOSTS
        ):
            raise ValueError("cloud metadata / link-local / unspecified endpoint_url rejected")
        is_loopback_ip = bool(chk_ip.is_loopback)
    except ValueError as exc:
        msg = str(exc)
        if "metadata" in msg or "link-local" in msg or "unspecified" in msg:
            raise

    if u.scheme == "http" and not (host_lower in _LOOPBACK_HOSTS or is_loopback_ip):
        raise ValueError(f"insecure non-HTTPS {label} endpoint_url rejected")
    return clean


def _normalize_chat_completions_url(base_or_full_url: str) -> str:
    validated = validate_grounder_endpoint_url(base_or_full_url)
    u = urlparse(validated)
    path = (u.path or "").rstrip("/")
    if path.endswith("/chat/completions"):
        return validated
    if not path:
        return validated.rstrip("/") + "/v1/chat/completions"
    return validated.rstrip("/") + "/chat/completions"


def smart_resize_dimensions(
    height: int,
    width: int,
    *,
    factor: int = DEFAULT_SMART_FACTOR,
    min_pixels: int = DEFAULT_MIN_PIXELS,
    max_pixels: int = DEFAULT_MAX_PIXELS,
) -> tuple[int, int]:
    """Exact `qwen_vl_utils` `smart_resize` returning `(resized_height, resized_width)` as multiples of `28`."""
    h = max(1, int(height))
    w = max(1, int(width))
    f = max(1, int(factor))
    h_bar = max(f, int(round(h / float(f))) * f)
    w_bar = max(f, int(round(w / float(f))) * f)
    if h_bar * w_bar > max_pixels:
        beta = math.sqrt((h * w) / float(max_pixels))
        h_bar = max(f, int(math.floor(h / beta / float(f))) * f)
        w_bar = max(f, int(math.floor(w / beta / float(f))) * f)
    elif h_bar * w_bar < min_pixels:
        beta = math.sqrt(float(min_pixels) / float(h * w))
        h_bar = max(f, int(math.ceil(h * beta / float(f))) * f)
        w_bar = max(f, int(math.ceil(w * beta / float(f))) * f)
    return h_bar, w_bar


def smart_resize_wh(
    width: int,
    height: int,
    *,
    factor: int = DEFAULT_SMART_FACTOR,
    min_pixels: int = DEFAULT_MIN_PIXELS,
    max_pixels: int = DEFAULT_MAX_PIXELS,
) -> tuple[int, int]:
    """Convenience wrapper returning `(resized_width, resized_height)` matching PIL `(width, height)` order."""
    rh, rw = smart_resize_dimensions(
        height, width, factor=factor, min_pixels=min_pixels, max_pixels=max_pixels
    )
    return rw, rh


def _extract_json_candidates(text: str) -> list[Any]:
    out: list[Any] = []
    if not text:
        return out
    # Extract fenced ```json ... ``` blocks first
    for m in re.finditer(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE):
        snippet = m.group(1).strip()
        if snippet:
            try:
                out.append(json.loads(snippet))
            except Exception:  # noqa: BLE001
                pass
    # Extract `<tool_call>...</tool_call>` blocks (Jedi / Qwen2.5-VL computer_use)
    for m in re.finditer(r"<tool_call>\s*(.*?)\s*</tool_call>", text, flags=re.DOTALL | re.IGNORECASE):
        snippet = m.group(1).strip()
        if snippet:
            try:
                out.append(json.loads(snippet))
            except Exception:  # noqa: BLE001
                pass
    # Scan balanced `{...}` or `[...]` objects
    dec = json.JSONDecoder()
    idx = 0
    n = len(text)
    while idx < n:
        ch = text[idx]
        if ch in "{[":
            try:
                obj, end_idx = dec.raw_decode(text, idx)
                out.append(obj)
                idx = max(idx + 1, end_idx)
                continue
            except Exception:  # noqa: BLE001
                pass
        idx += 1
    return out


def _resolve_xy_scale(
    xs: list[float],
    ys: list[float],
    raw_tokens: list[str],
    *,
    provider: str,
    model: str,
    image_size: tuple[int, int],
    smart_resized_size: tuple[int, int] | None,
    coord_scale: str,
) -> tuple[float, float, str]:
    img_w = max(1, int(image_size[0]))
    img_h = max(1, int(image_size[1]))
    sr_w, sr_h = (
        (max(1, int(smart_resized_size[0])), max(1, int(smart_resized_size[1])))
        if smart_resized_size is not None
        else smart_resize_wh(img_w, img_h)
    )
    mode = (coord_scale or "auto").strip().lower()
    if mode in ("0_1", "0..1", "normalized", "unit"):
        return 1.0, 1.0, "0_1"
    if mode in ("1000", "0_1000", "0..1000"):
        return 1000.0, 1000.0, "1000"
    if mode in ("smart_resize", "28px", "smart"):
        return float(sr_w), float(sr_h), "smart_resize"
    if mode in ("pixels", "pixel", "image", "abs", "absolute"):
        return float(img_w), float(img_h), "pixels"

    max_x = max((abs(v) for v in xs), default=0.0)
    max_y = max((abs(v) for v in ys), default=0.0)
    max_all = max(max_x, max_y)
    has_decimal = any("." in str(tok) for tok in raw_tokens)

    # 1. Normalized 0..1 float coordinates
    if max_all <= 1.05 and (has_decimal or (0.0 < max_all < 1.0)):
        return 1.0, 1.0, "0_1"

    p_low = (provider or "").strip().lower()
    m_low = (model or "").strip().lower()

    # 2. Explicit pre-resized `smart_resized_size` supplied by caller / `SpecialistGrounder`
    if smart_resized_size is not None:
        # Self-disambiguating guard: if a `0..1000` server (e.g. Qwen3-VL / UI-TARS-1.0 / Jedi) returned
        # a coordinate exceeding `sr_w` or `sr_h` (e.g. `y=920` on `1372x756`) while `<= 1000`, use `1000`!
        if max_all <= 1000.0 and (max_x > sr_w + 2 or max_y > sr_h + 2):
            return 1000.0, 1000.0, "1000"
        if ("qwen3" in m_low or "1.0" in m_low or "jedi" in m_low) and max_all <= 1000.0:
            return 1000.0, 1000.0, "1000"
        return float(sr_w), float(sr_h), "smart_resize"

    # 3. Coordinates > 1000 unambiguously indicate pixel / smart_resize space
    if max_all > 1000.0:
        if p_low in ("ui_tars", "gta1") or "1.5" in m_low or "2.5" in m_low or "gta" in m_low or max_x > img_w or max_y > img_h:
            return float(sr_w), float(sr_h), "smart_resize"
        return float(img_w), float(img_h), "pixels"

    # 4. Model-family & provider priors when coordinates lie inside `(1, 1000]` and `smart_resized_size` was not passed
    if "qwen3" in m_low or "1.0" in m_low or "jedi" in m_low or "atlas" in m_low:
        return 1000.0, 1000.0, "1000"
    if p_low in ("ui_tars", "gta1") or "1.5" in m_low or "2.5" in m_low or "gta" in m_low:
        if max_x <= sr_w + 2 and max_y <= sr_h + 2:
            return float(sr_w), float(sr_h), "smart_resize"
        return 1000.0, 1000.0, "1000"

    return 1000.0, 1000.0, "1000"


def _clamp01(v: float) -> float:
    if not math.isfinite(v):
        return 0.5
    return max(0.0, min(1.0, float(v)))


def _finalize_parsed_prediction(
    *,
    raw_box: tuple[float, float, float, float] | None,
    raw_pt: tuple[float, float] | None,
    raw_tokens: list[str],
    raw_format: str,
    provider: str,
    model: str,
    image_size: tuple[int, int],
    smart_resized_size: tuple[int, int] | None,
    coord_scale: str,
    confidence: float = 0.90,
) -> dict[str, Any] | None:
    if raw_box is None and raw_pt is None:
        return None
    xs: list[float] = []
    ys: list[float] = []
    if raw_box is not None:
        xs.extend([raw_box[0], raw_box[2]])
        ys.extend([raw_box[1], raw_box[3]])
    if raw_pt is not None:
        xs.append(raw_pt[0])
        ys.append(raw_pt[1])

    sx, sy, resolved_scale = _resolve_xy_scale(
        xs,
        ys,
        raw_tokens,
        provider=provider,
        model=model,
        image_size=image_size,
        smart_resized_size=smart_resized_size,
        coord_scale=coord_scale,
    )
    img_w = max(1, int(image_size[0]))
    img_h = max(1, int(image_size[1]))

    if raw_box is not None:
        l = _clamp01(raw_box[0] / sx)
        t = _clamp01(raw_box[1] / sy)
        r = _clamp01(raw_box[2] / sx)
        b = _clamp01(raw_box[3] / sy)
        if r < l:
            l, r = r, l
        if b < t:
            t, b = b, t
        if r - l < 0.004:
            cx_m = (l + r) * 0.5
            hw = max(0.006, 12.0 / float(img_w))
            l = max(0.0, cx_m - hw)
            r = min(1.0, cx_m + hw)
        if b - t < 0.004:
            cy_m = (t + b) * 0.5
            hh = max(0.008, 10.0 / float(img_h))
            t = max(0.0, cy_m - hh)
            b = min(1.0, cy_m + hh)
    else:
        assert raw_pt is not None
        px01 = _clamp01(raw_pt[0] / sx)
        py01 = _clamp01(raw_pt[1] / sy)
        hw = max(0.008, 14.0 / float(img_w))
        hh = max(0.010, 12.0 / float(img_h))
        l = max(0.0, px01 - hw)
        r = min(1.0, px01 + hw)
        t = max(0.0, py01 - hh)
        b = min(1.0, py01 + hh)

    if raw_pt is not None:
        x_01 = _clamp01(raw_pt[0] / sx)
        y_01 = _clamp01(raw_pt[1] / sy)
    else:
        x_01 = (l + r) * 0.5
        y_01 = (t + b) * 0.5

    box_01 = {
        "left": round(max(0.0, min(0.995, l)), 4),
        "top": round(max(0.0, min(0.995, t)), 4),
        "right": round(max(min(0.995, l) + 0.004, min(1.0, r)), 4),
        "bottom": round(max(min(0.995, t) + 0.004, min(1.0, b)), 4),
    }
    return {
        "box": box_01,
        "point_01": (round(x_01, 4), round(y_01, 4)),
        "x": round(x_01 * img_w, 1),
        "y": round(y_01 * img_h, 1),
        "confidence": round(max(0.0, min(1.0, float(confidence))), 4),
        "raw_format": raw_format,
        "coord_scale": resolved_scale,
    }


def _parse_json_grounder_obj(obj: Any) -> tuple[tuple[float, float, float, float] | None, tuple[float, float] | None, list[str], str] | None:
    if isinstance(obj, list):
        if len(obj) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in obj):
            vals = [float(v) for v in obj]
            return (vals[0], vals[1], vals[2], vals[3]), None, [str(v) for v in obj], "json_array_box"
        if len(obj) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in obj):
            vals = [float(v) for v in obj]
            return None, (vals[0], vals[1]), [str(v) for v in obj], "json_array_point"
        for item in obj:
            sub = _parse_json_grounder_obj(item)
            if sub is not None:
                return sub
        return None

    if not isinstance(obj, dict):
        return None

    # Unwrap `<tool_call>` `arguments` wrapper (Jedi / Qwen2.5-VL computer_use)
    if isinstance(obj.get("arguments"), dict):
        sub_args = _parse_json_grounder_obj(obj["arguments"])
        if sub_args is not None:
            return sub_args

    raw_box: tuple[float, float, float, float] | None = None
    raw_pt: tuple[float, float] | None = None
    toks: list[str] = []
    fmt = "json"

    for bk in ("bbox_2d", "bbox", "box", "start_box"):
        bval = obj.get(bk)
        if isinstance(bval, (list, tuple)) and len(bval) == 4:
            try:
                raw_box = (float(bval[0]), float(bval[1]), float(bval[2]), float(bval[3]))
                toks.extend(str(v) for v in bval)
                fmt = f"json_{bk}"
                break
            except (TypeError, ValueError):
                pass
        elif isinstance(bval, dict) and all(k in bval for k in ("left", "top", "right", "bottom")):
            try:
                raw_box = (
                    float(bval["left"]),
                    float(bval["top"]),
                    float(bval["right"]),
                    float(bval["bottom"]),
                )
                toks.extend(str(bval[k]) for k in ("left", "top", "right", "bottom"))
                fmt = f"json_{bk}_dict"
                break
            except (TypeError, ValueError):
                pass

    for pk in ("point_2d", "point", "coordinate", "position", "click_point"):
        pval = obj.get(pk)
        if isinstance(pval, (list, tuple)) and len(pval) == 2:
            try:
                raw_pt = (float(pval[0]), float(pval[1]))
                toks.extend(str(v) for v in pval)
                fmt = f"json_{pk}" if raw_box is None else f"{fmt}+{pk}"
                break
            except (TypeError, ValueError):
                pass

    if raw_pt is None:
        if "x" in obj and "y" in obj:
            try:
                raw_pt = (float(obj["x"]), float(obj["y"]))
                toks.extend([str(obj["x"]), str(obj["y"])])
                fmt = "json_xy" if raw_box is None else f"{fmt}+xy"
            except (TypeError, ValueError):
                pass
        elif "nx" in obj and "ny" in obj:
            try:
                raw_pt = (float(obj["nx"]), float(obj["ny"]))
                toks.extend([str(obj["nx"]), str(obj["ny"])])
                fmt = "json_nx_ny"
            except (TypeError, ValueError):
                pass

    if raw_box is None and raw_pt is None:
        return None
    return raw_box, raw_pt, toks, fmt


def parse_specialist_grounder_output(
    raw_text: str,
    *,
    provider: str = "openai_compat",
    model: str = "",
    image_size: tuple[int, int] = (1366, 768),
    smart_resized_size: tuple[int, int] | None = None,
    coord_scale: str = "auto",
) -> dict[str, Any] | None:
    """Parse UI-TARS-1.5, Qwen2.5/3-VL, GTA1, Jedi, or OS-Atlas output into normalized `0..1` box & point."""
    text = str(raw_text or "").strip()
    if not text:
        return None

    # 1. Explicit UI-TARS action / tag syntaxes (`start_box=...`, `<point>...</point>`, `<|box_start|>...`)
    m_sb4 = _START_BOX_4_RE.search(text)
    if m_sb4:
        g = m_sb4.groups()
        return _finalize_parsed_prediction(
            raw_box=(float(g[0]), float(g[1]), float(g[2]), float(g[3])),
            raw_pt=None,
            raw_tokens=list(g),
            raw_format="ui_tars_start_box_4",
            provider=provider,
            model=model,
            image_size=image_size,
            smart_resized_size=smart_resized_size,
            coord_scale=coord_scale,
            confidence=0.92,
        )

    m_bt = _BOX_TAG_PAIR_RE.search(text)
    if m_bt:
        g = m_bt.groups()
        return _finalize_parsed_prediction(
            raw_box=(float(g[0]), float(g[1]), float(g[2]), float(g[3])),
            raw_pt=None,
            raw_tokens=list(g),
            raw_format="box_tag_pair",
            provider=provider,
            model=model,
            image_size=image_size,
            smart_resized_size=smart_resized_size,
            coord_scale=coord_scale,
            confidence=0.92,
        )

    m_pt_tag = _POINT_TAG_RE.search(text)
    if m_pt_tag:
        g = m_pt_tag.groups()
        return _finalize_parsed_prediction(
            raw_box=None,
            raw_pt=(float(g[0]), float(g[1])),
            raw_tokens=list(g),
            raw_format="ui_tars_point_tag",
            provider=provider,
            model=model,
            image_size=image_size,
            smart_resized_size=smart_resized_size,
            coord_scale=coord_scale,
            confidence=0.92,
        )

    m_sb2 = _START_BOX_2_RE.search(text)
    if m_sb2:
        g = m_sb2.groups()
        return _finalize_parsed_prediction(
            raw_box=None,
            raw_pt=(float(g[0]), float(g[1])),
            raw_tokens=list(g),
            raw_format="ui_tars_start_box_2",
            provider=provider,
            model=model,
            image_size=image_size,
            smart_resized_size=smart_resized_size,
            coord_scale=coord_scale,
            confidence=0.92,
        )

    # 2. Structured JSON (`Qwen2.5-VL` / `Qwen3-VL` `bbox_2d` & `point_2d`, `Jedi` `<tool_call>`, OpenAI JSON)
    for jobj in _extract_json_candidates(text):
        parsed_j = _parse_json_grounder_obj(jobj)
        if parsed_j is not None:
            r_box, r_pt, toks, fmt = parsed_j
            eff_scale = "1000" if (fmt == "json_nx_ny" and coord_scale == "auto") else coord_scale
            conf = float(jobj.get("confidence", 0.91)) if isinstance(jobj, dict) else 0.91
            return _finalize_parsed_prediction(
                raw_box=r_box,
                raw_pt=r_pt,
                raw_tokens=toks,
                raw_format=fmt,
                provider=provider,
                model=model,
                image_size=image_size,
                smart_resized_size=smart_resized_size,
                coord_scale=eff_scale,
                confidence=conf,
            )

    # 3. Bare bracket / tuple coordinates (`GTA1`, `OS-Atlas`, `[x1, y1, x2, y2]`, `(x, y)`, `[x, y]`)
    m_b4 = _BRACKET_4_RE.search(text)
    if m_b4:
        g = m_b4.groups()
        return _finalize_parsed_prediction(
            raw_box=(float(g[0]), float(g[1]), float(g[2]), float(g[3])),
            raw_pt=None,
            raw_tokens=list(g),
            raw_format="bracket_4",
            provider=provider,
            model=model,
            image_size=image_size,
            smart_resized_size=smart_resized_size,
            coord_scale=coord_scale,
            confidence=0.89,
        )

    m_p4 = _PAREN_4_RE.search(text)
    if m_p4:
        g = m_p4.groups()
        return _finalize_parsed_prediction(
            raw_box=(float(g[0]), float(g[1]), float(g[2]), float(g[3])),
            raw_pt=None,
            raw_tokens=list(g),
            raw_format="paren_4",
            provider=provider,
            model=model,
            image_size=image_size,
            smart_resized_size=smart_resized_size,
            coord_scale=coord_scale,
            confidence=0.89,
        )

    # Use last `(x, y)` or `[x, y]` in text so reasoning prose numbers earlier in Thought don't shadow final answer
    p2_matches = list(_PAREN_2_RE.finditer(text))
    if p2_matches:
        g = p2_matches[-1].groups()
        return _finalize_parsed_prediction(
            raw_box=None,
            raw_pt=(float(g[0]), float(g[1])),
            raw_tokens=list(g),
            raw_format="gta1_paren_2",
            provider=provider,
            model=model,
            image_size=image_size,
            smart_resized_size=smart_resized_size,
            coord_scale=coord_scale,
            confidence=0.90,
        )

    b2_matches = list(_BRACKET_2_RE.finditer(text))
    if b2_matches:
        g = b2_matches[-1].groups()
        return _finalize_parsed_prediction(
            raw_box=None,
            raw_pt=(float(g[0]), float(g[1])),
            raw_tokens=list(g),
            raw_format="bracket_2",
            provider=provider,
            model=model,
            image_size=image_size,
            smart_resized_size=smart_resized_size,
            coord_scale=coord_scale,
            confidence=0.89,
        )

    return None


def _http_session() -> requests.Session:
    s = requests.Session()
    retry = Retry(
        total=1,
        redirect=0,
        backoff_factor=0.2,
        status_forcelist=(429, 502, 503, 504),
        allowed_methods=("POST",),
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=8, pool_maxsize=16)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


class SpecialistGrounder:
    """OpenAI-compatible SOTA Visual Grounder client (`ui_tars` | `qwen_vl` | `gta1` | `openai_compat`)."""

    def __init__(
        self,
        provider: str | None = None,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        coord_scale: str | None = None,
        jpeg_quality: int = 85,
    ):
        raw_prov = (
            provider
            if provider is not None
            else os.environ.get("SKY_GROUNDER_PROVIDER", "openai_compat")
        )
        norm_prov = _PROVIDER_ALIASES.get(raw_prov.strip().lower(), "")
        if not norm_prov:
            raise ValueError(f"unsupported SKY_GROUNDER_PROVIDER: {raw_prov!r}")
        self.provider = norm_prov
        self.provider_name = f"specialist_{norm_prov}"

        raw_url = base_url if base_url is not None else os.environ.get("SKY_GROUNDER_BASE_URL", "")
        self.endpoint_url = _normalize_chat_completions_url(raw_url)
        self.api_key = (
            api_key
            if api_key is not None
            else os.environ.get("SKY_GROUNDER_API_KEY", "")
        ).strip()
        raw_model = (
            model
            if model is not None
            else os.environ.get("SKY_GROUNDER_MODEL", "")
        ).strip()
        self.model = raw_model or _DEFAULT_MODELS[self.provider]

        if timeout is not None:
            self.timeout = max(0.5, float(timeout))
        else:
            try:
                self.timeout = max(
                    0.5,
                    float(os.environ.get("SKY_GROUNDER_TIMEOUT", str(DEFAULT_GROUNDER_TIMEOUT)) or DEFAULT_GROUNDER_TIMEOUT),
                )
            except ValueError:
                self.timeout = DEFAULT_GROUNDER_TIMEOUT

        self.coord_scale = (
            coord_scale
            if coord_scale is not None
            else os.environ.get("SKY_GROUNDER_COORD_SCALE", "auto")
        ).strip().lower() or "auto"
        self.jpeg_quality = max(50, min(95, int(jpeg_quality)))
        self.session = _http_session()
        self._usage_lock = threading.Lock()
        self.usage: dict[str, int] = {
            "calls": 0,
            "hits": 0,
            "errors": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def _prepare_image_payload(self, img: Image.Image) -> tuple[str, tuple[int, int] | None, tuple[int, int]]:
        orig_w, orig_h = img.size
        rgb = img.convert("RGB")
        m_low = self.model.lower()
        use_smart = (
            self.coord_scale in ("smart_resize", "28px", "smart")
            or (
                self.coord_scale == "auto"
                and self.provider in ("ui_tars", "qwen_vl", "gta1")
                and "qwen3" not in m_low
                and "1.0" not in m_low
            )
        )
        smart_sz: tuple[int, int] | None = None
        if use_smart:
            rw, rh = smart_resize_wh(orig_w, orig_h, max_pixels=2048 * 28 * 28)
            smart_sz = (rw, rh)
            if (rw, rh) != (orig_w, orig_h):
                rgb = rgb.resize((rw, rh), Image.Resampling.BICUBIC)
            send_sz = (rw, rh)
        else:
            if orig_w > 1920:
                sc = 1920.0 / float(orig_w)
                rgb = rgb.resize((1920, max(1, int(round(orig_h * sc)))), Image.Resampling.BICUBIC)
            send_sz = rgb.size

        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=self.jpeg_quality)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}", smart_sz, send_sz

    def _build_messages(
        self,
        data_url: str,
        target: str,
        *,
        send_size: tuple[int, int],
        is_text_input: bool = False,
    ) -> list[dict[str, Any]]:
        clean_target = str(target or "").strip()
        if is_text_input:
            clean_target = (
                f"{clean_target} (click inside the editable text input line, below any floating label and away from right-edge icons)"
            )
        send_w, send_h = send_size

        if self.provider == "ui_tars":
            prompt = (
                "Output only the coordinate of one point in your response.\n"
                f"What element matches the following task: {clean_target}"
            )
            return [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                }
            ]

        if self.provider == "gta1":
            sys_prompt = (
                "You are an expert UI element locator. Given a GUI image and a user's element description, "
                f"provide the coordinates of the specified element as a single (x,y) point. "
                f"The image resolution is height {send_h} and width {send_w}. "
                "For elements with area, return the center point.\n\n"
                "Output the coordinate pair exactly: (x,y)"
            )
            return [
                {"role": "system", "content": sys_prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": clean_target},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                },
            ]

        # `qwen_vl` and `openai_compat`: request strict `[x1, y1, x2, y2]` + `[x, y]` JSON
        prompt_qwen = (
            f"Locate the UI element: {clean_target}. "
            'Return ONLY JSON: {"bbox_2d": [x1, y1, x2, y2], "point_2d": [x, y]}'
        )
        return [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt_qwen},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ]

    def locate_target(
        self,
        img: Image.Image | bytes,
        target: str,
        *,
        approx_box: dict | list | tuple | None = None,
        retry_mode: bool = False,
        is_text_input: bool = False,
    ) -> dict[str, Any] | None:
        """Query the specialist visual grounder; returns normalized `0..1` box + point or `None` on error."""
        del approx_box, retry_mode
        pil_img = Image.open(io.BytesIO(img)) if isinstance(img, (bytes, bytearray)) else img
        orig_w, orig_h = pil_img.size
        try:
            data_url, smart_sz, send_sz = self._prepare_image_payload(pil_img)
            messages = self._build_messages(
                data_url, target, send_size=send_sz, is_text_input=is_text_input
            )
            payload: dict[str, Any] = {
                "model": self.model,
                "messages": messages,
                "max_tokens": 192,
                "temperature": 0.0,
            }
            resp = self.session.post(
                self.endpoint_url,
                headers=self._headers(),
                json=payload,
                timeout=self.timeout,
                allow_redirects=False,
            )
            if 300 <= int(resp.status_code) < 400:
                raise PermissionError(f"HTTP redirect {resp.status_code} rejected for SSRF safety")
            resp.raise_for_status()
            body = resp.json()
            u = body.get("usage") or {}
            in_tok = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
            out_tok = int(u.get("completion_tokens") or u.get("output_tokens") or 0)

            choices = body.get("choices") or []
            raw_content = ""
            if choices and isinstance(choices[0], dict):
                msg = choices[0].get("message") or {}
                content = msg.get("content")
                if isinstance(content, str):
                    raw_content = content
                elif isinstance(content, list):
                    raw_content = "\n".join(
                        str(part.get("text") or "")
                        for part in content
                        if isinstance(part, dict)
                    )

            parsed = parse_specialist_grounder_output(
                raw_content,
                provider=self.provider,
                model=self.model,
                image_size=(orig_w, orig_h),
                smart_resized_size=smart_sz,
                coord_scale=self.coord_scale,
            )
            with self._usage_lock:
                self.usage["calls"] += 1
                self.usage["input_tokens"] += in_tok
                self.usage["output_tokens"] += out_tok
                if parsed is not None:
                    self.usage["hits"] += 1
                else:
                    self.usage["errors"] += 1
            if parsed is None:
                return None
            return {
                "box": parsed["box"],
                "point_01": parsed["point_01"],
                "x": parsed["x"],
                "y": parsed["y"],
                "confidence": parsed["confidence"],
                "source": f"specialist_{self.provider}",
                "raw_format": parsed["raw_format"],
            }
        except Exception:  # noqa: BLE001
            with self._usage_lock:
                self.usage["calls"] += 1
                self.usage["errors"] += 1
            return None


def create_specialist_grounder(
    provider: str | None = None,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float | None = None,
    coord_scale: str | None = None,
    strict: bool = False,
) -> SpecialistGrounder | None:
    """Instantiate `SpecialistGrounder` when `SKY_GROUNDER_PROVIDER` != `none`; defaults safely to `None`."""
    raw_mode = provider if provider is not None else os.environ.get("SKY_GROUNDER_PROVIDER", "none")
    mode = str(raw_mode or "").strip().lower()
    if not mode or mode in ("none", "off", "0", "false", "disabled"):
        return None
    try:
        return SpecialistGrounder(
            mode,
            base_url=base_url,
            api_key=api_key,
            model=model,
            timeout=timeout,
            coord_scale=coord_scale,
        )
    except Exception:  # noqa: BLE001
        if strict:
            raise
        return None
