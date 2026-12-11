"""FastMCP server（stdio）：三個唯讀工具＋rules resource（docs/spec.md §6.4）。

stdout 只給 JSON-RPC；任何訊息一律走 stderr（D9）。
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict

from fastmcp import FastMCP
from fastmcp.exceptions import ResourceError, ToolError

from groundedcoach.config import load_settings
from groundedcoach.counting.rules import exercise_rules_path, load_exercise
from groundedcoach.errors import GCError
from groundedcoach.mcp_server import audit
from groundedcoach.verifier.rules_verifier import verify_claim

mcp = FastMCP("groundedcoach")

_NAME_RE = re.compile(r"^[A-Za-z0-9_\-]+$")


def _assert_no_image(obj) -> None:
    # T2 合併後改 import counting.session.assert_no_image
    if isinstance(obj, dict):
        for v in obj.values():
            _assert_no_image(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _assert_no_image(v)
    elif isinstance(obj, (bytes, bytearray)):
        raise GCError("session 含 bytes（疑似影像）")
    elif isinstance(obj, str):
        if len(obj) > 2000 or "base64," in obj or obj.startswith(("/9j/", "iVBOR")):
            raise GCError("session 含疑似影像資料")
    elif type(obj).__module__ == "numpy":
        raise GCError("session 含 ndarray（疑似影像）")


def _load_session(session_id: str) -> dict:
    path = load_settings().runs_dir / "sessions" / f"{session_id}.json"
    if not _NAME_RE.match(session_id) or not path.is_file():
        raise ToolError(f"session not found: {session_id}")
    return json.loads(path.read_text(encoding="utf-8"))


@mcp.tool()
def get_session(session_id: str) -> dict:
    """Return the full analysis session JSON (read-only)."""
    with audit.audited("tool", "get_session", {"session_id": session_id}):
        session = _load_session(session_id)
        try:
            _assert_no_image(session)
        except GCError as e:
            raise ToolError(str(e)) from None
        return session


@mcp.tool()
def get_rep_table(session_id: str) -> list[dict]:
    """Return the per-rep rows of a session (read-only)."""
    with audit.audited("tool", "get_rep_table", {"session_id": session_id}):
        return _load_session(session_id)["reps"]


@mcp.tool()
def check_claim(
    session_id: str,
    claim_text: str,
    claim_type: str = "form",
    evidence: list[dict] | None = None,
) -> dict:
    """Check a coach claim against a session with the rule-based verifier (verifier/checks)."""
    args = {
        "session_id": session_id,
        "claim_text": claim_text,
        "claim_type": claim_type,
        "evidence": evidence,
    }
    with audit.audited("tool", "check_claim", args):
        session = _load_session(session_id)
        try:
            rules = load_exercise(session["exercise"], load_settings().exercises_dir)
        except GCError as e:
            raise ToolError(str(e)) from None
        claim = {
            "id": "mcp",
            "text": claim_text,
            "type": claim_type,
            "evidence": evidence or [],
            "rule_id": None,
            "joint": None,
        }
        v = asdict(verify_claim(claim, session, rules))
        return {**v, "reason": v["detail"], "checks": [v["check"]]}


@mcp.resource("rules://{exercise}")
def rules(exercise: str) -> str:
    """Exercise rule file, verbatim JSON."""
    with audit.audited("resource", "rules", {"exercise": exercise}):
        path = exercise_rules_path(exercise, load_settings().exercises_dir)
        if not _NAME_RE.match(exercise) or not path.is_file():
            raise ResourceError(f"unknown exercise: {exercise}")
        return path.read_text(encoding="utf-8")
