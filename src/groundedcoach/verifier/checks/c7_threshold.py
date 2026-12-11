"""C7 threshold：句子引用的那一下，表上的數字要真的過了那條規則的門檻。

12/10：旗標標了身體晃動（trunk_swing），句子拿 7.2 度當證據，但門檻是 10 度。C5 只對
「數字和表上一不一樣」（角度還容許 ±5 度），擋不住。

- 適用 form、tempo 類、帶 rule_id 的句子。
- 條件是規則的主要條件加「或」條件（exercises/bicep_curl/rules.json 的 `or`）。
- 判門檻用表上的值，不用句子寫的值（C5 有容許誤差，句子把 7.2 寫成 10.5 也會過 C5）。
- evidence 引用到這些特徵的那幾下，至少一個表上的值要滿足比較式；否則 contradicted
  （evidence_below_threshold）。
- 做得好的那一段（section 是 did_well；D6a 草稿叫 good）反過來：不能有任何一個滿足
  （evidence_crosses_threshold）。要改的那一段是 to_fix（草稿叫 fix）。
- 沒有 section 或是別段（期中格式）：被引用的下裡，有一下的 flags 帶這條規則，才當成要改的查；
  否則沒意見。期中句子分不出是在講要改的還是做得好的；有旗標就是在講這個錯。
- evidence 裡完全沒有這條規則的特徵 ⇒ 沒意見（交給 C5）。規則不存在 ⇒ 沒意見（交給 C4）。
"""

from __future__ import annotations

from groundedcoach.counting.rep_table import OPS
from groundedcoach.verifier.checks import CheckContext, CheckResult, form_check

ID = "threshold"
APPLIES_TO = ("form", "tempo")

FIX_SECTIONS = ("to_fix", "fix")  # C1 合約（ROY-618）、D6a 草稿
GOOD_SECTIONS = ("did_well", "good")


def _conditions(fc: dict) -> list[tuple[str, str, float]]:
    conds = [(fc["feature"], fc["op"], fc["value"])]
    conds += [(alt["feature"], alt["op"], alt["value"]) for alt in fc.get("or", [])]
    return conds


def _meets(value, op: str, th: float) -> bool:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    return OPS[op](value, th)


def _fmt(conds) -> str:
    return " or ".join(f"{f} {op} {th}" for f, op, th in conds)


def run(claim: dict, ctx: CheckContext) -> CheckResult | None:
    fc = form_check(ctx.rules, claim.get("rule_id"))
    if fc is None:
        return None
    conds = _conditions(fc)
    by_feature: dict[str, list[tuple[str, float]]] = {}
    for f, op, th in conds:
        by_feature.setdefault(f, []).append((op, th))
    rows = {r.get("rep"): r for r in ctx.session.get("reps", [])}
    # (下, 特徵, 句子寫的值, 表上的值)；C5 已確認這一下和這個欄位在表上
    cited = []
    for ev in claim.get("evidence") or []:
        if isinstance(ev, dict) and isinstance(ev.get("field"), str) and ev["field"] in by_feature:
            row = rows.get(ev.get("rep")) or {}
            cited.append((ev.get("rep"), ev["field"], ev.get("value"), row.get(ev["field"])))
    if not cited:
        return None
    meeting = [c for c in cited if any(_meets(c[3], op, th) for op, th in by_feature[c[1]])]

    def show(items) -> str:
        return ", ".join(
            f"rep {rep} {f}: claimed {said!r}, table {real!r}" for rep, f, said, real in items
        )

    section = claim.get("section")
    if section in GOOD_SECTIONS:
        if meeting:
            return (
                "contradicted",
                f"{fc['id']}: section {section} but {show(meeting)} meets {_fmt(conds)}",
                "evidence_crosses_threshold",
            )
        return None
    if section not in FIX_SECTIONS:
        flagged = any(fc["id"] in ((rows.get(rep) or {}).get("flags") or []) for rep, *_ in cited)
        if not flagged:
            return None
    if meeting:
        return None
    return (
        "contradicted",
        f"{fc['id']}: {show(cited)} does not meet {_fmt(conds)}",
        "evidence_below_threshold",
    )
