"""tests/judge 共用：暫存 runs 資料夾（一個 session＋關鍵幀小圖）、測試題庫、經主 MCP server 呼叫。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastmcp import Client

from groundedcoach.config import REPO_ROOT
from groundedcoach.judge.settings import JudgeSettings
from groundedcoach.mcp import build_main

EXERCISES = Path(__file__).parent / "fixtures" / "exercises"
EXERCISE = "judge_curl"
SESSION_FIXTURE = REPO_ROOT / "contracts" / "fixtures" / "session" / "bicep_curl.json"
SESSION_ID = "demo-bicep-0001"  # 同 C1 範例的 session_id
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60 + b"\xff\xd9"  # 假的小 JPEG；假模型不解碼
ROLES = ("bottom", "mid", "top")
TOOL = "judge_ask_rep"


@dataclass
class JudgeEnv:
    root: Path
    runs_dir: Path
    monkeypatch: pytest.MonkeyPatch

    def frame_ids(self, rep: int) -> list[str]:
        return [f"rep{rep}_{role}" for role in ROLES]

    def args(self, rep: int = 2, **over: Any) -> dict[str, Any]:
        return {
            "session_id": SESSION_ID,
            "exercise": EXERCISE,
            "rep": rep,
            "keyframe_ids": self.frame_ids(rep),
            **over,
        }

    def script(self, script: dict[str, Any]) -> None:
        """假模型的腳本：寫成檔，設 GC_JUDGE_FAKE_SCRIPT。"""
        path = self.root / "fake_script.json"
        path.write_text(json.dumps(script), encoding="utf-8")
        self.monkeypatch.setenv("GC_JUDGE_FAKE_SCRIPT", str(path))

    def settings(self, **over: Any) -> JudgeSettings:
        return JudgeSettings(**{"runs_dir": self.runs_dir, "exercises_dir": EXERCISES, **over})

    def log_lines(self) -> list[str]:
        path = self.runs_dir / "judge_calls.jsonl"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def _write_session(runs_dir: Path) -> None:
    """用 C1 的 session 範例（contracts/fixtures/session/bicep_curl.json）當這一組的分析結果。

    動作改成測試題庫的 judge_curl；每張關鍵幀的 ref 在 runs 資料夾底下放一個假的小 JPEG。
    """
    session = json.loads(SESSION_FIXTURE.read_text("utf-8"))
    session["exercise"] = EXERCISE
    for k in session["keyframes"]:
        (runs_dir / k["ref"]).parent.mkdir(parents=True, exist_ok=True)
        (runs_dir / k["ref"]).write_bytes(JPEG)
    (runs_dir / "sessions").mkdir(parents=True)
    (runs_dir / "sessions" / f"{SESSION_ID}.json").write_text(json.dumps(session), "utf-8")


@pytest.fixture
def judge_env(tmp_path, monkeypatch) -> JudgeEnv:
    runs_dir = tmp_path / "runs"
    _write_session(runs_dir)
    for name in (
        "GC_JUDGE_PROVIDER",
        "GC_JUDGE_YES_MIN",
        "GC_JUDGE_NO_MAX",
        "GC_JUDGE_VISIBLE_MIN",
        "GC_JUDGE_TIMEOUT_S",
        "GC_JUDGE_FAKE_SCRIPT",
        "GC_MCP_SERVERS_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GC_RUNS_DIR", str(runs_dir))
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES))
    return JudgeEnv(root=tmp_path, runs_dir=runs_dir, monkeypatch=monkeypatch)


def _call_tool(args: dict[str, Any]):
    async def go():
        async with Client(build_main()) as c:
            return await c.call_tool(TOOL, args, raise_on_error=False)

    return anyio.run(go)


def _ask(args: dict[str, Any]) -> list[dict[str, Any]]:
    res = _call_tool(args)
    assert not res.is_error, res.content[0].text
    return res.structured_content["result"]


@pytest.fixture
def call_tool():
    """經主 MCP server（build_main 掃 mcp/servers/）呼叫 judge_ask_rep，回 CallToolResult（錯誤不丟）。"""
    return _call_tool


@pytest.fixture
def ask():
    """同 call_tool，但只回每題的結果清單；工具回錯就讓測試失敗。"""
    return _ask
