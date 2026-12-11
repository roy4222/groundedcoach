"""X11c run.py：規則與決策模型的一致率、不一致原因、門檻與「無法判斷」比例（不呼叫模型）。"""

from __future__ import annotations

import copy
import csv
import json
from dataclasses import replace
from pathlib import Path

import pytest

from tests.eval.x11_helpers import RUN_ID, load_json, result_md, write_session, x11c

M = x11c()
col = M.col
SES = "session/bicep_curl.json"


def row(**kw) -> M.Row:
    base = dict(
        category="mendeley", session_id="s", video="v.mp4", exercise="bicep_curl", label="bad",
        rep=1, rule_id="trunk_swing", flagged=True, value=14.0, threshold=10.0,
        provider="openrouter", model="google/gemini-decision-1", question_id="q", p_yes=0.9,
        judgeable=True, has_model=True, used_frames=1, keyframes=3, stored_outcome=None,
        stored_thresholds=None, rep_view="side", required_view=("side", "34"),
        missing_joints=(), rule_reason=None,
    )  # fmt: skip
    return M.Row(**(base | kw))


# ---- 裁定表 ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "flagged, kw, expected",
    [
        (True, {"p_yes": 0.9}, "agree"),
        (False, {"p_yes": 0.1}, "agree"),
        (True, {"p_yes": 0.1}, "rule_model_disagree"),
        (False, {"p_yes": 0.9}, "rule_model_disagree"),
        (True, {"p_yes": 0.5}, "model_uncertain"),
        (False, {"p_yes": 0.5}, "model_uncertain"),
        (True, {"judgeable": False}, "model_cannot_see"),
        (True, {"has_model": False, "p_yes": None}, "rule_only"),
        (True, {"p_yes": None}, "rule_only"),
        (None, {"p_yes": 0.9}, "not_applicable"),
    ],
)
def test_arbitration_table(flagged, kw, expected):
    assert M.arbitrate(row(flagged=flagged, **kw), 0.7, 0.3) == expected


@pytest.mark.parametrize(
    "p, state", [(0.7, "yes"), (0.69, "uncertain"), (0.3, "no"), (0.31, "uncertain")]
)
def test_thresholds_are_inclusive(p, state):
    assert M.model_state(row(p_yes=p), 0.7, 0.3) == state


def test_arbitration_matches_the_contract_reports():
    """合約範例（D6b5 的輸出樣子）存的 outcome，用這裡的表重算要一模一樣。"""
    rules = M.load_exercise("bicep_curl", M.REPO_ROOT / "src/groundedcoach/exercises")
    n = 0
    for name in ("all_verified", "with_undecidable", "rule_model_disagree", "with_system1"):
        rec = col.Record("s", col.Sample("v", "bicep_curl", "midterm_cc"), {},
                         load_json(SES), load_json(f"report/{name}.json"), False)  # fmt: skip
        for r in M.rows_for(rec, rules):
            hi, lo = r.stored_thresholds or M.CURRENT
            assert M.outcome(r, hi, lo) == r.stored_outcome, (name, r.rep, r.rule_id)
            n += 1
    assert n == 96


THREE = {"none": 0.5, "slight": 0.3, "large": 0.2}


@pytest.mark.parametrize(
    "kw, state, label",
    [
        # 三選一：選 none 但只有 0.5（< 1 − 0.3）⇒ 沒把握；只看 p(是)=0.2 會誤當成「沒有」
        ({"choice": "none", "probabilities": THREE, "p_yes": 0.2}, "uncertain", "model_uncertain"),
        # slight 算沒有（PM 12/11）：選 slight 0.8 ⇒ 沒有，和規則有旗標相反
        ({"choice": "slight", "probabilities": {"none": 0.1, "slight": 0.8, "large": 0.1},
          "p_yes": 0.1}, "no", "rule_model_disagree"),
        ({"choice": "large", "probabilities": {"none": 0.1, "slight": 0.1, "large": 0.8},
          "p_yes": 0.8}, "yes", "agree"),
        ({"choice": "cannot_tell", "probabilities": {"cannot_tell": 0.9}}, "cannot_see",
         "model_cannot_see"),
    ],
)  # fmt: skip
def test_choice_questions_follow_c8(kw, state, label):
    """模型這一邊直接用 C8（ROY-683）：看被選的選項和它的機率，不只看 p(是)。"""
    r = row(flagged=True, **kw)
    assert M.model_state(r, 0.7, 0.3) == state
    assert M.arbitrate(r, 0.7, 0.3) == label


