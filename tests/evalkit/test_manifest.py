"""evalkit.manifest：資料集資料夾 → 影片清單（誰、哪個動作、好或壞、哪個視角）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from groundedcoach.errors import GCError
from groundedcoach.evalkit.manifest import counts_markdown, parse_exercises, scan, summarize


def touch(root: Path, rel: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\x00")
    return p


def test_scan_reads_subject_exercise_quality_view_from_filename(tmp_path):
    touch(tmp_path, "bicep_curl/good/subject_3_bicep_curl_good_side.mp4")
    touch(tmp_path, "squat/bad/subject_12_squat_bad_diagonal.mp4")

    m = scan(tmp_path)

    assert [(e.subject, e.exercise, e.quality, e.view, e.rel) for e in m.entries] == [
        ("3", "bicep_curl", "good", "side", "bicep_curl/good/subject_3_bicep_curl_good_side.mp4"),
        ("12", "squat", "bad", "diagonal", "squat/bad/subject_12_squat_bad_diagonal.mp4"),
    ]
    assert m.rejects == []


def test_scan_rejects_videos_with_bad_names_and_says_why(tmp_path):
    touch(tmp_path, "bicep_curl/good/IMG_1234.mp4")
    touch(tmp_path, "bicep_curl/good/subject_3_bicep_curl_good_top.mp4")
    touch(tmp_path, "yoga/good/subject_3_yoga_good_side.mp4")

    m = scan(tmp_path)

    assert m.entries == []
    reasons = dict(m.rejects)
    assert set(reasons) == {
        "bicep_curl/good/IMG_1234.mp4",
        "bicep_curl/good/subject_3_bicep_curl_good_top.mp4",
        "yoga/good/subject_3_yoga_good_side.mp4",
    }
    assert "subject_<ID>_<exercise>_<quality>_<view>" in reasons["bicep_curl/good/IMG_1234.mp4"]
    assert "top" in reasons["bicep_curl/good/subject_3_bicep_curl_good_top.mp4"]
    assert "yoga" in reasons["yoga/good/subject_3_yoga_good_side.mp4"]


def test_scan_ignores_non_video_files_and_macos_leftovers(tmp_path):
    touch(tmp_path, "README.md")
    touch(tmp_path, "bicep_curl/.DS_Store")
    touch(tmp_path, "__MACOSX/bicep_curl/good/._subject_3_bicep_curl_good_side.mp4")
    touch(tmp_path, "bicep_curl/good/._subject_3_bicep_curl_good_side.mp4")

    m = scan(tmp_path)

    assert m.entries == []
    assert m.rejects == []


def test_scan_rejects_when_folder_and_filename_disagree(tmp_path):
    touch(tmp_path, "Squat/Good/subject_3_bicep_curl_good_side.mp4")
    touch(tmp_path, "Bicep Curl/bad/subject_4_bicep_curl_good_side.mp4")
    touch(tmp_path, "Bicep Curl/Good/subject_5_bicep_curl_good_side.mp4")

    m = scan(tmp_path)

    assert [e.subject for e in m.entries] == ["5"]
    reasons = dict(m.rejects)
    assert "squat" in reasons["Squat/Good/subject_3_bicep_curl_good_side.mp4"]
    assert "bad" in reasons["Bicep Curl/bad/subject_4_bicep_curl_good_side.mp4"]


def test_subject_ids_with_leading_zeros_are_the_same_person(tmp_path):
    touch(tmp_path, "subject_03_squat_good_front.mp4")
    touch(tmp_path, "subject_3_squat_bad_front.mp4")

    m = scan(tmp_path)

    assert {e.subject for e in m.entries} == {"3"}


def test_parse_exercises_accepts_the_four_we_do():
    assert parse_exercises("bicep_curl, squat,shoulder,back") == (
        "bicep_curl",
        "squat",
        "shoulder",
        "back",
    )


@pytest.mark.parametrize("excluded", ["abs", "push_up", "tricep"])
def test_parse_exercises_refuses_exercises_we_do_not_do(excluded):
    with pytest.raises(GCError, match="不處理"):
        parse_exercises(f"squat,{excluded}")


@pytest.mark.parametrize("arg", ["curl", "", " , "])
def test_parse_exercises_refuses_unknown_or_empty_and_lists_valid_names(arg):
    with pytest.raises(GCError, match="bicep_curl, squat, shoulder, back"):
        parse_exercises(arg)


def test_select_keeps_only_requested_exercises(tmp_path):
    touch(tmp_path, "subject_1_squat_good_front.mp4")
    touch(tmp_path, "subject_1_back_good_front.mp4")
    touch(tmp_path, "subject_1_abs_good_front.mp4")

    m = scan(tmp_path)

    assert [e.exercise for e in m.select(("squat", "back"))] == ["back", "squat"]


def _small_dataset(root: Path):
    for rel in (
        "subject_1_squat_good_front.mp4",
        "subject_2_squat_good_front.mp4",
        "subject_2_squat_good_side.mp4",
        "subject_1_squat_bad_diagonal.mp4",
        "subject_7_back_bad_side.mp4",
    ):
        touch(root, rel)
    return scan(root)


def test_summarize_counts_people_and_videos(tmp_path):
    s = summarize(_small_dataset(tmp_path).entries)

    assert s["n_videos"] == 5
    assert s["subjects"] == ["1", "2", "7"]
    assert s["counts"]["squat"]["good"] == {"front": 2, "side": 1, "diagonal": 0}
    assert s["counts"]["back"]["bad"] == {"front": 0, "side": 1, "diagonal": 0}


def test_counts_markdown_has_one_row_per_exercise_and_quality(tmp_path):
    table = counts_markdown(_small_dataset(tmp_path).entries)

    assert table.splitlines() == [
        "| 動作 | 好壞 | front | side | diagonal | 小計 | 人數 |",
        "|---|---|---:|---:|---:|---:|---:|",
        "| back | good | 0 | 0 | 0 | 0 | 0 |",
        "| back | bad | 0 | 1 | 0 | 1 | 1 |",
        "| squat | good | 2 | 1 | 0 | 3 | 2 |",
        "| squat | bad | 0 | 0 | 1 | 1 | 1 |",
        "| 合計 |  | 2 | 2 | 1 | 5 | 3 |",
    ]


def test_scan_rejects_when_view_folder_and_filename_disagree(tmp_path):
    touch(tmp_path, "squat/good/front/subject_1_squat_good_side.mp4")

    m = scan(tmp_path)

    assert m.entries == []
    assert "front" in dict(m.rejects)["squat/good/front/subject_1_squat_good_side.mp4"]


def test_known_filename_typo_is_accepted_only_when_the_folder_confirms_it(tmp_path):
    # 資料集 v3 實際有這支：檔名寫 bicep，資料夾是 bicep_curl/good/side
    touch(tmp_path, "bicep_curl/good/side/subject_003_bicep_good_side.mp4")
    touch(tmp_path, "subject_004_bicep_good_side.mp4")  # 沒有資料夾佐證

    m = scan(tmp_path)

    assert [(e.subject, e.exercise, e.rel) for e in m.entries] == [
        ("3", "bicep_curl", "bicep_curl/good/side/subject_003_bicep_good_side.mp4")
    ]
    assert m.notes == [
        (
            "bicep_curl/good/side/subject_003_bicep_good_side.mp4",
            "檔名寫 bicep，依資料夾判定為 bicep_curl",
        )
    ]
    assert "bicep" in dict(m.rejects)["subject_004_bicep_good_side.mp4"]
