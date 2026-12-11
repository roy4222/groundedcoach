"""evalkit.build：一行指令跑清單 → 切分 → 關鍵點快取；第二次直接讀快取。"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from groundedcoach.config import Settings
from groundedcoach.evalkit.build import main
from tests.test_pipeline import make_synthetic_video


@pytest.fixture
def dataset(tmp_path) -> Path:
    root = tmp_path / "mendeley"
    for n, (s, q) in enumerate([("1", "good"), ("1", "bad"), ("2", "good"), ("2", "bad")]):
        p = root / "squat" / q / f"subject_{s}_squat_{q}_side.mp4"
        p.parent.mkdir(parents=True, exist_ok=True)
        make_synthetic_video(p, seconds=1.0 + n / 10, fps=10)  # 長度不同 ⇒ 內容不同
    (root / "squat" / "good" / "IMG_0001.mp4").write_bytes(b"\x00")  # 檔名不合規則
    (root / "squat" / "bad" / "subject_3_squat_bad_front.mp4").write_bytes(b"broken")  # 壞檔
    p = root / "back" / "good" / "subject_1_back_good_front.mp4"  # 沒選的動作
    p.parent.mkdir(parents=True)
    make_synthetic_video(p, seconds=1.7, fps=10)  # 和 squat 1 號長度不同 ⇒ 內容不重複
    return root


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_build_writes_manifest_split_and_pose_cache_then_reuses_it(dataset, settings, tmp_path):
    out = tmp_path / "out"
    argv = ["--root", str(dataset), "--exercises", "squat", "--out", str(out)]

    assert main(argv, settings=settings) == 0

    manifest = _rows(out / "manifest.csv")
    assert sorted(r["rel"] for r in manifest) == [
        "squat/bad/subject_1_squat_bad_side.mp4",
        "squat/bad/subject_2_squat_bad_side.mp4",
        "squat/bad/subject_3_squat_bad_front.mp4",
        "squat/good/subject_1_squat_good_side.mp4",
        "squat/good/subject_2_squat_good_side.mp4",
    ]
    by_subject = {}
    for r in manifest:
        by_subject.setdefault(r["subject"], set()).add(r["split"])
    assert all(len(splits) == 1 for splits in by_subject.values())
    assert {r["rel"]: r["reason"] for r in _rows(out / "rejects.csv")} == {
        "squat/good/IMG_0001.mp4": "檔名不符合 subject_<ID>_<exercise>_<quality>_<view>"
    }

    first = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert first["pose_backend"] == "fake_sine"
    assert (first["n_videos"], first["cache_hits"], first["cache_misses"]) == (5, 0, 4)
    assert [f["rel"] for f in first["failed"]] == ["squat/bad/subject_3_squat_bad_front.mp4"]
    assert first["failed"][0]["reason"]
    assert (out / "pose_cache" / "fake_sine").is_dir()

    assert main(argv, settings=settings) == 0

    second = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert (second["cache_hits"], second["cache_misses"]) == (4, 0)
    assert len(second["failed"]) == 1
    videos = _rows(out / "videos.csv")
    assert {r["status"] for r in videos} == {"cache", "failed"}
    frames = {r["rel"]: r["n_frames"] for r in videos if r["status"] == "cache"}
    assert frames == {
        "squat/good/subject_1_squat_good_side.mp4": "10",
        "squat/bad/subject_1_squat_bad_side.mp4": "11",
        "squat/good/subject_2_squat_good_side.mp4": "12",
        "squat/bad/subject_2_squat_bad_side.mp4": "13",
    }
    assert second["duplicate_content"] == []


def test_identical_files_under_different_names_are_reported(dataset, settings, tmp_path):
    src = dataset / "squat" / "good" / "subject_1_squat_good_side.mp4"
    copy = dataset / "squat" / "bad" / "subject_1_squat_bad_front.mp4"  # 同一支片標成壞
    copy.write_bytes(src.read_bytes())
    out = tmp_path / "out"

    main(["--root", str(dataset), "--exercises", "squat", "--out", str(out)], settings=settings)

    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["duplicate_content"] == [
        ["squat/bad/subject_1_squat_bad_front.mp4", "squat/good/subject_1_squat_good_side.mp4"]
    ]
    # PM 12/11：內容相同的整組排除，不進計次與 X2
    excluded = {r["rel"]: r["excluded"] for r in _rows(out / "videos.csv")}
    assert excluded["squat/bad/subject_1_squat_bad_front.mp4"] == "duplicate_content"
    assert excluded["squat/good/subject_1_squat_good_side.mp4"] == "duplicate_content"
    assert excluded["squat/good/subject_2_squat_good_side.mp4"] == ""
    assert summary["n_usable"] == 6 - 1 - 2  # 6 支：1 支壞檔、2 支重複
    status = {r["rel"]: r["count_status"] for r in _rows(out / "videos.csv")}
    assert status["squat/bad/subject_1_squat_bad_front.mp4"] == "excluded"


def test_videos_csv_reports_mean_keypoint_confidence(dataset, settings, tmp_path):
    out = tmp_path / "out"

    main(["--root", str(dataset), "--exercises", "squat", "--out", str(out)], settings=settings)

    rows = {r["rel"]: r for r in _rows(out / "videos.csv")}
    ok = rows["squat/good/subject_1_squat_good_side.mp4"]
    assert float(ok["mean_kp_conf"]) == pytest.approx(0.9)  # fake_pose.SCORE
    assert rows["squat/bad/subject_3_squat_bad_front.mp4"]["mean_kp_conf"] == ""  # 壞檔


def test_limit_processes_only_the_first_n_videos(dataset, settings, tmp_path):
    out = tmp_path / "out"

    main(
        ["--root", str(dataset), "--exercises", "squat", "--out", str(out), "--limit", "2"],
        settings=settings,
    )

    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["n_videos"] == 2
    assert len(_rows(out / "manifest.csv")) == 5  # 清單照樣完整


@pytest.mark.parametrize(
    "argv, message",
    [
        (["--exercises", "abs"], "不處理"),
        (["--exercises", "squat", "--root", "/nonexistent/mendeley"], "/nonexistent/mendeley"),
    ],
)
def test_usage_errors_exit_2_with_one_line(argv, message, dataset, settings, tmp_path, capsys):
    if "--root" not in argv:
        argv = [*argv, "--root", str(dataset)]

    rc = main([*argv, "--out", str(tmp_path / "out")], settings=settings)

    assert rc == 2
    assert message in capsys.readouterr().err


def test_summary_lists_filename_typos_accepted_by_folder(dataset, settings, tmp_path):
    known = dataset / "bicep_curl" / "good" / "side" / "subject_3_bicep_good_side.mp4"
    unknown = dataset / "squat" / "good" / "side" / "subject_9_sqaut_good_side.mp4"
    for p in (known, unknown):
        p.parent.mkdir(parents=True)
        make_synthetic_video(p, seconds=0.5, fps=10)
    out = tmp_path / "out"

    main(["--root", str(dataset), "--exercises", "squat", "--out", str(out)], settings=settings)

    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["notes"] == [
        {
            "rel": "bicep_curl/good/side/subject_3_bicep_good_side.mp4",
            "note": "檔名寫 bicep，依資料夾判定為 bicep_curl",
        }
    ]
    rejected = {r["rel"] for r in _rows(out / "rejects.csv")}
    assert "squat/good/side/subject_9_sqaut_good_side.mp4" in rejected  # 不在已知筆誤清單


def test_build_counts_reps_where_a_plugin_exists_and_writes_a_spotcheck(tmp_path, settings):
    root = tmp_path / "m"
    curls = [
        root / "bicep_curl" / "good" / "side" / f"subject_{s}_bicep_curl_good_side.mp4"
        for s in (1, 2)
    ]
    back = root / "back" / "good" / "side" / "subject_1_back_good_side.mp4"
    for p, sec in ((curls[0], 13.0), (curls[1], 13.1), (back, 2.0)):
        p.parent.mkdir(parents=True, exist_ok=True)
        make_synthetic_video(p, seconds=sec, fps=10)
    out = tmp_path / "out"
    argv = ["--root", str(root), "--exercises", "bicep_curl,back", "--out", str(out)]

    assert main(argv, settings=settings) == 0

    videos = {r["rel"]: r for r in _rows(out / "videos.csv")}
    curl_rel = "bicep_curl/good/side/subject_1_bicep_curl_good_side.mp4"
    assert (videos[curl_rel]["count_status"], videos[curl_rel]["n_counted"]) == ("counted", "5")
    back_rel = "back/good/side/subject_1_back_good_side.mp4"
    assert (videos[back_rel]["count_status"], videos[back_rel]["n_counted"]) == ("no_plugin", "")
    reps = _rows(out / "reps.csv")
    assert sum(r["counted"] == "True" for r in reps) == 10
    assert {r["exercise"] for r in reps} == {"bicep_curl"}
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["rep_counts"] == {"bicep_curl": {"5": 2}}

    review = out / "spotcheck" / "review.csv"
    rows = _rows(review)
    assert len(rows) == len(reps)  # 不到 50 下就全拿
    assert len(list((out / "spotcheck").glob("*.jpg"))) == 3 * len(reps)

    rows[0]["verdict"] = "ok"  # 人填了一筆；重跑不能蓋掉
    with review.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    assert main(argv, settings=settings) == 0
    assert _rows(review)[0]["verdict"] == "ok"


def _tiny_dataset(root: Path) -> None:
    """squat 有 1–6 號、back 只有 1–4 號（舊做法這組人數會換邊）；每支內容不同。"""
    n = 0
    for ex, subjects in (("squat", range(1, 7)), ("back", range(1, 5))):
        for s in subjects:
            p = root / ex / "good" / "side" / f"subject_{s}_{ex}_good_side.mp4"
            p.parent.mkdir(parents=True, exist_ok=True)
            make_synthetic_video(p, seconds=0.3 + n / 10, fps=10)
            n += 1


def _split_of(out: Path) -> dict[str, str]:
    return {r["subject"]: r["split"] for r in _rows(out / "manifest.csv")}


def test_split_does_not_depend_on_which_exercises_are_selected(tmp_path, settings):
    # 審查 r1 必修 1：同一個人不能因為 --exercises 不同而換邊
    root = tmp_path / "m"
    _tiny_dataset(root)
    common = ["--root", str(root), "--spotcheck", "0", "--test-frac", "0.5"]

    main([*common, "--out", str(tmp_path / "all")], settings=settings)
    main([*common, "--exercises", "back", "--out", str(tmp_path / "back")], settings=settings)

    full = _split_of(tmp_path / "all")
    only_back = _split_of(tmp_path / "back")
    assert set(only_back) == {"1", "2", "3", "4"}
    assert only_back == {s: full[s] for s in only_back}


def test_duplicate_across_exercises_is_excluded_even_if_only_one_side_is_selected(
    tmp_path, settings
):
    # 審查 r1 必修 2：subject_007 back＝squat 那種跨動作重複，只選 squat 也要排除
    root = tmp_path / "m"
    _tiny_dataset(root)
    src = root / "back" / "good" / "side" / "subject_1_back_good_side.mp4"
    dup = root / "squat" / "good" / "side" / "subject_1_squat_good_side.mp4"
    dup.write_bytes(src.read_bytes())
    out = tmp_path / "out"

    main(["--root", str(root), "--exercises", "squat", "--out", str(out)], settings=settings)

    excluded = {r["rel"]: r["excluded"] for r in _rows(out / "videos.csv")}
    assert excluded["squat/good/side/subject_1_squat_good_side.mp4"] == "duplicate_content"
    assert excluded["squat/good/side/subject_2_squat_good_side.mp4"] == ""