def test_rule_not_measurable_is_never_said():
    r = row(flagged=None, p_yes=0.9)
    assert M.arbitrate(r, 0.7, 0.3) == "not_applicable"
    assert M.cross(r, 0.7, 0.3)["status"] == "model_only"
    assert M.outcome(r, 0.7, 0.3) == "undecidable" and not M.comparable(r)


def test_rep_status_follows_the_pm_rule():
    fix = row(flagged=True, p_yes=0.9)
    ok = row(flagged=False, p_yes=0.1, rule_id="a")
    unsure = row(flagged=False, p_yes=0.5, rule_id="b")
    not_measurable = row(flagged=None, rule_id="c")
    assert M.rep_status([fix, unsure], 0.7, 0.3) == "fix"
    assert M.rep_status([ok, unsure], 0.7, 0.3) == "undecidable"
    # 規則量不到的列不讓整下變灰
    assert M.rep_status([ok, not_measurable], 0.7, 0.3) == "ok"


@pytest.mark.parametrize(
    "kw, cause",
    [
        ({"rule_reason": "view_not_supported"}, "view"),
        ({"rep_view": "front"}, "view"),
        ({"rep_view": "unknown"}, "view"),
        ({"used_frames": 0}, "keyframe_missed"),
        ({"keyframes": 0}, "keyframe_missed"),
        ({"missing_joints": ("hip",)}, "joint_out_of_frame"),
        ({"rule_reason": "low_confidence"}, "joint_out_of_frame"),
        ({"value": 10.8}, "threshold_edge"),
        ({"p_yes": 0.5}, "model_uncertain"),
        ({}, "other"),
        # 依序歸第一個成立的：視角排在門檻邊緣前面
        ({"rep_view": "front", "value": 10.5}, "view"),
    ],
)
def test_cause_order(kw, cause):
    assert M.cause(row(**({"p_yes": 0.1} | kw)), 0.7, 0.3) == cause


def test_threshold_sweep():
    rows = [row(rep=1, p_yes=0.65), row(rep=2, p_yes=0.25), row(rep=3, p_yes=0.9)]
    t3 = {(t["high"], t["low"]): t for t in M.table3(rows)}
    assert t3[(0.7, 0.3)]["uncertain"] == 1 and t3[(0.7, 0.3)]["disagree"] == 1
    assert t3[(0.6, 0.4)]["uncertain"] == 0 and t3[(0.6, 0.4)]["disagree"] == 1
    assert t3[(0.8, 0.2)]["uncertain"] == 2 and t3[(0.8, 0.2)]["undecidable_rows"] == 2
    assert t3[(0.7, 0.3)]["reps_fix"] == 1 and t3[(0.7, 0.3)]["reps_undecidable"] == 2


def test_video_level_prf():
    rows = [
        row(session_id="bad1", label="bad", rep=1, flagged=False, p_yes=0.1),
        row(session_id="bad1", label="bad", rep=2, flagged=True, p_yes=0.1),  # 有一下被標就算
        row(session_id="bad2", label="bad", flagged=False, p_yes=0.9),
        row(session_id="good1", label="good", flagged=True, p_yes=0.2),
        row(session_id="good2", label="good", flagged=False, p_yes=0.1),
        row(session_id="cc", category="midterm_cc", label="", flagged=True),  # 不算
    ]
    # 答案從跑成功的 Mendeley 影片來：bad3、good3 沒有任何列（沒數到下），也要算，算「沒被標」
    videos = {"bad1": "bad", "bad2": "bad", "bad3": "bad",
              "good1": "good", "good2": "good", "good3": "good"}  # fmt: skip
    got = M.video_prf(rows, "trunk_swing", videos)
    r, m = got["rule"], got["model"]
    assert (r["tp"], r["fp"], r["fn"], r["n_bad"], r["n_good"]) == (1, 1, 2, 3, 3)
    assert r["precision"] == 0.5 and r["recall"] == 1 / 3
    assert (m["tp"], m["fp"], m["fn"]) == (1, 0, 2) and m["precision"] == 1.0
    assert M.video_prf(rows, None, {}) is None
    # 這批列都沒有模型結果 ⇒ 模型那欄空著，不是 0
    no_model = [replace(x, has_model=False, p_yes=None) for x in rows]
    assert M.video_prf(no_model, None, videos)["model"] is None


