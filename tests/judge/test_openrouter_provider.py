"""OpenRouter provider：請求組裝、圖片擋下、回應轉換、錯誤碼、重試、備援、快取。不打真 API。

HTTP 用 httpx.MockTransport；「錄好的回應」只拿來測轉換格式，不代表真模型通過（那是 smoke 的事）。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest

from groundedcoach.errors import GCError
from groundedcoach.judge.providers.openrouter import (
    API_URL,
    OpenRouterJudge,
    OpenRouterSettings,
    load_openrouter_settings,
)
from groundedcoach.judge.settings import JudgeSettings

KEY = "fake-openrouter-key-for-tests-0123456789abcdef"
REPO = Path(__file__).resolve().parents[2]
RECORDED = REPO / "experiments/X1a_decision_probe/raw/20261211T090829/cloudflare_clef-flash_1.json"
CONTEXT = "Three keyframes of one rep of a standing dumbbell bicep curl."
QUESTIONS = {
    "arm_visible": {"type": "noul", "instructions": "Is the working arm fully visible?"},
    "upper_arm_swing": {
        "type": "choice",
        "instructions": "Is the upper arm swinging forward?",
        "criteria": {"none": "stays", "slight": "a little", "large": "clearly", "unclear": "?"},
    },
    "torso_lean_back": {"type": "noul", "instructions": "Is the torso leaning back?"},
    "form_score": {
        "type": "score",
        "instructions": "Overall form?",
        "criteria": ["poor", "acceptable", "standard"],
    },
}


def _ok_body(**answers) -> dict:
    base = json.loads(RECORDED.read_text("utf-8"))
    base["answers"].update(answers)
    return base


class FakeAPI:
    """依序回 responses（最後一個會一直重複）；記下每個請求。"""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(r, Exception):
            raise r
        status, body = r
        text = body if isinstance(body, str) else json.dumps(body)
        return httpx.Response(status, text=text)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests]


def _jpeg(path: Path, w: int, h: int) -> Path:
    img = np.full((h, w, 3), 90, np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    path.write_bytes(buf.tobytes())
    return path


@pytest.fixture
def frames(tmp_path) -> list[Path]:
    return [_jpeg(tmp_path / f"rep2_{r}.jpg", 512, 288) for r in ("bottom", "mid", "top")]


class SyncJudge:
    """測試用：同步呼叫 async 的 OpenRouterJudge.ask。"""

    def __init__(self, judge: OpenRouterJudge):
        self.judge = judge

    def ask(self, *args, **kwargs):
        return asyncio.run(self.judge.ask(*args, **kwargs))


def make_judge(api: FakeAPI, tmp_path: Path, key: str | None = KEY, **kw) -> SyncJudge:
    kw.setdefault("fallback", None)
    s = OpenRouterSettings(cache_dir=tmp_path / "cache", retry_wait_s=0, **kw)
    return SyncJudge(OpenRouterJudge(s, transport=api.transport, api_key=lambda: key))


# ---------- 請求組裝 ----------


def test_request_shape_for_gemini(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert d.judgeable, d.to_dict()
    (req,) = api.requests
    assert str(req.url) == API_URL == "https://openrouter.ai/api/alpha/decisions"
    assert req.method == "POST"
    assert req.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(req.content)
    assert body["model"] == "google/gemini-decision-1"
    assert body["state"][0] == CONTEXT  # 文字項目是純字串
    images = body["state"][1:]
    assert len(images) == 3
    for part in images:  # 圖片只放最上層 state 陣列
        assert part["type"] == "image_url"
        assert part["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "images" not in body
    assert body["questions"] == QUESTIONS
    assert body["provider"] == {"data_collection": "deny"}
    assert KEY not in req.content.decode()


def test_clef_is_pinned_to_one_provider_without_fallbacks(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="clef")
    (body,) = api.bodies()
    assert body["model"] == "cloudflare/clef-flash"
    assert body["provider"] == {
        "data_collection": "deny",
        "order": ["cloudflare"],
        "allow_fallbacks": False,
    }
    assert d.pinned == "cloudflare"


def test_jev_model_id(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="jev")
    assert api.bodies()[0]["model"] == "typesafe/jev-1.14"


def test_question_objects_with_question_id_are_accepted(tmp_path, frames):
    class Q:  # 和 D4 的 standards.models.Question 同樣的屬性
        def __init__(self, qid, spec):
            self.question_id = qid
            self.type = spec["type"]
            self.instructions = spec["instructions"]
            self.criteria = spec.get("criteria")

    api = FakeAPI((200, _ok_body()))
    qs = [Q(k, v) for k, v in QUESTIONS.items()]
    make_judge(api, tmp_path).ask(frames, CONTEXT, qs, model="jev")
    assert api.bodies()[0]["questions"] == QUESTIONS


def test_bad_question_id_is_rejected_before_sending(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, {"bad id!": QUESTIONS["arm_visible"]})
    assert (d.judgeable, d.reason) == (False, "bad_question")
    assert api.requests == []


# ---------- 圖片在送出前擋下 ----------


def test_200x200_frame_is_blocked_before_jev(tmp_path, frames):
    small = _jpeg(tmp_path / "tiny.jpg", 200, 200)
    api = FakeAPI((200, _ok_body()))
    d = make_judge(api, tmp_path).ask([frames[0], small, frames[2]], CONTEXT, QUESTIONS, "jev")
    print(json.dumps(d.to_dict(), ensure_ascii=False))  # pytest -s 時看得到「不可判＋原因」
    assert api.requests == []  # 沒有送出去
    assert d.judgeable is False
    assert d.reason == "image_too_small"
    assert "tiny.jpg" in d.detail and "200×200" in d.detail
    assert set(d.answers) == set(QUESTIONS)
    for a in d.answers.values():
        assert (a.judgeable, a.reason, a.choice) == (False, "image_too_small", None)


def test_five_frames_are_blocked(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    d = make_judge(api, tmp_path).ask(frames + frames[:2], CONTEXT, QUESTIONS, model="clef")
    assert (d.judgeable, d.reason) == (False, "too_many_images")
    assert api.requests == []


# ---------- 回應轉換 ----------


def test_recorded_clef_response_is_converted(tmp_path, frames):
    api = FakeAPI((200, json.loads(RECORDED.read_text("utf-8"))))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="clef")
    assert d.judgeable and d.reason is None
    assert d.provider == "Cloudflare"
    assert d.served_model == "cloudflare/clef-flash"
    assert d.cost_usd == pytest.approx(0.000023864)
    assert d.request_id.startswith("gen-dec-")
    a = d.answers
    assert a["arm_visible"].choice == "true"
    assert a["arm_visible"].probabilities == {"true": 0.8256, "false": 0.1744}
    assert a["arm_visible"].confidence is None  # API 沒給就不編
    assert a["upper_arm_swing"].choice == "none"
    assert a["upper_arm_swing"].probabilities["none"] == 0.799
    assert a["upper_arm_swing"].confidence == 0.5395
    assert a["torso_lean_back"].choice == "false"
    assert a["form_score"].choice == "2"  # 機率最高的等級（0 起算）
    assert a["form_score"].probabilities == {"0": 0.0979, "1": 0.4267, "2": 0.4754}
    assert a["form_score"].confidence == 0.1264
    assert all(x.judgeable for x in a.values())
    out = d.to_dict()
    assert set(out["answers"]["arm_visible"]) >= {"choice", "probabilities", "confidence"}
    assert d.frames == [{"name": f.name, **_meta(f)} for f in frames]


def _meta(path: Path) -> dict:
    from groundedcoach.judge.imageprep import prepare_image

    img = prepare_image(path)
    return {"sha256": img.sha256, "width": img.width, "height": img.height}


def test_refusal_missing_and_wrong_type_are_not_judgeable(tmp_path, frames):
    body = _ok_body(arm_visible={"type": "refusal"}, torso_lean_back={"type": "choice"})
    del body["answers"]["upper_arm_swing"]
    api = FakeAPI((200, body))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert d.judgeable  # 呼叫本身成功
    reasons = {k: (v.judgeable, v.reason) for k, v in d.answers.items()}
    assert reasons == {
        "arm_visible": (False, "refused"),
        "upper_arm_swing": (False, "missing_answer"),
        "torso_lean_back": (False, "unexpected_type"),
        "form_score": (True, None),
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "noul", "noul": "high"},
        {"type": "noul", "noul": 1.7},
        {"type": "noul"},
    ],
)
def test_malformed_numbers_are_bad_answer(tmp_path, frames, bad):
    api = FakeAPI((200, _ok_body(arm_visible=bad)))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert (d.answers["arm_visible"].judgeable, d.answers["arm_visible"].reason) == (
        False,
        "bad_answer",
    )


def test_choice_outside_options_is_bad_answer(tmp_path, frames):
    bad = {"type": "choice", "choice": "huge", "probabilities": {"huge": 1.0}}
    api = FakeAPI((200, _ok_body(upper_arm_swing=bad)))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert d.answers["upper_arm_swing"].reason == "bad_answer"


def test_non_json_200_is_bad_response(tmp_path, frames):
    api = FakeAPI((200, "<html>oops</html>"))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert (d.judgeable, d.reason) == (False, "bad_response")
    assert len(api.requests) == 1


# ---------- 錯誤碼、逾時、重試 ----------


@pytest.mark.parametrize(
    ("status", "reason", "attempts"),
    [
        (400, "bad_request", 1),
        (401, "auth_failed", 1),
        (402, "no_credits", 1),
        (403, "forbidden", 1),
        (404, "no_provider", 1),
        (413, "payload_too_large", 1),
        (429, "rate_limited", 2),
        (500, "upstream_error", 2),
        (502, "upstream_error", 2),
        (503, "upstream_error", 2),
        (524, "upstream_error", 2),
        (529, "upstream_error", 2),
    ],
)
def test_error_status_maps_to_reason(tmp_path, frames, status, reason, attempts):
    api = FakeAPI((status, {"error": {"code": status, "message": f"boom {status}"}}))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert (d.judgeable, d.reason, d.attempts) == (False, reason, attempts)
    assert len(api.requests) == attempts  # 重試 1 次＝最多 2 次
    assert f"boom {status}" in d.detail
    assert all(a.reason == reason for a in d.answers.values())


def test_retry_once_then_success(tmp_path, frames):
    api = FakeAPI((503, {"error": {"code": 503, "message": "x"}}), (200, _ok_body()))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert d.judgeable and d.attempts == 2


def test_timeout_twice_returns_not_judgeable_without_raising(tmp_path, frames):
    api = FakeAPI(httpx.ReadTimeout("slow"))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert (d.judgeable, d.reason, d.attempts) == (False, "timeout", 2)


def test_network_error_returns_not_judgeable(tmp_path, frames):
    api = FakeAPI(httpx.ConnectError("down"))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert (d.judgeable, d.reason, d.attempts) == (False, "network_error", 2)


def test_each_request_gets_at_most_half_of_the_10s_budget(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    timeout = api.requests[0].extensions["timeout"]
    # 預設總時限 10 秒，早 0.5 秒結束 → 9.5；每次請求最多一半
    assert set(timeout.values()) == {4.75}


class SlowAPI:
    """回答前真的等 delay_s 秒（async），測時限用。"""

    def __init__(self, delay_s: float):
        self.delay_s = delay_s
        self.requests: list[httpx.Request] = []

    async def __call__(self, request):
        self.requests.append(request)
        await asyncio.sleep(self.delay_s)
        return httpx.Response(200, json=_ok_body())


def test_slow_model_times_out_inside_the_budget_and_retries_once(tmp_path, frames):
    api = SlowAPI(5)
    s = OpenRouterSettings(cache_dir=tmp_path / "cache", retry_wait_s=0, timeout_s=1.0)
    judge = SyncJudge(OpenRouterJudge(s, transport=httpx.MockTransport(api), api_key=lambda: KEY))
    d = judge.ask(frames, CONTEXT, QUESTIONS)  # 沒指定 model：主用 gemini，備援 jev
    assert (d.judgeable, d.reason, d.alias) == (False, "timeout", "gemini")
    assert d.attempts == 2 and len(api.requests) == 2  # 逾時後還重試了 1 次
    assert d.fallback_from is None  # 時間用完，不再問備援
    assert d.latency_ms < 1000  # 在總時限內自己結束
    (f,) = (tmp_path / "cache").rglob("*.json")  # 逾時也留一筆紀錄
    assert json.loads(f.read_text("utf-8"))["status"] == -2


def test_key_in_error_body_is_redacted(tmp_path, frames):
    api = FakeAPI((401, {"error": {"code": 401, "message": f"bad key {KEY}"}}))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    dumped = json.dumps(d.to_dict())
    assert KEY not in dumped and "[redacted]" in d.detail
    for f in (tmp_path / "cache").rglob("*.json"):
        assert KEY not in f.read_text("utf-8")


def test_missing_key_returns_not_judgeable_without_calling(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    d = make_judge(api, tmp_path, key=None).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert (d.judgeable, d.reason) == (False, "no_api_key")
    assert api.requests == []


def test_unknown_model_alias(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gpt")
    assert (d.judgeable, d.reason) == (False, "unknown_model")


# ---------- 主用、備援 ----------


def test_default_model_is_gemini_and_fallback_is_jev():
    s = load_openrouter_settings({}, judge=_judge_settings())
    assert (s.model, s.fallback) == ("gemini", "jev")


def test_fallback_after_primary_fails(tmp_path, frames):
    api = FakeAPI(
        (500, {"error": {"code": 500, "message": "x"}}),
        (500, {"error": {"code": 500, "message": "x"}}),
        (200, _ok_body()),
    )
    d = make_judge(api, tmp_path, fallback="jev").ask(frames, CONTEXT, QUESTIONS)
    assert [b["model"] for b in api.bodies()] == [
        "google/gemini-decision-1",
        "google/gemini-decision-1",
        "typesafe/jev-1.14",
    ]
    assert d.judgeable and d.alias == "jev" and d.fallback_from == "gemini"


def test_no_fallback_on_auth_error(tmp_path, frames):
    api = FakeAPI((401, {"error": {"code": 401, "message": "no"}}))
    d = make_judge(api, tmp_path, fallback="jev").ask(frames, CONTEXT, QUESTIONS)
    assert len(api.requests) == 1 and d.alias == "gemini" and d.reason == "auth_failed"


# ---------- 快取 ----------


def _cache_files(tmp_path) -> list[Path]:
    return sorted((tmp_path / "cache").rglob("*.json"))


def test_raw_response_is_saved_to_cache_without_images_or_key(tmp_path, frames):
    recorded = json.loads(RECORDED.read_text("utf-8"))
    api = FakeAPI((200, recorded))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="clef")
    (f,) = _cache_files(tmp_path)
    assert d.cache_path == str(f)
    text = f.read_text("utf-8")
    assert "data:image" not in text and KEY not in text
    entry = json.loads(text)
    assert entry["status"] == 200
    assert entry["response"] == recorded  # 原始回應原樣存
    assert entry["request"]["model"] == "cloudflare/clef-flash"
    assert entry["request"]["provider"]["order"] == ["cloudflare"]
    assert [p["sha256"] for p in entry["request"]["state"][1:]] == [x["sha256"] for x in d.frames]


def test_cache_hit_skips_http(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    judge = make_judge(api, tmp_path)
    first = judge.ask(frames, CONTEXT, QUESTIONS, model="gemini")
    again = judge.ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert len(api.requests) == 1
    assert again.from_cache and not first.from_cache
    assert again.cost_usd == 0.0
    assert again.answers == first.answers


def test_cache_key_differs_by_model_and_questions(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    judge = make_judge(api, tmp_path)
    judge.ask(frames, CONTEXT, QUESTIONS, model="gemini")
    judge.ask(frames, CONTEXT, QUESTIONS, model="jev")
    judge.ask(frames, CONTEXT, {"arm_visible": QUESTIONS["arm_visible"]}, model="gemini")
    assert len(api.requests) == 3


def test_refresh_mode_always_calls_and_keeps_every_response(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    judge = make_judge(api, tmp_path, cache_mode="refresh")
    for _ in range(3):
        judge.ask(frames, CONTEXT, QUESTIONS, model="clef")
    assert len(api.requests) == 3
    assert len(_cache_files(tmp_path)) == 3


def test_off_mode_writes_nothing(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    d = make_judge(api, tmp_path, cache_mode="off").ask(frames, CONTEXT, QUESTIONS, "gemini")
    assert _cache_files(tmp_path) == [] and d.cache_path is None


def test_error_responses_are_saved_but_not_reused(tmp_path, frames):
    api = FakeAPI((400, {"error": {"code": 400, "message": "bad"}}), (200, _ok_body()))
    judge = make_judge(api, tmp_path)
    assert judge.ask(frames, CONTEXT, QUESTIONS, model="gemini").reason == "bad_request"
    assert judge.ask(frames, CONTEXT, QUESTIONS, model="gemini").judgeable
    assert len(api.requests) == 2
    statuses = sorted(json.loads(f.read_text("utf-8"))["status"] for f in _cache_files(tmp_path))
    assert statuses == [200, 400]


# ---------- 設定 ----------


def test_timeout_and_cache_dir_follow_judge_settings(tmp_path):
    s = load_openrouter_settings({}, judge=_judge_settings(timeout_s=4, runs_dir=tmp_path))
    assert (s.timeout_s, s.cache_dir) == (4, tmp_path / "judge_cache")


def test_settings_from_env(tmp_path):
    s = load_openrouter_settings(
        {
            "GC_JUDGE_OPENROUTER_MODEL": "clef",
            "GC_JUDGE_OPENROUTER_FALLBACK": "none",
            "GC_JUDGE_OPENROUTER_RETRIES": "0",
            "GC_JUDGE_OPENROUTER_PINS": "clef=deepinfra,jev=typesafe",
            "GC_JUDGE_CACHE": "refresh",
            "GC_JUDGE_CACHE_DIR": str(tmp_path),
        },
        judge=_judge_settings(timeout_s=5, runs_dir=tmp_path),
    )
    assert (s.model, s.fallback, s.timeout_s, s.retries) == ("clef", None, 5.0, 0)
    assert s.pins == {"clef": "deepinfra", "jev": "typesafe"}
    assert (s.cache_mode, s.cache_dir) == ("refresh", tmp_path)


def test_empty_env_values_mean_defaults():
    s = load_openrouter_settings(
        {"GC_JUDGE_OPENROUTER_PINS": "", "GC_JUDGE_CACHE": ""}, judge=_judge_settings()
    )
    assert s.pins == {"clef": "cloudflare"} and s.cache_mode == "on"
    none = load_openrouter_settings({"GC_JUDGE_OPENROUTER_PINS": "none"}, judge=_judge_settings())
    assert none.pins == {}


@pytest.mark.parametrize(
    ("raw", "pins"),
    [
        # 審查建議 1：只鎖別家時，Clef 的預設鎖定不能被蓋掉（不然 X1b 的 Clef 數字會沒鎖）
        ("jev=typesafe", {"clef": "cloudflare", "jev": "typesafe"}),
        ("clef=deepinfra", {"clef": "deepinfra"}),
        ("clef=none", {}),
        ("clef=none,jev=typesafe", {"jev": "typesafe"}),
        ("CLEF=None", {}),
    ],
)
def test_pins_merge_with_default(raw, pins):
    s = load_openrouter_settings({"GC_JUDGE_OPENROUTER_PINS": raw}, judge=_judge_settings())
    assert s.pins == pins


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("GC_JUDGE_OPENROUTER_MODEL", "gpt"),
        ("GC_JUDGE_OPENROUTER_RETRIES", "-1"),
        ("GC_JUDGE_OPENROUTER_RETRIES", "x"),
        ("GC_JUDGE_OPENROUTER_PINS", "clef"),
        ("GC_JUDGE_CACHE", "maybe"),
    ],
)
def test_bad_settings_raise(name, value):
    with pytest.raises(GCError):
        load_openrouter_settings({name: value}, judge=_judge_settings())


def test_infinite_judge_timeout_is_rejected():
    with pytest.raises(GCError, match="GC_JUDGE_TIMEOUT_S"):
        load_openrouter_settings({}, judge=_judge_settings(timeout_s=float("inf")))


def _judge_settings(**over) -> JudgeSettings:
    """每個欄位都明給，不讀環境變數（測試不受開發機的 GC_JUDGE_* 影響）。"""
    fields = {
        "provider": "openrouter",
        "yes_min": 0.7,
        "no_max": 0.3,
        "visible_min": 0.5,
        "timeout_s": 10.0,
        "fake_script": None,
        "runs_dir": Path("runs"),
        "exercises_dir": Path("exercises"),
    }
    return JudgeSettings(**(fields | over))


# ---------- 自查補的回歸測試 ----------


def test_empty_frame_bytes_are_not_judgeable_instead_of_raising(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    d = make_judge(api, tmp_path).ask([frames[0], b""], CONTEXT, QUESTIONS, model="gemini")
    assert (d.judgeable, d.reason) == (False, "unreadable_image")
    assert api.requests == []


def test_zero_byte_frame_file_is_not_judgeable(tmp_path, frames):
    empty = tmp_path / "empty.jpg"
    empty.write_bytes(b"")
    api = FakeAPI((200, _ok_body()))
    d = make_judge(api, tmp_path).ask([empty], CONTEXT, QUESTIONS, model="gemini")
    assert (d.judgeable, d.reason) == (False, "unreadable_image")


def test_unreadable_frame_file_is_not_judgeable(tmp_path, frames, monkeypatch):
    def boom(self):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "read_bytes", boom)
    api = FakeAPI((200, _ok_body()))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert (d.judgeable, d.reason) == (False, "unreadable_image")


def test_unexpected_exception_becomes_internal_error(tmp_path, frames, monkeypatch):
    from groundedcoach.judge.providers import openrouter

    def boom(*a, **k):
        raise RuntimeError(f"oops {KEY}")

    monkeypatch.setattr(openrouter, "build_request", boom)
    d = make_judge(FakeAPI((200, _ok_body())), tmp_path).ask(frames, CONTEXT, QUESTIONS, "jev")
    assert (d.judgeable, d.reason) == (False, "internal_error")
    assert "RuntimeError" in d.detail and KEY not in d.detail
    assert all(a.reason == "internal_error" for a in d.answers.values())


@pytest.mark.parametrize(
    ("qid", "bad"),
    [
        ("upper_arm_swing", {"type": "choice", "choice": "none", "probabilities": [0.8, 0.2]}),
        ("form_score", {"type": "score", "score": 1.0, "probabilities": "high"}),
        ("form_score", {"type": "score", "score": float("inf")}),
        ("arm_visible", {"type": "noul", "noul": 0.9, "confidence": "high"}),
    ],
)
def test_odd_answer_shapes_are_bad_answer_not_exceptions(tmp_path, frames, qid, bad):
    api = FakeAPI((200, _ok_body(**{qid: bad})))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert d.judgeable and d.answers[qid].reason == "bad_answer"


def test_non_string_error_message_is_kept_as_text(tmp_path, frames):
    api = FakeAPI((400, {"error": {"code": 400, "message": {"nested": True}}}))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert d.reason == "bad_request" and "nested" in d.detail


def test_noul_with_string_criteria_is_bad_question(tmp_path, frames):
    bad = {"arm_visible": {"type": "noul", "instructions": "?", "criteria": "yes or no"}}
    api = FakeAPI((200, _ok_body()))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, bad, model="gemini")
    assert (d.judgeable, d.reason) == (False, "bad_question") and api.requests == []


def test_http_408_is_a_retried_timeout(tmp_path, frames):
    api = FakeAPI((408, {"error": {"code": 408, "message": "Request timed out"}}))
    d = make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert (d.reason, d.attempts) == ("timeout", 2)


def test_200_without_answers_is_not_replayed_from_cache(tmp_path, frames):
    api = FakeAPI((200, {"error": {"message": "overloaded"}}), (200, _ok_body()))
    judge = make_judge(api, tmp_path)
    assert judge.ask(frames, CONTEXT, QUESTIONS, model="gemini").reason == "bad_response"
    again = judge.ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert again.judgeable and not again.from_cache and len(api.requests) == 2


def test_cache_hit_does_not_need_a_key(tmp_path, frames):
    api = FakeAPI((200, _ok_body()))
    make_judge(api, tmp_path).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    d = make_judge(api, tmp_path, key=None).ask(frames, CONTEXT, QUESTIONS, model="gemini")
    assert d.judgeable and d.from_cache and len(api.requests) == 1


def test_fallback_reports_total_latency_and_attempts(tmp_path, frames):
    api = FakeAPI(httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow"), (200, _ok_body()))
    clock = iter(range(0, 10_000, 5))  # 每次讀時間 +5 秒

    from groundedcoach.judge.providers import openrouter

    judge = make_judge(api, tmp_path, fallback="jev", timeout_s=1000)  # 假時鐘跳很快，時限放大
    real = openrouter.time.perf_counter
    try:
        openrouter.time.perf_counter = lambda: float(next(clock))
        d = judge.ask(frames, CONTEXT, QUESTIONS)
    finally:
        openrouter.time.perf_counter = real
    assert d.alias == "jev" and d.fallback_from == "gemini"
    assert d.attempts == 3  # 主用 2 次＋備援 1 次
    assert d.latency_ms >= 10_000  # 從第一次問主用開始算


def test_score_tie_picks_the_lower_level_regardless_of_order(tmp_path, frames):
    tie_a = {"type": "score", "score": 1.4, "probabilities": {"2": 0.4, "1": 0.4, "0": 0.2}}
    tie_b = {"type": "score", "score": 1.4, "probabilities": {"1": 0.4, "2": 0.4, "0": 0.2}}
    choices = []
    for body in (tie_a, tie_b):
        api = FakeAPI((200, _ok_body(form_score=body)))
        d = make_judge(api, tmp_path, cache_mode="off").ask(frames, CONTEXT, QUESTIONS, "gemini")
        choices.append(d.answers["form_score"].choice)
    assert choices == ["1", "1"]


def test_cache_lookup_returns_newest_when_timestamps_collide(tmp_path, monkeypatch):
    from datetime import datetime as real_datetime

    from groundedcoach.judge import cache as cache_mod

    class Frozen(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return real_datetime(2026, 12, 11, 2, 0, 0, tzinfo=tz)

    monkeypatch.setattr(cache_mod, "datetime", Frozen)
    c = cache_mod.ResponseCache(tmp_path)
    for n in range(12):  # 超過 10 個也要照順序
        c.save("k", {"status": 200, "response": {"answers": {}, "n": n}})
    entry, _ = c.lookup("k")
    assert entry["response"]["n"] == 11


def test_cache_skips_non_object_files(tmp_path):
    from groundedcoach.judge.cache import ResponseCache

    (tmp_path / "k").mkdir()
    (tmp_path / "k" / "20991231T000000.000000Z_00.json").write_text("[1, 2]")
    assert ResponseCache(tmp_path).lookup("k") is None
