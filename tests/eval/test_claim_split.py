"""eval.claim_split：System 1 原文切句、補類型與數字（ROY-686 X11b）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from groundedcoach.counting.rules import load_exercise
from groundedcoach.eval.claim_split import (
    OTHER,
    TYPE_RULES,
    describe_rules,
    numbers,
    sentence_type,
    split,
    to_claim,
)
from groundedcoach.schema import CLAIM_FIELDS
from groundedcoach.verifier.rules_verifier import verify_claim

REPO = Path(__file__).resolve().parents[2]

SYSTEM1 = """**Great job!** You did 6 reps with perfect form. Keep your back straight.

### Form Feedback:
1. Your elbows drifted forward on rep 3 (about 34 degrees). Keep them pinned, e.g. at your sides.
- Lower the weight slowly: rep 5 came down in 0.74 seconds!
* Consider a warm-up set to avoid injury.
很好！你做了 6 下。手肘要夾緊。下放速度太快了，控制在 2 秒。
Form:
---
Keep it up"""


def test_same_text_twice_gives_same_sentences_and_ids():
    a, b = split(SYSTEM1), split(SYSTEM1)
    assert a == b
    assert [s["id"] for s in a] == [f"s{i}" for i in range(1, len(a) + 1)]
    assert [s["index"] for s in a] == list(range(1, len(a) + 1))
    # 換行符號不同（Windows／舊 Mac）也切出一樣的句子
    assert split(SYSTEM1.replace("\n", "\r\n")) == a


def test_split_points_and_cleanup():
    texts = [s["text"] for s in split(SYSTEM1)]
    assert texts == [
        "Great job!",
        "You did 6 reps with perfect form.",
        "Keep your back straight.",
        "Your elbows drifted forward on rep 3 (about 34 degrees).",
        "Keep them pinned, e.g. at your sides.",
        "Lower the weight slowly: rep 5 came down in 0.74 seconds!",
        "Consider a warm-up set to avoid injury.",
        "很好！",
        "你做了 6 下。",
        "手肘要夾緊。",
        "下放速度太快了，控制在 2 秒。",
        "Keep it up",
    ]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Rep 5 took 0.74 s. Slow down.", ["Rep 5 took 0.74 s.", "Slow down."]),
        ("Angle was 7.2 degrees; keep still", ["Angle was 7.2 degrees; keep still"]),
        ('He said "stop." Then go', ['He said "stop."', "Then go"]),
        ("做得好!下一組加油", ["做得好!", "下一組加油"]),
        ("1) first\n2、第二\n(3) third\n> quoted", ["first", "第二", "third", "quoted"]),
        ("# Heading line\nReal sentence", ["Real sentence"]),
        ("Summary:\nRep count: 6 reps total.", ["Rep count: 6 reps total."]),
        ("", []),
        ("   \n\n---\n***", []),
        # 括號裡的縮寫不切
        (
            "Brace first (e.g. tighten the core) then lift.",
            ["Brace first (e.g. tighten the core) then lift."],
        ),
        ("Compare left vs. right. Then rest.", ["Compare left vs. right.", "Then rest."]),
        # 單個 * 和 _ 的強調也拿掉；字中間的 _、算式的 * 不動
        ("Keep a *tight* core. _Slowly_ lower.", ["Keep a tight core.", "Slowly lower."]),
        ("Set rep_count to 3 * 4 or 2*3.", ["Set rep_count to 3 * 4 or 2*3."]),
        ("做得*很*好。", ["做得很好。"]),
    ],
)
def test_split_rules(text, expected):
    assert [s["text"] for s in split(text)] == expected


def test_none_is_empty():
    assert split(None) == []  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "text, ctype",
    [
        ("You did 6 reps.", "count"),
        ("Six reps in total.", "count"),
        ("你做了 6 下。", "count"),
        ("做了三下", "count"),
        # 稱讚字排在次數前面：「完美」要交給 C6 對旗標
        ("You did 6 reps with perfect form.", "encouragement"),
        ("動作非常標準", "encouragement"),
        ("Stop if you feel pain.", "safety"),
        ("Lower the weight slowly.", "tempo"),
        ("控制在 2 秒", "tempo"),
        ("Keep your elbows pinned.", "form"),
        ("膝蓋不要內夾", "form"),
        ("Nice work today!", "encouragement"),
        ("Thanks for sharing.", OTHER),
        # 英文關鍵字要整個字：painting 不是 pain、armchair 不是 arm
        ("Painting an armchair.", OTHER),
    ],
)
def test_sentence_type(text, ctype):
    assert sentence_type(text)[0] == ctype


def test_type_by_records_the_keyword():
    s = split("Keep your elbows pinned.")[0]
    assert (s["type"], s["type_by"]) == ("form", "elbows")
    assert split("Thanks.")[0]["type_by"] is None


def test_numbers_in_order():
    assert numbers("rep 3 at 34 degrees, -2.5 then 0.74") == [3, 34, -2.5, 0.74]
    assert isinstance(numbers("6 reps")[0], int)
    assert numbers("no digits") == []


@pytest.mark.parametrize(
    "text, expected",
    [
        ("你做了6下", [6]),  # 中文緊接數字
        ("第2下的手肘", [2]),
        ("3x10 reps", [3, 10]),
        ("3-5 reps", [3, 5]),  # 範圍不是負數
        ("-5 degrees", [-5]),
        ("rep 7.2", [7.2]),
    ],
)
def test_numbers_edge_cases(text, expected):
    assert numbers(text) == expected


def test_to_claim_is_a_midterm_claim_without_evidence():
    c = to_claim(split("Keep your elbows pinned.")[0])
    assert tuple(c) == CLAIM_FIELDS
    assert c["evidence"] == [] and c["rule_id"] is None and c["required_view"] is None


def test_describe_rules_lists_every_type_in_order():
    doc = describe_rules()
    rows = [line for line in doc.splitlines() if line.startswith("| ") and "Order" not in line]
    assert [r.split("|")[2].strip() for r in rows] == [t for t, _ in TYPE_RULES]
    assert "no language model" in doc


def test_types_drive_the_verifier_on_the_1210_session():
    """類型決定查核項：同一份 session，次數對的過、form 沒證據被擋、「完美」被 C6 擋。"""
    session = json.loads(
        (REPO / "tests/fixtures/verifier/real_1210/session.json").read_text("utf-8")
    )
    rules = load_exercise("bicep_curl", REPO / "src/groundedcoach/exercises")
    n = session["summary"]["reps_counted"]
    text = f"You did {n} reps. You did {n + 2} reps. Keep your torso still. Perfect set!"
    got = [verify_claim(to_claim(s), session, rules) for s in split(text)]
    assert [(v.verdict, v.check) for v in got] == [
        ("supported", "all"),
        ("contradicted", "count"),
        ("unsupported", "evidence"),
        ("contradicted", "praise"),
    ]
