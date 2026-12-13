"""D6b3 測試共用：一組彎舉 session、Coach 草稿（含三種注入錯句）、改寫用的假語言模型。

假語言模型是 X16（ROY-665）的 llm.client.FakeClient(json_reply=...)：achat_json 的格式檢查、
重試、備援與 call log 都走真的 client 那套，只是不打網路。
"""

from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from groundedcoach.config import REPO_ROOT, Settings
from groundedcoach.counting.rules import ExerciseRules, load_exercise
from groundedcoach.llm.client import FakeClient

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
        "schema_version": "1.1",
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
            "model": "qwen/qwen4-35b-a3b",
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


CONTRACTS = REPO_ROOT / "contracts"


@dataclass
class ContractCase:
    """合約範例（C1 步驟 2）上注入同樣三種錯句：草稿、session、次數句的錯版與改對版。"""

    draft: dict[str, Any]
    session: dict[str, Any]
    bad_count: str
    fixed_count: str


def contract_case() -> ContractCase:
    """contracts/fixtures/report/all_verified.json 注入 (a)(b)(c)；session 是合約的 bicep_curl.json
    （D1c 假站的 session_get_session 也回這份）。"""
    draft = json.loads(
        (CONTRACTS / "fixtures" / "report" / "all_verified.json").read_text(encoding="utf-8")
    )
    session_ = json.loads(
        (CONTRACTS / "fixtures" / "session" / "bicep_curl.json").read_text(encoding="utf-8")
    )
    claims = {c["id"]: c for c in draft["claims"]}
    fixed_count = claims["s1"]["text"]
    bad_count = fixed_count.replace("6 counted", "8 counted")
    assert bad_count != fixed_count
    claims["s1"]["text"] = bad_count  # (c) 次數寫錯
    draft["summary"] = bad_count  # 合約：summary 照抄概況句（Coach 草稿照抄的是錯句）
    claims["s2"]["rule_id"] = "elbow_wobble"  # (a) 自編 rule_id
    claims["s4"]["text"] = BAD_PRAISE  # (b) 第 4–6 下有旗標卻說 perfect
    return ContractCase(draft, session_, bad_count, fixed_count)


def original_of(messages: list[dict]) -> str:
    """改寫請求最後一則訊息帶 `"sentence": <原句>` 的 JSON；從那裡取原句。"""
    payload = json.loads(messages[-1]["content"].split("\n", 1)[1])
    return payload["sentence"]


class SlowFakeClient(FakeClient):
    """X16 的 FakeClient，每次送出前真的 await delay_s 秒（測逾時與多句同時改寫）。"""

    def __init__(self, *args: Any, delay_s: float = 0.0, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.delay_s = delay_s
        self.inflight = 0
        self.max_inflight = 0

    async def _ajson_call(self, *args: Any, **kwargs: Any) -> Any:
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        try:
            await asyncio.sleep(self.delay_s)
            return await super()._ajson_call(*args, **kwargs)
        finally:
            self.inflight -= 1


def fake_llm(
    runs_dir: Path,
    replies: dict[str, str] | None = None,
    *,
    error: BaseException | None = None,
    delay_s: float = 0.0,
) -> SlowFakeClient:
    """改寫用的假語言模型：X16 的 FakeClient（achat_json 的重試、備援、call log 走真的流程）。

    replies：原句 → 改寫後的句子；沒列到的回原句（＝改不好）。error：每次送出都丟這個（例
    GCError＝主用、備援都失敗）。call log 寫在 runs_dir。
    """
    replies = dict(replies or {})

    def reply(messages: list[dict], model: str) -> Any:
        if error is not None:
            return error
        original = original_of(messages)
        return {"text": replies.get(original, original)}

    return SlowFakeClient(
        settings=Settings(runs_dir=Path(runs_dir)), json_reply=reply, delay_s=delay_s
    )


def calls_for(client: FakeClient, original: str) -> int:
    """這句原句真的送出幾次（FakeClient.json_calls，含格式重試與備援）。"""
    return sum(original_of(messages) == original for _, messages in client.json_calls)
