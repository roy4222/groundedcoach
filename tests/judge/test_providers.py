"""JudgeProvider 介面：provider 檔自動載入、用設定選、壞檔指出檔名；模型回壞格式標 bad_response。"""

from __future__ import annotations

import sys

import anyio
import pytest

from groundedcoach.errors import GCError
from groundedcoach.judge import providers, service
from groundedcoach.judge.models import ProviderAnswer, ProviderReply
from groundedcoach.judge.providers import JudgeProvider, available, get_provider
from groundedcoach.judge.providers.fake import FakeProvider

PROVIDER_FILE = """
from groundedcoach.judge.models import ProviderAnswer, ProviderReply
from groundedcoach.judge.providers import JudgeProvider


class EchoProvider(JudgeProvider):
    name = "__NAME__"

    async def ask(self, frames, context, questions):
        answers = {q.question_id: ProviderAnswer({"true": 0.95, "false": 0.05})
                   if q.type == "noul" else None for q in questions}
        return ProviderReply(answers={k: v for k, v in answers.items() if v}, model="echo/1")


PROVIDER = __CLS__
"""


@pytest.fixture
def extra_providers(tmp_path, monkeypatch):
    """在暫存資料夾放 provider 檔，接到 providers 套件的搜尋路徑（不動 src/）。"""
    d = tmp_path / "providers"
    d.mkdir()
    monkeypatch.setattr(providers, "__path__", [*providers.__path__, str(d)])
    added: list[str] = []

    def write(stem: str, name: str = "echo", cls: str = "EchoProvider") -> None:
        body = PROVIDER_FILE.replace("__NAME__", name).replace("__CLS__", cls)
        (d / f"{stem}.py").write_text(body, encoding="utf-8")
        added.append(f"{providers.__name__}.{stem}")

    yield write
    for mod in added:
        sys.modules.pop(mod, None)


def test_fake_is_the_default_provider(judge_env):
    assert "fake" in available()
    assert isinstance(get_provider(judge_env.settings()), FakeProvider)


def test_a_new_provider_file_is_loaded_automatically(judge_env, extra_providers):
    extra_providers("echo")
    assert set(available()) >= {"fake", "echo"}
    p = get_provider(judge_env.settings(provider="echo"))
    assert type(p).__name__ == "EchoProvider" and isinstance(p, JudgeProvider)


def test_unknown_provider_lists_what_exists(judge_env):
    with pytest.raises(GCError, match="'nope' 不存在；可用：.*fake"):
        get_provider(judge_env.settings(provider="nope"))


def test_broken_provider_files_name_the_file(extra_providers):
    extra_providers("dup", name="fake")
    with pytest.raises(GCError, match="名稱 'fake' 重複：.*dup.py"):
        available()


def test_provider_file_that_fails_to_import_names_the_file(extra_providers, tmp_path):
    extra_providers("broken")
    path = next(p for p in providers.__path__ if p.startswith(str(tmp_path)))
    with open(f"{path}/broken.py", "a", encoding="utf-8") as f:
        f.write("\nimport no_such_sdk_for_judge\n")
    with pytest.raises(GCError, match="broken.py: 載入失敗：ModuleNotFoundError"):
        available()


def test_provider_file_without_provider_class(extra_providers):
    extra_providers("bad", cls="None")
    with pytest.raises(GCError, match="bad.py: 缺 PROVIDER"):
        available()


# ---- 模型回壞格式 ---------------------------------------------------------------------


class _Scripted(JudgeProvider):
    name = "scripted"

    def __init__(self, reply):
        self.reply = reply

    async def ask(self, frames, context, questions):
        return self.reply


def _ask(judge_env, reply, **kw):
    return anyio.run(
        lambda: service.ask_rep(
            "demo-bicep-0001",
            "judge_curl",
            2,
            judge_env.frame_ids(2),
            settings=judge_env.settings(),
            provider=_Scripted(reply),
            **kw,
        )
    )


VISIBLE = {
    "body_in_frame": ProviderAnswer({"true": 0.9, "false": 0.1}),
    "arm_visible": ProviderAnswer({"true": 0.9, "false": 0.1}),
}


@pytest.mark.parametrize(
    "answer",
    [
        None,  # 缺題
        ProviderAnswer({"yes": 0.9, "no": 0.1}),  # 不認得的選項
        ProviderAnswer({"true": 0.9, "false": 0.5}),  # 加總不是 1
        ProviderAnswer({"true": 1.2, "false": -0.2}),  # 超出 0..1
        ProviderAnswer({"true": float("nan"), "false": 0.5}),
        ProviderAnswer({"true": True, "false": False}),  # 布林不算機率
        {"true": 0.9, "false": 0.1},  # 不是 ProviderAnswer
    ],
)
def test_bad_answer_marks_only_that_question(judge_env, answer):
    answers = dict(VISIBLE, upper_arm_swing=ProviderAnswer({"none": 1.0}))
    if answer is not None:
        answers["trunk_swing"] = answer
    got = {r["question_id"]: r for r in _ask(judge_env, ProviderReply(answers, model="m"))}
    assert got["trunk_swing"]["judgeable"] is False
    assert got["trunk_swing"]["reason"] == "bad_response"
    assert got["upper_arm_swing"]["judgeable"] is True  # 缺的選項算 0
    assert got["upper_arm_swing"]["probabilities"]["slight"] == 0.0
    assert judge_env.log_lines() and '"outcome": "bad_response"' in judge_env.log_lines()[-1]


def test_bad_visibility_answer_blocks_the_whole_rep(judge_env):
    reply = ProviderReply({"body_in_frame": VISIBLE["body_in_frame"]}, model="m")
    got = {r["question_id"]: (r["judgeable"], r["reason"]) for r in _ask(judge_env, reply)}
    assert got == {
        "body_in_frame": (True, None),
        "arm_visible": (False, "bad_response"),  # 缺這題：看不出看不看得到
        "upper_arm_swing": (False, "bad_response"),
        "trunk_swing": (False, "bad_response"),
        "control": (False, "bad_response"),
    }


def test_reply_of_the_wrong_type_is_bad_response(judge_env):
    results = _ask(judge_env, {"answers": {}})
    assert {(r["judgeable"], r["reason"], r["model"]) for r in results} == {
        (False, "bad_response", None)
    }


def test_raw_confidence_goes_to_the_log_only(judge_env):
    answers = dict(VISIBLE)
    answers["trunk_swing"] = ProviderAnswer({"true": 0.1, "false": 0.9}, raw_confidence=0.61)
    results = _ask(
        judge_env, ProviderReply(answers, model="m", cost_usd=0.0001), question_ids=["trunk_swing"]
    )
    got = {r["question_id"]: r for r in results}
    assert got["trunk_swing"]["confidence"] == 0.9  # 回傳的是選中選項的機率
    assert "0.61" in judge_env.log_lines()[-1] and '"cost_usd": 0.0001' in judge_env.log_lines()[-1]
