"""ROY-781：judge_ask_live_rep（即時每一下）經主 MCP server，和即時用的 OpenRouter 設定。

工具測試全部經 build_main() 掛載後的名字呼叫（fastmcp.Client），假模型不連網；session 檔刻意不存在。
OpenRouter 那段用 httpx.MockTransport 當假 HTTP，看主用、備援、重試、鎖供應商。
"""

from __future__ import annotations

import asyncio
import json

import anyio
import httpx
import pytest
from fastmcp import Client

from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.errors import GCError
from groundedcoach.judge.live import LiveJudgeSettings, get_live_provider, load_live_judge_settings
from groundedcoach.judge.providers.fake import FakeProvider
from groundedcoach.judge.providers.openrouter import (
    DEFAULT_PINS,
    OpenRouterJudge,
    OpenRouterProvider,
    load_live_openrouter_settings,
)
from groundedcoach.judge.service import ask_live_rep
from groundedcoach.mcp import build_main
from tests.judge.conftest import EXERCISE, JPEG

TOOL = "judge_ask_live_rep"
SID = "web-1b4e28ba-2fa1-41d2-883f-0016d3cca427"
KEY = "fake-openrouter-key-for-live-tests-0123456789"
VISIBILITY = ["body_in_frame", "arm_visible"]
FORM = ["upper_arm_swing", "trunk_swing", "control"]


@pytest.fixture
def live_env(judge_env, monkeypatch):
    """judge_env 的 runs 資料夾，但這一組沒有 session 檔：只有 keyframes/<SID>/rep2_*.jpg。"""
    for name in ("GC_LIVE_JUDGE_PROVIDER", "GC_LIVE_JUDGE_TIMEOUT_S", "GC_LIVE_JUDGE_MODEL",
                 "GC_LIVE_JUDGE_FALLBACK", "GC_LIVE_JUDGE", "GC_LIVE_JUDGE_FRAMES"):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    folder = judge_env.runs_dir / "keyframes" / SID
    folder.mkdir(parents=True)
    for role in ("bottom", "mid", "top"):
        (folder / f"rep2_{role}.jpg").write_bytes(JPEG)
    assert not (judge_env.runs_dir / "sessions" / f"{SID}.json").exists()
    return judge_env


def args(**over) -> dict:
    return {"session_id": SID, "exercise": EXERCISE, "rep": 2,
            "keyframe_ids": ["rep2_bottom", "rep2_mid", "rep2_top"], **over}  # fmt: skip


def call(a: dict):
    async def go():
        async with Client(build_main()) as c:
            return await c.call_tool(TOOL, a, raise_on_error=False, meta={"job_id": SID})

    return anyio.run(go)


def ok(a: dict) -> list[dict]:
    res = call(a)
    assert not res.is_error, res.content[0].text
    return res.structured_content["result"]


def test_tool_matches_the_naming_contract():
    contract = json.loads((REPO_ROOT / "contracts" / "mcp" / "judge.json").read_text("utf-8"))
    spec = next(t for t in contract["tools"] if t["local_name"] == "ask_live_rep")

    async def go():
        async with Client(build_main()) as c:
            return {t.name: t for t in await c.list_tools()}

    tool = anyio.run(go)[spec["mounted_name"]]
    props = tool.input_schema["properties"]
    assert list(props) == [p["name"] for p in spec["params"]]
    assert set(tool.input_schema.get("required", [])) == {
        p["name"] for p in spec["params"] if p["required"]
    }
    for p in spec["params"]:
        types = {s.get("type") for s in props[p["name"]].get("anyOf", [props[p["name"]]])}
        assert p["type"] in types, (p["name"], props[p["name"]])
    assert tool.annotations.read_only_hint is spec["read_only"] is True


def test_asks_without_a_session_file_same_format_as_ask_rep(live_env):
    results = ok(args())
    assert [r["question_id"] for r in results] == VISIBILITY + FORM
    for r in results:
        assert r["judgeable"] is True and r["model"] == "fake/judge-v0"
        assert r["used_frames"] == ["rep2_bottom", "rep2_mid", "rep2_top"]
    row = json.loads(live_env.log_lines()[-1])
    assert (row["session_id"], row["rep"], row["outcome"]) == (SID, 2, "ok")
    assert row["keyframe_ids"] == ["rep2_bottom", "rep2_mid", "rep2_top"]
    # 稽核：一列，job_id 是呼叫端帶的，參數只有代號
    audit = [
        json.loads(x) for x in (live_env.runs_dir / "mcp_audit.jsonl").read_text().splitlines()
    ]
    assert [(a["name"], a["namespace"], a["job_id"]) for a in audit] == [(TOOL, "judge", SID)]
    assert audit[0]["args"]["keyframe_ids"] == ["rep2_bottom", "rep2_mid", "rep2_top"]


