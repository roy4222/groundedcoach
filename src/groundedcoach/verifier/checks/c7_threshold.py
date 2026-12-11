"""C7 threshold：句子拿來當證據的數字，要真的過了那條規則的門檻。

12/10：旗標標了身體晃動（trunk_swing），句子拿 7.2 度當證據，但門檻是 10 度。C5 只對
「數字和表上一不一樣」，擋不住。

- 適用 form、tempo 類、帶 rule_id 的句子。
- 條件是規則的主要條件加「或」條件（exercises/bicep_curl/rules.json 的 `or`）。
- evidence 裡屬於這些特徵的值，至少一個要滿足比較式；否則 contradicted（evidence_below_threshold）。
- section 是 good（做得好的那一段）時反過來：不能有任何一個滿足（evidence_crosses_threshold）。
- 沒有 section（期中格式）：被引用的下裡，有一下的 flags 帶這條規則，才當成 fix 查；否則沒意見。
  期中句子分不出是在講要改的還是做得好的；有旗標就是在講這個錯。
- evidence 裡完全沒有這條規則的特徵 ⇒ 沒意見（交給 C5）。規則不存在 ⇒ 沒意見（交給 C4）。
"""

from __future__ import annotations

from groundedcoach.counting.rep_table import OPS
from groundedcoach.verifier.checks import form_check

ID = "threshold"
APPLIES_TO = ("form", "tempo")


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


def run(claim: dict, ctx):
    fc = form_check(ctx.rules, claim.get("rule_id"))
    if fc is None:
        return None
    conds = _conditions(fc)
    by_feature: dict[str, list[tuple[str, float]]] = {}
    for f, op, th in conds:
        by_feature.setdefault(f, []).append((op, th))
    cited = [
        ev
        for ev in claim.get("evidence") or []
        if isinstance(ev, dict) and ev.get("field") in by_feature
    ]
    if not cited:
        return None
    meeting = [
        ev
        for ev in cited
        if any(_meets(ev.get("value"), op, th) for op, th in by_feature[ev["field"]])
    ]

    def show(evs) -> str:
        return ", ".join(f"rep {ev.get('rep')} {ev['field']}={ev.get('value')!r}" for ev in evs)

    section = claim.get("section")
    if section not in ("fix", "good"):
        rows = {r.get("rep"): r for r in ctx.session.get("reps", [])}
        flagged = any(
            fc["id"] in ((rows.get(ev.get("rep")) or {}).get("flags") or []) for ev in cited
        )
        if not flagged:
            return None
    if section == "good":
        if meeting:
            return (
                "contradicted",
                f"{fc['id']}: section good but {show(meeting)} meets {_fmt(conds)}",
                "evidence_crosses_threshold",
            )
        return None
    if meeting:
        return None
    return (
        "contradicted",
        f"{fc['id']}: {show(cited)} does not meet {_fmt(conds)}",
        "evidence_below_threshold",
    )
