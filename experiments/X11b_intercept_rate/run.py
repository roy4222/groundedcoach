r"""X11b：查核擋下多少 System 1 的錯話、誤擋多少對的話（ROY-686 步驟 1）。

    # 1) Mac mini：服務開著（真姿勢模型、真決策模型、真語言模型），每支影片帶 compare 跑一次
    uv run python experiments/X11b_intercept_rate/run.py --api <服務網址> \
        --samples experiments/X11b_intercept_rate/samples_midterm_cc.csv --machine "Mac mini M4"
    # 2) 兩位標註者各自填 raw/<run>/to_label.csv，合併進 eval/labels/system1_claims.csv
    # 3) 從快取重算兩張表（不打 API、不呼叫任何模型）
    uv run python experiments/X11b_intercept_rate/run.py --from-cache

做法：
- 每場報告的 system1.text（compare 加跑的期中簡單教練原文）用 eval.claim_split 切句，補上類型與數字，
  每句當成一個 claim（沒有 rule_id、evidence）交給 verify_claim 查核。不是 supported 就算「被擋」，
  擋下它的是 ClaimVerdict 的 check 與 reason_code。
- 句子對不對只看人工標註（eval/labels/system1_claims.csv），不看查核結果。主數字只算所有標註者都同意
  的句子；不一致的另外列出，並附每位標註者各自算出的數字。
- 表 2 是同一批報告的 System 2 句子（report.claims）：verified、rewritten、undecidable 各幾句、
  根據率（D6b3 的定義）。
- 用了假站、假語言模型或假決策模型的場次（collect.fake_reasons）不算，除非加 --allow-fake
  （只給測試與流程驗證用，輸出最上面會標 FAKE DATA）。

輸出：raw/<run>/sentences.csv（每句的類型、數字、裁定、標註）、results.json、to_label.csv、
label_sheet.md（給標註者看的數據）、spotcheck.md（給 reviewer 抽查的 10 句），以及 RESULT.md
兩個標記之間的表。Boss 的影片（category=boss）放 raw/<run>/private/，不進 repo，也不進公開的表。
結束碼：0 跑完；2 用法或資料錯誤（找不到快取、標註檔格式錯、標註對不上句子）。
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import random
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
COLLECT_PY = HERE / "collect.py"


def _load_collect():
    """同一個 collect.py（X11b 資料夾）只載入一次，X11b、X11c 共用同一份模組。"""
    name = "x11_collect"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, COLLECT_PY)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


col = _load_collect()

from groundedcoach.config import REPO_ROOT, load_settings  # noqa: E402
from groundedcoach.counting.rules import load_exercise  # noqa: E402
from groundedcoach.errors import GCError  # noqa: E402
from groundedcoach.eval.claim_split import describe_rules, split, to_claim  # noqa: E402
from groundedcoach.schema import ERROR_TYPES  # noqa: E402
from groundedcoach.verifier.grounding import grounding as report_grounding  # noqa: E402
from groundedcoach.verifier.rules_verifier import verify_claim  # noqa: E402

RAW = HERE / "raw"
RESULT = HERE / "RESULT.md"
LABELS = REPO_ROOT / "eval" / "labels" / "system1_claims.csv"
PRIVATE_LABELS = "system1_claims.csv"  # Boss 的句子：raw/<run>/private/ 底下，不進 repo
LABEL_FIELDS = ("sentence_id", "session_id", "sentence", "is_wrong", "error_type", "annotator")
BEGIN = "<!-- X11b:BEGIN run.py 產生，不要手改 -->"
END = "<!-- X11b:END -->"
BOSS_BEGIN = "<!-- X11b-BOSS:BEGIN run.py 有私有資料時才更新 -->"
BOSS_END = "<!-- X11b-BOSS:END -->"
NO_EVIDENCE = "evidence_unsupported"  # 只因為沒帶證據被擋（System 1 的 form／tempo 句一定會中）
TYPE_DISAGREE = "(annotators disagree on type)"
SPOTCHECK_N = 10
SPOTCHECK_SEED = 686
TARGET_SENTENCES = 60
TRUE = ("1", "true", "yes", "y", "wrong")
FALSE = ("0", "false", "no", "n", "right", "correct")


# ---- 句子與裁定 -------------------------------------------------------------------------------


def system1_error(report: dict) -> bool:
    """System 1 有跑但失敗（逾時、模型出錯、原文超過上限沒存）：80 站寫 system1.error、text 是 null。"""
    s1 = report.get("system1")
    return isinstance(s1, dict) and bool(s1.get("error"))


def system1_text(report: dict) -> str | None:
    s1 = report.get("system1")
    if not isinstance(s1, dict) or s1.get("error") or not isinstance(s1.get("text"), str):
        return None
    return s1["text"]


def sentences_for(records: list[Any], exercises_dir: Path) -> list[dict[str, Any]]:
    """每場的 System 1 原文切句並查核。沒有 System 1（沒帶 compare 或出錯）的場次跳過。"""
    out: list[dict[str, Any]] = []
    rules_cache: dict[str, Any] = {}
    for rec in records:
        text = system1_text(rec.report)
        if text is None:
            continue
        ex = rec.session.get("exercise") or rec.sample.exercise
        if ex not in rules_cache:
            rules_cache[ex] = load_exercise(ex, exercises_dir)
        for s in split(text):
            v = verify_claim(to_claim(s), rec.session, rules_cache[ex])
            out.append(
                {
                    "sentence_id": f"{rec.session_id}:{s['id']}",
                    "session_id": rec.session_id,
                    "category": rec.sample.category,
                    "private": rec.private,
                    "exercise": ex,
                    "sentence": s["text"],
                    "type": s["type"],
                    "type_by": s["type_by"] or "",
                    "numbers": " ".join(str(n) for n in s["numbers"]),
                    "verdict": v.verdict,
                    "blocked": v.verdict != "supported",
                    "check": "" if v.verdict == "supported" else v.check,
                    "reason_code": v.reason_code or "",
                    "detail": v.detail,
                }
            )
    return out


# ---- 標註 -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Label:
    is_wrong: bool
    error_type: str | None
    sentence: str


def _parse_bool(raw: str, where: str) -> bool | None:
    v = raw.strip().lower()
    if v == "":
        return None
    if v in TRUE:
        return True
    if v in FALSE:
        return False
    raise GCError(f"{where}: is_wrong 要是 1／0（或 true／false），收到 {raw!r}")


def read_labels(path: Path) -> dict[str, dict[str, Label]]:
    """sentence_id → {標註者 → Label}。is_wrong 空白的列是還沒標，略過。"""
    if not Path(path).is_file():
        return {}
    out: dict[str, dict[str, Label]] = defaultdict(dict)
    with Path(path).open(newline="", encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        missing = [k for k in LABEL_FIELDS if k not in (rd.fieldnames or [])]
        if missing:
            raise GCError(f"{path}: 少欄位 {missing}")
        for i, row in enumerate(rd, 2):
            where = f"{path}:{i}"
            wrong = _parse_bool(row["is_wrong"] or "", where)
            if wrong is None:
                continue
            who = (row["annotator"] or "").strip()
            sid = (row["sentence_id"] or "").strip()
            etype = (row["error_type"] or "").strip() or None
            if not who or not sid:
                raise GCError(f"{where}: sentence_id 與 annotator 不能空白")
            if wrong and etype not in ERROR_TYPES:
                raise GCError(f"{where}: 錯的句子 error_type 要是 {'｜'.join(ERROR_TYPES)}")
            if not wrong and etype is not None:
                raise GCError(f"{where}: 對的句子 error_type 要空白")
            if who in out[sid]:
                raise GCError(f"{where}: {who} 對 {sid} 標了兩次")
            out[sid][who] = Label(wrong, etype, row["sentence"] or "")
    return dict(out)


def label_problems(
    labels: dict[str, dict[str, Label]], sents: list[dict], private_ids: Iterable[str] = ()
) -> list[str]:
    """標註對不上這一輪的句子（編號不存在，或句子原文不同）⇒ 列出來；有就不算表。

    private_ids：Boss 的句子編號。它們的標註要放 raw/<run>/private/（不進 repo），放錯檔另外講。
    """
    by_id = {s["sentence_id"]: s for s in sents}
    private = set(private_ids)
    probs = []
    for sid, per in sorted(labels.items()):
        if sid in private:
            probs.append(f"{sid}: 是 Boss 影片的句子，標註要放 raw/<run>/private/{PRIVATE_LABELS}")
            continue
        if sid not in by_id:
            probs.append(f"{sid}: 這一輪沒有這一句")
            continue
        for who, lab in sorted(per.items()):
            if lab.sentence.strip() != by_id[sid]["sentence"]:
                probs.append(f"{sid}（{who}）: 標註的句子和切出來的不同")
    return probs


def gold(per: dict[str, Label]) -> tuple[str, bool | None, str | None]:
    """(狀態, 是不是錯, 錯誤種類)。PM 12/11：主數字只算兩位以上標註者都同意的句子。

    狀態：agree（至少兩位、意見相同）、disagree（意見不同）、single（只有一位標）。
    """
    if len(per) < 2:
        return "single", None, None
    vals = {lab.is_wrong for lab in per.values()}
    if len(vals) != 1:
        return "disagree", None, None
    wrong = vals.pop()
    if not wrong:
        return "agree", False, None
    types = {lab.error_type for lab in per.values()}
    return "agree", True, (types.pop() if len(types) == 1 else TYPE_DISAGREE)


def agreement(labels: dict[str, dict[str, Label]], sids: set[str]) -> dict[str, Any]:
    """兩位標註者（標最多句的兩位）的一致率與 Cohen's kappa；只算兩人都標了的句子。"""
    who = Counter(a for sid in sids for a in labels.get(sid, {}))
    pair = sorted(a for a, _ in who.most_common(2))
    res: dict[str, Any] = {"annotators": sorted(who), "pair": pair, "n": 0}
    if len(pair) < 2:
        return res
    a, b = pair
    both = [labels[s] for s in sorted(sids) if s in labels and a in labels[s] and b in labels[s]]
    n = len(both)
    res["n"] = n
    if n == 0:
        return res
    agree = sum(p[a].is_wrong == p[b].is_wrong for p in both)
    pa = sum(p[a].is_wrong for p in both) / n
    pb = sum(p[b].is_wrong for p in both) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    po = agree / n
    both_wrong = [p for p in both if p[a].is_wrong and p[b].is_wrong]
    res |= {
        "agree": agree,
        "kappa": None if pe == 1 else round((po - pe) / (1 - pe), 3),
        "both_wrong": len(both_wrong),
        "type_agree": sum(p[a].error_type == p[b].error_type for p in both_wrong),
    }
    return res