@pytest.mark.parametrize("view", [None, "unknown"])
def test_no_view_asks_every_question(live_env, view):
    assert [r["reason"] for r in ok(args(view=view))] == [None] * 5


def test_view_filters_questions_like_ask_rep(live_env):
    got = {r["question_id"]: r for r in ok(args(view="front"))}
    for q in FORM:  # 測試題庫的判斷題只適用 side、34
        assert got[q]["judgeable"] is False and got[q]["reason"] == "view_not_supported"
    assert json.loads(live_env.log_lines()[-1])["question_ids"] == VISIBILITY


def test_one_keyframe_is_enough(live_env):
    assert {tuple(r["used_frames"]) for r in ok(args(keyframe_ids=["rep2_bottom"]))} == {
        ("rep2_bottom",)
    }


BAD = {
    "bad_role": ({"keyframe_ids": ["rep2_bottom", "rep2_side"]}, "rep<k>_bottom"),
    "not_written": ({"rep": 3, "keyframe_ids": ["rep3_bottom"]}, "keyframe not found: rep3_bottom"),
    "other_rep": ({"keyframe_ids": ["rep3_bottom"]}, "是第 3 下，不是第 2 下"),
    "empty": ({"keyframe_ids": []}, "不能是空的"),
    "four": ({"keyframe_ids": ["rep2_bottom", "rep2_mid", "rep2_top", "rep2_x"]}, "最多 3 個"),
    "duplicate": ({"keyframe_ids": ["rep2_bottom", "rep2_bottom"]}, "有重複"),
    "traversal": ({"session_id": "../web-x"}, "session_id 只能有英數"),
    "view": ({"view": "back"}, "view 只能是"),
    "rep_zero": ({"rep": 0}, "rep 要是從 1 起的整數"),
    "exercise": ({"exercise": "nope_curl"}, "nope_curl"),
}


@pytest.mark.parametrize("case", list(BAD))
def test_bad_input_is_a_tool_error(live_env, case):
    over, needle = BAD[case]
    res = call(args(**over))
    assert res.is_error and needle in res.content[0].text, res.content[0].text
    assert str(live_env.runs_dir) not in res.content[0].text  # 錯誤訊息不帶伺服器上的路徑


@pytest.mark.parametrize("exercise", ["squat", "wall_push_up", "lunge"])
def test_exercise_without_a_question_bank_asks_nothing(live_env, monkeypatch, exercise):
    """沒有題庫的動作（徒手三個動作，ROY-785 PR5a）：改前丟錯（「沒有題目」）；改後不呼叫模型、回空的
    judge_result[]（verifier_check_rep 的「空的＝只靠規則」），judge_calls.jsonl 照樣記一列，outcome 是 no_questions。"""
    # repo 的動作資料夾：這三個沒有 questions.json
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    live_env.script({"delay_s": 30})  # 萬一真的呼叫了模型，會逾時而不是回 []
    assert ok(args(exercise=exercise)) == []
    row = json.loads(live_env.log_lines()[-1])
    got = (row["exercise"], row["outcome"], row["question_ids"], row["model"], row["results"])
    assert got == (exercise, "no_questions", [], None, [])
    assert row["keyframe_ids"] == ["rep2_bottom", "rep2_mid", "rep2_top"]


def test_no_question_bank_still_checks_the_input(live_env, monkeypatch):
    """沒有題庫也照樣檢查輸入：關鍵幀找不到、指定題號（題庫裡沒有）還是工具錯誤。"""
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    for over, needle in (
        ({"keyframe_ids": ["rep3_bottom"]}, "是第 3 下，不是第 2 下"),
        ({"question_ids": ["depth"]}, "沒有題目"),
    ):
        res = call(args(exercise="squat", **over))
        assert res.is_error and needle in res.content[0].text, res.content[0].text


