"""Unit tests for the JEV grounding fallback (_ground) with a fake JEV (no API calls)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PIL import Image
from io import BytesIO

from sky.orchestrator import _ground


class FakeDesk:
    width, height = 1366, 800


def fake_png(w=1366, h=800):
    buf = BytesIO()
    Image.new("RGB", (w, h), "white").save(buf, "PNG")
    return buf.getvalue()


class FakeJev:
    def __init__(self, answers):
        self.answers = list(answers)

    def box(self, frame, target):
        return self.answers.pop(0)


class FakePlanner:
    def __init__(self, loc):
        self.loc = loc

    def locate(self, frame, target):
        return self.loc


def box(l, t, r, b):
    return {"left": l, "top": t, "right": r, "bottom": b}


def test_high_confidence_uses_full_box():
    jev = FakeJev([{"box": box(0.1, 0.5, 0.5, 0.7), "confidence": 0.92}])
    x, y, info = _ground(FakeDesk(), jev, fake_png(), "button")
    assert abs(x - 0.3 * 1366) < 1 and abs(y - 0.6 * 800) < 1
    assert len(info["tries"]) == 1


def test_low_confidence_crops_then_accepts_better():
    # 第一次低置信度;裁剪图里 0.5,0.5 是目标(裁剪区域覆盖原图 0.0-0.6 x 0.0-0.6 -> 中心 0.3,0.3)
    jev = FakeJev([
        {"box": box(0.2, 0.2, 0.4, 0.4), "confidence": 0.40},
        {"box": box(0.45, 0.45, 0.55, 0.55), "confidence": 0.95},  # crop answer
        {"box": box(0.2, 0.2, 0.4, 0.4), "confidence": 0.50},      # full2 answer
    ])
    x, y, info = _ground(FakeDesk(), jev, fake_png(), "button", low_conf=0.75)
    assert len(info["tries"]) == 3
    assert info["confidence"] >= 0.9  # crop answer wins
    assert 0 < x < 1366 and 0 < y < 800


def test_all_low_falls_back_to_deepseek_locate():
    jev = FakeJev([
        {"box": box(0.2, 0.2, 0.4, 0.4), "confidence": 0.30},
        {"box": box(0.4, 0.4, 0.6, 0.6), "confidence": 0.35},
        {"box": box(0.2, 0.2, 0.4, 0.4), "confidence": 0.32},
    ])
    x, y, info = _ground(FakeDesk(), jev, fake_png(), "button",
                         planner=FakePlanner({"x": 700, "y": 300}), accept_conf=0.5)
    assert (x, y) == (700, 300)
    assert info["source"] == "deepseek"
    assert info["tries"][-1]["stage"] == "deepseek"


if __name__ == "__main__":
    for fn in (test_high_confidence_uses_full_box,
               test_low_confidence_crops_then_accepts_better,
               test_all_low_falls_back_to_deepseek_locate):
        fn()
        print("ok:", fn.__name__)
