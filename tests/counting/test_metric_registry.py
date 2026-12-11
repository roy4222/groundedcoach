"""D13 步驟 1：指標註冊表（加指標只加檔、期中 18 欄不動、被擋的輸入、CSV、每組觀察者）。"""

from __future__ import annotations

import json
import math
import textwrap

import jsonschema
import pandas as pd
import pytest

from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.counting import rep_metrics, set_metrics
from groundedcoach.counting.rep_metrics import METRIC_UNITS, NULL_REASONS
from groundedcoach.counting.rep_table import build_rep_row, rows_to_csv
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.session import assert_no_image, build_session
from groundedcoach.counting.set_metrics import SetMetricsObserver
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.errors import GCError
from groundedcoach.schema import REP_ROW_FIELDS, SESSION_EXTRA_FIELDS
from tests.fixtures.counting.synth import curl_sequence, feats_for

# 期中 schema.py:42-46 的 18 欄（固定清單，不從程式讀）
MIDTERM_18 = (
    "rep", "exercise", "side", "t_start", "t_end", "counted", "reject_reason",
    "min_elbow", "max_elbow", "shoulder_rise", "trunk_swing_deg", "body_line_deg",
    "min_knee", "keypoint_conf", "view", "view_confidence", "visible_joints", "flags",
)  # fmt: skip
META_KEYS = ("key", "label", "unit", "description", "null_reason")
# 合約 C1 步驟 1 的匯出檔（contracts/src/session.ts → npm run export）
CONTRACT = json.loads((REPO_ROOT / "contracts/schema/session.schema.json").read_text("utf-8"))
SESSION_PROPS = CONTRACT["$defs"]["Session"]["properties"]
REP_ROW_SCHEMA = CONTRACT["$defs"]["rep_row"]

TOY = """
NAME = "toy_const"
UNIT = "ratio"
DESCRIPTION = "Always 1.0. Registry test metric."


def compute(window, side, rules, plugin, view):
    return 1.0
"""


def _metric_file(name: str, unit: str = "deg", body: str = "return 1.0") -> str:
    return textwrap.dedent(f"""
        NAME = "{name}"
        UNIT = "{unit}"
        DESCRIPTION = "Test metric {name}."


        def compute(window, side, rules, plugin, view):
            {body}
        """)


@pytest.fixture
def curl_rules():
    return load_exercise("bicep_curl", EXERCISES_DIR)


@pytest.fixture
def rep_dir(tmp_path, monkeypatch):
    """每下指標只掃這個暫存資料夾。"""
    d = tmp_path / "rep_metrics_tmp"
    d.mkdir()
    monkeypatch.setattr(rep_metrics, "METRIC_DIRS", [d])
    return d


@pytest.fixture
def set_dir(tmp_path, monkeypatch):
    d = tmp_path / "set_metrics_tmp"
    d.mkdir()
    monkeypatch.setattr(set_metrics, "SET_METRIC_DIRS", [d])
    return d


def _rows(rules, reps: int = 5, view: str = "34"):
    rc = RepCounter(rules)
    rows = []
    for t, v in curl_sequence(reps, 30, 50, 170, 2.0):
        ev = rc.update(t, v, "right", feats_for("bicep_curl", v))
        if ev:
            row = build_rep_row(ev, rules, "bicep_curl", view, 0.8)
            rep_metrics.fill_from_history(row, rows)  # 和逐幀核心同一個順序
            rows.append(row)
    assert len(rows) == reps
    return rows


def _observe(rows, rules=None, **kw):
    obs = SetMetricsObserver(rules, **kw)
    for r in rows:
        obs.on_rep(None, r)
    return obs.finish()


# ---- 驗收 1：加指標只加檔 ----


def test_toy_metric_only_adds_a_file(rep_dir, set_dir, curl_rules):
    (rep_dir / "toy.py").write_text(TOY, encoding="utf-8")
    rows = _rows(curl_rules)
    print("AC1 rep row metrics:", [r.to_dict()["metrics"] for r in rows])
    assert all(r.to_dict()["metrics"] == {"toy_const": 1.0} for r in rows)
    out = _observe(rows, curl_rules)
    print("AC1 metrics_meta:", json.dumps(out["metrics_meta"]))
    assert out["metrics_meta"] == [
        {
            "key": "toy_const",
            "label": "toy_const",
            "unit": "ratio",
            "description": "Always 1.0. Registry test metric.",
            "null_reason": None,
        }
    ]
    assert out["set_metrics"] == {}


# ---- 驗收 2：期中 18 欄不動；第 19 個是 metrics；沒有指標檔時 metrics 是空物件 ----