def test_symlinked_keyframe_is_not_followed(live_env, tmp_path):
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(JPEG)
    link = live_env.runs_dir / "keyframes" / SID / "rep2_mid.jpg"
    link.unlink()
    link.symlink_to(outside)
    res = call(args())
    assert res.is_error and "keyframe not found: rep2_mid" in res.content[0].text


def test_timeout_comes_from_the_live_setting(live_env, monkeypatch):
    monkeypatch.setenv("GC_JUDGE_TIMEOUT_S", "30")  # 一組結束後的時限不影響即時
    monkeypatch.setenv("GC_LIVE_JUDGE_TIMEOUT_S", "0.2")
    live_env.script({"delay_s": 2})
    results = ok(args())
    assert {r["reason"] for r in results} == {"timeout"}
    assert all(150 <= r["latency_ms"] < 1500 for r in results)


def test_live_provider_overrides_the_judge_provider(live_env, monkeypatch):
    monkeypatch.setenv("GC_JUDGE_PROVIDER", "openrouter")  # 一組結束後用真模型
    monkeypatch.setenv("GC_LIVE_JUDGE_PROVIDER", "fake")  # 即時另外指定
    assert ok(args())[0]["model"] == "fake/judge-v0"


# ---- 設定 ---------------------------------------------------------------------------------


def test_live_settings_defaults_and_switch():
    s = load_live_judge_settings({})
    assert (s.enabled, s.provider, s.frames, s.timeout_s, s.max_reps, s.concurrency) == (
        False, "fake", 3, 3.0, 30, 4,
    )  # fmt: skip
    for raw in ("1", "on", "TRUE", " yes "):
        assert load_live_judge_settings({"GC_LIVE_JUDGE": raw}).enabled is True
    for raw in ("0", "off", "", "no"):
        assert load_live_judge_settings({"GC_LIVE_JUDGE": raw}).enabled is False
    assert load_live_judge_settings({"GC_JUDGE_PROVIDER": "openrouter"}).provider == "openrouter"


@pytest.mark.parametrize(
    "env, needle",
    [
        ({"GC_LIVE_JUDGE": "maybe"}, "GC_LIVE_JUDGE"),
        ({"GC_LIVE_JUDGE_FRAMES": "2"}, "GC_LIVE_JUDGE_FRAMES"),
        ({"GC_LIVE_JUDGE_TIMEOUT_S": "0"}, "GC_LIVE_JUDGE_TIMEOUT_S"),
        ({"GC_LIVE_JUDGE_TIMEOUT_S": "inf"}, "GC_LIVE_JUDGE_TIMEOUT_S"),
        ({"GC_LIVE_JUDGE_MAX_REPS": "0"}, "GC_LIVE_JUDGE_MAX_REPS"),
        ({"GC_LIVE_JUDGE_CONCURRENCY": "x"}, "GC_LIVE_JUDGE_CONCURRENCY"),
        ({"GC_LIVE_JUDGE_PROVIDER": "openrouter", "GC_LIVE_JUDGE_MODEL": "gpt"}, "GC_LIVE_JUDGE_MODEL"),
    ],
)  # fmt: skip
def test_bad_live_settings_name_the_variable(env, needle):
    with pytest.raises(GCError, match=needle):
        load_live_judge_settings(env)


def test_live_openrouter_settings_ignore_the_report_settings(tmp_path):
    judge = LiveJudgeSettings(provider="openrouter", timeout_s=3).judge_settings()
    env = {
        "GC_JUDGE_OPENROUTER_MODEL": "gemini",  # 一組結束後的報告用 gemini
        "GC_JUDGE_OPENROUTER_FALLBACK": "jev",
        "GC_JUDGE_OPENROUTER_RETRIES": "2",
        "GC_JUDGE_OPENROUTER_PINS": "none",
        "GC_JUDGE_CACHE": "refresh",
        "GC_JUDGE_CACHE_DIR": str(tmp_path / "cache"),
    }
    s = load_live_openrouter_settings(env, judge=judge)
    assert (s.model, s.fallback, s.retries, s.pins) == ("jev", "clef", 0, DEFAULT_PINS)
    assert s.pins == {"clef": "cloudflare"}
    assert (s.timeout_s, s.cache_mode, s.cache_dir) == (3, "refresh", tmp_path / "cache")
    s = load_live_openrouter_settings(
        {"GC_LIVE_JUDGE_MODEL": "clef", "GC_LIVE_JUDGE_FALLBACK": "none"}, judge=judge
    )
    assert (s.model, s.fallback) == ("clef", None)


