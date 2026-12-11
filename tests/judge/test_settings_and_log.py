"""門檻設定的檢查、呼叫紀錄的守門（不寫影像、不寫金鑰）、真的經 stdio 啟動主 MCP server 呼叫一次。"""

from __future__ import annotations

import json
import os
import sys

import anyio
import pytest

from groundedcoach.config import REPO_ROOT
from groundedcoach.errors import GCError
from groundedcoach.judge import call_log
from groundedcoach.judge.settings import JudgeSettings, load_judge_settings


def test_defaults_are_the_proposed_thresholds(judge_env):
    s = load_judge_settings()
    assert (s.provider, s.yes_min, s.no_max, s.visible_min, s.timeout_s) == (
        "fake",
        0.7,
        0.3,
        0.5,
        10.0,
    )
    assert s.runs_dir == judge_env.runs_dir


@pytest.mark.parametrize(
    "env, expect",
    [
        ({"GC_JUDGE_YES_MIN": "0.3", "GC_JUDGE_NO_MAX": "0.3"}, "NO_MAX < GC_JUDGE_YES_MIN"),
        ({"GC_JUDGE_YES_MIN": "1.5"}, "≤ 1"),
        ({"GC_JUDGE_VISIBLE_MIN": "-0.1"}, "VISIBLE_MIN"),
        ({"GC_JUDGE_TIMEOUT_S": "0"}, "TIMEOUT_S 要大於 0"),
        ({"GC_JUDGE_TIMEOUT_S": "nan"}, "TIMEOUT_S 要大於 0"),
        ({"GC_JUDGE_YES_MIN": "high"}, "要是數字"),
    ],
)
def test_bad_thresholds_fail_loudly(judge_env, env, expect):
    for k, v in env.items():
        judge_env.monkeypatch.setenv(k, v)
    with pytest.raises(GCError, match=expect):
        load_judge_settings()


def _row(**over):
    row = {k: None for k in call_log.CALL_FIELDS}
    row.update(ts="2026-12-11T00:00:00Z", results=[], question_ids=[], keyframe_ids=[])
    row.update(over)
    return row


@pytest.mark.parametrize(
    "over, expect",
    [
        ({"session_id": "data:image/jpeg;base64,AAAA"}, "疑似影像"),
        ({"results": [{"x": "/9j/4AAQSkZJRg"}]}, r"results\[0\].x 疑似影像"),
        ({"model": b"\xff\xd8"}, "bytes"),
        ({"model": "x" * 2001}, "疑似影像"),
    ],
)
def test_call_log_refuses_image_data(tmp_path, over, expect):
    with pytest.raises(GCError, match=expect):
        call_log.append(tmp_path, _row(**over))
    assert call_log.read_all(tmp_path) == []


def test_call_log_refuses_the_api_key(tmp_path, monkeypatch):
    fake_key = "sk-or-v1-" + "a" * 40  # 測試用的假值
    monkeypatch.setenv("OPENROUTER_API_KEY", fake_key)
    with pytest.raises(GCError, match="含金鑰") as e:
        call_log.append(tmp_path, _row(model=f"m {fake_key}"))
    assert fake_key not in str(e.value)
    assert call_log.read_all(tmp_path) == []


def test_call_log_rejects_unknown_fields(tmp_path):
    with pytest.raises(GCError, match="多欄位 \\['image'\\]"):
        call_log.append(tmp_path, _row(image="x"))


def test_settings_can_be_built_without_env():
    s = JudgeSettings(runs_dir=REPO_ROOT / "runs", exercises_dir=REPO_ROOT, timeout_s=1)
    assert s.timeout_s == 1


def test_stdio_entrypoint_answers_judge_ask_rep(judge_env):
    """真的起 `python -m groundedcoach.mcp`（stdio），用官方 SDK client 呼叫一次。"""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    env = os.environ.copy()  # judge_env 已設好 GC_RUNS_DIR、GC_EXERCISES_DIR
    env["GC_ENV_FILE"] = str(judge_env.root / "no-such.env")  # 不讀本機 .env
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "groundedcoach.mcp", "--transport", "stdio"],
        env=env,
        cwd=str(REPO_ROOT),
    )

    async def go():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                names = [t.name for t in (await s.list_tools()).tools]
                res = await s.call_tool("judge_ask_rep", judge_env.args(rep=3))
                return names, res

    names, res = anyio.run(go)
    assert "judge_ask_rep" in names
    assert not res.is_error
    results = json.loads(res.content[0].text)
    assert len(results) == 5 and all(r["judgeable"] for r in results)
    assert results[0]["used_frames"] == ["rep3_bottom", "rep3_mid", "rep3_top"]
    assert len(judge_env.log_lines()) == 1