def test_mendeley_videos_come_from_records():
    def rec(sid, cat, label, ex="squat"):
        return col.Record(sid, col.Sample(f"{sid}.mp4", ex, cat, label=label),
                          {}, {"exercise": ex}, {}, False)  # fmt: skip

    recs = [rec("a", "mendeley", "bad"), rec("b", "mendeley", "good"), rec("c", "midterm_cc", "")]
    assert M.mendeley_videos(recs) == {"a": ("squat", "bad"), "b": ("squat", "good")}


def test_limit_per_group_keeps_each_stratum():
    S = col.Sample
    mend = [S(f"{ex}{q}{i}.mp4", ex, "mendeley", label=q)
            for ex in ("squat", "bicep_curl") for q in ("good", "bad") for i in range(3)]  # fmt: skip
    got = M.limit_per_group(mend, 1, lambda s: (s.exercise, s.label))
    assert [s.video for s in got] == ["squatgood0.mp4", "squatbad0.mp4",
                                      "bicep_curlgood0.mp4", "bicep_curlbad0.mp4"]  # fmt: skip
    assert M.limit_per_group(mend, None, lambda s: s.category) == mend


def test_mendeley_samples_exclude_duplicates_and_failures(tmp_path):
    x0 = tmp_path / "x0"
    x0.mkdir()
    with (x0 / "manifest.csv").open("w", newline="") as fh:
        wr = csv.writer(fh)
        wr.writerow(["subject", "exercise", "quality", "view", "split", "rel"])
        wr.writerow(["1", "bicep_curl", "good", "side", "train", "bicep_curl/good/side/a.mp4"])
        wr.writerow(["2", "bicep_curl", "bad", "side", "test", "bicep_curl/bad/side/b.mp4"])
        wr.writerow(["3", "squat", "bad", "front", "test", "squat/bad/front/c.mp4"])
        wr.writerow(["4", "squat", "good", "front", "test", "squat/good/front/d.mp4"])
        wr.writerow(["5", "back", "good", "side", "test", "back/good/side/e.mp4"])
    summary = {
        "duplicate_content": [["squat/bad/front/c.mp4", "back/good/side/e.mp4"]],
        "failed": [{"rel": "squat/good/front/d.mp4", "reason": "x"}],
    }
    (x0 / "summary.json").write_text(json.dumps(summary))
    got, skipped = M.mendeley_samples(x0)
    assert [(s.video, s.label, s.split) for s in got] == [
        ("bicep_curl/good/side/a.mp4", "good", "train"),
        ("bicep_curl/bad/side/b.mp4", "bad", "test"),
    ]
    assert skipped == {"duplicate_content": 1, "x0_failed": 1}
    assert all(s.license == "CC BY 4.0" and s.category == "mendeley" for s in got)
    got, skipped = M.mendeley_samples(x0, split="test")
    assert [s.subject for s in got] == ["2"] and skipped["other_split"] == 1
    (x0 / "summary.json").unlink()
    assert M.mendeley_samples(x0)[1]["no_summary_json"] == 1
    with pytest.raises(M.GCError, match="manifest"):
        M.mendeley_samples(tmp_path / "nope")
    # 欄位照 X0（evalkit/build.py 的 MANIFEST_FIELDS）；少欄位就停
    (x0 / "manifest.csv").write_text("subject,exercise,quality,rel\n1,squat,bad,a.mp4\n")
    with pytest.raises(M.GCError, match="少欄位"):
        M.mendeley_samples(x0)


