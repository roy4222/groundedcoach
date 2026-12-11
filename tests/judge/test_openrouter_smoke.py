"""smoke 指令的離線測試：結束碼、輸出格式、供應商一致性、費用上限。不打真 API。"""

from __future__ import annotations

import json

import cv2
import httpx
import numpy as np
import pytest

from groundedcoach.judge import smoke

KEY = "fake-openrouter-key-for-tests-0123456789abcdef"


def _answers(provider: str = "Cloudflare", cost: float | None = 0.00006) -> dict:
    answers = {
        qid: {"type": "noul", "noul": 0.9}
        for qid, q in smoke.QUESTIONS.items()
        if q["type"] == "noul"
    }
    answers["upper_arm_swing"] = {
        "type": "choice",
        "choice": "none",
        "probabilities": {"none": 0.8, "slight": 0.15, "large": 0.05},
        "confidence": 0.6,
    }
    usage = {"input_tokens": 600, "output_tokens": 0}
    if cost is not None:
        usage["cost"] = cost
    return {
        "model": "cloudflare/clef-flash",
        "answers": answers,
        "usage": usage,
        "id": "gen-dec-test",
        "provider": provider,
    }


class FakeAPI:
    def __init__(self, *bodies):
        self.bodies = list(bodies)
        self.requests: list[httpx.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        body = self.bodies.pop(0) if len(self.bodies) > 1 else self.bodies[0]
        return httpx.Response(200, json=body)


@pytest.fixture
def frames(tmp_path):
    paths = []
    for name in ("bottom", "mid", "top"):
        ok, buf = cv2.imencode(".jpg", np.full((288, 512, 3), 100, np.uint8))
        assert ok
        p = tmp_path / f"{name}.jpg"
        p.write_bytes(buf.tobytes())
        paths.append(str(p))
    return paths


@pytest.fixture(autouse=True)
def cache_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("GC_JUDGE_CACHE_DIR", str(tmp_path / "cache"))
    for name in ("GC_JUDGE_OPENROUTER_PINS", "GC_JUDGE_OPENROUTER_MODEL", "GC_JUDGE_CACHE"):
        monkeypatch.delenv(name, raising=False)


def _run(argv, api, capsys):
    rc = smoke.main(argv, transport=httpx.MockTransport(api), api_key=lambda: KEY)
    out, err = capsys.readouterr()
    decoder, blocks, rest = json.JSONDecoder(), [], out.lstrip()
    while rest.startswith("{"):
        obj, end = decoder.raw_decode(rest)
        blocks.append(obj)
        rest = rest[end:].lstrip()
    return rc, blocks, rest, err


def test_pinned_clef_three_times_same_provider_passes(frames, capsys):
    api = FakeAPI(_answers())
    rc, blocks, rest, err = _run(
        ["--frames", *frames, "--provider", "clef", "--repeat", "3"], api, capsys
    )
    assert rc == 0, err
    assert len(api.requests) == 3  # refresh：每次都真的打
    assert [b["provider"] for b in blocks] == ["Cloudflare"] * 3
    assert all(b["pinned"] == "cloudflare" for b in blocks)
    body = json.loads(api.requests[0].content)
    assert body["provider"] == {
        "data_collection": "deny",
        "order": ["cloudflare"],
        "allow_fallbacks": False,
    }
    assert "raw" not in blocks[0]["answers"]["full_top"]
    assert all(b["cache_path"] for b in blocks)
    assert rest.startswith("smoke: PASS provider=clef")
    assert "served_by=Cloudflare×3" in rest
    assert KEY not in rest + err + json.dumps(blocks)


def test_provider_changing_between_calls_fails(frames, capsys):
    api = FakeAPI(_answers("Cloudflare"), _answers("DeepInfra"), _answers("Cloudflare"))
    rc, _, rest, err = _run(
        ["--frames", *frames, "--provider", "clef", "--repeat", "3"], api, capsys
    )
    assert rc == 1
    assert "smoke: FAIL" in rest and "供應商不一致" in err


def test_small_frame_is_not_judgeable_and_not_sent(frames, tmp_path, capsys):
    ok, buf = cv2.imencode(".jpg", np.zeros((200, 200, 3), np.uint8))
    tiny = tmp_path / "tiny.jpg"
    tiny.write_bytes(buf.tobytes())
    api = FakeAPI(_answers())
    rc, blocks, _, err = _run(["--frames", frames[0], str(tiny), "--provider", "jev"], api, capsys)
    assert rc == 1 and api.requests == []
    assert blocks[0]["reason"] == "image_too_small"
    assert "200×200" in blocks[0]["detail"]


def test_budget_stops_further_calls(frames, capsys):
    api = FakeAPI(_answers(cost=0.02))
    rc, blocks, _, err = _run(
        ["--frames", *frames, "--provider", "gemini", "--repeat", "5", "--max-cost-usd", "0.03"],
        api,
        capsys,
    )
    assert rc == 1 and len(blocks) == 2 and "上限" in err


def test_missing_cost_stops(frames, capsys):
    api = FakeAPI(_answers(cost=None))
    rc, blocks, _, err = _run(
        ["--frames", *frames, "--provider", "gemini", "--repeat", "3"], api, capsys
    )
    assert rc == 1 and len(blocks) == 1 and "usage.cost" in err


def test_bad_repeat_is_usage_error(frames, capsys):
    rc, _, _, err = _run(
        ["--frames", *frames, "--provider", "gemini", "--repeat", "9"], None, capsys
    )
    assert rc == 2 and "--repeat" in err


def test_last_call_going_over_the_cap_fails(frames, capsys):
    api = FakeAPI(_answers(cost=0.03))
    rc, blocks, _, err = _run(
        ["--frames", *frames, "--provider", "gemini", "--repeat", "2", "--max-cost-usd", "0.05"],
        api,
        capsys,
    )
    assert rc == 1 and len(blocks) == 2 and "上限" in err
