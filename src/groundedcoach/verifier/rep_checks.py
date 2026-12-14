"""D6b5 逐下檢查清單（ROY-690）：報告的 reps[]，每一下 × 每條規則一列（合約 report.ts 的 CheckRow）。

- rule：那一下的 rule_checks（D2d）照抄（含 triggered_by；「或」條件觸發時 feature、門檻、值改寫主條件的，
  合約 CheckRow 的寫法）；沒有這條規則的 rule_checks 時
  （D2d 之前的 session），值取那一下的欄位、triggered_by 用 _legacy_trigger 推。
  有沒有旗標以裁定表讀到的為準，和 cross_check 同一個來源。
- model：同一下、對到這條規則的題目的 judge_result（ROY-606）；模型沒有結果時是 null。
  probability 是「是」那個答案的模型回傳選項機率（noul 題就是 probabilities["true"]，
  單選題見 _probability_and_verdict），不是校準過的機率，也不用 confidence 欄。
- cross_check：呼叫 D6b4 的裁定表（verifier/arbitration.py 的 cross_check），這裡不另寫裁定。
- outcome：裁定不能說 → undecidable；能說時規則有旗標 → fix，沒旗標 → ok。
- 每下的 status：見 rep_status。
- 只算計入的下（counted），照第幾下排；每下的列照規則檔的順序。
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path
from typing import Any

from groundedcoach.config import load_settings
from groundedcoach.counting.calibration import (
    applied_for_session,
    rules_for_backend,
    rules_for_session,
)
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.counting.session import assert_no_image
from groundedcoach.errors import GCError
from groundedcoach.verifier import arbitration
from groundedcoach.verifier.settings import XCheckSettings, load_xcheck_settings

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def build_rep_checks(
    session: dict,
    rules: Any,
    judge_results: Any,
    *,
    questions: Any = None,
) -> list[dict]:
    """回合約的 reps[]：每一下 {rep, status, n_issues, checks}。

    rules：ExerciseRules、rules.json 的內容，或 standards 的 rules 文件。
    judge_results：judge_result 清單、以第幾下為鍵的表（D1f 的 ctx.data），或 {"results": [...]}。
    questions：題目檔（D4 的 questions.json 或 gc://standards/questions/{exercise}）；
    沒給時裁定表自己讀動作資料夾的 questions.json，題目原文用題號代替。
    """
    rules_obj, form_checks = normalize_rules(rules)
    results = judge_rows(judge_results)
    payload: Any = results if questions is None else {"results": results, "questions": questions}
    texts = _question_texts(questions)
    settings = load_xcheck_settings()
    # 和 cross_check 讀同一份題庫：單選題哪些選項算「有」照它（choice_stance，含每題的對照）
    bank = arbitration.question_bank(payload, rules_obj.exercise) if results else None
    keyframes = _keyframes_by_rep(session)
    units = _metric_units(session)
    out = []
    for row in _counted_reps(session):
        rep = row["rep"]
        checks = []
        for fc in form_checks:
            cc = arbitration.cross_check(rep, fc, session, rules_obj, payload, settings)
            model = _model_part(rep, cc, results, texts, settings, bank)
            checks.append(_check_row(rep, row, fc, cc, model, keyframes.get(rep, []), units))
        out.append(
            {
                "rep": rep,
                "status": rep_status(checks),
                "n_issues": sum(c["outcome"] == "fix" for c in checks),
                "checks": checks,
            }
        )
    return out


def build_one_rep(
    rep_row: dict,
    rules: ExerciseRules,
    judge_results: Any,
    pose_backend: str | None = None,
    *,
    exercises_dir: Path | None = None,
) -> dict:
    """即時每一下（ROY-781）：一列 C1 數據列＋這一下的模型結果 → 報告 reps[] 的一項。

    把 rep_row 包成只有這一下的 session，交給 build_rep_checks（裡面就是 C8 的 cross_check，
    和報告同一條規則）。門檻照 pose_backend 換成那個姿勢後端的（rules_for_backend；None＝rules.json）。
    rep_row 有 rule_checks 時只列它有的規則（即時頁只送瀏覽器量得到的幾條）；沒有就列規則檔全部，
    旗標看 flags。關鍵幀取模型結果的 used_frames。
    """
    if not isinstance(rep_row, dict):
        raise GCError("rep_row must be an object")
    assert_no_image(rep_row, "$.rep_row")
    rep = rep_row.get("rep")
    if not isinstance(rep, int) or isinstance(rep, bool) or rep < 1:
        raise GCError(f"rep_row.rep must be an integer from 1, got {rep!r}")
    d = exercises_dir if exercises_dir is not None else load_settings().exercises_dir
    rules = rules_for_backend(rules, pose_backend, d)
    checks = rep_row.get("rule_checks")
    if checks is not None:
        if not isinstance(checks, list) or not checks:
            raise GCError("rep_row.rule_checks must be a non-empty list when given")
        ids = [c.get("rule_id") if isinstance(c, dict) else None for c in checks]
        known = [fc["id"] for fc in rules.form_checks]
        unknown = [i for i in ids if i not in known]
        if unknown:
            raise GCError(f"rep_row.rule_checks: unknown rule_id for {rules.exercise}: {unknown}")
        if len(set(ids)) != len(ids):
            raise GCError(f"rep_row.rule_checks: duplicate rule_id: {ids}")
        rules = dataclasses.replace(
            rules, form_checks=[fc for fc in rules.form_checks if fc["id"] in ids]
        )
    rows = [r for r in judge_rows(judge_results) if r.get("rep") == rep]
    frames = list(
        dict.fromkeys(f for r in rows for f in r.get("used_frames") or [] if isinstance(f, str))
    )
    session = {
        "exercise": rules.exercise,
        "reps": [{**rep_row, "counted": True}],
        "keyframes": [{"id": f, "rep": rep} for f in frames],
    }
    return build_rep_checks(session, rules, rows)[0]


def rep_status(checks: list[dict]) -> str:
    """一下的色塊：有 fix 就 fix；否則有「規則量得到、卻判不了」的列（對不上、模型沒把握、
    模型看不到）就 undecidable；否則 ok。

    規則本身量不到的列（rule.flagged 是 null，例：側拍看不到手肘外開）不讓整下變灰：
    不然側拍的每一下都是灰的。合約範例 all_verified.json 第 1 下就是這樣。
    """
    if any(c["outcome"] == "fix" for c in checks):
        return "fix"
    if any(c["outcome"] == "undecidable" and c["rule"]["flagged"] is not None for c in checks):
        return "undecidable"
    return "ok"


def _check_row(
    rep: int,
    row: dict,
    fc: dict,
    cc: Any,
    model: dict | None,
    keyframes: list[str],
    units: dict[str, str],
) -> dict:
    rule = _rule_part(row, fc, cc.rule.state, units)
    if not cc.can_say or rule["flagged"] is None:
        outcome = "undecidable"
    else:
        outcome = "fix" if rule["flagged"] else "ok"
    return {
        "check_id": f"r{rep}:{fc['id']}",
        "rep": rep,
        "rule_id": fc["id"],
        "label": _label(fc),
        "rule": rule,
        "model": model,
        "cross_check": {
            "status": cc.status,
            "reason_code": cc.reason_code,
            "can_say": cc.can_say,
        },
        "outcome": outcome,
        "source": _source(fc),
        "keyframes": list(keyframes),
    }


# ---- 規則一方 -----------------------------------------------------------------------------


def _rule_check(row: dict, fc: dict) -> dict | None:
    checks = row.get("rule_checks")
    if not isinstance(checks, list):
        return None
    return next(
        (c for c in checks if isinstance(c, dict) and c.get("rule_id") == fc["id"]),
        None,
    )


def _num(x: Any) -> float | None:
    return x if isinstance(x, int | float) and not isinstance(x, bool) else None


_OPS = {
    ">": lambda a, b: a > b,
    "<": lambda a, b: a < b,
    ">=": lambda a, b: a >= b,
    "<=": lambda a, b: a <= b,
}


def _holds(value: Any, op: Any, threshold: Any) -> bool:
    v, t = _num(value), _num(threshold)
    return v is not None and t is not None and op in _OPS and _OPS[op](v, t)


def _legacy_trigger(row: dict, fc: dict) -> str:
    """沒有 rule_checks 時，推旗標是哪個條件觸發的（合約：primary 或 or:<feature>）。

    主條件成立 → primary；否則第一個成立的「或」條件；再不然是第一個值不在表上的「或」條件
    （12/10 的資料只記了第 1 下的值）。都不是就寫 primary：值和旗標對不上，交給合約檢查抓，不替它圓。
    """
    if _holds(row.get(fc["feature"]), fc["op"], fc["value"]):
        return "primary"
    alts = [
        a for a in fc.get("or") or [] if isinstance(a, dict) and isinstance(a.get("feature"), str)
    ]
    hit = next(
        (a for a in alts if _holds(row.get(a["feature"]), a.get("op"), a.get("value"))), None
    )
    unknown = next((a for a in alts if _num(row.get(a["feature"])) is None), None)
    alt = hit or unknown
    return f"or:{alt['feature']}" if alt else "primary"


def _rule_part(row: dict, fc: dict, state: str, units: dict[str, str]) -> dict:
    """state 是裁定表讀到的規則狀態：flagged／not_flagged／not_applicable。"""
    rc = _rule_check(row, fc)
    flagged = {"flagged": True, "not_flagged": False}.get(state)
    if rc is not None:
        feature = rc.get("feature") or fc["feature"]
        op, threshold, value = rc.get("op") or fc["op"], rc.get("threshold"), _num(rc.get("value"))
        triggered_by, null_reason = rc.get("triggered_by"), rc.get("reason")
        if flagged and feature != fc["feature"]:
            # 「或」條件觸發：D2d（PM 12/11）的 rule_checks 記觸發的那個條件；合約的檢查列記主條件的
            # feature、門檻、值（那一下數據列頂層的值，沒有是 null），觸發的條件寫在 triggered_by。
            # 和報告句子的 basis.rule 同一套（claims：主條件值從數據列頂層拿），合約才對得上（ROY-776）
            feature, op, threshold = fc["feature"], fc["op"], fc["value"]
            value = _num(row.get(feature))
    else:
        feature, op, threshold = fc["feature"], fc["op"], None
        value = _num(row.get(feature)) if flagged is not None else None
        triggered_by = _legacy_trigger(row, fc) if flagged else None
        null_reason = "view_not_supported"
    return {
        "feature": feature,
        "op": op,
        "threshold": threshold if _num(threshold) is not None else fc["value"],
        "value": value,
        "unit": _unit(fc, feature, units),
        "value_status": fc.get("value_status"),
        "flagged": flagged,
        "triggered_by": triggered_by if flagged else None,
        "null_reason": null_reason if flagged is None else None,
    }


# ---- 模型一方 -----------------------------------------------------------------------------


def judge_rows(judge_results: Any) -> list[dict]:
    """judge_results → judge_result 清單。外層帶的 provider、model 補進每一筆（每筆自己有就用自己的）。"""
    if isinstance(judge_results, list | tuple):
        return [r for r in judge_results if isinstance(r, dict)]
    if not isinstance(judge_results, dict):
        return []
    if "question_id" in judge_results:
        return [judge_results]
    if "results" in judge_results:
        rows = []
        for r in judge_rows(judge_results["results"]):
            merged = dict(r)
            for k in ("provider", "model"):
                if not merged.get(k) and isinstance(judge_results.get(k), str):
                    merged[k] = judge_results[k]
            rows.append(merged)
        return rows
    rows = []
    for key, value in judge_results.items():  # D1f：以第幾下為鍵（JSON 來的鍵是字串）
        rep = int(key) if isinstance(key, str) and key.isdigit() else key
        rows += [r if "rep" in r else {**r, "rep": rep} for r in judge_rows(value)]
    return rows


def _question_texts(questions: Any) -> dict[str, str]:
    items = questions.get("questions") if isinstance(questions, dict) else questions
    out: dict[str, str] = {}
    for q in items if isinstance(items, list) else []:
        if not isinstance(q, dict):
            continue
        qid = q.get("question_id", q.get("id"))
        text = next(
            (q[k] for k in ("question_text", "instructions", "text") if isinstance(q.get(k), str)),
            None,
        )
        if isinstance(qid, str) and text and text.strip():
            out[qid] = text
    return out


def _probability_and_verdict(
    probs: dict | None,
    settings: XCheckSettings,
    qid: str,
    bank: arbitration.QuestionBank | None = None,
) -> tuple[float | None, str | None]:
    """回（probability、verdict），照合約（618 步驟 2b）。規則寫在 arbitration.model_verdict：
    C8 的裁定讀同一個函式，報告同一列的 model.verdict 和 cross_check 才不會一個說沒有、一個說沒把握
    （ROY-759）。等級題（score）與讀不出來的：兩個都是 null。
    """
    p_yes, _p_no, verdict = arbitration.model_verdict(probs, settings, qid, bank)
    return p_yes, verdict


def _name(x: Any) -> str:
    return x if isinstance(x, str) and x.strip() else "unknown"


def _model_part(
    rep: int,
    cc: Any,
    results: list[dict],
    texts: dict[str, str],
    settings: XCheckSettings,
    bank: arbitration.QuestionBank | None = None,
) -> dict | None:
    """模型沒有結果（裁定表的 no_result）時是 null；合約：cross_check 是 no_model_result 時 model 填 null。"""
    if cc.model.state == "no_result" or cc.status == "no_model_result":
        return None
    qid = cc.model.question_id
    r = next((x for x in results if x.get("rep") == rep and x.get("question_id") == qid), None)
    if r is None:
        return None
    raw = r.get("probabilities")
    probs = raw if isinstance(raw, dict) and raw else None  # 606 判不了時回 {}，合約要 null
    p_yes, verdict = _probability_and_verdict(probs, settings, str(qid), bank)
    judgeable = cc.model.state != "cannot_see" and r.get("judgeable") is not False
    if not judgeable:
        verdict = "not_visible"
    return {
        "provider": _name(r.get("provider")),
        "model": _name(r.get("model")),
        "question_id": qid,
        "question_text": texts.get(qid, qid),
        "choice": r.get("choice"),
        "probabilities": probs,
        "probability": p_yes,
        "threshold_yes": settings.high,
        "threshold_no": settings.low,
        "verdict": verdict,
        "judgeable": judgeable,
        "used_frames": [f for f in r.get("used_frames") or [] if isinstance(f, str)],
    }


def _label(fc: dict) -> str:
    label = fc.get("label")
    if isinstance(label, dict):
        label = label.get("en")
    if isinstance(label, str) and label.strip():
        return label
    return fc["id"].replace("_", " ").capitalize()


def _source(fc: dict) -> dict | None:
    """出處：規則檔的網址與讀取日期（D4 的 source_read_at）。缺日期時是 null，不編日期。"""
    src = fc.get("source")
    if isinstance(src, dict):
        url, accessed = src.get("url"), src.get("read_at")
    else:
        url, accessed = src, fc.get("source_read_at")
    if not (isinstance(url, str) and url and isinstance(accessed, str) and _DATE.match(accessed)):
        return None
    title = fc.get("source_title")
    return {
        "title": title if isinstance(title, str) and title else url,
        "url": url,
        "accessed": accessed,
    }


_UNITS = ("deg", "sec", "deg_per_sec", "pct", "pct_of_first_rep", "torso_len", "count", "ratio")


def _unit(fc: dict, feature: str, metric_units: dict[str, str]) -> str:
    """規則檔有 unit 就用；其次 session 的 metrics_meta；都沒有就照特徵名推（規則檔還沒寫單位）。"""
    for unit in (fc.get("unit"), metric_units.get(feature)):
        if unit in _UNITS:
            return unit
    parts = set(feature.split("_"))
    if "sec" in parts:
        return "deg_per_sec" if "deg" in parts else "sec"
    if "velocity" in parts:
        return "deg_per_sec"
    for key, unit in (
        ("norm", "torso_len"),
        ("ratio", "ratio"),
        ("pct", "pct"),
        ("count", "count"),
    ):
        if key in parts:
            return unit
    if parts & {"deg", "angle", "knee", "elbow", "tilt"}:
        return "deg"
    if parts & {"level", "rise", "shift", "dx", "dy"}:  # 位移都除以軀幹長
        return "torso_len"
    return "ratio"


# ---- session 與規則檔 ---------------------------------------------------------------------


def _counted_reps(session: dict) -> list[dict]:
    reps = session.get("reps") if isinstance(session, dict) else None
    if not isinstance(reps, list):
        raise GCError("session has no reps list")
    rows = [r for r in reps if isinstance(r, dict) and r.get("counted") is True]
    return sorted(rows, key=lambda r: r["rep"])


def _keyframes_by_rep(session: dict) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for k in session.get("keyframes") or []:
        if isinstance(k, dict) and isinstance(k.get("id"), str) and isinstance(k.get("rep"), int):
            out.setdefault(k["rep"], []).append(k["id"])
    return out


def _metric_units(session: dict) -> dict[str, str]:
    return {
        m["key"]: m["unit"]
        for m in session.get("metrics_meta") or []
        if isinstance(m, dict) and isinstance(m.get("key"), str)
    }


def _from_standards(r: dict) -> dict:
    """standards 的 rules 文件（gc://standards/rules/{exercise}）一條 → rules.json 的 form_check。"""
    extra = r.get("extra")
    return {
        **(extra if isinstance(extra, dict) else {}),
        "id": r["rule_id"],
        "feature": r["feature"],
        "op": r["op"],
        "value": r["value"],
        "value_status": r.get("value_status"),
        "required_view": list(r.get("applicable_views") or r.get("required_view") or []),
        "required_joints": list(r.get("required_joints") or []),
        "message": r.get("message"),
        "source": r.get("source"),
    }