def test_real_x0_output_is_readable():
    """ROY-609 已合併：repo 裡 X0 的 manifest.csv、summary.json 讀得進來，重複的影片排掉。"""
    x0 = M.REPO_ROOT / "experiments" / "X0_mendeley" / "raw"
    got, skipped = M.mendeley_samples(x0)
    assert got and {s.exercise for s in got} <= {"bicep_curl", "squat"}
    assert {s.label for s in got} <= {"good", "bad"} and "no_summary_json" not in skipped
    assert skipped.get("duplicate_content", 0) > 0


def test_clef_flash_without_provider_lock_is_excluded(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    assert M.clef_status(run)["state"] == "unverified"
    calls = [
        {"session_id": "s", "model": "cloudflare/clef-flash", "upstream": "DeepInfra"},
        {"session_id": "s", "model": "cloudflare/clef-flash", "upstream": "Cloudflare [cache]"},
        {"session_id": "s", "model": "google/gemini-decision-1", "upstream": "Google"},
        # 備援、快取的尾巴都拿掉；沒有供應商的不算一家
        {
            "session_id": "s",
            "model": "cloudflare/clef-flash",
            "upstream": "DeepInfra [fallback from google/gemini-decision-1] [cache]",
        },
        {"session_id": "s", "model": "cloudflare/clef-flash", "upstream": None},
    ]
    (run / "judge_calls.jsonl").write_text("\n".join(json.dumps(c) for c in calls))
    st = M.clef_status(run)
    assert st == {"state": "unlocked", "upstreams": ["Cloudflare", "DeepInfra"]}
    rows = [row(model="cloudflare/clef-flash"), row(model="google/gemini-decision-1")]
    M.mark_clef(rows, st)
    assert rows[0].excluded == "clef-flash provider unlocked" and rows[1].excluded is None
    (run / "judge_calls.jsonl").write_text(json.dumps(calls[0]))
    assert M.clef_status(run)["state"] == "locked"


# ---- 從快取跑整條 ------------------------------------------------------------------------------


def disagree_report(sid: str) -> dict:
    rep = copy.deepcopy(load_json("report/rule_model_disagree.json"))
    rep["session_id"] = sid
    return rep


def run(tmp_path: Path, *extra: str) -> tuple[int, Path]:
    res = result_md(tmp_path, (M.BEGIN, M.END), (M.BOSS_BEGIN, M.BOSS_END))
    argv = ["--from-cache", "--raw-dir", str(tmp_path / "raw"), "--result", str(res), *extra]
    return M.main(argv), res


def results(tmp_path: Path, private: bool = False) -> dict:
    base = tmp_path / "raw" / RUN_ID / ("private" if private else "")
    return json.loads((base / "results.json").read_text("utf-8"))


def seed(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    write_session(
        raw,
        "subject_001_bicep_curl_bad_side-a",
        report=disagree_report("x"),
        sample={"category": "mendeley", "label": "bad", "license": "CC BY 4.0"},
    )
    write_session(
        raw,
        "subject_002_bicep_curl_good_side-b",
        report="report/all_verified.json",
        sample={"category": "mendeley", "label": "good", "license": "CC BY 4.0"},
    )
    write_session(raw, "kimmerle-c", report="report/with_undecidable.json",
                  sample={"video": "bicep_curl/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4",
                          "license": "CC BY 3.0 (YouTube)"})  # fmt: skip


def test_tables_from_cache(tmp_path, capsys):
    seed(tmp_path)
    rc, res_md = run(tmp_path)
    assert rc == 0
    r = results(tmp_path)
    assert r["consistency"] == {"checked": 72, "mismatch": 0}
    assert [(s["category"], s["videos"], s["good"], s["bad"], s["reps"]) for s in r["samples"]] == [
        ("mendeley", 2, 1, 1, 12),
        ("midterm_cc", 1, 0, 0, 6),
    ]
    trunk = next(t for t in r["table1"] if t["rule_id"] == "trunk_swing")
    assert trunk["compared"] == 18 and trunk["agree"] + trunk["disagree"] + trunk["uncertain"] == 18
    assert set(trunk["by_category"]) == {"mendeley", "midterm_cc"}
    assert trunk["mendeley_video"]["rule"]["n_bad"] == 1
    t2 = r["table2"]
    assert t2["n"] == sum(t2["counts"].values()) and t2["n"] > 0
    # 12/10 的案例：那支影片的第 2 下、身體晃動
    assert t2["case_1210"]["session_id"] == "kimmerle-c" and t2["case_1210"]["rep"] == 2
    assert t2["case_1210"]["arbitration"] == "agree" and t2["case_1210"]["cause"] is None
    assert [(t["high"], t["low"]) for t in r["table3"]] == [(0.7, 0.3), (0.6, 0.4), (0.8, 0.2)]
    text = res_md.read_text("utf-8")
    assert "First example — 12/10 real case" in text and "`kimmerle-c` rep 2" in text
    assert "TBD (no per-rep labels)" in text and "0.7 / 0.3 (current)" in text
    assert "hand-written text stays" in text
    # 沒有 Boss 的資料：那一段不動
    boss_block = text.split(M.BOSS_BEGIN)[1].split(M.BOSS_END)[0]
    assert boss_block.strip() == "old"
    rows = list(csv.DictReader((tmp_path / "raw" / RUN_ID / "rows.csv").open()))
    assert len(rows) == 72 and {"arbitration", "cause", "outcome"} <= set(rows[0])
    assert "raw:" in capsys.readouterr().out


def test_from_cache_twice_gives_the_same_numbers(tmp_path):
    seed(tmp_path)
    run(tmp_path)
    first = results(tmp_path)
    run(tmp_path)
    assert results(tmp_path) == first


def test_boss_numbers_only_in_their_own_block(tmp_path):
    seed(tmp_path)
    run(tmp_path)
    public = results(tmp_path)
    write_session(tmp_path / "raw", "boss-1", report=disagree_report("x"), private=True,
                  sample={"category": "boss"})  # fmt: skip
    rc, res_md = run(tmp_path)
    assert rc == 0
    assert results(tmp_path) == public  # 公開的數字不受影響
    assert results(tmp_path, private=True)["samples"][0]["category"] == "boss"
    text = res_md.read_text("utf-8")
    boss_block = text.split(M.BOSS_BEGIN)[1].split(M.BOSS_END)[0]
    assert "Boss videos (private, numbers only" in boss_block and "boss-1" not in text


def test_fake_judge_is_excluded(tmp_path):
    seed(tmp_path)
    rep = disagree_report("x")
    for rr in rep["reps"]:
        for c in rr["checks"]:
            if c["model"]:
                c["model"]["provider"] = "fake"
    write_session(tmp_path / "raw", "fake-1", report=rep)
    run(tmp_path)
    assert sum(s["videos"] for s in results(tmp_path)["samples"]) == 3
    rc, res_md = run(tmp_path, "--allow-fake")
    assert sum(s["videos"] for s in results(tmp_path)["samples"]) == 4
    assert "FAKE DATA" in res_md.read_text("utf-8")


def test_rows_for_reads_session_details():
    rules = M.load_exercise("bicep_curl", M.REPO_ROOT / "src/groundedcoach/exercises")
    ses = load_json(SES)
    ses["reps"][0]["visible_joints"] = ["left_shoulder", "left_elbow"]
    rec = col.Record("s", col.Sample("v", "bicep_curl", "midterm_cc"), {}, ses,
                     load_json("report/all_verified.json"), False)  # fmt: skip
    rows = {(r.rep, r.rule_id): r for r in M.rows_for(rec, rules)}
    r = rows[(1, "trunk_swing")]
    assert r.rep_view == "34" and r.required_view == ("side", "34")
    assert r.missing_joints == ("hip",)  # trunk_swing 要 shoulder、hip
    assert replace(r, missing_joints=()).missing_joints == ()


def test_main_needs_samples(tmp_path, capsys):
    assert M.main(["--api", "http://api.test", "--raw-dir", str(tmp_path)]) == 2
    assert "沒有任何樣本" in capsys.readouterr().err
    assert M.main(["--api", "http://x", "--mendeley-x0", str(tmp_path)]) == 2
    assert "--mendeley-root" in capsys.readouterr().err
