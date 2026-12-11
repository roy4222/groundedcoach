"""D14b 送出的事件照 C1f（ROY-623，contracts/src/live.ts）：

- 每一則都用匯出的 JSON Schema（live_event）驗：嚴格物件、原因只有 C1f 列的九種。
- 整段時間軸用合約正本的 Zod 驗（`npm --prefix contracts run validate -- LiveEventTimeline`）：
  提示不超過 3 則、n_in_set 照順序、提示與 cues_suppressed 只指已算到的下。
  JSON Schema 驗不到這些跨則規則；這台沒裝 node 或 contracts 的套件時 skip（裝法：npm --prefix contracts ci）。
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.contracts import validate
from groundedcoach.standards.loader import load_standards
from groundedcoach.stream.engine.cue_policy import CuePolicy, CueSettings
from tests.stream_cues import test_cue_live_frames as live
from tests.stream_cues.stub_engine import StubEngine
from tests.stream_cues.toy import TOY_UNITS, check, row, toy_rules_doc


def _toy(rows) -> StubEngine:
    policy = CuePolicy("toy", toy_rules_doc(), settings=CueSettings(), units=TOY_UNITS)
    return StubEngine(policy).run_rows(rows)


def _bicep(rows) -> StubEngine:
    doc = load_standards("bicep_curl", EXERCISES_DIR).rules_doc()
    return StubEngine(CuePolicy("bicep_curl", doc, settings=CueSettings())).run_rows(rows)


def _set_limit():
    hits = ["rule_a", "rule_a", "rule_b", "rule_b", "rule_c", "rule_c", "rule_d", "rule_d"]
    return _toy([row(i + 1, h) for i, h in enumerate(hits)])


def _every_reason():
    """一組裡出現九種擋下原因的大部分，外加被退的那一下夾在中間。"""
    unobs = [check("rule_c", "unobservable", value=None, reason="joint_out_of_frame")]
    rows = [
        row(1, "rule_a", "rule_minor", "no_such_rule"),
        row(2, "rule_a", "rule_front", "rule_c", checks=unobs),
        row(3, counted=False, reject_reason="too_short"),
        row(4, "rule_a", "rule_b", feat_b=None),
        row(5, "rule_b", feat_b=None),
        row(6, "rule_d"),
    ]
    return _toy(rows)


def _bicep_trunk_swing():
    base = {"exercise": "bicep_curl", "flags": ["trunk_swing"], "trunk_swing_deg": 14.2}
    return _bicep([{**row(i), **base} for i in (1, 2, 3)])


def _live_frames():
    return live.run(sway_from_rep=3, settings=CueSettings())


TIMELINES = {
    "set_limit": _set_limit,
    "every_reason": _every_reason,
    "bicep_trunk_swing": _bicep_trunk_swing,
    "live_frames": _live_frames,
}


@pytest.mark.parametrize("name", sorted(TIMELINES))
def test_every_event_matches_live_event_schema(name):
    eng = TIMELINES[name]()
    assert eng.cues() or eng.suppressed()  # 這段真的有提示或擋下的東西可以驗
    problems = {i: validate("live_event", ev) for i, ev in enumerate(eng.events)}
    assert {i: p for i, p in problems.items() if p} == {}


def test_every_reason_timeline_covers_reasons():
    reasons = {s["reason"] for s in _every_reason().suppressed()}
    assert {"not_major", "unknown_rule", "view_mismatch", "unobservable", "no_value",
            "below_min_hits"} <= reasons  # fmt: skip


def _npm_validate_ready() -> bool:
    return shutil.which("npm") is not None and (REPO_ROOT / "contracts/node_modules/zod").is_dir()


@pytest.mark.skipif(not _npm_validate_ready(), reason="沒有 npm 或 contracts/node_modules")
@pytest.mark.parametrize("name", sorted(TIMELINES))
def test_timeline_passes_c1f_zod(name, tmp_path):
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(TIMELINES[name]().events, ensure_ascii=False), encoding="utf-8")
    cmd = ["npm", "--prefix", "contracts", "run", "--silent", "validate", "--",
           "LiveEventTimeline", str(path)]  # fmt: skip
    r = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
