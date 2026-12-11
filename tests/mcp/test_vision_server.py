"""ROY-662 步驟 1：Vision 子 server（vision_analyze_set、vision_get_keyframes）。

一律經記憶體內的 MCP client 呼叫主 server（build_main 照平常啟動的方式掛載），不直接呼叫函式。
姿勢用假後端（GC_POSE_BACKEND=fake）；影片是 13 秒、30 fps 的合成影片（假後端不看影像）。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
from pathlib import Path

import anyio
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from groundedcoach import contracts
from groundedcoach.config import REPO_ROOT
from groundedcoach.mcp import build_main, list_components
from groundedcoach.mcp.servers import vision
from groundedcoach.mcp.stubs import names_diff
from tests.fixtures.llm.synth_video import write_synth_mp4

VIDEO_REF = "uploads/job_t/source.mp4"
FIXTURE_SESSION = REPO_ROOT / "contracts/fixtures/session/bicep_curl.json"


@pytest.fixture(scope="module")
def video13(tmp_path_factory) -> Path:
    return write_synth_mp4(tmp_path_factory.mktemp("v") / "synth13.mp4", seconds=13.0, w=160, h=120)


@pytest.fixture
def runs(tmp_path, video13, monkeypatch) -> Path:
    runs = tmp_path / "runs"
    dest = runs / VIDEO_REF
    dest.parent.mkdir(parents=True)
    shutil.copy(video13, dest)
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    monkeypatch.setenv("GC_POSE_BACKEND", "fake")
    for name in ("GC_POSE_MODEL", "GC_FAKE_REPS", "GC_EXERCISES_DIR"):
        monkeypatch.delenv(name, raising=False)
    return runs


def payload(result):
    """工具回的原值（非物件包在 {"result": …}）。"""
    return result.data if result.data is not None else result.structured_content


def call(name: str, args: dict, *, main=None):
    async def go():
        async with Client(main or build_main()) as c:
            return payload(await c.call_tool(name, args))

    return anyio.run(go)


def analyze(**over):
    args = {"user_id": "demo-user", "exercise": "bicep_curl", "video_ref": VIDEO_REF} | over
    return call("vision_analyze_set", args)


def assert_real_keyframes(runs: Path, s: dict) -> list[dict]:
    """關鍵幀（D2a3）：每個計入的下 bottom／mid／top 各一張，ref 指到這一場的資料夾，JPEG 真的在。"""
    kfs = s["keyframes"]
    counted = [r["rep"] for r in s["reps"] if r["counted"]]
    assert counted
    assert [(k["rep"], k["role"]) for k in kfs] == [
        (r, role) for r in counted for role in ("bottom", "mid", "top")
    ]
    assert contracts.validate("keyframe[]", kfs) == []
    for k in kfs:
        assert k["id"] == f"rep{k['rep']}_{k['role']}"
        assert k["ref"] == f"keyframes/{s['session_id']}/{k['id']}.jpg"
        data = (runs / k["ref"]).read_bytes()
        assert data[:3] == b"\xff\xd8\xff"  # JPEG
        assert hashlib.sha256(data).hexdigest() == k["sha256"]
    return kfs


# ---------------------------------------------------------------- 1. 名字、真的取代假站


def test_vision_tools_are_real_and_names_match_table(runs, monkeypatch):
    monkeypatch.setenv("GC_MCP_STUBS", "on")  # 平常啟動的樣子：缺的由假站補
    comps = anyio.run(list_components, build_main())
    vision_tools = {t["name"]: t for t in comps["tools"] if t["namespace"] == "vision"}
    assert set(vision_tools) == {"vision_analyze_set", "vision_get_keyframes"}
    assert all(t["meta"]["stub"] is False for t in vision_tools.values())
    assert vision_tools["vision_analyze_set"]["annotations"]["readOnlyHint"] is False
    assert vision_tools["vision_get_keyframes"]["annotations"]["readOnlyHint"] is True
    assert names_diff(comps, contracts.load_naming_table()).ok


def test_schema_version_matches_contract():
    doc = json.loads((REPO_ROOT / "contracts/schema/session.schema.json").read_text("utf-8"))
    text = json.dumps(doc)
    assert f'"const": "{vision.SCHEMA_VERSION}"' in text


# ---------------------------------------------------------------- 2–3. 真的分析


def test_analyze_set_returns_real_session_that_fits_contract(runs):
    s = analyze()
    assert s["summary"]["reps_counted"] == 5 and len(s["reps"]) == 5
    assert s["model"]["pose"] == "fake_sine"
    assert contracts.validate("session", s) == []
    assert s["user_id"] == "demo-user" and s["source"]["type"] == "upload"
    fixture = json.loads(FIXTURE_SESSION.read_text("utf-8"))
    assert s != fixture and s["session_id"] != fixture["session_id"]  # 不是假站的範例
    saved = json.loads((runs / "sessions" / f"{s['session_id']}.json").read_text("utf-8"))
    assert saved == s  # 存檔的就是回的那份
    assert s["series_ref"] == f"sessions/{s['session_id']}.series.json"
    series = json.loads((runs / s["series_ref"]).read_text("utf-8"))
    assert contracts.validate("series", series) == []
    assert [(r["t_start"], r["t_end"]) for r in series["reps"]] == [
        (r["t_start"], r["t_end"]) for r in s["reps"]
    ]


@pytest.fixture
def taipei_tz(monkeypatch):
    """程序的本機時區換成台北（+08:00）；測完換回來。"""
    monkeypatch.setenv("TZ", "Asia/Taipei")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_created_at_carries_the_local_timezone(runs, taipei_tz):
    """訓練紀錄（D5a）拿 created_at 的日期當使用者當地的訓練日：要帶本機時區，不能寫 UTC，
    不然台灣 00:00–07:59 練的組會算到前一天。"""
    s = analyze()
    assert s["created_at"].endswith("+08:00"), s["created_at"]
    saved = json.loads((runs / "sessions" / f"{s['session_id']}.json").read_text("utf-8"))
    assert saved["created_at"] == s["created_at"]


def test_fake_reps_env_changes_the_count(runs, monkeypatch):
    monkeypatch.setenv("GC_FAKE_REPS", "3")
    s = analyze()
    assert s["summary"]["reps_counted"] == 3 and len(s["reps"]) == 3
    assert contracts.validate("session", s) == []


# ---------------------------------------------------------------- 4. 已知會被擋


@pytest.fixture
def spy(monkeypatch):
    """記下 analyze_video 有沒有被叫（被擋的輸入不該讀到影片）。"""
    calls = []
    real = vision.analyze_video

    def wrapped(*a, **kw):
        calls.append(a[0])
        return real(*a, **kw)

    monkeypatch.setattr(vision, "analyze_video", wrapped)
    return calls


@pytest.mark.parametrize(
    "ref, msg",
    [
        ("/etc/passwd", "relative to GC_RUNS_DIR"),
        ("~/video.mp4", "relative to GC_RUNS_DIR"),
        ("file:///etc/passwd", "relative to GC_RUNS_DIR"),
        ("C:\\videos\\a.mp4", "relative to GC_RUNS_DIR"),
        ("../outside.mp4", "must not contain '..'"),
        ("uploads/../../outside.mp4", "must not contain '..'"),
        ("uploads\\..\\x.mp4", "must not contain '..'"),
        ("uploads/job_t/missing.mp4", "video not found"),
        ("uploads/job_t/bad\x00.mp4", "invalid video_ref"),
    ],
)
def test_bad_video_ref_is_refused_without_reading(runs, spy, ref, msg):
    with pytest.raises(ToolError, match=msg) as e:
        analyze(video_ref=ref)
    assert "\n" not in str(e.value)
    assert spy == []


def test_absolute_path_to_a_real_video_is_refused(runs, spy, video13):
    with pytest.raises(ToolError, match="relative to GC_RUNS_DIR"):
        analyze(video_ref=str(video13))  # 檔案真的存在也不讀
    with pytest.raises(ToolError, match="relative to GC_RUNS_DIR"):
        analyze(video_ref=str(runs / VIDEO_REF))
    assert spy == []


def test_symlink_out_of_runs_dir_is_refused(runs, spy, video13):
    link = runs / "uploads" / "link.mp4"
    link.symlink_to(video13)
    with pytest.raises(ToolError, match="outside GC_RUNS_DIR"):
        analyze(video_ref="uploads/link.mp4")
    assert spy == []


def test_unknown_exercise_is_one_line_and_later_calls_still_work(runs, spy):
    with pytest.raises(ToolError) as e:
        analyze(exercise="deadlift")
    assert "unknown exercise: 'deadlift'" in str(e.value) and "\n" not in str(e.value)
    with pytest.raises(ToolError):
        analyze(exercise="../squat")
    assert spy == []
    s = analyze()  # 之後的呼叫照常
    assert s["summary"]["reps_counted"] == 5


def test_bad_user_id_and_counter_mode_are_refused(runs, spy):
    for over in ({"user_id": "x"}, {"user_id": "Demo User"}, {"counter_mode": "lenient"}):
        with pytest.raises(ToolError):
            analyze(**over)
    assert spy == []


# ---------------------------------------------------------------- session_id（ROY-650 合約）


def test_session_id_param_matches_naming_table(runs):
    """命名表 analyze_set 的 session_id：選填、pattern 一字不差（合約改了這裡會紅）。"""
    entry = next(e for e in contracts.load_naming_table() if e.mounted == "vision_analyze_set")
    spec = next(p for p in entry.params if p["name"] == "session_id")

    async def schema():
        async with Client(build_main()) as c:
            return {t.name: t.input_schema for t in await c.list_tools()}["vision_analyze_set"]

    params = anyio.run(schema)
    assert spec["required"] is False and "session_id" not in params.get("required", [])
    prop = params["properties"]["session_id"]
    patterns = {prop.get("pattern")} | {b.get("pattern") for b in prop.get("anyOf", [])}
    assert spec["pattern"] == vision.SESSION_ID_PATTERN and spec["pattern"] in patterns


def test_given_session_id_names_the_session_and_series_files(runs):
    sid = "s_20261211022133_9d2137da"  # 上傳工作給的代號（API 的 s_<job_id>）
    s = analyze(session_id=sid)
    assert s["session_id"] == sid and s["summary"]["reps_counted"] == 5
    assert contracts.validate("session", s) == []
    saved = json.loads((runs / "sessions" / f"{sid}.json").read_text("utf-8"))
    assert saved == s
    assert s["series_ref"] == f"sessions/{sid}.series.json"
    series = json.loads((runs / s["series_ref"]).read_text("utf-8"))
    assert series["session_id"] == sid and contracts.validate("series", series) == []
    # 沒給：照舊由影片檔名產生
    assert analyze()["session_id"].startswith("source-")


@pytest.mark.parametrize("bad", ["../demo-bicep-0001", "a/b", "demo.json", "", "s job", ".x"])
def test_bad_session_id_is_refused_without_reading(runs, spy, bad):
    with pytest.raises(ToolError, match="session_id"):
        analyze(session_id=bad)
    assert spy == []
    assert not (runs / "sessions").exists() or not any((runs / "sessions").iterdir())


# ---------------------------------------------------------------- 5. 門檻不因人而異


def test_tool_has_no_level_param_and_extra_level_is_refused(runs, spy):
    async def schema():
        async with Client(build_main()) as c:
            return {t.name: t.input_schema for t in await c.list_tools()}["vision_analyze_set"]

    params = anyio.run(schema)
    assert set(params["properties"]) == {
        "user_id",
        "exercise",
        "video_ref",
        "session_id",
        "counter_mode",
    }
    assert params.get("additionalProperties") is False
    with pytest.raises(ToolError, match="level"):
        analyze(level="beginner")
    assert spy == []


def test_two_users_get_identical_flags(runs):
    a, b = analyze(user_id="user_a"), analyze(user_id="user_b")
    assert (a["user_id"], b["user_id"]) == ("user_a", "user_b")
    assert [r["flags"] for r in a["reps"]] == [r["flags"] for r in b["reps"]]
    strip = ("session_id", "user_id", "created_at", "perf", "series_ref", "keyframes")
    assert {k: v for k, v in a.items() if k not in strip} == {
        k: v for k, v in b.items() if k not in strip
    }
    # 關鍵幀（D2a3）：同一支影片 ⇒ 同樣的幀、同樣的圖（sha256）；只有 ref 帶各自的 session_id
    kfs_a, kfs_b = assert_real_keyframes(runs, a), assert_real_keyframes(runs, b)
    no_ref = [[{k: v for k, v in kf.items() if k != "ref"} for kf in kfs] for kfs in (kfs_a, kfs_b)]
    assert no_ref[0] == no_ref[1]


# ---------------------------------------------------------------- 6. 分析期間不卡住


def test_readonly_call_returns_within_1s_while_analysis_runs(runs, monkeypatch):
    """分析卡在半路（最多 10 秒）時，同一個程序的唯讀呼叫要在分析開始後 1 秒內回來。

    工具若在事件迴圈裡跑，唯讀呼叫要等分析放手才輪得到：會超過 1 秒，而且分析已經不在跑了。
    """
    fixture = json.loads(FIXTURE_SESSION.read_text("utf-8"))
    (runs / "sessions").mkdir(exist_ok=True)
    (runs / "sessions" / f"{fixture['session_id']}.json").write_text(json.dumps(fixture), "utf-8")
    started, release, resumed = threading.Event(), threading.Event(), threading.Event()
    started_at: list[float] = []
    real = vision.analyze_video

    def slow(*a, **kw):
        started_at.append(time.perf_counter())
        started.set()
        release.wait(timeout=10)
        resumed.set()
        return real(*a, **kw)

    monkeypatch.setattr(vision, "analyze_video", slow)
    main = build_main()
    args = {"user_id": "demo-user", "exercise": "bicep_curl", "video_ref": VIDEO_REF}

    async def go():
        out: dict = {}
        async with Client(main) as c:

            async def run_analysis():
                out["session"] = payload(await c.call_tool("vision_analyze_set", args))

            async with anyio.create_task_group() as tg:
                tg.start_soon(run_analysis)
                while not started.is_set():
                    await anyio.sleep(0.01)
                kf = await c.call_tool(
                    "vision_get_keyframes", {"session_id": fixture["session_id"]}
                )
                out["readonly_sec"] = time.perf_counter() - started_at[0]
                out["analysis_still_running"] = not resumed.is_set()
                out["keyframes"] = payload(kf)
                release.set()
        return out

    out = anyio.run(go)
    assert out["analysis_still_running"], "唯讀呼叫等到分析放手才回來（工具在事件迴圈裡跑？）"
    assert out["readonly_sec"] < 1.0
    assert out["keyframes"] == fixture["keyframes"]
    assert out["session"]["summary"]["reps_counted"] == 5


# ---------------------------------------------------------------- get_keyframes


def test_get_keyframes_filters_by_rep_and_refuses_bad_ids(runs):
    fixture = json.loads(FIXTURE_SESSION.read_text("utf-8"))
    sid = fixture["session_id"]
    (runs / "sessions").mkdir(exist_ok=True)
    (runs / "sessions" / f"{sid}.json").write_text(json.dumps(fixture), "utf-8")
    assert call("vision_get_keyframes", {"session_id": sid}) == fixture["keyframes"]
    rep2 = call("vision_get_keyframes", {"session_id": sid, "rep": 2})
    assert rep2 and all(k["rep"] == 2 for k in rep2)
    assert contracts.validate("keyframe[]", rep2) == []
    for bad in ("../secret", "a/b", "a\\b", ".hidden", "..", ""):
        with pytest.raises(ToolError, match="invalid session_id"):
            call("vision_get_keyframes", {"session_id": bad})
    for missing in ("nope-0001", "a.b"):
        with pytest.raises(ToolError, match="session not found"):
            call("vision_get_keyframes", {"session_id": missing})
    # 同一個資料夾的序列檔（<id>.series.json）不能被當成 session 讀
    (runs / "sessions" / f"{sid}.series.json").write_text(json.dumps({"session_id": sid}), "utf-8")
    with pytest.raises(ToolError, match="session not found"):
        call("vision_get_keyframes", {"session_id": f"{sid}.series"})
    with pytest.raises(ToolError):
        call("vision_get_keyframes", {"session_id": sid, "rep": 0})


def test_session_id_from_a_dotted_cjk_file_name_reads_back(runs):
    """session_id 來自影片檔名（可能有 .、空白、中文）：寫得出來的就讀得回來。"""
    dest = runs / "uploads" / "深蹲 set.1.mp4"
    shutil.copy(runs / VIDEO_REF, dest)
    s = analyze(video_ref="uploads/深蹲 set.1.mp4")
    assert s["session_id"].startswith("深蹲 set.1-")
    kfs = assert_real_keyframes(runs, s)  # 圖存在 keyframes/<這個 session_id>/ 底下
    assert call("vision_get_keyframes", {"session_id": s["session_id"]}) == kfs
    assert (runs / s["series_ref"]).is_file()


def test_keyframes_of_a_fresh_analysis_are_real_jpegs(runs):
    """D2a3 合併後，剛分析完的一場就有關鍵幀：get_keyframes 讀回的和 session 的同一份。"""
    s = analyze()
    kfs = assert_real_keyframes(runs, s)
    assert len(kfs) == 3 * sum(r["counted"] for r in s["reps"])
    assert call("vision_get_keyframes", {"session_id": s["session_id"]}) == kfs