def test_midterm_18_fields_unchanged_and_metrics_is_19th():
    assert REP_ROW_FIELDS[:18] == MIDTERM_18
    assert REP_ROW_FIELDS[18] == "metrics"


def test_no_metric_files_gives_empty_metrics(rep_dir, set_dir, curl_rules):
    rows = _rows(curl_rules, reps=2)
    d = rows[0].to_dict()
    assert tuple(d)[:18] == MIDTERM_18 and d["metrics"] == {}
    assert _observe(rows, curl_rules) == {"set_metrics": {}, "metrics_meta": []}


# ---- 驗收 3：會被擋的輸入 ----


def test_duplicate_name_fails_at_startup_naming_both_files(rep_dir, curl_rules):
    (rep_dir / "first.py").write_text(_metric_file("same_name"), encoding="utf-8")
    (rep_dir / "second.py").write_text(_metric_file("same_name"), encoding="utf-8")
    with pytest.raises(GCError) as e:
        SetMetricsObserver(curl_rules)
    print("AC3 duplicate:", e.value)
    assert "same_name" in str(e.value)
    assert "first.py" in str(e.value) and "second.py" in str(e.value)
    with pytest.raises(GCError, match="first.py and .*second.py"):
        _rows(curl_rules, reps=1)  # 不經過觀察者，第一下就報


def test_unit_not_in_contract_fails_at_startup_naming_file(rep_dir, curl_rules):
    (rep_dir / "bad_unit.py").write_text(_metric_file("wrist_cm", unit="cm"), encoding="utf-8")
    with pytest.raises(GCError) as e:
        SetMetricsObserver(curl_rules)
    print("AC3 unit:", e.value)
    assert "bad_unit.py" in str(e.value) and "'cm'" in str(e.value)


def test_set_metric_name_clashing_with_rep_metric_fails(rep_dir, set_dir, curl_rules):
    (rep_dir / "a.py").write_text(_metric_file("clash"), encoding="utf-8")
    (set_dir / "b.py").write_text(
        _metric_file("clash").replace("window, side, rules, plugin, view", "rows, rules"),
        encoding="utf-8",
    )
    with pytest.raises(GCError, match=r"'clash'.*a\.py and .*b\.py"):
        SetMetricsObserver(curl_rules)


@pytest.mark.parametrize(
    ("body", "want"),
    [
        ("NAME = 'x'\nUNIT = 'deg'\nDESCRIPTION = 'X.'\n", "missing compute"),
        ("UNIT = 'deg'\nDESCRIPTION = 'X.'\ncompute = len\n", "missing NAME"),
        ("NAME = 'Bad-Name'\nUNIT = 'deg'\nDESCRIPTION = 'X.'\ncompute = len\n", "NAME"),
        ("NAME = 'x'\nUNIT = 'deg'\nDESCRIPTION = '中文說明'\ncompute = len\n", "English"),
        ("import nope_not_a_module\n", "import failed"),
        ("METRICS = ['not a Metric']\n", "list of Metric"),
    ],
)
def test_broken_metric_file_fails_at_startup(rep_dir, curl_rules, body, want):
    (rep_dir / "broken.py").write_text(body, encoding="utf-8")
    with pytest.raises(GCError, match=want) as e:
        SetMetricsObserver(curl_rules)
    assert "broken.py" in str(e.value)


def test_relative_to_must_name_a_computed_rep_metric(rep_dir, curl_rules):
    (rep_dir / "rel.py").write_text(
        "from groundedcoach.counting.rep_metrics import Metric\n"
        "METRICS = [Metric(name='x_pct', unit='pct_of_first_rep', description='X.',"
        " relative_to='nope')]\n",
        encoding="utf-8",
    )
    with pytest.raises(GCError, match="rel.py.*relative_to 'nope'"):
        SetMetricsObserver(curl_rules)


@pytest.mark.parametrize(
    "body",
    [
        "return 'fast'",  # 字串
        "return float('nan')",  # NaN
        "return float('inf')",
        "return None",  # 沒帶原因
        "return True",
        "raise ZeroDivisionError('boom')",
        "return (None, 'Not A Code!')",
        "return (None, 'hidden')",  # 格式對，但不在合約 null_reason 列舉裡
    ],
)
def test_bad_value_is_null_with_compute_error_and_rep_survives(rep_dir, set_dir, curl_rules, body):
    (rep_dir / "toy.py").write_text(TOY, encoding="utf-8")
    (rep_dir / "zz_bad.py").write_text(_metric_file("bad_metric", body=body), encoding="utf-8")
    rows = _rows(curl_rules, reps=3)  # 每一下都還在
    for r in rows:
        assert r.to_dict()["metrics"] == {"toy_const": 1.0, "bad_metric": None}
        assert r.counted is True
    meta = {m["key"]: m for m in _observe(rows, curl_rules)["metrics_meta"]}
    print(f"AC3 {body!r} ->", meta["bad_metric"])
    assert meta["bad_metric"]["null_reason"] == "compute_error"
    assert meta["toy_const"]["null_reason"] is None