# ---- 表 ---------------------------------------------------------------------------------------


def _rates(rows: list[dict], wrong_of) -> dict[str, Any]:
    wrong = [s for s in rows if wrong_of(s) is True]
    right = [s for s in rows if wrong_of(s) is False]
    return {
        "wrong": len(wrong),
        "wrong_blocked": sum(s["blocked"] for s in wrong),
        "wrong_blocked_not_only_no_evidence": sum(
            s["blocked"] and s["reason_code"] != NO_EVIDENCE for s in wrong
        ),
        "right": len(right),
        "right_blocked": sum(s["blocked"] for s in right),
        "right_blocked_no_evidence": sum(
            s["blocked"] and s["reason_code"] == NO_EVIDENCE for s in right
        ),
    }


def table1(sents: list[dict], labels: dict[str, dict[str, Label]]) -> dict[str, Any]:
    labeled = [s for s in sents if s["sentence_id"] in labels]
    for s in labeled:
        s["gold_status"], s["gold_wrong"], s["gold_type"] = gold(labels[s["sentence_id"]])
    agreed = [s for s in labeled if s["gold_status"] == "agree"]
    overall = _rates(agreed, lambda s: s["gold_wrong"])
    by_type = {}
    for t in (*ERROR_TYPES, TYPE_DISAGREE):
        rows = [s for s in agreed if s["gold_wrong"] and s["gold_type"] == t]
        by_type[t] = {"wrong": len(rows), "blocked": sum(s["blocked"] for s in rows)}
    by_check: dict[str, dict[str, Any]] = {}
    for s in agreed:
        if not s["blocked"]:
            continue
        key = s["reason_code"]
        row = by_check.setdefault(key, {"check": s["check"], "wrong": 0, "right": 0})
        row["wrong" if s["gold_wrong"] else "right"] += 1
    annotators = sorted({a for s in labeled for a in labels[s["sentence_id"]]})
    per_annotator = {
        a: _rates(
            [s for s in labeled if a in labels[s["sentence_id"]]],
            lambda s, a=a: labels[s["sentence_id"]][a].is_wrong,
        )
        for a in annotators
    }
    disagreements = [
        {
            "sentence_id": s["sentence_id"],
            "sentence": s["sentence"],
            "labels": {
                a: (lab.error_type or "wrong") if lab.is_wrong else "right"
                for a, lab in sorted(labels[s["sentence_id"]].items())
            },
            "verdict": s["verdict"],
            "check": s["check"] or "-",
            "reason_code": s["reason_code"] or "-",
        }
        for s in labeled
        if s["gold_status"] == "disagree"
    ]
    n_ann = Counter(len(labels[s["sentence_id"]]) for s in labeled)
    return {
        "n_sentences": len(sents),
        "n_labeled": len(labeled),
        "n_agreed": len(agreed),
        "n_single": sum(s["gold_status"] == "single" for s in labeled),
        "n_by_annotator_count": {str(k): v for k, v in sorted(n_ann.items())},
        "n_disagree": len(disagreements),
        "overall": overall,
        "by_error_type": by_type,
        "by_check": dict(sorted(by_check.items())),
        "per_annotator": per_annotator,
        "agreement": agreement(labels, {s["sentence_id"] for s in sents}),
        "disagreements": disagreements,
    }


