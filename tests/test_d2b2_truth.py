"""ROY-712：期中 9 支片的次數真值（AI判斷）和 D2b2 run.py 拿它算的表 1、表 1b。

真值是 Claude 看縮圖逐下判斷的（Boss 決定不做人工複核），不是人工標註；這裡只驗檔案自洽、
配對規則、和 raw/ 的數字對得起來，不驗真值本身對不對。
"""

from __future__ import annotations

import csv
import importlib.util
import json

import pytest

from groundedcoach.config import REPO_ROOT
from groundedcoach.errors import GCError

HERE = REPO_ROOT / "experiments" / "D2b2_pose_backend_compare"


@pytest.fixture(scope="module")
def d2b2():
    spec = importlib.util.spec_from_file_location("d2b2_run", HERE / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rep(t0, t1, true_rep=True):
    return {"rep": 0, "t_start": t0, "t_end": t1, "true_rep": true_rep}


def _ev(t0, t1, counted=True):
    return {"t_start": t0, "t_end": t1, "counted": counted}


# ---- 真值檔 ----


def test_truth_covers_the_nine_videos_and_is_marked_ai(d2b2):
    truth = d2b2.load_truth()
    assert set(truth) == {d2b2._stem(rel) for rel, _, _ in d2b2.VIDEOS}
    with d2b2.TRUTH_COUNTS.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 9
    for r in rows:
        assert r["annotator"] == "Claude（AI判斷）", r
        assert r["notes"].startswith("AI判斷"), r
    with d2b2.TRUTH_REPS.open(newline="", encoding="utf-8") as f:
        reps = list(csv.DictReader(f))
    for r in reps:
        assert r["note"].startswith("AI判斷"), r
        assert r["true_rep"] in ("0", "1"), r
        assert float(r["t_start"]) < float(r["t_mid"]) <= float(r["t_end"]), r


def test_truth_reps_are_ordered_and_do_not_overlap(d2b2):
    for stem, t in d2b2.load_truth().items():
        rs = t["reps"]
        assert [r["rep"] for r in rs] == list(range(1, len(rs) + 1)), stem
        for a, b in zip(rs, rs[1:], strict=False):
            assert a["t_end"] <= b["t_start"], (stem, a, b)


def test_load_truth_rejects_count_mismatch(d2b2, tmp_path):
    counts = tmp_path / "c.csv"
    reps = tmp_path / "r.csv"
    counts.write_text(
        "video,exercise,t_start,t_end,true_reps,annotator,notes\nv.mp4,squat,,,2,x,AI判斷\n",
        encoding="utf-8",
    )
    reps.write_text(
        "video,rep,t_start,t_mid,t_end,true_rep,note\nv,1,0,1,2,1,AI判斷\nv,2,3,4,5,0,AI判斷\n",
        encoding="utf-8",
    )
    with pytest.raises(GCError, match="truth mismatch"):
        d2b2.load_truth(counts, reps)


def test_load_truth_missing_files_is_empty(d2b2, tmp_path):
    assert d2b2.load_truth(tmp_path / "no.csv", tmp_path / "no2.csv") == {}


# ---- 配對規則 ----


def test_match_split_rep_is_one_hit_one_extra(d2b2):
    m = d2b2.match_truth([_rep(0, 3)], [_ev(0, 1.4), _ev(1.5, 3)])
    assert m == {"hit": 1, "missed_rejected": 0, "missed_none": 0, "extra": 1}


def test_match_merged_rejected_event_misses_both_reps_as_rejected(d2b2):
    m = d2b2.match_truth([_rep(0, 2), _rep(3, 5)], [_ev(0, 5, counted=False)])
    assert m == {"hit": 0, "missed_rejected": 2, "missed_none": 0, "extra": 0}


def test_match_incomplete_movement_counted_is_extra(d2b2):
    m = d2b2.match_truth([_rep(0, 2), _rep(3, 4, true_rep=False)], [_ev(0, 2), _ev(3, 4)])
    assert m == {"hit": 1, "missed_rejected": 0, "missed_none": 0, "extra": 1}


def test_match_no_event_and_event_outside_any_rep(d2b2):
    m = d2b2.match_truth([_rep(0, 2), _rep(3, 5)], [_ev(3, 5), _ev(8, 9)])
    assert m == {"hit": 1, "missed_rejected": 0, "missed_none": 1, "extra": 1}


def test_match_short_rejected_fragment_inside_rep_is_rejected(d2b2):
    """amandaking 的 partial_range：被退的短片段落在真的一下裡，IoU 不到 0.3 也算「被退」。"""
    m = d2b2.match_truth([_rep(2.6, 4.8)], [_ev(2.8, 3.3, counted=False)])
    assert m == {"hit": 0, "missed_rejected": 1, "missed_none": 0, "extra": 0}


# ---- 和 raw/ 的數字對得起來 ----


def test_identities_hold_on_raw_sessions(d2b2):
    """每支影片、每個後端：hit + extra ＝ 算的下數；hit + missed ＝ 真值。"""
    meta = json.loads((d2b2.RAW / "run_meta.json").read_text(encoding="utf-8"))
    data = d2b2.load_cache(meta)
    truth = d2b2.load_truth()
    for name in d2b2.BACKENDS:
        for stem, t in truth.items():
            sess = data[name][stem]["session"]
            m = d2b2.match_truth(t["reps"], sess["reps"])
            missed = m["missed_rejected"] + m["missed_none"]
            assert m["hit"] + m["extra"] == sess["summary"]["reps_counted"], (name, stem, m)
            assert m["hit"] + missed == t["true_reps"], (name, stem, m)


def test_result_md_tables_match_raw_and_truth(d2b2):
    """RESULT.md 標記區＝從 raw/ 和真值檔重算的表（等同 run.py --from-cache --check）。"""
    meta = json.loads((d2b2.RAW / "run_meta.json").read_text(encoding="utf-8"))
    text = d2b2.render(d2b2.load_cache(meta), meta, d2b2.load_truth())
    assert d2b2.check_result(text)