# ---- 驗收 4：CSV 把 metrics 展開成 metrics.<名>，pandas 讀得回來 ----


def test_rows_to_csv_expands_metrics(tmp_path, curl_rules):
    rows = _rows(curl_rules)
    p = tmp_path / "t.csv"
    rows_to_csv(rows, p)
    df = pd.read_csv(p)
    names = list(rows[0].metrics)
    print("AC4 CSV columns:", list(df.columns))
    n = 18 + len(names)
    assert list(df.columns)[:n] == list(MIDTERM_18) + [f"metrics.{k}" for k in names]
    assert list(df.columns)[n] == "rule_checks"  # D2d；後面接頂層證據值
    assert len(names) >= 7
    assert df["counted"].tolist() == [True] * 5
    assert df["visible_joints"][0] == "right_shoulder;right_elbow;right_wrist;right_hip"
    for i, r in enumerate(rows):
        for k, v in r.metrics.items():
            got = df[f"metrics.{k}"][i]
            assert (v is None and math.isnan(got)) or got == pytest.approx(v), k


def test_rows_to_csv_without_metric_files(tmp_path, rep_dir, curl_rules):
    p = tmp_path / "t.csv"
    rows_to_csv(_rows(curl_rules, reps=2), p)
    assert list(pd.read_csv(p).columns)[:19] == list(MIDTERM_18) + ["rule_checks"]  # D2d


# ---- 驗收 5：SetMetricsObserver.finish() 回 set_metrics 與 metrics_meta ----


def test_observer_finish_keys_are_allowed_session_keys(curl_rules):
    rows = _rows(curl_rules)
    obs = SetMetricsObserver(curl_rules)
    assert obs.on_frame(None, None) is None
    for r in rows:
        obs.on_rep(None, r)
    out = obs.finish()
    assert tuple(out) == ("set_metrics", "metrics_meta")
    assert set(out) <= set(list(SESSION_PROPS)[10:])  # 合約 Session 在期中 10 鍵之後的新鍵
    for k, v in out.items():
        jsonschema.validate(v, SESSION_PROPS[k])
    for r in rows:
        jsonschema.validate(r.to_dict()["metrics"], REP_ROW_SCHEMA["properties"]["metrics"])
    assert_no_image(out)
    assert isinstance(out["metrics_meta"], list)
    for m in out["metrics_meta"]:
        assert tuple(m) == META_KEYS and m["unit"] in METRIC_UNITS
    keys = [m["key"] for m in out["metrics_meta"]]
    assert keys == list(rows[0].metrics) + list(out["set_metrics"])
    assert set(out["set_metrics"]) == {"velocity_loss_pct", "mean_rep_sec"}
    # 一份帶 metrics 與 set_metrics 的 session 片段（證據）
    session = build_session(
        session_id="d13-sample",
        source={"type": "fixture", "path_or_url": "synth.mp4", "license": None},
        exercise="bicep_curl",
        model={},
        rules=curl_rules,
        counter_mode="hysteresis",
        rows=rows,
        poses_meta=None,
        perf=None,
    )
    session.update(out)
    assert_no_image(session)
    print("AC5 session fragment:")
    print(json.dumps({"reps": session["reps"][:1], **out}, indent=2))


def test_default_registry_names_and_units():
    rep = {m.name: m.unit for m in rep_metrics.registry()}
    st = {m.name: m.unit for m in set_metrics.registry()}
    assert rep == {
        "rom_deg": "deg",
        "rom_pct_of_first": "pct_of_first_rep",
        "lr_diff_deg": "deg",
        "tempo_concentric_sec": "sec",
        "tempo_eccentric_sec": "sec",
        "peak_velocity_deg_s": "deg_per_sec",
        "peak_velocity_pct_of_first": "pct_of_first_rep",
    }
    assert st == {"velocity_loss_pct": "pct", "mean_rep_sec": "sec"}


# ---- 第 19 欄另外測（PM 回覆：期中測試只比前 18 欄，第 19 欄在這裡測）----


