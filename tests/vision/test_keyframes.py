"""D2a3 關鍵幀（ROY-656）：每一下挑 bottom／mid／top 存成 JPEG，session 只放相對路徑參照。

觀察者的測試用期中真的 RepCounter 推進狀態（和 FrameProcessor 同一份計次），
影格是合成圖：每幀把 frame_idx 編進兩塊灰階方塊，讀回 JPEG 就能核對存的是哪一幀。
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tracemalloc
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from groundedcoach import contracts
from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.session import assert_no_image, write_session
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.errors import GCError
from groundedcoach.vision.keyframes import KeyframeObserver, check_keyframes, purge

SYNTH = REPO_ROOT / "tests" / "fixtures" / "counting" / "synth.py"
FPS = 30


def _curl_sequence():
    spec = importlib.util.spec_from_file_location("_kf_synth", SYNTH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.curl_sequence


def synth_values(reps: int = 5) -> list[tuple[float, float | None]]:
    """5 下彎舉：前後各停 1 秒在 170 度，每下 2 秒、最低 40 度（和 FakeSinePose 同一份序列）。"""
    return _curl_sequence()(reps, FPS, 40.0, 170.0, 2.0)


def frame_image(idx: int, w: int = 640, h: int = 480) -> np.ndarray:
    """RGB 影格：左半＝(idx % 64)*4、右半＝(idx // 64)*8，JPEG 之後讀得回 idx（最多 2047）。"""
    img = np.zeros((h, w, 3), np.uint8)
    img[:, : w // 2] = (idx % 64) * 4
    img[:, w // 2 :] = (idx // 64) * 8
    return img


def decode_idx(jpeg: Path) -> int:
    img = cv2.imread(str(jpeg), cv2.IMREAD_GRAYSCALE)
    h, w = img.shape
    left = float(img[h // 4 : 3 * h // 4, w // 8 : 3 * w // 8].mean())
    right = float(img[h // 4 : 3 * h // 4, 5 * w // 8 : 7 * w // 8].mean())
    return round(right / 8) * 64 + round(left / 4)


def drive(
    obs, values, *, w: int = 640, h: int = 480, image=frame_image, events: list | None = None
) -> dict:
    """照 FrameProcessor 的順序餵觀察者：每幀 on_frame，這一幀剛完成一下就接著 on_rep。"""
    rules = load_exercise("bicep_curl", EXERCISES_DIR)
    counter = RepCounter(rules)
    for idx, (t, v) in enumerate(values):
        ev = counter.update(t, v, "left", {})
        row = SimpleNamespace(rep=ev.rep_index, counted=ev.counted) if ev else None
        out = SimpleNamespace(
            frame_idx=idx, t_sec=t, value=v, state=counter.state, rep=row, event=ev
        )
        obs.on_frame(image(idx, w, h), out)
        if ev is not None:
            obs.on_rep(ev, row)
            if events is not None:
                events.append(ev)
    return obs.finish()


def concentric_mid(vals: list, start: int, bottom: int) -> int:
    """出力段在極值之前（彎舉）：開始到 bottom 之間，計次值最接近兩端中間值的那一幀（同樣近取最早）。"""
    target = (vals[start] + vals[bottom]) / 2
    return min(range(start, bottom), key=lambda i: (abs(vals[i] - target), i))


@pytest.fixture
def runs(tmp_path) -> Path:
    return tmp_path / "runs"


def test_five_reps_give_three_real_jpegs_each(runs):
    seq, events = synth_values(), []
    obs = KeyframeObserver("s1", runs, "bottom_mid_top", concentric="decreasing")  # 彎舉
    got = drive(obs, seq, events=events)

    assert list(got) == ["keyframes"]
    kfs = got["keyframes"]
    assert len(kfs) == 15
    vals = [v for _, v in seq]
    for k, ev in zip(range(1, 6), events, strict=True):
        mine = [kf for kf in kfs if kf["rep"] == k]
        assert [kf["role"] for kf in mine] == ["bottom", "mid", "top"]
        # 第 k 下：計次視窗從肘角剛離開 150 度那一幀開始（第 60k-23 幀，153 度）；
        # 最低點在第 60k 幀（40 度）；回到 150 度以上第 3 幀（遲滯 min_frames=3）是第 60k+25 幀。
        # mid＝彎起那段（開始→最低點）中間值最近的一幀：第 60k-14 幀，還在 TOP 狀態（預錄）
        start = round(ev.t_start * FPS)
        assert start == 60 * k - 23
        assert [kf["frame_idx"] for kf in mine] == [60 * k, 60 * k - 14, 60 * k + 25]
        assert mine[1]["frame_idx"] == concentric_mid(vals, start, 60 * k)
    for kf in kfs:
        assert kf["id"] == f"rep{kf['rep']}_{kf['role']}"
        assert kf["ref"] == f"keyframes/s1/{kf['id']}.jpg"
        assert kf["t_sec"] == pytest.approx(kf["frame_idx"] / FPS, abs=1e-3)
        path = runs / kf["ref"]
        assert path.is_file()
        data = path.read_bytes()
        assert data[:3] == b"\xff\xd8\xff"  # JPEG
        assert kf["sha256"] == hashlib.sha256(data).hexdigest()
        assert (kf["w"], kf["h"]) == (640, 480)
        assert decode_idx(path) == kf["frame_idx"]  # 存的就是那一幀


def noise_image(idx: int, w: int, h: int) -> np.ndarray:
    """最難壓的畫面：每幀不同的雜訊（JPEG 品質 80 時 768×768 約 385 KB）。"""
    return np.random.default_rng(idx).integers(0, 256, (h, w, 3), dtype=np.uint8)


def assert_image_limits(runs: Path, kfs: list[dict], max_side: int) -> None:
    """逐張讀檔核對：JPEG、長邊 ≤ max_side、短邊 ≥ 256、200 KB 以下，清單的 w、h 對得上。"""
    assert kfs
    for kf in kfs:
        path = runs / kf["ref"]
        data = path.read_bytes()
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        h, w = img.shape[:2]
        print(f"{kf['id']}: {w}x{h} {len(data) / 1024:.1f}KB")
        assert data[:3] == b"\xff\xd8\xff", kf["id"]
        assert (kf["w"], kf["h"]) == (w, h), kf["id"]
        assert max(w, h) <= max_side, kf["id"]
        assert min(w, h) >= 256, kf["id"]
        assert len(data) <= 200 * 1024, kf["id"]


@pytest.mark.parametrize(
    ("w", "h", "max_side", "want"),
    [
        (1920, 1080, None, (768, 432)),  # 橫拍 1080p：長邊縮到預設 768
        (1080, 1920, None, (432, 768)),  # 直拍
        (640, 480, None, (640, 480)),  # 已經夠小：不放大
        (320, 180, None, (455, 256)),  # 太小：放大到短邊 256
        (1920, 1080, "512", (512, 288)),  # GC_KEYFRAME_MAX_SIDE 改小
    ],
)
def test_every_image_respects_size_limits(runs, monkeypatch, w, h, max_side, want):
    if max_side is None:
        monkeypatch.delenv("GC_KEYFRAME_MAX_SIDE", raising=False)
    else:
        monkeypatch.setenv("GC_KEYFRAME_MAX_SIDE", max_side)
    got = drive(KeyframeObserver("s1", runs, "bottom_mid_top"), synth_values(2), w=w, h=h)
    kfs = got["keyframes"]
    assert len(kfs) == 6
    assert {(kf["w"], kf["h"]) for kf in kfs} == {want}
    assert_image_limits(runs, kfs, int(max_side or 768))


def test_hard_to_compress_frames_still_fit_200kb(runs, monkeypatch):
    monkeypatch.delenv("GC_KEYFRAME_MAX_SIDE", raising=False)
    got = drive(KeyframeObserver("s1", runs), synth_values(1), w=1080, h=1080, image=noise_image)
    assert len(got["keyframes"]) == 3
    assert_image_limits(runs, got["keyframes"], 768)


@pytest.mark.parametrize("bad", ["255", "1569", "big", ""])
def test_max_side_out_of_range_is_rejected(runs, monkeypatch, bad):
    monkeypatch.setenv("GC_KEYFRAME_MAX_SIDE", bad)
    if bad == "":  # 空字串＝沒設，用預設
        assert KeyframeObserver("s1", runs).max_side == 768
        return
    with pytest.raises(GCError, match="GC_KEYFRAME_MAX_SIDE"):
        KeyframeObserver("s1", runs)


def test_colors_stay_rgb(runs):
    """影格是 RGB；寫出的 JPEG 讀回來紅色還在紅色通道（cv2 編碼要先轉 BGR）。"""

    def red(idx, w, h):
        img = np.zeros((h, w, 3), np.uint8)
        img[..., 0] = 220
        return img

    got = drive(KeyframeObserver("s1", runs), synth_values(1), image=red)
    b, g, r = cv2.imread(str(runs / got["keyframes"][0]["ref"])).reshape(-1, 3).mean(axis=0)
    assert r > 200 and g < 30 and b < 30


@pytest.mark.parametrize(
    ("strategy", "roles"),
    [("bottom", ["bottom"]), ("bottom_mid", ["bottom", "mid"]),
     ("bottom_mid_top", ["bottom", "mid", "top"]), (None, ["bottom", "mid", "top"])],
)  # fmt: skip
def test_strategy_env_picks_one_two_or_three_per_rep(runs, monkeypatch, strategy, roles):
    if strategy is None:
        monkeypatch.delenv("GC_KEYFRAME_STRATEGY", raising=False)  # 預設 bottom_mid_top
    else:
        monkeypatch.setenv("GC_KEYFRAME_STRATEGY", strategy)
    kfs = drive(KeyframeObserver("s1", runs), synth_values())["keyframes"]
    assert len(kfs) == 5 * len(roles)
    for k in range(1, 6):
        assert [kf["role"] for kf in kfs if kf["rep"] == k] == roles
    assert sorted(p.name for p in (runs / "keyframes" / "s1").iterdir()) == sorted(
        f"rep{k}_{r}.jpg" for k in range(1, 6) for r in roles
    )


@pytest.mark.parametrize("bad", ["top", "mid_bottom", "bottom_bottom", "all", "bottom,mid"])
def test_unknown_strategy_is_rejected(runs, bad):
    with pytest.raises(GCError, match="GC_KEYFRAME_STRATEGY"):
        KeyframeObserver("s1", runs, bad)


def test_rejected_reps_get_no_keyframes(runs):
    """第 2 下只彎到 100 度（partial_range，沒算進去）：不存圖，其他下照常、編號照 rep。"""
    seq = synth_values(3)
    vals = [v for _, v in seq]
    for i in range(90, 150):  # 第 2 下（第 90–149 幀）
        vals[i] = max(vals[i], 100.0)
    kfs = drive(KeyframeObserver("s1", runs), [(t, v) for (t, _), v in zip(seq, vals, strict=True)])
    kfs = kfs["keyframes"]
    assert sorted({kf["rep"] for kf in kfs}) == [1, 3]
    assert len(kfs) == 6
    assert not list((runs / "keyframes" / "s1").glob("rep2_*"))


def test_built_from_analysis_context(runs, monkeypatch):
    """核心的預先登記用 `KeyframeObserver(ctx)` 建：session_id、settings.runs_dir 從 ctx 拿。"""
    monkeypatch.setenv("GC_KEYFRAME_STRATEGY", "bottom_mid")
    rules = load_exercise("bicep_curl", EXERCISES_DIR)
    ctx = SimpleNamespace(
        session_id="ctx-1", exercise="bicep_curl", rules=rules, counter_mode="hysteresis",
        fps=30.0, settings=SimpleNamespace(runs_dir=runs), source=None,
    )  # fmt: skip
    obs = KeyframeObserver(ctx)
    assert (obs.session_id, obs.runs_dir, obs.roles) == ("ctx-1", runs, ("bottom", "mid"))
    kfs = drive(obs, synth_values(1))["keyframes"]
    assert [kf["ref"] for kf in kfs] == [
        "keyframes/ctx-1/rep1_bottom.jpg",
        "keyframes/ctx-1/rep1_mid.jpg",
    ]


@pytest.mark.parametrize(("exercise", "mid_offset"), [("bicep_curl", -14), ("squat", 14)])
def test_mid_is_the_middle_of_the_lifting_phase(runs, exercise, mid_offset):
    """mid＝出力段的中點（審查 r1 必修 1），出力段照 rep_metrics.split_at_turn 同一條規則判斷。

    彎舉（down_then_up、CONCENTRIC=decreasing）出力在最低點之前：肘角還在變小＝彎起中。
    深蹲（down_then_up、increasing）出力在最低點之後：膝角在變大＝起身中，維持原本的挑法。
    兩個動作的計次方向相同，值序列都用彎舉的合成序列，只換 ctx.exercise（動作外掛）。
    """
    rules = load_exercise("bicep_curl", EXERCISES_DIR)
    ctx = SimpleNamespace(
        session_id="s1", exercise=exercise, rules=rules, counter_mode="hysteresis",
        fps=30.0, settings=SimpleNamespace(runs_dir=runs), source=None,
    )  # fmt: skip
    seq, events = synth_values(3), []
    kfs = drive(KeyframeObserver(ctx), seq, events=events)["keyframes"]
    vals = [v for _, v in seq]
    for k, ev in enumerate(events, 1):
        mid = next(kf for kf in kfs if kf["rep"] == k and kf["role"] == "mid")
        i, bottom, start = mid["frame_idx"], 60 * k, round(ev.t_start * FPS)
        print(f"{exercise} rep{k}: start={start} bottom={bottom} mid={i} value={vals[i]:.1f}")
        assert decode_idx(runs / mid["ref"]) == i
        assert i == 60 * k + mid_offset
        if exercise == "bicep_curl":
            assert start <= i < bottom and vals[i - 1] > vals[i] > vals[i + 1]
            assert i == concentric_mid(vals, start, bottom)
        else:
            assert bottom < i and vals[i - 1] < vals[i] < vals[i + 1]


def test_up_then_down_takes_the_maximum_as_bottom(runs):
    """先上後下的動作（ROY-679）：計次值的極值是最大值。"""
    rules = load_exercise("bicep_curl", EXERCISES_DIR)
    flipped = dict(
        rules.counter, direction="up_then_down", enter_threshold=-70, exit_threshold=-150
    )
    rules = SimpleNamespace(**{**vars(rules), "counter": flipped})
    obs = KeyframeObserver("s1", runs, "bottom", direction="up_then_down")
    counter = RepCounter(rules)
    for idx, (t, v) in enumerate(synth_values(2)):
        v = -v  # 值整個翻過來：最「低」點變成最大值
        ev = counter.update(t, v, "left", {})
        row = SimpleNamespace(rep=ev.rep_index, counted=ev.counted) if ev else None
        out = SimpleNamespace(frame_idx=idx, t_sec=t, value=v, state=counter.state, rep=row)
        obs.on_frame(frame_image(idx), out)
        if ev is not None:
            obs.on_rep(ev, row)
    assert [kf["frame_idx"] for kf in obs.finish()["keyframes"]] == [60, 120]


def test_bad_session_id_is_rejected(runs):
    for bad in ["", "../x", "a/b", "a\\b", ".hidden", "x\x00y"]:
        with pytest.raises(GCError, match="session_id"):
            KeyframeObserver(bad, runs)


# ---- 無影像守門（先紅後綠：壞的被擋、正常流程過）----


def _session_with(kfs: list[dict]) -> dict:
    return {"session_id": "s1", "keyframes": kfs}


def test_normal_flow_passes_assert_no_image(runs):
    kfs = drive(KeyframeObserver("s1", runs), synth_values(2))["keyframes"]
    assert_no_image(_session_with(kfs))
    path = write_session(_session_with(kfs), runs)
    assert path.is_file()


def test_base64_image_in_session_is_blocked_on_write(runs):
    kfs = drive(KeyframeObserver("s1", runs), synth_values(1))["keyframes"]
    b64 = base64.b64encode((runs / kfs[0]["ref"]).read_bytes()).decode()
    short = [dict(kfs[0], ref="data:image/jpeg;base64," + b64[:200])]  # 資料網址
    with pytest.raises(GCError, match="base64 image data not allowed") as e1:
        write_session(_session_with(short), runs)
    whole = [dict(kfs[0], ref=b64)]  # 整張圖（/9j/ 開頭、超過 2000 字）
    with pytest.raises(GCError, match="image data") as e2:
        write_session(_session_with(whole), runs)
    print(f"blocked: {e1.value}\nblocked: {e2.value}")
    assert not (runs / "sessions" / "s1.json").exists()


@pytest.mark.parametrize(
    "ref",
    ["/srv/gc/runs/keyframes/s1/rep1_bottom.jpg", "C:\\runs\\rep1_bottom.jpg",
     "~/runs/rep1_bottom.jpg", "file:///tmp/rep1_bottom.jpg", "keyframes/../../etc/passwd",
     "keyframes/s1/..", "data:image/jpeg;base64,/9j/4AAQ"],
)  # fmt: skip
def test_keyframe_ref_must_be_relative(runs, ref):
    kfs = drive(KeyframeObserver("s1", runs), synth_values(1))["keyframes"]
    check_keyframes(kfs)  # 正常的過
    with pytest.raises(GCError, match="keyframes\\[0\\]") as e:
        check_keyframes([dict(kfs[0], ref=ref)])
    print(f"blocked: {e.value}")


def test_finish_guards_its_own_output(runs):
    obs = KeyframeObserver("s1", runs)
    drive(obs, synth_values(1))
    obs._keyframes[0]["ref"] = str((runs / obs._keyframes[0]["ref"]).resolve())  # 被改成絕對路徑
    with pytest.raises(GCError, match="relative"):
        obs.finish()


# ---- purge ----


def test_purge_deletes_one_sessions_images_and_counts(runs):
    drive(KeyframeObserver("s1", runs), synth_values(2))
    drive(KeyframeObserver("s2", runs), synth_values(1))
    assert purge("s1", runs) == 6
    assert not (runs / "keyframes" / "s1").exists()
    assert len(list((runs / "keyframes" / "s2").iterdir())) == 3  # 別場不動
    assert purge("s1", runs) == 0  # 再清一次：沒東西


def test_purge_reads_gc_runs_dir(runs, monkeypatch):
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    drive(KeyframeObserver("s1"), synth_values(1))
    assert purge("s1") == 3


@pytest.mark.parametrize("bad", ["../sessions", "..", "/etc", "a/../../x", "", ".", "x\\..\\y"])
def test_purge_refuses_paths_outside_the_keyframe_folder(runs, bad):
    outside = runs / "sessions"
    outside.mkdir(parents=True)
    (outside / "keep.json").write_text("{}")
    with pytest.raises(GCError):
        purge(bad, runs)
    assert (outside / "keep.json").is_file()


def test_purge_refuses_a_symlink_that_points_outside(runs, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "rep1_bottom.jpg").write_bytes(b"\xff\xd8\xff not ours")
    (runs / "keyframes").mkdir(parents=True)
    (runs / "keyframes" / "evil").symlink_to(outside, target_is_directory=True)
    with pytest.raises(GCError, match="outside"):
        purge("evil", runs)
    assert (outside / "rep1_bottom.jpg").is_file()


def test_purge_leaves_files_it_did_not_write(runs):
    drive(KeyframeObserver("s1", runs), synth_values(1))
    other = runs / "keyframes" / "s1" / "notes.txt"
    other.write_text("not a keyframe")
    assert purge("s1", runs) == 3
    assert other.is_file()


# ---- 端到端：gc analyze 合成影片（ROY-684 的逐幀核心預設掛上 KeyframeObserver）----


def run_analyze(video: Path, runs: Path, **env_extra: str) -> dict:
    """`GC_POSE_BACKEND=fake gc analyze <影片> --exercise bicep_curl --json`。"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GC_")}
    env.pop("OPENROUTER_API_KEY", None)
    env.update(
        GC_POSE_BACKEND="fake", GC_RUNS_DIR=str(runs), GC_ENV_FILE="/nonexistent", **env_extra
    )
    cmd = [sys.executable, "-m", "groundedcoach.cli", "analyze", str(video),
           "--exercise", "bicep_curl", "--json"]  # fmt: skip
    r = subprocess.run(cmd, env=env, cwd=REPO_ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


# 合約 C1 目前的版號（ROY-727 起 1.1）：照匯出檔的 const，合約改版不用再改這裡
SESSION_SCHEMA_VERSION = json.loads(
    (REPO_ROOT / "contracts" / "schema" / "session.schema.json").read_text(encoding="utf-8")
)["$defs"]["Session"]["properties"]["schema_version"]["const"]


def completed_for_contract(session: dict) -> dict:
    """分析核心只出期中 10 鍵＋觀察者的鍵（ROY-684）；其他票負責的必填鍵
    （存檔站補的 schema_version、created_at、media，D13 的指標，D2d 的 rule_checks 等）
    還沒有時填中性值，才能驗整份 Session。已經有的鍵（含這張的 keyframes）原樣，不覆蓋。
    """
    s = json.loads(json.dumps(session))
    for k, v in {
        "schema_version": SESSION_SCHEMA_VERSION, "user_id": "demo", "created_at": "2026-12-11T00:00:00Z",
        "set_metrics": {}, "metrics_meta": [], "framing": None, "set_bounds": None,
        "series_ref": None, "media": {"video_url": None, "expires_at": None},
    }.items():  # fmt: skip
        s.setdefault(k, v)
    for r in s["reps"]:
        r.setdefault("metrics", {})
        r.setdefault("rule_checks", [])
    return s


def contract_check(path: Path) -> subprocess.CompletedProcess:
    """票上的驗收指令：`uv run python scripts/contract_check.py --schema session <session 檔>`。"""
    cmd = [sys.executable, str(REPO_ROOT / "scripts" / "contract_check.py"),
           "--schema", "session", str(path)]  # fmt: skip
    env = {k: v for k, v in os.environ.items() if k != "GC_CONTRACTS_DIR"}
    return subprocess.run(cmd, env=env, cwd=REPO_ROOT, capture_output=True, text=True, timeout=60)


@pytest.fixture(scope="module")
def video(tmp_path_factory) -> Path:
    from tests.test_pipeline import make_synthetic_video

    return make_synthetic_video(tmp_path_factory.mktemp("kf") / "synth13.mp4", seconds=13.0)


def test_gc_analyze_writes_15_keyframes_and_is_reproducible(video, tmp_path):
    runs = [tmp_path / "run1", tmp_path / "run2"]
    sessions = [run_analyze(video, r) for r in runs]
    for s, r in zip(sessions, runs, strict=True):
        kfs = s["keyframes"]
        counted = [row["rep"] for row in s["reps"] if row["counted"]]
        assert len(counted) == 5
        assert len(kfs) == 15
        for k in counted:
            assert [kf["role"] for kf in kfs if kf["rep"] == k] == ["bottom", "mid", "top"]
        assert "keyframe" not in json.dumps(s["reps"])  # RepRow 裡不放
        for kf in kfs:
            assert kf["ref"] == f"keyframes/{s['session_id']}/{kf['id']}.jpg"
            data = (r / kf["ref"]).read_bytes()
            assert hashlib.sha256(data).hexdigest() == kf["sha256"]
        assert_image_limits(r, kfs, 768)
        assert_no_image(s)
        assert contracts.validate("keyframe[]", kfs) == []  # 只驗這張產生的清單，不用補別的鍵
        saved = json.loads((r / "sessions" / f"{s['session_id']}.json").read_text("utf-8"))
        assert saved["keyframes"] == kfs
    a, b = ([(kf["id"], kf["sha256"]) for kf in s["keyframes"]] for s in sessions)
    for (kid, h1), (_, h2) in zip(a, b, strict=True):
        print(f"{kid} {h1} {h2}")
    assert a == b  # 同一支影片跑兩次，每張圖的 sha256 相同


@pytest.mark.parametrize(("strategy", "per_rep"), [("bottom", 1), ("bottom_mid", 2),
                                                   ("bottom_mid_top", 3)])  # fmt: skip
def test_gc_analyze_strategies_pass_the_session_contract(video, tmp_path, strategy, per_rep):
    s = run_analyze(video, tmp_path / "runs", GC_KEYFRAME_STRATEGY=strategy)
    assert len(s["keyframes"]) == 5 * per_rep
    good = tmp_path / "session.json"
    good.write_text(json.dumps(completed_for_contract(s)), encoding="utf-8")
    r = contract_check(good)
    print(r.stdout)
    assert r.returncode == 0, r.stdout + r.stderr
    bad = completed_for_contract(s)
    bad["keyframes"][0]["ref"] = "/srv/gc/runs/" + bad["keyframes"][0]["ref"]
    bad_path = tmp_path / "session_absref.json"
    bad_path.write_text(json.dumps(bad), encoding="utf-8")
    r = contract_check(bad_path)
    print(r.stdout)
    assert r.returncode == 1
    assert "$.keyframes[0].ref" in r.stdout


# ---- 慢的一下、記憶體上限、重跑、呼叫順序（code review 補）----


def _slow_rep_values(fps: int) -> list[tuple[float, float | None]]:
    """一下 8 秒（max_rep_sec 的上限），fps 高：上升段約 4 秒、好幾百幀。"""
    return _curl_sequence()(1, fps, 40.0, 170.0, 8.0)


@pytest.mark.parametrize("concentric", ["decreasing", "increasing"])  # 彎舉類、深蹲類
def test_mid_is_right_even_on_a_slow_high_fps_rep(runs, concentric):
    fps = 120  # 出力段約 360–480 幀；只留最後 96 張的話真正的 mid 早被擠掉
    seq, events = _slow_rep_values(fps), []
    kfs = drive(KeyframeObserver("s1", runs, concentric=concentric), seq, events=events)
    kfs = kfs["keyframes"]
    by_role = {kf["role"]: kf for kf in kfs}
    vals = [v for _, v in seq]
    b, t = by_role["bottom"]["frame_idx"], by_role["top"]["frame_idx"]
    if concentric == "decreasing":  # 出力段在極值之前：開始→bottom
        start = round(events[0].t_start * fps)
        true_mid, span = concentric_mid(vals, start, b), b - start
    else:  # 出力段在極值之後：bottom→top
        target = (vals[b] + vals[t]) / 2
        true_mid = min(range(b + 1, t), key=lambda i: (abs(vals[i] - target), i))
        span = t - b
    got = by_role["mid"]["frame_idx"]
    print(f"{concentric}: bottom={b} top={t} true_mid={true_mid} got={got} span={span}")
    assert abs(got - true_mid) <= span // 32  # 允許取樣間隔內的誤差
    assert decode_idx(runs / by_role["mid"]["ref"]) == got


@pytest.mark.parametrize("concentric", [None, "decreasing"])  # 深蹲類、彎舉類（多了 TOP 預錄）
def test_buffer_memory_is_bounded_on_a_slow_rep(runs, concentric):
    """1280×720 影格（縮圖 768×432 約 1 MB）、一下 8 秒 60 fps：峰值記憶體不隨幀數長。"""
    tracemalloc.start()
    try:
        obs = KeyframeObserver("s1", runs, concentric=concentric)
        drive(obs, _slow_rep_values(60), w=1280, h=720)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    print(f"peak={peak / 2**20:.1f} MiB")
    assert peak < 72 * 2**20


def test_rerun_of_the_same_session_leaves_only_the_new_images(runs):
    drive(KeyframeObserver("s1", runs), synth_values(5))
    kfs = drive(KeyframeObserver("s1", runs, "bottom"), synth_values(2))["keyframes"]
    assert sorted(p.name for p in (runs / "keyframes" / "s1").iterdir()) == sorted(
        f"{kf['id']}.jpg" for kf in kfs
    )


def test_on_rep_without_the_completing_frame_is_an_error(runs):
    """核心的約定：同一幀先 on_frame 再 on_rep。順序錯了要大聲失敗，不是默默少圖。"""
    obs = KeyframeObserver("s1", runs)
    row = SimpleNamespace(rep=1, counted=True)
    with pytest.raises(GCError, match="on_frame"):
        obs.on_rep(None, row)
