"""run.py 的離線測試：假的分析（寫真的 JPEG）＋假的模型，不打 API、不需要影片。

跑法：uv run pytest experiments/X5_questions -q
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.errors import GCError
from groundedcoach.standards.loader import load_standards

_spec = importlib.util.spec_from_file_location("x5_run", Path(__file__).with_name("run.py"))
assert _spec is not None and _spec.loader is not None
run = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = run  # dataclass 要從 sys.modules 找得到模組
_spec.loader.exec_module(run)

BANK = load_standards("bicep_curl", EXERCISES_DIR)
CC_FRONT = "bicep_curl_front_alternating_amandaking_yt-owqeyGCYUlE.mp4"
CC_34 = "bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4"
PRIVATE = "boss_side_closeup_secret.mov"  # 私人影片：檔名不能出現在彙整裡


def _session(sid: str, runs_dir: Path, n_reps: int, view: str, *, write: bool = True) -> dict:
    """像 gc analyze --json 的輸出：reps＋頂層 keyframes（ROY-656 的格式），圖真的寫出來。"""
    keyframes = []
    for rep in range(1, n_reps + 1):
        # 時間順序是 mid（上升中段）→ bottom（彎到最緊）→ top（回到起點），session 裡照 role 排
        for role, dt in (("bottom", 0.6), ("mid", 0.3), ("top", 1.0)):  # session 照 role 排
            ref = f"keyframes/{sid}/rep{rep}_{role}.jpg"
            if write:
                (runs_dir / ref).parent.mkdir(parents=True, exist_ok=True)
                img = np.full((480, 360, 3), 40 * rep % 255, np.uint8)
                cv2.imwrite(str(runs_dir / ref), img)
            keyframes.append(
                {
                    "id": f"rep{rep}_{role}",
                    "rep": rep,
                    "role": role,
                    "frame_idx": rep * 30,
                    "t_sec": rep * 2 + dt,
                    "ref": ref,
                    "w": 360,
                    "h": 480,
                    "sha256": "0" * 64,
                }
            )
    reps = [{"rep": r, "counted": True, "view": view} for r in range(1, n_reps + 1)]
    return {"session_id": sid, "exercise": "bicep_curl", "reps": reps, "keyframes": keyframes}


def _analyzer(views: dict[str, tuple[int, str]]):
    def analyze(video: Path, runs_dir: Path) -> dict:
        n, view = views[video.name]
        return _session(video.stem, runs_dir, n, view)

    return analyze


def _asker(calls: list, *, fail_on: frozenset[int] = frozenset(), p_visible: float = 0.9):
    async def ask(frames, context, questions):
        calls.append(([f.role for f in frames], context, [q.question_id for q in questions]))
        rep = int(frames[0].id.split("_")[0].removeprefix("rep"))
        if rep in fail_on:
            raise RuntimeError("boom")
        answers = {}
        for q in questions:
            if q.type == "noul":
                answers[q.question_id] = {
                    "probabilities": {"true": p_visible, "false": round(1 - p_visible, 4)},
                    "raw_confidence": p_visible,
                }
            else:
                opts = list(q.criteria)
                rest = 0.45 / (len(opts) - 1)
                probs = {o: (0.55 if i == 0 else rest) for i, o in enumerate(opts)}
                answers[q.question_id] = {"probabilities": probs, "raw_confidence": 0.55}
        return {"model": "fake/x5", "upstream": "Fake", "cost_usd": 0.0001, "answers": answers}

    return ("fake", 0.7, 0.3, 5.0, ask)


def _videos(tmp_path: Path, names: list[str]) -> Path:
    d = tmp_path / "videos"
    d.mkdir()
    for n in names:
        (d / n).write_bytes(b"not really a video")
    return d


def _args(**kw) -> argparse.Namespace:
    base = dict(videos=[], reps_per_video=3, provider=None, out=None, max_cost_usd=0.05)
    return argparse.Namespace(**(base | kw))


# ---- 挑下 ----


@pytest.mark.parametrize(
    ("n_reps", "picked"),
    [(10, [2, 6, 9]), (6, [2, 4, 5]), (5, [2, 3, 4]), (4, [2, 3, 4]), (3, [1, 2, 3]), (2, [1, 2])],
)
def test_pick_reps_spreads_out_and_skips_first_and_last_when_it_can(n_reps, picked):
    s = _session("s", Path("/nonexistent"), n_reps, "side", write=False)
    assert run.pick_reps(s, 3) == picked
    assert run.pick_reps(s, 1) == [picked[len(picked) // 2]]  # 一下就挑中間


def test_pick_reps_skips_uncounted_reps_and_reps_missing_a_keyframe():
    s = _session("s", Path("/nonexistent"), 5, "side", write=False)
    s["reps"][1]["counted"] = False  # 第 2 下
    s["keyframes"] = [k for k in s["keyframes"] if k["id"] != "rep4_top"]  # 第 4 下少一張
    assert run.pick_reps(s, 5) == [1, 3, 5]


def test_frames_are_sent_in_time_order_and_must_stay_inside_runs(tmp_path):
    s = _session("s", tmp_path, 2, "side")
    frames = run.rep_frames(s, 2, tmp_path)
    assert [f.role for f in frames] == ["mid", "bottom", "top"]
    s["keyframes"][0]["ref"] = "../escape.jpg"
    with pytest.raises(GCError, match="ref"):
        run.rep_frames(s, 1, tmp_path)


def test_cc_by_list_comes_from_sources_md_and_other_videos_get_private_names():
    cc = run.cc_by_videos()
    assert len(cc) == 5 and all(v.license == "CC BY" for v in cc.values())
    named = run.name_videos([Path(CC_34), Path(PRIVATE), Path("b.mp4")], cc)
    assert named[Path(CC_34)].url == "https://www.youtube.com/watch?v=P8MNX2ocp2U"
    assert [named[Path(PRIVATE)].alias, named[Path("b.mp4")].alias] == ["private1", "private2"]


# ---- ask ----


def test_ask_writes_answers_sheet_and_review_and_respects_views(tmp_path, capsys):
    videos = _videos(tmp_path, [CC_FRONT, CC_34, PRIVATE])
    analyze = _analyzer({CC_FRONT: (6, "front"), CC_34: (4, "34"), PRIVATE: (5, "side")})
    calls: list = []
    out = tmp_path / "out"
    rc = run.cmd_ask(_args(videos=[str(videos)], out=str(out)), analyze, _asker(calls))
    assert rc == 0
    assert len(calls) == 9  # 3 支 × 3 下
    roles, context, _ = calls[0]
    assert roles == ["mid", "bottom", "top"] and "in time order" in context
    rows = [json.loads(x) for x in (out / "answers.jsonl").read_text().splitlines()]
    assert len(rows) == 9 and {r["video"] for r in rows} >= {"private1"}
    front = next(r for r in rows if r["view"] == "front")
    side = next(r for r in rows if r["view"] == "side")
    # 正面不問上臂、軀幹；側面不問手肘外飄（題庫的 applicable_views）
    assert set(front["skipped"]) == {"upper_arm_swing", "torso_swing"}
    assert side["skipped"] == ["elbow_flare"]
    a = side["answers"]["upper_arm_swing"]
    assert a["choice"] == "none" and a["verdict"] == "cannot_tell"  # 0.55 < 0.7
    assert side["answers"]["arm_visible"]["verdict"] == "true"
    run_id = rows[0]["run"]
    sheet = (out / f"sheet-{run_id}.html").read_text()
    assert sheet.count("<img") == 27 and "runs/keyframes/" in sheet
    with (out / f"review-{run_id}.csv").open(encoding="utf-8-sig") as fh:
        review = list(csv.DictReader(fh))
    assert len(review) == 9
    assert review[0]["upper_arm_swing"] in ("— (view)", "cannot_tell (none 0.55)")
    assert "X5 ask: 9/9 reps answered" in capsys.readouterr().out


def test_model_error_is_recorded_and_the_run_goes_on(tmp_path):
    videos = _videos(tmp_path, [CC_34])
    out = tmp_path / "out"
    rc = run.cmd_ask(
        _args(videos=[str(videos)], out=str(out)),
        _analyzer({CC_34: (3, "34")}),
        _asker([], fail_on=frozenset({2})),
    )
    rows = [json.loads(x) for x in (out / "answers.jsonl").read_text().splitlines()]
    assert rc == 1
    assert [r["error"] for r in rows] == [None, "RuntimeError", None]


def test_video_without_keyframes_is_skipped_with_a_reason(tmp_path, capsys):
    videos = _videos(tmp_path, [CC_34, PRIVATE])

    def analyze(video, runs_dir):
        s = _session(video.stem, runs_dir, 3, "34")
        if video.name == PRIVATE:
            s.pop("keyframes")  # ROY-656 還沒進來時的樣子
        return s

    rc = run.cmd_ask(_args(videos=[str(videos)], out=str(tmp_path / "o")), analyze, _asker([]))
    out = capsys.readouterr().out
    assert rc == 1 and "private1" in out and "ROY-656" in out


def test_malformed_keyframe_skips_only_that_video(tmp_path, capsys):
    videos = _videos(tmp_path, [CC_34, PRIVATE])

    def analyze(video, runs_dir):
        s = _session(video.stem, runs_dir, 5, "34")
        if video.name == PRIVATE:
            del s["keyframes"][3]["t_sec"]
            s["keyframes"].append(None)
        return s

    rc = run.cmd_ask(_args(videos=[str(videos)], out=str(tmp_path / "o")), analyze, _asker([]))
    out = capsys.readouterr().out
    assert rc == 1 and "SKIP private1" in out and "X5 ask: 3/3 reps answered" in out


def test_relative_out_dir_works(tmp_path, monkeypatch):
    videos = _videos(tmp_path, [CC_34])
    monkeypatch.chdir(tmp_path)
    rc = run.cmd_ask(
        _args(videos=[str(videos)], out="rel/out"), _analyzer({CC_34: (5, "34")}), _asker([])
    )
    assert rc == 0
    reps = json.loads((tmp_path / "rel/out/reps.json").read_text())
    assert reps[0]["frames"][0]["path"].startswith("runs/keyframes/")


def test_second_ask_reuses_the_same_reps_without_analysis(tmp_path):
    videos = _videos(tmp_path, [CC_34])
    out = tmp_path / "out"
    run.cmd_ask(
        _args(videos=[str(videos)], out=str(out)), _analyzer({CC_34: (5, "34")}), _asker([])
    )

    def no_analysis(video, runs_dir):
        raise AssertionError("不該重跑分析")

    calls: list = []
    assert run.cmd_ask(_args(out=str(out)), no_analysis, _asker(calls)) == 0
    assert len(calls) == 3


def test_ask_goes_through_the_real_form_judge_provider(tmp_path, monkeypatch, capsys):
    """不注入假的 asker：--provider fake 走 ROY-606 的 get_provider、FrameRef、ProviderReply。"""
    for var in ("GC_JUDGE_PROVIDER", "GC_JUDGE_FAKE_SCRIPT", "GC_JUDGE_YES_MIN", "GC_JUDGE_NO_MAX"):
        monkeypatch.delenv(var, raising=False)
    videos = _videos(tmp_path, [CC_34, CC_FRONT])
    out = tmp_path / "out"
    analyze = _analyzer({CC_34: (5, "34"), CC_FRONT: (5, "front")})
    rc = run.cmd_ask(_args(videos=[str(videos)], out=str(out), provider="fake"), analyze)
    assert rc == 0, capsys.readouterr().out
    rows = [json.loads(x) for x in (out / "answers.jsonl").read_text().splitlines()]
    assert len(rows) == 6 and {r["provider"] for r in rows} == {"fake"}
    assert {r["model"] for r in rows} == {"fake/judge-v0"}
    side = rows[0]  # 34side 先排
    # 606 的假模型：可見性題 0.9「是」；單選題第一個選項 0.8（≥ 0.7 就是那個選項）
    assert side["answers"]["arm_visible"] == {
        "probabilities": {"true": 0.9, "false": 0.1},
        "raw_confidence": None,
        "choice": "true",
        "confidence": 0.9,
        "verdict": "true",
    }
    assert side["answers"]["upper_arm_swing"]["verdict"] == "none"
    assert side["answers"]["top_range"]["verdict"] == "full"
    assert side["skipped"] == ["elbow_flare"]
    assert set(rows[-1]["skipped"]) == {"upper_arm_swing", "torso_swing"}  # 正面


def test_unknown_provider_is_a_usage_error(tmp_path, monkeypatch):
    monkeypatch.delenv("GC_JUDGE_PROVIDER", raising=False)
    with pytest.raises(GCError, match="nope"):
        run.judge_asker("nope")


# ---- summarize ----


def _fill_review(path: Path, n: int, reviewer: str = "Roy") -> None:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
        fields = list(rows[0])
    for i, r in enumerate(rows[:n]):
        r["reviewer"] = reviewer
        for q in BANK.questions:
            if r[q.question_id] != "— (view)":
                r[f"{q.question_id}_human"] = (
                    "不合理" if (i, q.question_id) == (0, "top_range") else "合理"
                )
        r["notes"] = "top frame is mid-rise | blurry" if i == 0 else ""
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def _seven_videos(tmp_path: Path) -> tuple[Path, str]:
    cc = list(run.cc_by_videos())
    names = [*cc, "boss_secret_a.mov", "boss_secret_b.mp4"]
    videos = _videos(tmp_path, names)
    views = {n: (6, "front" if "front" in n else "34" if "34" in n else "side") for n in names}
    out = tmp_path / "out"
    run.cmd_ask(_args(videos=[str(videos)], out=str(out)), _analyzer(views), _asker([]))
    run_id = json.loads((out / "answers.jsonl").read_text().splitlines()[0])["run"]
    return out, run_id


def test_summarize_needs_20_reviewed_reps(tmp_path, capsys):
    out, run_id = _seven_videos(tmp_path)  # 7 支 × 3 下 = 21 下
    _fill_review(out / f"review-{run_id}.csv", 19)
    assert run.main(["summarize", "--out", str(out)]) == 1
    assert "reviewed 19 reps < 20" in capsys.readouterr().out


def test_summarize_tables_and_frames_only_for_cc_by(tmp_path):
    out, run_id = _seven_videos(tmp_path)
    _fill_review(out / f"review-{run_id}.csv", 21)
    frames = tmp_path / "frames"
    assert run.main(["summarize", "--out", str(out), "--frames-out", str(frames)]) == 0
    md = (out / f"summary-{run_id}.md").read_text()
    assert "Reviewed reps: 21 by Roy" in md
    # 第一下的 top_range 標不合理；假模型每題第一個選項 0.55（低於 0.7 → cannot_tell）
    assert "| `top_range` | cannot_tell 21 | full 21 (0.55) | 20 / 1 / 0 |" in md
    assert md.count("\n| ") >= 21 + 6  # 每下一列＋每題一列
    assert "top frame is mid-rise / blurry" in md  # 備註裡的 | 不會弄壞表格
    first = json.loads((out / "answers.jsonl").read_text().splitlines()[0])
    if first["license"] == "CC BY":
        assert len(list(frames.glob("*.jpg"))) == 3 and "CC BY" in md
    assert "secret" not in md and "private1" in md  # 私人影片只用 private1、private2，不帶檔名


def test_summarize_uses_the_question_ids_of_that_run(tmp_path):
    out, run_id = _seven_videos(tmp_path)
    path = out / "answers.jsonl"
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    for r in rows:  # 假裝那一輪的題庫只有兩題，其中一題後來改名了
        r["question_ids"] = ["arm_visible", "old_name"]
        r["answers"]["old_name"] = r["answers"].pop("top_range")
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    run.main(["summarize", "--out", str(out)])
    md = (out / f"summary-{run_id}.md").read_text()
    assert "| `old_name` |" in md and "`top_range`" not in md


def test_summarize_rejects_unknown_marks(tmp_path):
    out, run_id = _seven_videos(tmp_path)
    path = out / f"review-{run_id}.csv"
    text = path.read_text(encoding="utf-8-sig").splitlines()
    head = text[0].split(",")
    cells = text[1].split(",")
    cells[head.index("top_range_human")] = "maybe"
    path.write_text("\n".join([text[0], ",".join(cells), *text[2:]]), encoding="utf-8-sig")
    assert run.main(["summarize", "--out", str(out)]) == 2


def test_summarize_without_answers_is_a_usage_error(tmp_path, capsys):
    assert run.main(["summarize", "--out", str(tmp_path)]) == 2
    assert "先跑 ask" in capsys.readouterr().err