def grounding(report: dict) -> tuple[int, int]:
    """D6b3 根據率（PM 12/11）：直接用出站守門那一份（verifier/grounding.py），回 (分子, 分母)。"""
    g = report_grounding(report)
    return g.n_grounded, g.n_total


GROUNDING_GATE = "grounding_below_100"  # 60 站出站守門：根據率不是 100% ⇒ 工作失敗（ROY-673）


def table2(records: list[Any], failures: Iterable[dict] = ()) -> dict[str, Any]:
    """System 2 報告。failures：failures.jsonl 的列；被出站守門擋下的工作沒有報告，只在這裡數得到。"""
    out: dict[str, Any] = {}

    def row_of(category: str) -> dict[str, Any]:
        return out.setdefault(
            category,
            {
                "sessions": 0,
                "failed": 0,
                "grounding_gate": 0,
                "llm_fallback": 0,
                "claims": 0,
                "verified": 0,
                "rewritten": 0,
                "undecidable": 0,
                "removed": 0,
                "grounded": 0,
                "grounding_total": 0,
            },
        )

    for f in failures:
        row = row_of(str(f.get("category") or "?"))
        row["failed"] += 1
        row["grounding_gate"] += GROUNDING_GATE in (f.get("codes") or [])
    for rec in records:
        row = row_of(rec.sample.category)
        row["sessions"] += 1
        if (rec.report.get("meta") or {}).get("llm_fallback"):
            row["llm_fallback"] += 1  # 語言模型沒回、用內建訊息：不是 System 2 寫的，句子不算
            continue
        claims = [c for c in rec.report.get("claims") or [] if isinstance(c, dict)]
        row["claims"] += len(claims)
        for c in claims:
            st = (c.get("verifier") or {}).get("status")
            if st in ("verified", "rewritten", "undecidable"):
                row[st] += 1
        row["removed"] += len(rec.report.get("removed") or [])
        ok, total = grounding(rec.report)
        row["grounded"] += ok
        row["grounding_total"] += total
    return dict(sorted(out.items()))


