"""ROY-684 逐幀分析核心：上傳與即時用同一份，結果和整支批次一樣。

驗收對照：等價（1）、行為不變（2）、跳幀不解碼（3）、觀察者（4）、每下把關（5）、
已知會被擋（6）、即時也能用（7）。
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from groundedcoach.analysis import FrameProcessor
from groundedcoach.analysis import frame_processor as fp
from groundedcoach.config import REPO_ROOT, Settings
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.session import build_session
from groundedcoach.errors import GCError
from groundedcoach.pipeline import analyze_video, make_pose_model
from groundedcoach.schema import (
    REP_ROW_FIELDS,
    SESSION_EXTRA_FIELDS,
    SESSION_FIELDS,
    SESSION_MEDIA_FIELDS,
    SESSION_PERF_EXTRA_FIELDS,
    SESSION_PERF_FIELDS,
)
from groundedcoach.vision.video import iter_frames, probe
from tests.test_pipeline import _real_video_skip_reason, make_synthetic_video

# ---------------------------------------------------------------- 3. 跳幀不解碼


class _CountingCapture:
    """包一層真的 cv2.VideoCapture，數 grab（只往前移）與完整解碼（read／retrieve）。"""

    counts: dict[str, int] = {}

    def __init__(self, *args):
        self._cap = _REAL_CAPTURE(*args)

    def __getattr__(self, name):
        return getattr(self._cap, name)

    def grab(self):
        self.counts["grab"] = self.counts.get("grab", 0) + 1
        return self._cap.grab()

    def retrieve(self, *args):
        self.counts["full"] = self.counts.get("full", 0) + 1
        return self._cap.retrieve(*args)

    def read(self, *args):
        self.counts["full"] = self.counts.get("full", 0) + 1
        return self._cap.read(*args)


_REAL_CAPTURE = cv2.VideoCapture


@pytest.fixture
def counting_capture(monkeypatch):
    _CountingCapture.counts = {}
    monkeypatch.setattr(cv2, "VideoCapture", _CountingCapture)
    return _CountingCapture.counts


def _all_frames_bgr(path: Path) -> list[np.ndarray]:
    cap = _REAL_CAPTURE(str(path))
    out = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        out.append(f)
    cap.release()
    return out


def test_max_fps_skips_full_decode(tmp_path, counting_capture):
    video = make_synthetic_video(tmp_path / "v30.mp4", seconds=3.0, fps=30)
    reference = _all_frames_bgr(video)  # 不經過計數器
    total = len(reference)

    frames = list(iter_frames(video, max_fps=10, bgr=True))

    full = counting_capture.get("full", 0)
    print(f"decode counts: total_frames={total} yielded={len(frames)} full_decode={full}")
    assert full == len(frames)  # 只有要用的幀才完整解碼
    assert abs(full - total / 3) <= 1  # max_fps=10 對 30 fps ≈ 三分之一
    assert counting_capture["grab"] >= total  # 其餘只 grab 往前移
    # 幀號與秒數仍照原始影片，影像和完整解碼同一幀一模一樣
    assert [i for i, _, _ in frames[:4]] == [0, 3, 6, 9]
    for idx, t, bgr in frames:
        assert t == pytest.approx(idx / 30.0)
        assert np.array_equal(bgr, reference[idx])


# ---------------------------------------------------------------- session 只增不改

# C1 合約（ROY-618）步驟 1 列的新鍵，順序照合約
CONTRACT_NEW_KEYS = (
    "schema_version", "user_id", "created_at", "keyframes", "set_metrics", "metrics_meta",
    "framing", "set_bounds", "series_ref", "media",
)  # fmt: skip


def _session(extra=None, perf=None):
    rules = load_exercise("bicep_curl", Settings().exercises_dir)
    return build_session(
        session_id="t-0001",
        source={"type": "upload", "path_or_url": "x.mp4", "license": None},
        exercise="bicep_curl",
        model={"pose": "fake_sine", "onnx": None, "threads": 4},
        rules=rules,
        counter_mode="hysteresis",
        rows=[],
        poses_meta=None,
        perf=perf or {"e2e_fps": 30.0, "pose_ms_p50": 1.0, "pose_ms_p95": 2.0},
        extra=extra,
    )


def test_allowed_extra_keys_listed_once():
    assert SESSION_EXTRA_FIELDS == CONTRACT_NEW_KEYS
    assert not set(SESSION_EXTRA_FIELDS) & set(SESSION_FIELDS)
    assert SESSION_PERF_EXTRA_FIELDS == ("pose_ms_total", "count_ms_total")


def test_extra_keys_follow_midterm_ten_in_list_order():
    s = _session(extra={"framing": {"ok": True}, "user_id": "u1"})
    assert tuple(s)[:10] == SESSION_FIELDS
    assert tuple(s)[10:] == ("user_id", "framing")  # 照允許清單的順序，不照傳入順序
    assert s["user_id"] == "u1" and s["framing"] == {"ok": True}
    assert tuple(_session()) == SESSION_FIELDS  # 沒有 extra ⇒ 和期中一樣 10 鍵


def test_extra_key_not_in_allowed_list_is_rejected():
    with pytest.raises(GCError, match="bogus") as ei:
        _session(extra={"bogus": 1})
    print("blocked:", ei.value)
    with pytest.raises(GCError, match="summary"):
        _session(extra={"summary": {}})  # 期中鍵不能從 extra 覆寫


def test_perf_extra_fields_only_when_given():
    base = {"e2e_fps": 30.0, "pose_ms_p50": 1.0, "pose_ms_p95": 2.0}
    assert tuple(_session(perf=base)["perf"]) == SESSION_PERF_FIELDS
    s = _session(perf={**base, "count_ms_total": 5.0, "pose_ms_total": 9.0})
    assert tuple(s["perf"]) == SESSION_PERF_FIELDS + SESSION_PERF_EXTRA_FIELDS
    assert s["perf"]["pose_ms_total"] == 9.0


# ---------------------------------------------------------------- 1. 等價、2. 行為不變、7. 即時

GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "fake_curl_session.json"  # D0 期中基準
SOURCE = {"type": "upload", "path_or_url": "synth13.mp4", "license": None}


@pytest.fixture(scope="module")
def video13(tmp_path_factory) -> Path:
    """和 D0 基準檔同一支：13 秒、30 fps、640×480 的合成影片。"""
    return make_synthetic_video(tmp_path_factory.mktemp("v") / "synth13.mp4", seconds=13.0)


@pytest.fixture
def fake_settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")


@pytest.fixture(scope="module")
def golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def _backend(settings: Settings, fps: float = 30.0):
    """照設定建姿勢後端（ROY-674：GC_POSE_BACKEND，舊變數 GC_POSE_MODEL 有設就以它為準）。"""
    return make_pose_model(settings, fps)


def _processor(settings, observers=(), rep_gates=(), fps: float = 30.0) -> FrameProcessor:
    rules = load_exercise("bicep_curl", settings.exercises_dir)
    return FrameProcessor(
        "bicep_curl", rules, _backend(settings, fps), "hysteresis", observers, rep_gates
    )


def _rep18(row) -> dict:
    """一下的期中 18 欄（基準檔只有這些）。D13 起接在後面的新欄（metrics）先確認位置再拿掉，另外測。"""
    d = row.to_dict() if hasattr(row, "to_dict") else dict(row)
    assert list(d)[18:] == list(REP_ROW_FIELDS[18:])
    return {k: d[k] for k in REP_ROW_FIELDS[:18]}


def _midterm(session: dict) -> dict:
    """這張負責的期中 10 鍵（去 session_id、perf）。別的模組掛上去多出的鍵不比；每一下只比期中 18 欄。"""
    out = {k: session[k] for k in SESSION_FIELDS if k not in ("session_id", "perf")}
    out["reps"] = [_rep18(r) for r in out["reps"]]
    return out


def _registered(settings, session_id: str) -> list:
    """analyze_video 預設掛登記的觀察者（D13 的 SetMetricsObserver 會回填「和第一下比」的 %）；
    逐幀這邊掛同一組，兩邊的 rep row 才比得了。"""
    rules = load_exercise("bicep_curl", settings.exercises_dir)
    ctx = fp.AnalysisContext(
        session_id=session_id, exercise="bicep_curl", rules=rules, counter_mode="hysteresis",
        settings=settings, source=SOURCE,
    )  # fmt: skip
    return fp.load_registered(fp.OBSERVER_REGISTRY, ctx)


def _assert_layout(session: dict) -> None:
    """期中 10 鍵在前、順序不變；後面多出的鍵（觀察者給的）只能是允許清單裡的。"""
    keys = tuple(session)
    assert keys[: len(SESSION_FIELDS)] == SESSION_FIELDS
    assert set(keys[len(SESSION_FIELDS) :]) <= set(SESSION_EXTRA_FIELDS)


def test_frame_by_frame_equals_analyze_video(video13, fake_settings, golden):
    # 兩邊都不掛把關：登記的把關（D2d）退件是它的事，這裡只比核心等不等價
    batch = analyze_video(video13, "bicep_curl", settings=fake_settings, rep_gates=[])

    proc = _processor(fake_settings, observers=_registered(fake_settings, "frame-by-frame"))
    for idx, t, rgb in iter_frames(video13):
        proc.push(rgb, idx, t)
    res = proc.finish(SOURCE, 13.0, session_id="frame-by-frame")

    key = [(r.rep, r.counted, r.t_start, r.t_end, r.flags) for r in res.rows]
    assert len(key) == 5
    assert key == [(r.rep, r.counted, r.t_start, r.t_end, r.flags) for r in batch.rows]
    assert [r.to_dict() for r in res.rows] == [r.to_dict() for r in batch.rows]
    # 和期中程式產的基準檔逐下相同（起訖時間、flags、每個量測值），不是自己比自己
    assert [_rep18(r) for r in res.rows] == golden["reps"]
    assert _midterm(res.session) == golden == _midterm(batch.session)
    assert list(_midterm(batch.session)) == list(golden)  # 鍵的順序也一樣
    _assert_layout(batch.session)


KIMMERLE = (
    "bicep_curl/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4"  # CC BY（SOURCES.md）
)


@pytest.mark.slow
@pytest.mark.parametrize("max_fps", [None, 10.0], ids=["all_frames", "max_fps10"])
def test_real_video_frame_by_frame_equals_analyze_video(
    max_fps, video_path, settings, tmp_path, monkeypatch
):
    """真影片＋MoveNet：逐幀餵 FrameProcessor 和 analyze_video 逐下完全相同。"""
    # 預設已改成 mediapipe（ROY-670），明講 movenet；MediaPipe 版在 tests/vision/test_mediapipe_backend.py
    monkeypatch.setenv("GC_POSE_BACKEND", "movenet")
    video = video_path(KIMMERLE)
    s = dataclasses.replace(settings, runs_dir=tmp_path / "runs")
    reason = _real_video_skip_reason(s)  # 照實際載入的 onnx 判斷；不是 movenet 後端也 skip
    if reason:
        pytest.skip(reason)
    batch = analyze_video(video, "bicep_curl", settings=s, max_fps=max_fps, rep_gates=[])

    fps = probe(video).fps  # 和 analyze_video 建後端時用同一個 fps（平滑會用到）
    proc = _processor(s, observers=_registered(s, "frame-by-frame"), fps=fps)
    n = 0
    for idx, t, rgb in iter_frames(video, max_fps=max_fps):
        proc.push(rgb, idx, t)
        n += 1
    res = proc.finish(batch.session["source"], batch.session["summary"]["duration_sec"])

    print(
        f"real video max_fps={max_fps}: frames={n} reps={[(r.rep, r.counted, r.t_start, r.t_end, r.flags) for r in res.rows]}"
    )
    assert res.session["summary"]["reps_counted"] >= 1  # 不是兩邊都 0 下
    key = [(r.rep, r.counted, r.t_start, r.t_end, r.flags) for r in res.rows]
    assert key == [(r.rep, r.counted, r.t_start, r.t_end, r.flags) for r in batch.rows]
    assert [r.to_dict() for r in res.rows] == [r.to_dict() for r in batch.rows]
    assert _midterm(res.session) == _midterm(batch.session)
    _assert_layout(batch.session)


def test_live_push_gives_each_rep_row_without_finish(fake_settings, golden):
    """即時模式：沒有影片、沒有結尾，只連續 push；每完成一下當幀就拿得到那一下的 RepRow。"""
    proc = _processor(fake_settings)
    blank = np.zeros((480, 640, 3), np.uint8)
    got = []
    for i in range(round(13.0 * 30)):
        out = proc.push(blank, i, i / 30.0)
        assert out.frame_idx == i and out.state in ("TOP", "ATTEMPT", "BOTTOM", "PAUSED")
        if out.rep is not None:
            assert out.event is not None and out.rep.t_end == round(i / 30.0, 3)
            got.append(_rep18(out.rep))
    assert got == golden["reps"]
    assert [_rep18(r) for r in proc.rows] == golden["reps"]


def test_push_after_finish_is_an_error(fake_settings):
    proc = _processor(fake_settings)
    proc.push(np.zeros((48, 64, 3), np.uint8), 0, 0.0)
    proc.finish(SOURCE, 0.1, session_id="x")
    with pytest.raises(GCError, match="finished"):
        proc.push(np.zeros((48, 64, 3), np.uint8), 1, 1 / 30)


def test_core_output_is_not_a_complete_session_yet(video13, fake_settings):
    """分析核心的輸出還不是完整的 Session（PM 12/11 回覆）：只有期中 10 鍵加觀察者給的鍵。

    C1 合約必填的 schema_version、user_id、created_at、keyframes、media 等，
    由存檔那一站補齊後再驗合約；這裡不補、也不拿合約驗。只看核心本身（不掛觀察者）。
    """
    s = analyze_video(
        video13, "bicep_curl", settings=fake_settings, observers=[], rep_gates=[]
    ).session
    assert tuple(s) == SESSION_FIELDS
    assert not set(s) & set(SESSION_EXTRA_FIELDS)  # 合約要的新鍵一個都還沒有


def test_analyze_video_perf_has_pose_and_count_totals(video13, fake_settings):
    s = analyze_video(video13, "bicep_curl", settings=fake_settings).session
    _assert_layout(s)
    assert tuple(s["perf"]) == SESSION_PERF_FIELDS + SESSION_PERF_EXTRA_FIELDS
    assert all(isinstance(v, float) and v > 0 for v in s["perf"].values())


# ---------------------------------------------------------------- 4. 觀察者、6. 已知會被擋


class RecordingObserver:
    """假的觀察者：記下收到幾次 on_frame／on_rep，finish 回固定的 session 鍵。"""

    def __init__(self, result=None):
        self.frames: list[int] = []
        self.reps: list[tuple[int, int]] = []
        self.result = {"framing": {"ok": True, "hint_code": None}} if result is None else result

    def on_frame(self, rgb, out):
        assert rgb.shape == (480, 640, 3)
        self.frames.append(out.frame_idx)

    def on_rep(self, event, row):
        assert event.rep_index == row.rep
        assert row.t_end <= self.frames[-1] / 30.0 + 1e-6  # 那一幀的 on_frame 先到
        self.reps.append((row.rep, row.counted))

    def finish(self):
        return self.result


def test_observer_gets_every_frame_every_rep_and_finish_keys(video13, fake_settings):
    obs = RecordingObserver()
    res = analyze_video(
        video13, "bicep_curl", settings=fake_settings, observers=[obs], rep_gates=[]
    )  # 只測觀察者掛點；登記的把關（D2d）會多出 set_bounds、也可能退件
    assert obs.frames == list(range(390))  # 每幀一次 on_frame
    assert obs.reps == [(i, True) for i in range(1, 6)]  # 每下一次 on_rep
    s = json.loads(res.json_path.read_text(encoding="utf-8"))
    assert tuple(s)[:10] == SESSION_FIELDS and tuple(s)[10:] == ("framing",)
    assert s["framing"] == {"ok": True, "hint_code": None}


def test_user_id_goes_into_session(video13, fake_settings):
    s = analyze_video(video13, "bicep_curl", settings=fake_settings, user_id="u-001").session
    _assert_layout(s)
    assert "user_id" in tuple(s)[10:] and s["user_id"] == "u-001"


def test_observer_can_set_media(fake_settings):
    media = {"video_url": "https://example.invalid/v.mp4", "expires_at": "2026-12-12T00:00:00Z"}
    proc = _processor(fake_settings, observers=[RecordingObserver({"media": media})])
    _run_live(proc)
    s = proc.finish(SOURCE, 2.0, session_id="x").session
    assert tuple(s)[10:] == ("media",) and s["media"] == media


def _run_live(proc, n=60):
    blank = np.zeros((480, 640, 3), np.uint8)
    for i in range(n):
        proc.push(blank, i, i / 30.0)


def test_observer_key_not_in_allowed_list_is_blocked(fake_settings):
    proc = _processor(fake_settings, observers=[RecordingObserver({"bogus_key": 1})])
    _run_live(proc)
    with pytest.raises(GCError, match="bogus_key") as ei:
        proc.finish(SOURCE, 2.0, session_id="x")
    print("blocked:", ei.value)
    assert "RecordingObserver" in str(ei.value)


def test_observer_base64_image_is_blocked(fake_settings):
    leak = {"keyframes": [{"id": "rep1_bottom", "ref": "data:image/jpeg;base64,/9j/4AAQSkZJRg=="}]}
    proc = _processor(fake_settings, observers=[RecordingObserver(leak)])
    _run_live(proc)
    with pytest.raises(GCError, match="base64") as ei:
        proc.finish(SOURCE, 2.0, session_id="x")
    print("blocked:", ei.value)
    assert "$.keyframes[0].ref" in str(ei.value)


def test_two_observers_same_key_is_blocked(fake_settings):
    proc = _processor(fake_settings, observers=[RecordingObserver(), RecordingObserver()])
    _run_live(proc)
    with pytest.raises(GCError, match="framing"):
        proc.finish(SOURCE, 2.0, session_id="x")


# ---------------------------------------------------------------- 5. 每下把關


class RejectSecondRep:
    """假的把關：把第 2 下退掉；記下每下收到的 ctx。"""

    def __init__(self):
        self.seen = []

    def review(self, event, ctx):
        self.seen.append((event.rep_index, ctx.view, len(ctx.rows)))
        if event.rep_index == 2:
            return False, "outside_set"
        return True, None


def test_rep_gate_rejects_second_rep(video13, fake_settings):
    gate = RejectSecondRep()
    res = analyze_video(video13, "bicep_curl", settings=fake_settings, rep_gates=[gate])
    assert gate.seen == [(i, "34", i - 1) for i in range(1, 6)]  # 組數據列之前呼叫
    rep2 = res.rows[1].to_dict()
    assert rep2["counted"] is False and rep2["reject_reason"] == "outside_set"
    assert rep2["flags"][0] == "outside_set"  # 和期中被退的下一樣：原因排在 flags 第一個
    assert [r.counted for r in res.rows] == [True, False, True, True, True]
    assert res.session["summary"]["reps_counted"] == 4  # 少 1
    assert res.session["summary"]["reps_rejected"] == 1
    # 其他下和沒有把關時完全一樣
    plain = analyze_video(video13, "bicep_curl", settings=fake_settings, rep_gates=[]).rows
    for a, b in zip(res.rows, plain, strict=True):
        if a.rep != 2:
            assert a.to_dict() == b.to_dict()


def test_rep_gate_cannot_reject_without_reason(fake_settings):
    class Silent:
        def review(self, event, ctx):
            return False, None

    proc = _processor(fake_settings, rep_gates=[Silent()])
    with pytest.raises(GCError, match="reject_reason"):
        for i in range(round(4.0 * 30)):
            proc.push(np.zeros((480, 640, 3), np.uint8), i, i / 30.0)


# ---------------------------------------------------------------- 預先登記（模組存在才載入）

PLUGIN_SRC = '''
class Obs:
    def __init__(self, ctx):
        self.ctx = ctx
        self.n = 0
    def on_frame(self, rgb, out):
        self.n += 1
    def on_rep(self, event, row):
        pass
    def finish(self):
        return {"series_ref": f"series/{self.ctx.session_id}.json", "set_metrics": {"n": self.n}}


class Gate(Obs):
    """把關兼觀察者：只會被掛一次。"""
    def review(self, event, ctx):
        return (event.rep_index != 5, "after_set_end")
    def finish(self):
        return {"set_bounds": {"t_start": 1.3, "t_end": 8.9, "method": "test", "basis": "proposed"},
                "framing": {"frames_seen": self.n}}
'''


@pytest.fixture
def plugin_mod(tmp_path, monkeypatch):
    (tmp_path / "gc_test_plugin.py").write_text(PLUGIN_SRC, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    return "gc_test_plugin"


def test_registry_lists_later_tickets():
    """登記清單是這張定的；各模組在不在由各自的票負責（存在就載入，見下一條）。"""
    assert fp.OBSERVER_REGISTRY == (
        "groundedcoach.vision.keyframes:KeyframeObserver",
        "groundedcoach.analysis.series:SeriesObserver",
        "groundedcoach.counting.set_metrics:SetMetricsObserver",
        "groundedcoach.vision.framing:FramingObserver",
    )
    assert fp.GATE_REGISTRY == ("groundedcoach.counting.set_bounds:SetBoundary",)


def test_registry_loads_only_existing_modules(plugin_mod):
    ctx = fp.AnalysisContext(session_id="s1", exercise="bicep_curl", rules=None, counter_mode="x")
    got = fp.load_registered(
        (f"{plugin_mod}:Obs", "gc_no_such_module:Obs", "groundedcoach.no_such_pkg.mod:Obs"), ctx
    )
    assert len(got) == 1 and got[0].ctx is ctx
    with pytest.raises(GCError, match="NoSuchClass"):
        fp.load_registered((f"{plugin_mod}:NoSuchClass",), ctx)


def test_analyze_video_uses_registered_plugins_by_default(
    video13, fake_settings, plugin_mod, monkeypatch
):
    monkeypatch.setattr(fp, "OBSERVER_REGISTRY", (f"{plugin_mod}:Obs",))
    monkeypatch.setattr(fp, "GATE_REGISTRY", (f"{plugin_mod}:Gate",))
    s = analyze_video(video13, "bicep_curl", settings=fake_settings).session
    assert tuple(s)[10:] == ("set_metrics", "framing", "set_bounds", "series_ref")
    assert s["series_ref"] == f"series/{s['session_id']}.json"
    assert s["set_metrics"] == {"n": 390}
    assert s["framing"] == {"frames_seen": 390}  # 把關兼觀察者只掛一次
    assert [r["counted"] for r in s["reps"]] == [True, True, True, True, False]
    # 明確傳 [] ⇒ 不掛登記的
    s0 = analyze_video(video13, "bicep_curl", settings=fake_settings, observers=[], rep_gates=[])
    assert tuple(s0.session) == SESSION_FIELDS


# ---------------------------------------------------------------- 和 C1 合約（ROY-618）對一次

CONTRACT_SESSION = REPO_ROOT / "contracts" / "schema" / "session.schema.json"


def _resolve(node: dict, root: dict) -> dict:
    """跟著 "#/$defs/..." 的 $ref 走到實際的 schema。"""
    while "$ref" in node:
        ref = node["$ref"]
        assert ref.startswith("#/"), ref
        node = root
        for part in ref[2:].split("/"):
            node = node[part]
    return node


def test_allowed_keys_match_contract_session_schema():
    root = json.loads(CONTRACT_SESSION.read_text(encoding="utf-8"))
    session = _resolve(root.get("$defs", {}).get("Session", root), root)
    props = session["properties"]
    assert list(props)[: len(SESSION_FIELDS)] == list(SESSION_FIELDS)
    assert set(props) - set(SESSION_FIELDS) == set(SESSION_EXTRA_FIELDS)
    perf = _resolve(props["perf"], root)
    assert set(SESSION_PERF_FIELDS) | set(SESSION_PERF_EXTRA_FIELDS) <= set(perf["properties"])
    media = _resolve(props["media"], root)
    assert tuple(media["properties"]) == SESSION_MEDIA_FIELDS  # 存檔那一站照這兩欄補


# ---------------------------------------------------------------- 動作外掛和規則檔同一個資料夾（D2c）


def test_plugins_come_from_settings_exercises_dir(video13, tmp_path, monkeypatch, golden):
    """settings.exercises_dir 指到別的資料夾時，特徵外掛也要從那裡載（不靠 GC_EXERCISES_DIR）。"""
    import shutil

    ex_dir = tmp_path / "exercises"
    shutil.copytree(Settings().exercises_dir / "bicep_curl", ex_dir / "bicep_curl")
    monkeypatch.setenv("GC_EXERCISES_DIR", str(tmp_path / "no_such_dir"))
    s = Settings(
        data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake", exercises_dir=ex_dir
    )
    res = analyze_video(video13, "bicep_curl", settings=s, rep_gates=[])
    assert [_rep18(r) for r in res.rows] == golden["reps"]


# 存檔那一站要補的（PM 12/11 回覆：分析核心不補）。值是合約允許的最小值，只為了驗核心自己產的部分
PERSIST_FILLS = {
    "schema_version": "1.0",
    "user_id": "u-test",
    "created_at": "2026-12-11T00:00:00Z",
    "keyframes": [],
    "set_metrics": {},
    "metrics_meta": [],
    "framing": None,
    "set_bounds": None,
    "series_ref": None,
    "media": {"video_url": None, "expires_at": None},
}
REP_FILLS = {"metrics": {}, "rule_checks": []}  # 每下的指標（D13）與規則檢查（D2d 步驟 2）


def test_core_output_fits_contract_once_persist_fills_the_rest(video13, fake_settings):
    """核心產的部分（期中 10 鍵、perf 5 欄、source.type=upload、每下 18 欄）都合合約；
    缺的只有存檔那一站補的頂層鍵與每下的 metrics／rule_checks。"""
    import jsonschema

    s = analyze_video(
        video13, "bicep_curl", settings=fake_settings, observers=[], rep_gates=[]
    ).session  # 只驗核心本身；觀察者給的鍵由各自的票驗
    root = json.loads(CONTRACT_SESSION.read_text(encoding="utf-8"))
    v = jsonschema.Draft202012Validator(root)
    missing = {e.message for e in v.iter_errors(s) if not e.absolute_path}
    assert missing == {f"'{k}' is a required property" for k in SESSION_EXTRA_FIELDS}

    filled = {**s, **PERSIST_FILLS, "reps": [{**r, **REP_FILLS} for r in s["reps"]]}
    errors = [f"{list(e.absolute_path)}: {e.message}" for e in v.iter_errors(filled)]
    assert errors == []