def test_pipeline_rep_rows_carry_metrics_as_19th_column(tmp_path):
    """D0 基準同一支 13 秒假影片：每一下第 19 個鍵是 metrics，值是這組指標的實際值。

    假姿勢是 40°–170° 的餘弦、每下 2 秒（下 1 秒、上 1 秒）。走 analyze_video（逐幀核心＋登記的觀察者）。
    計次視窗從角度跨過 exit 門檻（150°）
    才開始，幅度和節奏都量同一段（視窗起點 153.3° → 谷底 40.4° → 回到 153.3°）：幅度 112.9°（不是
    130°）、兩段節奏各 0.767 秒（不是 1 秒）；兩段仍然一樣長。
    """
    from groundedcoach.config import Settings
    from groundedcoach.pipeline import analyze_video
    from tests.test_pipeline import make_synthetic_video

    video = make_synthetic_video(tmp_path / "synth13.mp4", seconds=13.0)
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    res = analyze_video(video, "bicep_curl", settings=settings)
    reps = res.session["reps"]
    assert len(reps) == 5
    names = [m.name for m in rep_metrics.registry()]
    for r in reps:
        assert list(r)[18] == "metrics" and list(r["metrics"]) == names
        m = r["metrics"]
        print(f"19th column rep {r['rep']}: {m}")
        assert m["rom_deg"] == pytest.approx(112.948, abs=0.01)
        assert m["tempo_concentric_sec"] == pytest.approx(0.767, abs=0.001)
        assert m["tempo_eccentric_sec"] == pytest.approx(0.767, abs=0.001)
        assert m["peak_velocity_deg_s"] == pytest.approx(65 * math.pi, rel=0.01)  # 餘弦峰值 65π
        assert m["lr_diff_deg"] is None  # 假影片判成 34 視角，不是正面
        # 逐幀核心掛了登記的 SetMetricsObserver：和第一下比的 % 由它回填；五下一樣 ⇒ 100
        assert m["rom_pct_of_first"] == 100.0 and m["peak_velocity_pct_of_first"] == 100.0
    # 驗收 5 走完整管線：session 頂層有 set_metrics、metrics_meta，照合約的匯出檔驗
    s = res.session
    # 期中 10 鍵後面是觀察者的鍵、照 SESSION_EXTRA_FIELDS 排；別的觀察者（例：關鍵幀）的鍵可能在前
    extra = list(s)[10:]
    assert extra == [k for k in SESSION_EXTRA_FIELDS if k in s]
    assert {"set_metrics", "metrics_meta"} <= set(extra)
    print("pipeline set_metrics:", s["set_metrics"])
    assert s["set_metrics"] == {"velocity_loss_pct": 0.0, "mean_rep_sec": 1.6}
    for k in ("set_metrics", "metrics_meta"):
        jsonschema.validate(s[k], SESSION_PROPS[k])
    reasons = {m["key"]: m["null_reason"] for m in s["metrics_meta"]}
    assert reasons["lr_diff_deg"] == "view_not_front" and reasons["rom_deg"] is None
    assert {m["key"] for m in s["metrics_meta"]} == set(names) | set(s["set_metrics"])


# ---- 和合約 C1 步驟 1 對一次（ROY-618 已合併）----


def test_units_and_null_reasons_match_contract():
    meta_item = SESSION_PROPS["metrics_meta"]["items"]
    assert tuple(meta_item["properties"]["unit"]["enum"]) == METRIC_UNITS
    reason = meta_item["properties"]["null_reason"]["anyOf"][0]["enum"]
    assert tuple(reason) == NULL_REASONS
    assert tuple(meta_item["required"]) == META_KEYS


def test_rep_row_fields_match_contract_order():
    # 合約 RepRow＝期中 18 欄＋metrics＋rule_checks（rule_checks 是 D2d 的）
    assert tuple(REP_ROW_SCHEMA["required"][:20]) == REP_ROW_FIELDS


def test_metrics_meta_with_null_reasons_passes_contract(curl_rules):
    rows = _rows(curl_rules, view="front")  # 正面：lr_diff_deg 有值
    out = _observe(rows[:2], curl_rules)  # 2 下：velocity_loss_pct 是 too_few_reps
    reasons = {m["key"]: m["null_reason"] for m in out["metrics_meta"]}
    assert reasons["velocity_loss_pct"] == "too_few_reps"
    jsonschema.validate(out["metrics_meta"], SESSION_PROPS["metrics_meta"])
    bad = [dict(out["metrics_meta"][0], null_reason="hidden")]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, SESSION_PROPS["metrics_meta"])  # 先證明合約會擋列舉外的代碼


# ---- 審查 r1：other_side_of 的載入檢查；套件外的指標檔要登記進 sys.modules ----