def test_get_live_provider_builds_openrouter_from_live_settings(monkeypatch):
    monkeypatch.setenv("GC_LIVE_JUDGE_MODEL", "clef")
    p = get_live_provider(LiveJudgeSettings(provider="openrouter").judge_settings())
    assert isinstance(p, OpenRouterProvider) and p.judge.settings.model == "clef"
    assert isinstance(get_live_provider(LiveJudgeSettings().judge_settings()), FakeProvider)


# ---- 假 HTTP：主用 jev，失敗不重試、改問鎖 Cloudflare 的 clef ---------------------------------------


class FakeAPI:
    """照請求的模型回：jev 回 jev_status，clef 回 200；記下每個請求。"""

    def __init__(self, jev_status: int):
        self.jev_status = jev_status
        self.bodies: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        if body["model"] == "typesafe/jev-1.14" and self.jev_status != 200:
            return httpx.Response(self.jev_status, json={"error": {"message": "busy"}})
        answers = {q: {"type": "noul", "noul": 0.9} for q in body["questions"]}
        return httpx.Response(200, json={"answers": answers, "model": body["model"],
                                         "provider": "Test", "usage": {"cost": 0.0001}})  # fmt: skip


def _provider(api: FakeAPI, tmp_path) -> OpenRouterProvider:
    judge = LiveJudgeSettings(provider="openrouter", timeout_s=3).judge_settings()
    s = load_live_openrouter_settings({"GC_JUDGE_CACHE": "off"}, judge=judge)
    return OpenRouterProvider(
        OpenRouterJudge(s, transport=httpx.MockTransport(api), api_key=lambda: KEY)
    )


def _frames(live_env) -> list:
    """把這一組的關鍵幀換成解得開的 JPEG（conftest 的假 JPEG 只給假模型用，OpenRouter 會先解碼）。"""
    from tests.judge.test_openrouter_provider import _jpeg

    folder = live_env.runs_dir / "keyframes" / SID
    return [_jpeg(folder / f"rep2_{r}.jpg", 512, 288) for r in ("bottom", "mid", "top")]


def test_jev_first_and_no_retry_then_clef_pinned_to_cloudflare(live_env, tmp_path):
    api = FakeAPI(jev_status=503)
    frames = _frames(live_env)
    results = asyncio.run(
        ask_live_rep(SID, EXERCISE, 2, ["rep2_bottom", "rep2_mid", "rep2_top"],
                     settings=live_env.settings(provider="openrouter", timeout_s=3),
                     provider=_provider(api, tmp_path))
    )  # fmt: skip
    assert [b["model"] for b in api.bodies] == ["typesafe/jev-1.14", "cloudflare/clef-flash"]
    assert api.bodies[0]["provider"] == {"data_collection": "deny"}
    assert api.bodies[1]["provider"] == {
        "data_collection": "deny", "order": ["cloudflare"], "allow_fallbacks": False,
    }  # fmt: skip
    assert len([s for s in api.bodies[0]["state"] if isinstance(s, dict)]) == len(frames) == 3
    row = json.loads(live_env.log_lines()[-1])
    assert "fallback from jev" in row["upstream"] and row["model"] == "cloudflare/clef-flash"
    assert {r["model"] for r in results} == {"cloudflare/clef-flash"}


def test_jev_ok_asks_only_jev(live_env, tmp_path):
    api = FakeAPI(jev_status=200)
    _frames(live_env)
    asyncio.run(
        ask_live_rep(SID, EXERCISE, 2, ["rep2_bottom"],
                     settings=live_env.settings(provider="openrouter", timeout_s=3),
                     provider=_provider(api, tmp_path))
    )  # fmt: skip
    assert [b["model"] for b in api.bodies] == ["typesafe/jev-1.14"]


def test_bad_request_is_not_retried_and_not_sent_to_the_fallback(live_env, tmp_path):
    api = FakeAPI(jev_status=400)
    _frames(live_env)
    results = asyncio.run(
        ask_live_rep(SID, EXERCISE, 2, ["rep2_bottom"],
                     settings=live_env.settings(provider="openrouter", timeout_s=3),
                     provider=_provider(api, tmp_path))
    )  # fmt: skip
    assert [b["model"] for b in api.bodies] == ["typesafe/jev-1.14"]
    assert {r["reason"] for r in results} == {"provider_error"}