def _keywords(rules: dict) -> dict[str, list[str]]:
    """規則檔選填的 unobservable_keywords（Verifier C2 用，ROY-785 PR5a）照抄；沒有或形狀不對 ⇒ {}。
    standards 的 rules 文件照合約沒有這欄（只有 unobservable），所以從它轉來的規則沒有動作專屬關鍵字。"""
    kws = rules.get("unobservable_keywords")
    if not isinstance(kws, dict):
        return {}
    return {str(code): list(words) for code, words in kws.items() if isinstance(words, list)}


def normalize_rules(rules: Any) -> tuple[ExerciseRules, list[dict]]:
    """認三種規則：ExerciseRules、rules.json 的內容、standards 的 rules 文件。
    unobservable_keywords 要帶過來（ROY-785 PR5b-1）：不帶的話弓箭步的膝內夾關鍵字會被丟掉，C2 擋不到。"""
    if isinstance(rules, ExerciseRules):
        return rules, list(rules.form_checks)
    if isinstance(rules, dict) and isinstance(rules.get("form_checks"), list):
        fcs = [fc for fc in rules["form_checks"] if isinstance(fc, dict)]
    elif isinstance(rules, dict) and isinstance(rules.get("rules"), list):
        fcs = [_from_standards(r) for r in rules["rules"] if isinstance(r, dict)]
    else:
        raise GCError("rules must be ExerciseRules, a rules.json object or a standards rules doc")
    obj = ExerciseRules(
        exercise=str(rules.get("exercise") or ""),
        rules_version=str(rules.get("rules_version") or ""),
        counter=dict(rules.get("counter") or {}),
        form_checks=fcs,
        unobservable=list(rules.get("unobservable") or []),
        unobservable_keywords=_keywords(rules),
    )
    return obj, fcs


