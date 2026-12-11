"""schema 拆成一個概念一檔後，舊的 import 方式照常可用；名稱只增不減。"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import groundedcoach.schema as schema

# 期中 schema.py 的公開名稱（ROY-635 拆檔前）
MIDTERM_NAMES = {
    "CLAIM_FIELDS", "COACH_OUTPUT_FIELDS", "COUNTER_FIELDS", "ERROR_TYPES", "EVIDENCE_FIELDS",
    "EXERCISE_FILE_FIELDS", "FORM_CHECK_FIELDS", "KEYPOINT_NAMES", "KP", "LLM_CALL_FIELDS",
    "REP_ROW_FIELDS", "SESSION_FIELDS", "SESSION_MODEL_FIELDS", "SESSION_PERF_FIELDS",
    "SESSION_SOURCE_FIELDS", "SESSION_SUMMARY_FIELDS", "VALUE_STATUS", "VLOG_FIELDS",
    "ClaimType", "CounterMode", "FramePose", "RepRow", "Side", "Verdict", "View",
}  # fmt: skip
SUBMODULES = ("pose", "rep", "session", "coach", "vlog", "exercise", "llm")


def test_midterm_names_still_importable():
    assert MIDTERM_NAMES <= set(schema.__all__)
    for name in MIDTERM_NAMES:
        assert getattr(schema, name) is not None, name


def _defined_names(mod) -> set[str]:
    """這個子模組自己定義（賦值或 class）的頂層名稱，不含 import 進來的。"""
    tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return {n for n in names if not n.startswith("_")}


def test_every_submodule_name_is_reexported_once():
    seen: dict[str, str] = {}
    for sub in SUBMODULES:
        mod = importlib.import_module(f"groundedcoach.schema.{sub}")
        for n in _defined_names(mod):
            assert n not in seen, f"{n} 同時定義在 {seen.get(n)} 與 {sub}"
            seen[n] = sub
            assert getattr(schema, n) is getattr(mod, n), n
    assert set(seen) == set(schema.__all__)
