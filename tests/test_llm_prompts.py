"""T3：System 1 簡單 prompt（AC-22）與 Baseline 訊息格式。"""

from __future__ import annotations

import json

import pytest

from groundedcoach.errors import GCError
from groundedcoach.llm.prompts import PROMPT_REFS, baseline_messages, system1_naive_messages


@pytest.fixture
def session(fixtures_dir):
    return json.loads((fixtures_dir / "session_sample.json").read_text())


def _user(msgs):
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert msgs[0]["content"] == "You are a friendly fitness coach."
    return msgs[1]["content"]


def test_system1_naive_zh_en(session):
    zh = _user(system1_naive_messages(session, "zh"))
    en = _user(system1_naive_messages(session, "en"))
    assert '"reps_counted": 2' in zh
    assert "繁體中文" in zh and zh.endswith("Reply in 繁體中文.")
    assert "English" in en and en.endswith("Reply in English.")
    for text in (zh, en):
        for banned in ("evidence", "rule_id", "cannot_judge", "rules://", "perf", "e2e_fps"):
            assert banned not in text
        assert "Give feedback on this set of bicep_curl." in text
    # 只有指令句不同：JSON 部分一模一樣
    assert zh.rsplit("\n\n", 1)[0] == en.rsplit("\n\n", 1)[0]
    payload = json.loads(en.rsplit("\n\n", 1)[0])
    assert list(payload) == [k for k in session if k != "perf"]


def test_system1_does_not_mutate_session(session):
    before = json.dumps(session)
    system1_naive_messages(session, "en")
    assert json.dumps(session) == before


def test_unknown_lang():
    with pytest.raises(GCError, match="lang"):
        system1_naive_messages({"exercise": "squat"}, "fr")


def test_baseline_messages_multimodal():
    msgs = baseline_messages([b"\xff\xd8abc", b"\xff\xd8def"], "squat", "zh")
    parts = msgs[1]["content"]
    assert parts[0]["type"] == "text"
    assert "Count the reps and critique the form." in parts[0]["text"]
    assert parts[0]["text"].endswith("Reply in 繁體中文.")
    imgs = [p for p in parts if p["type"] == "image_url"]
    assert len(imgs) == 2
    assert imgs[0]["image_url"]["url"].startswith("data:image/jpeg;base64,/9h")
    assert PROMPT_REFS == {"system1_naive_v1", "baseline_v1"}
