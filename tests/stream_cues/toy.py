"""合成的標準與每下資料：形狀照 gc://standards/rules/{exercise}（D4）與合約的 rep_row（C1）。

toy 動作有四條重大規則 A–D（側面）、一條一般規則、一條只看正面的重大規則；
severity 放在 extra（規則檔多一個 severity 欄時，D4 的 loader 會放進 extra）。
"""

from __future__ import annotations

SRC = {"url": "https://example.org/toy-standard", "read_at": "2026-12-11"}
ALL_JOINTS = [f"{s}_{j}" for j in ("shoulder", "elbow", "wrist", "hip") for s in ("left", "right")]


def _rule(rid: str, feature: str, *, severity: str, views=("side", "34"), extra=None) -> dict:
    return {
        "rule_id": rid,
        "feature": feature,
        "op": ">",
        "value": 10,
        "value_status": "proposed",
        "source": dict(SRC),
        "applicable_views": list(views),
        "required_joints": ["shoulder", "hip"],
        "message": {"zh": f"{rid} 的中文提示", "en": f"English cue for {rid}"},
        "extra": {"severity": severity, **(extra or {})},
    }


def toy_rules_doc() -> dict:
    return {
        "exercise": "toy",
        "rules_version": "0.0.1",
        "rules": [
            _rule("rule_a", "feat_a", severity="major"),
            _rule(
                "rule_b",
                "feat_b",
                severity="major",
                extra={"or": [{"feature": "feat_b_alt", "op": ">", "value": 0.2}]},
            ),
            _rule("rule_c", "feat_c", severity="major"),
            _rule("rule_d", "feat_d", severity="major"),
            _rule("rule_minor", "feat_minor", severity="minor"),
            _rule("rule_front", "feat_front", severity="major", views=("front",)),
        ],  # fmt: skip
        "unobservable": [],
    }


FEATURE = {r["rule_id"]: r["feature"] for r in toy_rules_doc()["rules"]}
# 特徵 → C1 合約的 Unit（真動作的表在 cue_defaults.json）
TOY_UNITS = {f: "deg" for f in FEATURE.values()} | {"feat_b_alt": "torso_len"}


def row(rep: int, *hits: str, view: str = "side", checks=None, rep_sec: float = 2.0, **extra):
    """第 rep 下（1 起算）：hits 的規則觸發（放進 flags，特徵值 12＞門檻 10）。

    checks：rule_checks（合約 D2d 的每條規則結果）；None＝期中的每下資料，沒有這個鍵。
    """
    t_start = 1.0 + (rep - 1) * rep_sec
    r = {
        "rep": rep,
        "exercise": "toy",
        "side": "right",
        "t_start": t_start,
        "t_end": t_start + rep_sec,
        "counted": True,
        "reject_reason": None,
        "view": view,
        "view_confidence": 0.9,
        "visible_joints": list(ALL_JOINTS),
        "flags": list(hits),
    }
    for h in hits:
        if h in FEATURE:
            r[FEATURE[h]] = 12.0
    if checks is not None:
        r["rule_checks"] = checks
    r.update(extra)
    return r


def check(rid: str, status: str, *, value=12.0, reason=None, triggered_by=None) -> dict:
    """一條 rule_check（合約 RuleCheck）。flagged 沒給 triggered_by 就是 primary。"""
    if status == "flagged" and triggered_by is None:
        triggered_by = "primary"
    return {
        "rule_id": rid,
        "status": status,
        "reason": reason,
        "feature": FEATURE.get(rid, "feat_x"),
        "op": ">",
        "threshold": 10,
        "value": value,
        "triggered_by": triggered_by,
    }