def report_rules(rules: Any, session: Any, exercises_dir: Path | None = None) -> ExerciseRules:
    """一份報告用的規則（ROY-790／773）：50 Coach 挑句子、60 Verifier、62 逐下檢查都叫這個。

    三種規則都收（normalize_rules），門檻換成這份 session 姿勢後端那組（rules_for_session，和 MCP 的
    verifier_check_claim、計次時的旗標同一組）。這樣 calibration.json 的 by_backend 和提案值不同時，
    三處的門檻、value_status 也一樣。校正紀錄不合格 ⇒ GCError。
    冪等（ROY-806）：傳進來的已經是這份 session 換過門檻的規則 ⇒ 原樣回傳，不再換一次
    （counting.calibration.applied_for_session：拿真正的 rules.json 照這份 session 換一次，要一模一樣；
    校正紀錄不合格照樣 GCError）。只保證 rules.json 形狀的輸入（ExerciseRules、rules.json dict，和用它們
    叫這個函式的回傳）；standards 文件轉來的規則（counter 是空的）換過門檻後再傳回來會 GCError（ROY-809）。
    """
    obj, _ = normalize_rules(rules)
    d = exercises_dir if exercises_dir is not None else load_settings().exercises_dir
    try:
        return rules_for_session(obj, session, d)
    except GCError:
        if applied_for_session(obj, session, d):
            return obj
        raise
