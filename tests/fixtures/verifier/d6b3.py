"""D6b3 測試共用：一組彎舉 session、Coach 草稿（含三種注入錯句）、假的改寫 client。

假 client 照 X16（ROY-665）票面的 `achat_json(messages, *, role, schema, session_id, prompt_ref,
lang)` 介面，回的物件有 `.data`；X16 合併後可換成 llm.client.FakeClient(json_reply=...)。
"""

from __future__ import annotations

import asyncio
import copy
from dataclasses import dataclass, field
from typing import Any

from groundedcoach.config import REPO_ROOT
from groundedcoach.counting.rules import ExerciseRules, load_exercise

SESSION_ID = "demo-bicep-0001"


def _rep(n: int, swing: float, flags: list[str]) -> dict[str, Any]:
    return {
        "rep": n,
        "exercise": "bicep_curl",
        "side": "right",
        "t_start": 2.0 * n,
        "t_end": 2.0 * n + 1.8,
        "counted": True,
        "reject_reason": None,
        "min_elbow": 42.0,
        "max_elbow": 160.0,
        "shoulder_rise": 0.02,
        "trunk_swing_deg": swing,
        "body_line_deg": None,
        "min_knee": None,
        "keypoint_conf": 0.9,
        "view": "side",
        "view_confidence": 0.9,
        "visible_joints": [],
        "flags": flags,
    }


def session() -> dict[str, Any]:
    """6 下；第 4、5 下標了 trunk_swing（12.6、14.2 度），其他沒旗標。"""
    reps = [_rep(1, 3.1, []), _rep(2, 4.0, []), _rep(3, 5.2, [])]
    reps += [_rep(4, 12.6, ["trunk_swing"]), _rep(5, 14.2, ["trunk_swing"]), _rep(6, 6.0, [])]
    return {
        "session_id": SESSION_ID,
        "exercise": "bicep_curl",
        "summary": {"reps_counted": 6, "reps_rejected": 0, "dominant_view": "side"},
        "reps": reps,
    }


def rules() -> ExerciseRules:
    return load_exercise("bicep_curl", REPO_ROOT / "src" / "groundedcoach" / "exercises")


def _sentence(sid: str, text: str, ctype: str, section: str, **kw: Any) -> dict[str, Any]:
    s = {
        "id": sid,
        "text": text,
        "type": ctype,
        "evidence": [],
        "rule_id": None,
        "joint": None,
        "required_view": None,
        "section": section,
        "check_ids": [],
        "basis": {"kind": "none", "rule": None, "model": None},
        "keyframes": [],
        "certainty": "firm",
        "rank_reason": None,
    }
    s.update(kw)
    return s


SWING_EVIDENCE = [
    {"rep": 4, "field": "trunk_swing_deg", "value": 12.6},
    {"rep": 5, "field": "trunk_swing_deg", "value": 14.2},
]
SWING_BASIS = {
    "kind": "rule",
    "rule": {
        "rule_id": "trunk_swing",
        "feature": "trunk_swing_deg",
        "op": ">",
        "threshold": 10,
        "value": 14.2,
        "value_status": "proposed",
        "source_url": None,
    },
    "model": None,
}

# 三個注入的錯句（驗收 1）
BAD_RULE = "Your elbows wobbled on reps 4 and 5; hold them steady."  # (a) 自編 rule_id
BAD_PRAISE = "Perfect form on every rep!"  # (b) 有旗標卻說 perfect
BAD_COUNT = "You completed 8 reps in this set."  # (c) 次數寫錯
GOOD_SWING = "Keep your torso still: it swung on reps 4 and 5."


def draft() -> dict[str, Any]:
    """Coach 的草稿報告（合約 C1 步驟 2 的 Report 形狀，verifier 欄還沒填）。"""
    claims = [
        _sentence(
            "s1",
            BAD_COUNT,
            "count",
            "overview",
            basis={"kind": "count", "rule": None, "model": None},
        ),
        _sentence(
            "s2",
            GOOD_SWING,
            "form",
            "to_fix",
            evidence=copy.deepcopy(SWING_EVIDENCE),
            rule_id="trunk_swing",
            joint="trunk",
            required_view=["side", "34"],
            basis=copy.deepcopy(SWING_BASIS),
        ),
        _sentence(
            "s3",
            BAD_RULE,
            "form",
            "to_fix",
            evidence=copy.deepcopy(SWING_EVIDENCE),
            rule_id="elbow_wobble",
            joint="elbow",
            basis={"kind": "none", "rule": None, "model": None},
        ),
        _sentence("s4", BAD_PRAISE, "encouragement", "did_well"),
        _sentence(
            "s5",
            "Next set: keep your torso still.",
            "form",
            "next_set",
            evidence=copy.deepcopy(SWING_EVIDENCE),  # form 句要有 evidence（C5），下一組建議也一樣
            rule_id="trunk_swing",
            joint="trunk",
            basis=copy.deepcopy(SWING_BASIS),
        ),
    ]
    return {
        "summary": "Six curls; the torso swung on reps 4 and 5.",
        "claims": claims,
        "cannot_judge": [{"topic": "grip_type", "reason": "The pose model has no finger points."}],
        "next_set_tip": "Keep your torso still.",
        "lang": "en",
        "schema_version": "1.0",
        "session_id": SESSION_ID,
        "user_id": "demo-user",
        "exercise": "bicep_curl",
        "system1": None,
        "removed": [],
        "omitted": [],
        "errors": [],
        "meta": {
            "source": "coach",
            "verified_by": None,
            "prompt_ref": "coach_report",
            "llm_fallback": False,
        },
        "policy": {"level": "beginner", "max_to_fix": 2},
        "sections": {
            "overview": {
                "sentence_id": "s1",
                "reps_counted": 6,
                "reps_rejected": 0,
                "view": "side",
                "duration_sec": 12.0,
                "framing_ok": True,
            },
            "to_fix": ["s2", "s3"],
            "did_well": "s4",
            "next_set": {
                "sentence_id": "s5",
                "focus_rule_id": "trunk_swing",
                "rest_sec": 90,
                "rest_basis": "proposed",
            },
        },
        "reps": [],
    }


@dataclass
class JsonReply:
    data: dict[str, Any]
    text: str
    model: str = "fake"
    call_id: str = "fake-call"


@dataclass
class FakeRewriteClient:
    """replies：原句 → 改寫後的句子；沒列到的回原句（＝改不好）。delay_s>0 模擬慢。"""

    replies: dict[str, str] = field(default_factory=dict)
    delay_s: float = 0.0
    error: BaseException | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)
    inflight: int = 0
    max_inflight: int = 0

    async def achat_json(
        self,
        messages: list[dict],
        *,
        role: str,
        schema: dict,
        session_id: str | None,
        prompt_ref: str,
        lang: str = "en",
    ) -> JsonReply:
        self.calls.append(
            {"messages": messages, "role": role, "schema": schema, "prompt_ref": prompt_ref}
        )
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        try:
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
            if self.error is not None:
                raise self.error
            original = _original_of(messages)
            text = self.replies.get(original, original)
            return JsonReply(data={"text": text}, text=f'{{"text": "{text}"}}')
        finally:
            self.inflight -= 1

    def calls_for(self, original: str) -> int:
        return sum(_original_of(c["messages"]) == original for c in self.calls)


def _original_of(messages: list[dict]) -> str:
    """改寫請求最後一則訊息帶 `"sentence": <原句>` 的 JSON；從那裡取原句。"""
    import json

    payload = json.loads(messages[-1]["content"].split("\n", 1)[1])
    return payload["sentence"]