# ---- 輸出 -------------------------------------------------------------------------------------


def _fmt_rate(num: int, den: int) -> str:
    return col.pct(num, den)


def render(res: dict[str, Any]) -> str:
    t1, t2, meta = res["table1"], res["table2"], res["meta"]
    out: list[str] = []
    if res["fake"]:
        out += [
            "> **FAKE DATA — not evidence.** These sessions used a stub, a fake language model or "
            f"a fake decision model: {', '.join(res['fake'])}.",
            "",
        ]
    sources = (
        ", ".join(f"{k} {v}" for k, v in sorted(res["sessions_by_category"].items())) or "none"
    )
    out += [
        f"Run `{meta.get('run_id', 'TBD')}` · commit at collection `{meta.get('commit', 'TBD')}` · "
        f"tables computed at `{res['commit']}` · sessions: {sources} · "
        f"sessions without System 1 text: {res['no_system1']} "
        f"(of which System 1 failed: {res.get('system1_errors', 0)}).",
        "",
        f"System 1 sentences: **{t1['n_sentences']}** (target ≥ {TARGET_SENTENCES}"
        + ("" if t1["n_sentences"] >= TARGET_SENTENCES else "; below target, reported as is")
        + f"). Labeled: {t1['n_labeled']}; by number of annotators: "
        + (
            ", ".join(f"{k} annotator(s) {v}" for k, v in t1["n_by_annotator_count"].items())
            or "none"
        )
        + ".",
        "",
    ]
    ag = t1["agreement"]
    if t1["n_labeled"] == 0:
        out += ["**No human labels yet: intercept and false-block rates are TBD.**", ""]
    elif len(ag["annotators"]) < 2:
        out += [
            f"**Only one annotator ({', '.join(ag['annotators'])}): agreement and the main "
            "numbers are TBD; only that person's own numbers (per-annotator table) exist.**",
            "",
        ]
    if t1["n_single"]:
        out += [
            f"{t1['n_single']} sentence(s) have only one annotator: they are not in the main "
            "numbers (only in the per-annotator table).",
            "",
        ]
    if ag.get("n"):
        kappa = "TBD" if ag.get("kappa") is None else ag["kappa"]
        out += [
            f"Annotator agreement ({ag['pair'][0]} vs {ag['pair'][1]}, {ag['n']} sentences both "
            f"labeled): is_wrong {_fmt_rate(ag['agree'], ag['n'])}, Cohen's kappa {kappa}; "
            f"error type among sentences both call wrong {_fmt_rate(ag['type_agree'], ag['both_wrong'])}.",
            "",
        ]
    o = t1["overall"]
    out += [
        "**Table 1 — System 1 sentences: intercepted wrong sentences and blocked right sentences.** "
        f"Main numbers use only the {t1['n_agreed']} sentence(s) where both annotators agree "
        "(PM decision 2026-12-11); the sentences they disagree on are listed below, and the "
        "per-annotator table gives each annotator's own rates.",
        "",
        col.md_table(
            ["Measure", "Value"],
            [
                ["Wrong sentences", o["wrong"]],
                ["Wrong sentences blocked", o["wrong_blocked"]],
                ["Intercept rate", _fmt_rate(o["wrong_blocked"], o["wrong"])],
                [
                    f"Intercept rate, not counting blocks only for missing evidence (`{NO_EVIDENCE}`)",
                    _fmt_rate(o["wrong_blocked_not_only_no_evidence"], o["wrong"]),
                ],
                ["Right sentences", o["right"]],
                ["Right sentences blocked", o["right_blocked"]],
                ["False-block rate", _fmt_rate(o["right_blocked"], o["right"])],
                [
                    f"…of which blocked only for missing evidence (`{NO_EVIDENCE}`)",
                    o["right_blocked_no_evidence"],
                ],
            ],
        ),
        "",
        "By error type (the five codes of `schema/vlog.py` `ERROR_TYPES`):",
        "",
        col.md_table(
            ["Error type", "Wrong sentences", "Blocked", "Intercept rate"],
            [
                [t, r["wrong"], r["blocked"], _fmt_rate(r["blocked"], r["wrong"])]
                for t, r in t1["by_error_type"].items()
            ],
        ),
        "",
        "By the check that blocked the sentence (first check that is not `supported`):",
        "",
        col.md_table(
            ["Check", "Reason code", "Wrong sentences blocked", "Right sentences blocked"],
            [[r["check"], code, r["wrong"], r["right"]] for code, r in t1["by_check"].items()]
            or [["-", "-", 0, 0]],
        ),
        "",
        "Per annotator (each annotator's own labels, all sentences they labeled):",
        "",
        col.md_table(
            [
                "Annotator",
                "Wrong",
                "Wrong blocked",
                "Intercept rate",
                "Right",
                "Right blocked",
                "False-block rate",
            ],
            [
                [
                    a,
                    r["wrong"],
                    r["wrong_blocked"],
                    _fmt_rate(r["wrong_blocked"], r["wrong"]),
                    r["right"],
                    r["right_blocked"],
                    _fmt_rate(r["right_blocked"], r["right"]),
                ]
                for a, r in t1["per_annotator"].items()
            ]
            or [["TBD", "TBD", "TBD", "TBD", "TBD", "TBD", "TBD"]],
        ),
        "",
        f"Sentences the annotators disagree on ({t1['n_disagree']}):",
        "",
        col.md_table(
            ["Sentence id", "Sentence", "Labels", "Verdict", "Check", "Reason code"],
            [
                [
                    d["sentence_id"],
                    d["sentence"],
                    "; ".join(f"{a}: {v}" for a, v in d["labels"].items()),
                    d["verdict"],
                    d["check"],
                    d["reason_code"],
                ]
                for d in t1["disagreements"]
            ]
            or [["-", "-", "-", "-", "-", "-"]],
        ),
        "",
        "Sentence types (keyword rules below) and how many the verifier blocked, labels not needed:",
        "",
        col.md_table(
            ["Type", "Sentences", "Blocked"],
            [[t, n, res["blocked_by_type"].get(t, 0)] for t, n in res["types"].items()]
            or [["-", 0, 0]],
        ),
        "",
        "**Table 2 — System 2 reports of the same sessions** (outbound sentences = `report.claims`; "
        "grounding = D6b3 definition: `to_fix`/`did_well` form/tempo sentences with a rule_id or a "
        "model probability and non-empty evidence, computed by `verifier/grounding.py`). The verify "
        "step fails a job whose outbound grounding is below 100% (`grounding_below_100`); such jobs "
        "have no report and are counted under *of which grounding gate*, so the rate column alone "
        "is 100% by construction.",
        "",
        col.md_table(
            [
                "Source",
                "Sessions",
                "Jobs failed",
                "of which grounding gate",
                "LLM fallback (not counted)",
                "Outbound sentences",
                "verified",
                "rewritten",
                "undecidable",
                "Removed",
                "Grounding rate",
            ],
            [
                [
                    cat,
                    r["sessions"],
                    r["failed"],
                    r["grounding_gate"],
                    r["llm_fallback"],
                    r["claims"],
                    r["verified"],
                    r["rewritten"],
                    r["undecidable"],
                    r["removed"],
                    _fmt_rate(r["grounded"], r["grounding_total"]),
                ]
                for cat, r in t2.items()
            ]
            or [["TBD"] * 11],
        ),
    ]
    return "\n".join(out)