@pytest.mark.parametrize(
    ("body", "want"),
    [
        ("other_side_of='nope'", "other_side_of 'nope' must name a per-rep metric"),
        ("other_side_of='base_pct'", "other_side_of 'base_pct' must name a per-rep metric"),
        ("other_side_of='base_deg', unit='sec'", "UNIT 'sec' must equal the unit of 'base_deg'"),
        ("other_side_of='base_deg', relative_to='base_deg'", "not both"),
    ],
)
def test_other_side_of_is_checked_at_startup(rep_dir, curl_rules, body, want):
    unit = "" if "unit=" in body else "unit='deg', "
    (rep_dir / "pair.py").write_text(
        "from groundedcoach.counting.rep_metrics import Metric\n"
        "def f(window, side, rules, plugin, view):\n    return 1.0\n"
        "METRICS = [\n"
        "    Metric(name='base_deg', unit='deg', description='B.', compute=f),\n"
        "    Metric(name='base_pct', unit='pct_of_first_rep', description='P.',"
        " relative_to='base_deg'),\n"
        f"    Metric(name='pair_deg', {unit}description='X.', compute=f, {body}),\n"
        "]\n",
        encoding="utf-8",
    )
    with pytest.raises(GCError, match=want) as e:
        SetMetricsObserver(curl_rules)
    assert "pair.py" in str(e.value)


def test_metric_file_outside_package_can_use_dataclass(rep_dir, set_dir, curl_rules):
    (rep_dir / "dc.py").write_text(
        textwrap.dedent("""
            from __future__ import annotations

            from dataclasses import dataclass

            NAME = "dc_const"
            UNIT = "ratio"
            DESCRIPTION = "Uses a dataclass."


            @dataclass
            class Box:
                value: float


            def compute(window, side, rules, plugin, view):
                return Box(2.0).value
            """),
        encoding="utf-8",
    )
    rows = _rows(curl_rules, reps=1)
    assert rows[0].to_dict()["metrics"] == {"dc_const": 2.0}


def test_observer_is_built_from_analysis_context(curl_rules):
    """逐幀核心登記後用 Cls(ctx) 建：ctx 是 AnalysisContext，觀察者要從它拿 rules。"""
    from groundedcoach.analysis import frame_processor as fp

    ctx = fp.AnalysisContext(
        session_id="t", exercise="bicep_curl", rules=curl_rules, counter_mode="hysteresis"
    )
    built = [o for o in fp.load_registered(fp.OBSERVER_REGISTRY, ctx) if isinstance(o, SetMetricsObserver)]  # fmt: skip
    assert len(built) == 1 and built[0].rules is curl_rules
    assert SetMetricsObserver(curl_rules).rules is curl_rules  # 直接給 ExerciseRules 也可以


def test_frame_by_frame_without_observers_equals_analyze_video(tmp_path):
    """逐幀核心沒掛觀察者（即時模式的用法）和 analyze_video（上傳，掛登記的觀察者）逐下完全相同，
    metrics 也一樣（逐幀核心的等價原則）。和第一下比的 %、交替式左右差要在核心組 rep row 時就填好，
    不能只靠 SetMetricsObserver。寫法照 tests/vision/test_mediapipe_backend.py 的同名測試，換成假後端。"""
    from groundedcoach.analysis.frame_processor import FrameProcessor
    from groundedcoach.config import Settings
    from groundedcoach.pipeline import analyze_video
    from groundedcoach.vision.backends import make_backend
    from groundedcoach.vision.settings import load_pose_settings
    from groundedcoach.vision.video import iter_frames, probe
    from tests.test_pipeline import make_synthetic_video

    video = make_synthetic_video(tmp_path / "synth13.mp4", seconds=13.0)
    s = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    batch = analyze_video(video, "bicep_curl", settings=s, rep_gates=[])
    backend = make_backend(settings=load_pose_settings(s), fps=probe(video).fps)
    rules = load_exercise("bicep_curl", s.exercises_dir)
    proc = FrameProcessor("bicep_curl", rules, backend, "hysteresis", (), ())
    try:
        for idx, t, rgb in iter_frames(video):
            proc.push(rgb, idx, t)
    finally:
        backend.close()
    res = proc.finish(batch.session["source"], batch.session["summary"]["duration_sec"])
    print("frame-by-frame rep 2 metrics:", res.rows[1].metrics)
    print("analyze_video  rep 2 metrics:", batch.rows[1].metrics)
    assert res.session["summary"]["reps_counted"] == 5
    assert [r.to_dict() for r in res.rows] == [r.to_dict() for r in batch.rows]
    assert res.rows[1].metrics["rom_pct_of_first"] == 100.0  # 不是 None：核心自己就填了