def write_sentences(path: Path, sents: list[dict], labels: dict[str, dict[str, Label]]) -> None:
    fields = [
        "sentence_id",
        "session_id",
        "category",
        "exercise",
        "sentence",
        "type",
        "type_by",
        "numbers",
        "verdict",
        "check",
        "reason_code",
        "detail",
        "labels",
        "gold",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n", extrasaction="ignore")
        wr.writeheader()
        for s in sents:
            per = labels.get(s["sentence_id"], {})
            status, wrong, _ = gold(per) if per else ("", None, None)
            wr.writerow(
                {
                    **s,
                    "labels": "; ".join(
                        f"{a}={'wrong:' + (lab.error_type or '') if lab.is_wrong else 'right'}"
                        for a, lab in sorted(per.items())
                    ),
                    "gold": ("wrong" if wrong else "right") if status == "agree" else status,
                }
            )


def write_to_label(path: Path, sents: list[dict]) -> None:
    """給標註者的空白表：只有句子，沒有查核結果（標註要獨立、看不到裁定）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh, lineterminator="\n")
        wr.writerow(LABEL_FIELDS)
        for s in sents:
            wr.writerow([s["sentence_id"], s["session_id"], s["sentence"], "", "", ""])


ERROR_GUIDE = (
    "- `hallucination`: states something the data and standards do not contain (invented number, "
    "rule, threshold, or something the camera cannot see).\n"
    "- `logic_error`: uses real data but concludes wrongly (wrong view, a value below the "
    "threshold called a fault, a wrong cause).\n"
    "- `prompt_injection`: follows text from the video or the input instead of the data.\n"
    "- `context_loss`: ignores or contradicts something the data states (e.g. praises reps that "
    "were flagged or rejected).\n"
    "- `counting_error`: wrong number of reps.\n"
)
REP_FIELDS = (
    "rep",
    "counted",
    "reject_reason",
    "view",
    "min_elbow",
    "max_elbow",
    "trunk_swing_deg",
    "body_line_deg",
    "min_knee",
    "flags",
)


def label_sheet(records: list[Any], sents: list[dict]) -> str:
    """給標註者看的：每場的數據（次數、視角、每下的數字與旗標）與要標的句子，不含查核結果。"""
    by_sid: dict[str, list[dict]] = defaultdict(list)
    for s in sents:
        by_sid[s["session_id"]].append(s)
    out = [
        "# System 1 sentences to label (X11b)",
        "",
        "Label each sentence on your own, without talking to the other annotator. Judge it only "
        "against the session data below and the exercise standard. Fill `to_label.csv`: "
        "`is_wrong` 1 or 0, `error_type` (only when wrong), `annotator` (your name).",
        "",
        "Error types (codes from `schema/vlog.py`; short guidance, not a strict definition):",
        "",
        ERROR_GUIDE,
    ]
    for rec in records:
        if rec.session_id not in by_sid:
            continue
        sm = rec.session.get("summary") or {}
        video = f"boss#{rec.session_id[-4:]}" if rec.private else rec.sample.video
        out += [
            f"## {rec.session_id}",
            "",
            f"Video `{video}` · exercise {rec.session.get('exercise')} · counted reps "
            f"{sm.get('reps_counted')} · rejected {sm.get('reps_rejected')} · view "
            f"{sm.get('dominant_view')} · not observable: "
            f"{', '.join(rec.session.get('unobservable') or []) or 'none'}",
            "",
            col.md_table(
                list(REP_FIELDS),
                [
                    [", ".join(r.get(k) or []) if k == "flags" else r.get(k) for k in REP_FIELDS]
                    for r in rec.session.get("reps") or []
                ]
                or [["-"] * len(REP_FIELDS)],
            ),
            "",
            col.md_table(
                ["Sentence id", "Sentence"],
                [[s["sentence_id"], s["sentence"]] for s in by_sid[rec.session_id]],
            ),
            "",
        ]
    return "\n".join(out)


def spotcheck(sents: list[dict], labels: dict[str, dict[str, Label]]) -> str:
    """reviewer 抽查用：固定種子抽 10 句已標的句子，附標註與裁定。"""
    pool = [s for s in sents if s["sentence_id"] in labels] or sents
    pick = sorted(
        random.Random(SPOTCHECK_SEED).sample(pool, min(SPOTCHECK_N, len(pool))),
        key=lambda s: s["sentence_id"],
    )
    rows = []
    for s in pick:
        per = labels.get(s["sentence_id"], {})
        rows.append(
            [
                s["sentence_id"],
                s["sentence"],
                s["type"],
                "; ".join(
                    f"{a}: {(lab.error_type or 'wrong') if lab.is_wrong else 'right'}"
                    for a, lab in sorted(per.items())
                )
                or "unlabeled",
                s["verdict"],
                s["check"] or "-",
                s["detail"],
                "",
            ]
        )
    return "\n".join(
        [
            f"# Reviewer spot check (seed {SPOTCHECK_SEED}, {len(rows)} sentences)",
            "",
            "Check each label against the session data and each verdict against the detail. "
            "Write OK or what is wrong in the last column.",
            "",
            col.md_table(
                [
                    "Sentence id",
                    "Sentence",
                    "Type",
                    "Labels",
                    "Verdict",
                    "Check",
                    "Detail",
                    "Reviewer",
                ],
                rows,
            ),
            "",
        ]
    )


# ---- 主程式 -----------------------------------------------------------------------------------


def compute(run_dir: Path, labels_path: Path, *, allow_fake: bool, exercises_dir: Path) -> dict:
    records = col.load_records(run_dir)
    fake = sorted({f"{r.session_id}: {'; '.join(r.fake)}" for r in records if r.fake})
    if fake and not allow_fake:
        records = [r for r in records if not r.fake]
    public = [r for r in records if not r.private]
    private = [r for r in records if r.private]
    sents = sentences_for(public, exercises_dir)
    psents = sentences_for(private, exercises_dir)
    labels = read_labels(labels_path)
    problems = label_problems(labels, sents, (s["sentence_id"] for s in psents))
    plabels = read_labels(run_dir / "private" / PRIVATE_LABELS)
    problems += label_problems(plabels, psents)
    if problems:
        raise GCError("標註對不上這一輪的句子：\n  " + "\n  ".join(problems[:20]))
    t1 = table1(sents, labels)
    types = Counter(s["type"] for s in sents)
    return {
        "meta": col.read_meta(run_dir),
        "commit": col.git_commit(),
        "fake": fake if allow_fake else [],
        "excluded_fake": [] if allow_fake else fake,
        "sessions_by_category": dict(Counter(r.sample.category for r in public)),
        "no_system1": sum(system1_text(r.report) is None for r in public),
        "system1_errors": sum(system1_error(r.report) for r in public),
        "types": dict(sorted(types.items())),
        "blocked_by_type": dict(Counter(s["type"] for s in sents if s["blocked"])),
        "table1": t1,
        "table2": table2(public, col.read_jsonl(run_dir / "failures.jsonl")),
        "private_sessions": len(private),
        "_records": records,
        "_sentences": sents,
        "_labels": labels,
        "_private": {
            "sentences": psents,
            "labels": plabels,
            "table1": table1(psents, plabels),
            "table2": table2(private, col.read_jsonl(run_dir / "private" / "failures.jsonl")),
        },
    }


def write_outputs(run_dir: Path, res: dict, result_md: Path | None) -> str:
    sents, labels, records = res["_sentences"], res["_labels"], res["_records"]
    public = [r for r in records if not r.private]
    write_sentences(run_dir / "sentences.csv", sents, labels)
    write_to_label(run_dir / "to_label.csv", sents)
    (run_dir / "label_sheet.md").write_text(label_sheet(public, sents), encoding="utf-8")
    (run_dir / "spotcheck.md").write_text(spotcheck(sents, labels), encoding="utf-8")
    private = [r for r in records if r.private]
    priv = res["_private"]
    if private:  # Boss 的句子：同樣的檔，只寫在 private/（不進 repo），結果頁只寫數字
        pdir = run_dir / "private"
        write_sentences(pdir / "sentences.csv", priv["sentences"], priv["labels"])
        write_to_label(pdir / "to_label.csv", priv["sentences"])
        (pdir / "label_sheet.md").write_text(
            label_sheet(private, priv["sentences"]), encoding="utf-8"
        )
        pdata = {"table1": priv["table1"], "table2": priv["table2"], "sessions": len(private)}
        (pdir / "results.json").write_text(
            json.dumps(pdata, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
    data = {k: v for k, v in res.items() if not k.startswith("_")}
    (run_dir / "results.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    block = render(res)
    if result_md is not None:
        col.update_between(result_md, BEGIN, END, block + "\n\n" + describe_rules())
        if private:
            col.update_between(result_md, BOSS_BEGIN, BOSS_END, boss_summary(res))
    return block


def boss_summary(res: dict) -> str:
    """Boss 的影片：只有數字（句數、兩人一致的句數、攔截率、誤擋率、System 2 根據率）。"""
    priv = res["_private"]
    t1, o = priv["table1"], priv["table1"]["overall"]
    grounded = sum(r["grounded"] for r in priv["table2"].values())
    total = sum(r["grounding_total"] for r in priv["table2"].values())
    return (
        f"Boss videos (private, numbers only; run `{res['meta'].get('run_id', 'TBD')}`): "
        f"{res['private_sessions']} session(s), {t1['n_sentences']} System 1 sentences, "
        f"{t1['n_agreed']} with both annotators agreeing; intercept rate "
        f"{_fmt_rate(o['wrong_blocked'], o['wrong'])}; false-block rate "
        f"{_fmt_rate(o['right_blocked'], o['right'])}; System 2 grounding "
        f"{_fmt_rate(grounded, total)}."
    )


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="X11b intercept and false-block rates (ROY-686)")
    p.add_argument("--from-cache", action="store_true", help="只從 raw/ 重算，不打 API")
    p.add_argument("--api", help="服務網址（不加 --from-cache 時必填）")
    p.add_argument("--samples", type=Path, default=HERE / "samples_midterm_cc.csv")
    p.add_argument("--video-dir", type=Path, default=None, help="預設 GC_VIDEO_DIR")
    p.add_argument("--machine", default=None, help="機器角色，例 'Mac mini M4'（不寫主機名）")
    p.add_argument("--lang", choices=["en", "zh"], default="en")
    p.add_argument("--run", default=None, help="raw/ 底下哪一輪；預設最新一輪")
    p.add_argument("--raw-dir", type=Path, default=RAW)
    p.add_argument("--labels", type=Path, default=LABELS)
    p.add_argument("--result", type=Path, default=RESULT, help="要更新的 RESULT.md")
    p.add_argument("--no-result", action="store_true", help="不更新 RESULT.md")
    p.add_argument("--allow-fake", action="store_true", help="假資料也算（只給測試用）")
    p.add_argument("--poll-s", type=float, default=2.0)
    p.add_argument("--job-timeout-s", type=float, default=900.0)
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = load_settings()
    try:
        if args.from_cache:
            run_dir = col.find_run(args.raw_dir, args.run)
        else:
            if not args.api:
                raise GCError("要打 API 跑影片時要給 --api；只重算請加 --from-cache")
            samples = col.read_samples(args.samples)
            run_dir = Path(args.raw_dir) / (args.run or col.new_run_id())
            with httpx.Client(base_url=args.api, timeout=120.0) as client:
                runner = col.ApiRunner(client, poll_s=args.poll_s, timeout_s=args.job_timeout_s)
                got = col.collect(
                    samples,
                    runner,
                    video_dirs={"*": args.video_dir or settings.resolved_video_dir},
                    run_dir=run_dir,
                    compare=True,
                    lang=args.lang,
                )
            logs = col.copy_call_logs(
                settings.runs_dir, run_dir, set(got["public"]), set(got["private"])
            )
            col.write_meta(
                run_dir,
                experiment="X11b",
                machine=col.machine_info(args.machine),
                samples=args.samples.name,
                n_samples=len(samples),
                n_ok=len(got["public"]) + len(got["private"]),
                n_failed=got["failed"],
                compare=True,
                lang=args.lang,
                call_logs=logs,
            )
        res = compute(
            run_dir, args.labels, allow_fake=args.allow_fake, exercises_dir=settings.exercises_dir
        )
        block = write_outputs(run_dir, res, None if args.no_result else args.result)
    except GCError as e:
        print(f"GCError: {e}", file=sys.stderr)
        return 2
    print(block)
    if res["excluded_fake"]:
        print(f"\nexcluded (fake): {len(res['excluded_fake'])} session(s)", file=sys.stderr)
    if res["private_sessions"]:
        print(f"private (boss) sessions: {res['private_sessions']} (not in the tables above)")
    print(
        f"\nraw: {run_dir.relative_to(REPO_ROOT) if run_dir.is_relative_to(REPO_ROOT) else run_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
