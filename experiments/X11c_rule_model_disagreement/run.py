r"""X11c：規則和決策模型在同一下多常對不上；門檻 0.7／0.3 會讓多少變「無法判斷」（ROY-686 步驟 2）。

    # 1) Mac mini：服務開著（真姿勢模型、真決策模型），每支影片跑一次（不加跑 System 1）
    # 服務那邊先設 GC_JUDGE_CACHE_DIR=experiments/X11c_rule_model_disagreement/raw/<run>/judge_cache
    uv run python experiments/X11c_rule_model_disagreement/run.py --api <服務網址> \
        --mendeley-x0 <X0 輸出資料夾> --mendeley-root <資料集解壓後的根目錄> \
        --samples experiments/X11b_intercept_rate/samples_midterm_cc.csv --machine "Mac mini M4"
    # 2) 從快取重算三張表（不打 API、不呼叫任何模型）
    uv run python experiments/X11c_rule_model_disagreement/run.py --from-cache

資料：每場報告的 reps[].checks[]（合約 report.ts 的 CheckRow：同一下、同一條規則，規則有沒有旗標、
決策模型「是」那個答案的機率、可不可判）。session 用來找每一下的視角、看得到的關節、規則檢查的原因。

定義（都寫進結果頁）：
- 比得起來的一列：規則量得到（rule.flagged 不是 null），模型有結果、可判、有機率。
- 模型的答案照門檻：機率 ≥ 高門檻是「有」，≤ 低門檻是「沒有」，中間是「沒把握」。
- 一致率＝（規則有旗標且模型答有＋規則沒旗標且模型答沒有）／比得起來的列。不一致＝答案相反＋沒把握。
- 影片級 P／R／F1（只有 Mendeley）：壞＝正類；一支影片只要有一下被規則標（或模型答有）就算「有問題」。
- 不一致的原因依序歸第一個成立的：視角 → 關鍵幀沒拍到 → 關節出鏡 → 門檻邊緣 → 模型沒把握 → 其他。
- 「無法判斷」直接用 C8 交叉查核（verifier/arbitration.py）：模型那邊看被選的選項和它的機率，再查裁定表；
  答案相反、沒把握、看不到、規則量不到 → 無法判斷；模型沒有結果 → 只靠規則。
  每下的色塊照 PM 12/11（ROY-690）：有要改的就是要改；否則規則量得到的列有一列無法判斷就是無法判斷。
- 不鎖供應商的 Clef-flash 結果不算（同一題會跳）：judge_calls.jsonl 裡 Clef-flash 由兩家以上供應商回答，
  或沒有呼叫紀錄可查，那幾列整批排除並在結果頁註明。
- 用了假站、假決策模型的場次不算，除非加 --allow-fake（只給測試用，輸出最上面標 FAKE DATA）。

輸出：raw/<run>/rows.csv（每一列的裁定與原因）、results.json、RESULT.md 兩個標記之間的表。
Boss 的影片放 raw/<run>/private/，數字只寫在 RESULT.md 另一組標記之間（有私有資料時才更新）。
結束碼：0 跑完；2 用法或資料錯誤。
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
COLLECT_PY = HERE.parent / "X11b_intercept_rate" / "collect.py"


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
from groundedcoach.evalkit.build import MANIFEST_FIELDS  # noqa: E402
from groundedcoach.verifier import arbitration as arb  # noqa: E402
from groundedcoach.verifier.settings import DEFAULT_HIGH, DEFAULT_LOW, XCheckSettings  # noqa: E402

RAW = HERE / "raw"
RESULT = HERE / "RESULT.md"
BEGIN = "<!-- X11c:BEGIN run.py 產生，不要手改 -->"
END = "<!-- X11c:END -->"
BOSS_BEGIN = "<!-- X11c-BOSS:BEGIN run.py 有私有資料時才更新 -->"
BOSS_END = "<!-- X11c-BOSS:END -->"
# 第一組是 C8 現在的預設（GC_XCHECK_HIGH／LOW，D6b4 12/10 決定 3 的提案值）；後兩組是敏感度
THRESHOLDS = ((DEFAULT_HIGH, DEFAULT_LOW), (0.6, 0.4), (0.8, 0.2))
CURRENT = THRESHOLDS[0]
EDGE_REL = 0.10  # 規則的值離門檻在 10% 以內 ⇒ 門檻邊緣
CAUSES = (
    "view",
    "keyframe_missed",
    "joint_out_of_frame",
    "threshold_edge",
    "model_uncertain",
    "other",
)
CAUSE_LABEL = {
    "view": "View (rule needs another view, or view unknown)",
    "keyframe_missed": "Keyframe missed (no keyframes, or the model used none)",
    "joint_out_of_frame": "Joint out of frame (required joint not visible, or low confidence)",
    "threshold_edge": f"Threshold edge (rule value within {EDGE_REL:.0%} of the threshold)",
    "model_uncertain": "Model uncertain (probability between the two thresholds)",
    "other": "Other",
}
MENDELEY_EXERCISES = ("bicep_curl", "squat")
MENDELEY_LICENSE = "CC BY 4.0"
MENDELEY_URL = "https://doi.org/10.17632/kgbb3yn47p.3"
CLEF = "clef-flash"
# 12/10 的真實案例（ROY-686 表 2 第一個例子）：期中規則每一下都標身體晃動，三個決策模型看第 2 下的
# 關鍵幀都答沒晃（X1a raw/20261210_tmp-probe）。新流程裡同一支影片的那一下，由 run.py 自己找。
CASE_1210_VIDEO = "P8MNX2ocp2U"
CASE_1210_REP = 2
CASE_1210_RULE = "trunk_swing"


# ---- 樣本 -------------------------------------------------------------------------------------


def mendeley_samples(
    x0_dir: Path, *, exercises: Iterable[str] = MENDELEY_EXERCISES, split: str = "all"
) -> tuple[list[Any], dict[str, int]]:
    """X0（ROY-609）的 manifest.csv ＋ summary.json → 樣本。排除內容重複（PM 12/11）與處理失敗的影片。"""
    manifest, summary_path = Path(x0_dir) / "manifest.csv", Path(x0_dir) / "summary.json"
    if not manifest.is_file():
        raise GCError(f"找不到 {manifest}（先跑 ROY-609 的 groundedcoach.evalkit.build）")
    summary = json.loads(summary_path.read_text("utf-8")) if summary_path.is_file() else {}
    dup = {rel for group in summary.get("duplicate_content") or [] for rel in group}
    failed = {f.get("rel") for f in summary.get("failed") or [] if isinstance(f, dict)}
    wanted = set(exercises)
    out: list[Any] = []
    skipped: Counter[str] = Counter()
    with manifest.open(newline="", encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        missing = [k for k in MANIFEST_FIELDS if k not in (rd.fieldnames or [])]
        if missing:  # 欄位照 X0 寫清單的那一份（evalkit/build.py）；對不上就停，不猜
            raise GCError(f"{manifest} 少欄位 {missing}（X0 的 manifest 格式變了？）")
        for row in rd:
            if row.get("exercise") not in wanted:
                continue
            if split != "all" and row.get("split") != split:
                skipped["other_split"] += 1
                continue
            if row["rel"] in dup:
                skipped["duplicate_content"] += 1
                continue
            if row["rel"] in failed:
                skipped["x0_failed"] += 1
                continue
            out.append(
                col.Sample(
                    video=row["rel"],
                    exercise=row["exercise"],
                    category="mendeley",
                    license=MENDELEY_LICENSE,
                    source_url=MENDELEY_URL,
                    label=row["quality"],
                    split=row.get("split", ""),
                    subject=row.get("subject", ""),
                )
            )
    if not summary:
        skipped["no_summary_json"] = 1  # 沒有 summary.json 就排不掉重複的影片：結果頁要註明
    return out, dict(skipped)


# ---- 每一列 -----------------------------------------------------------------------------------


def _num(x: Any) -> float | None:
    return float(x) if isinstance(x, int | float) and not isinstance(x, bool) else None


@dataclass
class Row:
    """報告的一列檢查（這一下 × 這條規則），加上原因分類要的 session 資料。"""

    category: str
    session_id: str
    video: str
    exercise: str
    label: str
    rep: int
    rule_id: str
    flagged: bool | None
    value: float | None
    threshold: float | None
    provider: str | None
    model: str | None
    question_id: str | None
    p_yes: float | None
    judgeable: bool
    has_model: bool
    used_frames: int
    keyframes: int
    stored_outcome: str | None
    stored_thresholds: tuple[float, float] | None
    rep_view: str | None
    required_view: tuple[str, ...]
    missing_joints: tuple[str, ...]
    rule_reason: str | None
    excluded: str | None = None  # 不算的原因（例：Clef-flash 沒鎖供應商）
    choice: Any = None  # 模型選的選項（報告 checks[].model.choice）
    probabilities: dict | None = None  # 各選項的機率（報告 checks[].model.probabilities）


def _joint_visible(joint: str, visible: Iterable[str]) -> bool:
    return any(v == joint or v.endswith("_" + joint) for v in visible)


def rows_for(rec: Any, rules: Any) -> list[Row]:
    fcs = {fc["id"]: fc for fc in rules.form_checks}
    reps = {r.get("rep"): r for r in rec.session.get("reps") or [] if isinstance(r, dict)}
    out = []
    for rep in rec.report.get("reps") or []:
        for c in rep.get("checks") or []:
            if not isinstance(c, dict):
                continue
            ru = c.get("rule") or {}
            m = c.get("model") if isinstance(c.get("model"), dict) else None
            srow = reps.get(c.get("rep")) or {}
            fc = fcs.get(c.get("rule_id")) or {}
            rc = next(
                (
                    x
                    for x in srow.get("rule_checks") or []
                    if isinstance(x, dict) and x.get("rule_id") == c.get("rule_id")
                ),
                {},
            )
            visible = [v for v in srow.get("visible_joints") or [] if isinstance(v, str)]
            ty, tn = (_num((m or {}).get("threshold_yes")), _num((m or {}).get("threshold_no")))
            out.append(
                Row(
                    category=rec.sample.category,
                    session_id=rec.session_id,
                    video=rec.sample.video,
                    exercise=rec.session.get("exercise") or rec.sample.exercise,
                    label=rec.sample.label,
                    rep=int(c.get("rep") or 0),
                    rule_id=str(c.get("rule_id")),
                    flagged=ru.get("flagged") if isinstance(ru.get("flagged"), bool) else None,
                    value=_num(ru.get("value")),
                    threshold=_num(ru.get("threshold")),
                    provider=(m or {}).get("provider"),
                    model=(m or {}).get("model"),
                    question_id=(m or {}).get("question_id"),
                    p_yes=_num((m or {}).get("probability")),
                    judgeable=bool((m or {}).get("judgeable")),
                    has_model=m is not None,
                    used_frames=len((m or {}).get("used_frames") or []),
                    keyframes=len(c.get("keyframes") or []),
                    stored_outcome=c.get("outcome"),
                    stored_thresholds=(ty, tn) if ty is not None and tn is not None else None,
                    rep_view=srow.get("view"),
                    required_view=tuple(fc.get("required_view") or ()),
                    missing_joints=tuple(
                        j for j in fc.get("required_joints") or () if not _joint_visible(j, visible)
                    ),
                    rule_reason=rc.get("reason"),
                    choice=(m or {}).get("choice"),
                    probabilities=(m or {}).get("probabilities"),
                )
            )
    return out


# ---- 裁定：用 C8 交叉查核（verifier/arbitration.py，ROY-683）---------------------------------


def _judge_row(r: Row) -> dict[str, Any]:
    """報告這一列的模型答案 → C8 讀的 judge_result 形狀。只有 probability（是非題）時補成 true／false。"""
    probs = r.probabilities if isinstance(r.probabilities, dict) else None
    choice = r.choice
    if probs is None and r.p_yes is not None:
        probs = {"true": r.p_yes, "false": round(1.0 - r.p_yes, 6)}
        if choice is None:
            choice = "true" if r.p_yes >= 0.5 else "false"
    return {
        "rep": r.rep,
        "question_id": r.question_id,
        "choice": choice,
        "probabilities": probs or {},
        "judgeable": r.judgeable,
    }


def model_state(r: Row, high: float, low: float) -> str:
    """模型這一邊：yes／no／uncertain／cannot_see／no_result，直接用 C8 的 model_side（ROY-683）。

    題目對到哪條規則照報告這一列（管線已經配好）；選項怎麼算有／沒有照裁定表的 choice_stance
    （含這個動作各題的對照）；選「有」要被選項目的機率 ≥ high，選「沒有」要 ≥ 1 − low。
    """
    if not r.has_model or not r.question_id:
        return "no_result"
    bank = arb.question_bank(
        {"questions": [{"question_id": r.question_id, "maps_to_rule": r.rule_id}]}, r.exercise
    )
    side = arb.model_side(r.rep, r.rule_id, [_judge_row(r)], bank, XCheckSettings(high, low))
    return side.state


def rule_state(r: Row) -> str:
    """規則這一邊：報告的 rule.flagged（管線照 C8 的 rule_side 算好）；null ＝量不到、視角不合。"""
    if r.flagged is None:
        return "not_applicable"
    return "flagged" if r.flagged else "not_flagged"


def cross(r: Row, high: float, low: float) -> dict[str, Any]:
    """C8 裁定表（verifier/arbitration_table.json）的那一列：status、reason_code、can_say。"""
    return arb.row_for(rule_state(r), model_state(r, high, low))


def arbitrate(r: Row, high: float, low: float) -> str:
    """裁定表那一列換成這份實驗的分類：not_applicable、rule_only、agree、rule_model_disagree、
    model_uncertain、model_cannot_see。"""
    row = cross(r, high, low)
    if row["reason_code"] == "rule_cannot_see":
        return "not_applicable"
    if row["status"] == "agree":
        return "agree"
    if row["status"] == "no_model_result":
        return "rule_only"
    return str(row["reason_code"] or row["status"])


UNDECIDABLE = ("rule_model_disagree", "model_uncertain", "model_cannot_see")


def outcome(r: Row, high: float, low: float) -> str:
    """D6b5 的 outcome：裁定表說不能講（can_say false）→ undecidable；能講時有旗標 → fix，沒有 → ok。"""
    if not cross(r, high, low)["can_say"]:
        return "undecidable"
    return "fix" if r.flagged else "ok"


def rep_status(rows: list[Row], high: float, low: float) -> str:
    """PM 12/11（ROY-690）：有 fix 就 fix；否則規則量得到的列有一列無法判斷就 undecidable；否則 ok。"""
    outs = [(r, outcome(r, high, low)) for r in rows]
    if any(o == "fix" for _, o in outs):
        return "fix"
    if any(o == "undecidable" and r.flagged is not None for r, o in outs):
        return "undecidable"
    return "ok"


def comparable(r: Row) -> bool:
    """規則量得到、模型也給了有／沒有／沒把握（門檻只在這三個之間移動，所以和門檻無關）。"""
    return r.flagged is not None and model_state(r, *CURRENT) in ("yes", "no", "uncertain")


def cause(r: Row, high: float, low: float) -> str:
    """不一致（答案相反或沒把握）的一列歸到第一個成立的原因。"""
    if (
        r.rule_reason == "view_not_supported"
        or r.rep_view in (None, "unknown")
        or (r.required_view and r.rep_view not in r.required_view)
    ):
        return "view"
    if r.used_frames == 0 or r.keyframes == 0:
        return "keyframe_missed"
    if r.rule_reason in ("joint_out_of_frame", "low_confidence") or r.missing_joints:
        return "joint_out_of_frame"
    if (
        r.value is not None
        and r.threshold is not None
        and abs(r.value - r.threshold) <= EDGE_REL * abs(r.threshold)
    ):
        return "threshold_edge"
    if model_state(r, high, low) == "uncertain":
        return "model_uncertain"
    return "other"


# ---- Clef-flash 鎖供應商 ----------------------------------------------------------------------


_BRACKETED = re.compile(r"\s*\[[^\]]*\]")


def clef_status(run_dir: Path, private: bool = False) -> dict[str, Any]:
    base = run_dir / "private" if private else run_dir
    calls = col.read_jsonl(base / "judge_calls.jsonl")
    ups = sorted(
        {
            up
            for c in calls
            if CLEF in str(c.get("model") or "")
            # 「 [cache]」「 [fallback from X]」這類尾巴都拿掉，只比供應商本身
            for up in [_BRACKETED.sub("", str(c.get("upstream") or "")).strip()]
            if up and up != "None"
        }
    )
    if not calls:
        return {"state": "unverified", "upstreams": []}
    if not ups:
        return {"state": "not_used", "upstreams": []}
    return {"state": "locked" if len(ups) == 1 else "unlocked", "upstreams": ups}


def mark_clef(rows: list[Row], status: dict[str, Any]) -> None:
    if status["state"] in ("locked", "not_used"):
        return
    for r in rows:
        if r.model and CLEF in r.model:
            r.excluded = f"clef-flash provider {status['state']}"


# ---- 表 ---------------------------------------------------------------------------------------


def prf(truth: list[bool], pred: list[bool]) -> dict[str, Any]:
    tp = sum(t and p for t, p in zip(truth, pred, strict=True))
    fp = sum((not t) and p for t, p in zip(truth, pred, strict=True))
    fn = sum(t and (not p) for t, p in zip(truth, pred, strict=True))
    prec = tp / (tp + fp) if tp + fp else None
    rec = tp / (tp + fn) if tp + fn else None
    f1 = (
        2 * prec * rec / (prec + rec)
        if prec is not None and rec is not None and prec + rec
        else None
    )
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "n_bad": sum(truth),
        "n_good": len(truth) - sum(truth),
        "precision": prec,
        "recall": rec,
        "f1": f1,
    }


def mendeley_videos(records: Iterable[Any]) -> dict[str, tuple[str, str]]:
    """跑成功的 Mendeley 影片：session_id → (動作, good/bad)。影片級的答案從這裡來，不從檢查列來。"""
    return {
        rec.session_id: (rec.session.get("exercise") or rec.sample.exercise, rec.sample.label)
        for rec in records
        if rec.sample.category == "mendeley" and rec.sample.label in ("good", "bad")
    }


def video_prf(
    rows: list[Row], rule_id: str | None, videos: Mapping[str, str]
) -> dict[str, Any] | None:
    """Mendeley 影片級：一支影片只要有一下被標就算「有問題」。rule_id=None 是任一條規則。

    videos：這個動作的 Mendeley 影片 session_id → good/bad。沒有任何列的影片（沒數到下、
    這條規則都量不到）也算，算「沒被標」。這批列裡沒有模型結果 ⇒ 模型那欄是 None。
    """
    if not videos:
        return None
    flagged_rule: set[str] = set()
    flagged_model: set[str] = set()
    hi, lo = CURRENT
    mine = [r for r in rows if r.session_id in videos and (rule_id is None or r.rule_id == rule_id)]
    for r in mine:
        if r.flagged is True:
            flagged_rule.add(r.session_id)
        if model_state(r, hi, lo) == "yes":
            flagged_model.add(r.session_id)
    sids = sorted(videos)
    truth = [videos[s] == "bad" for s in sids]
    return {
        "rule": prf(truth, [s in flagged_rule for s in sids]),
        "model": (
            prf(truth, [s in flagged_model for s in sids])
            if any(r.has_model for r in mine)
            else None
        ),
    }


def _agree_counts(rows: list[Row]) -> dict[str, int]:
    hi, lo = CURRENT
    c = Counter(arbitrate(r, hi, lo) for r in rows if comparable(r))
    return {
        "compared": sum(c.values()),
        "agree": c["agree"],
        "disagree": c["rule_model_disagree"],
        "uncertain": c["model_uncertain"],
    }


def table1(
    rows: list[Row], videos: Mapping[str, tuple[str, str]] | None = None
) -> list[dict[str, Any]]:
    """videos：mendeley_videos() 的結果（影片級 P/R/F1 的答案）；沒給就沒有影片級那欄。"""
    videos = videos or {}

    def labels_of(ex: str) -> dict[str, str]:
        return {sid: lab for sid, (e, lab) in videos.items() if e == ex}

    out = []
    keys = sorted({(r.exercise, r.rule_id) for r in rows})
    for ex, rid in keys:
        mine = [r for r in rows if r.exercise == ex and r.rule_id == rid]
        hi, lo = CURRENT
        states = Counter(model_state(r, hi, lo) for r in mine if r.flagged is not None)
        qids = sorted({r.question_id for r in mine if r.question_id})
        row = {
            "exercise": ex,
            "rule_id": rid,
            "question_id": ", ".join(qids) or "-",
            "measurable": sum(r.flagged is not None for r in mine),
            "not_measurable": sum(r.flagged is None for r in mine),
            "cannot_see": states["cannot_see"],
            "no_result": states["no_result"],
            **_agree_counts(mine),
            "by_category": {
                cat: _agree_counts([r for r in mine if r.category == cat])
                for cat in sorted({r.category for r in mine})
            },
            "mendeley_video": video_prf(mine, rid, labels_of(ex)),
        }
        out.append(row)
    for ex in sorted({r.exercise for r in rows}):
        mine = [r for r in rows if r.exercise == ex]
        out.append(
            {
                "exercise": ex,
                "rule_id": "(any rule)",
                "question_id": "-",
                "measurable": sum(r.flagged is not None for r in mine),
                "not_measurable": sum(r.flagged is None for r in mine),
                "cannot_see": None,
                "no_result": None,
                **_agree_counts(mine),
                "by_category": {
                    cat: _agree_counts([r for r in mine if r.category == cat])
                    for cat in sorted({r.category for r in mine})
                },
                "mendeley_video": video_prf(mine, None, labels_of(ex)),
            }
        )
    return out


def _is_case_1210(r: Row) -> bool:
    return CASE_1210_VIDEO in r.video and r.rep == CASE_1210_REP and r.rule_id == CASE_1210_RULE


def table2(rows: list[Row]) -> dict[str, Any]:
    hi, lo = CURRENT
    bad = [
        r
        for r in rows
        if comparable(r) and arbitrate(r, hi, lo) in ("rule_model_disagree", "model_uncertain")
    ]
    counts = Counter(cause(r, hi, lo) for r in bad)
    examples: dict[str, Any] = {}
    for r in sorted(bad, key=lambda r: (r.session_id, r.rep, r.rule_id)):
        examples.setdefault(cause(r, hi, lo), r)
    case = next((r for r in rows if _is_case_1210(r)), None)
    return {
        "n": len(bad),
        "counts": {c: counts[c] for c in CAUSES},
        "examples": {
            c: {
                "session_id": r.session_id,
                "rep": r.rep,
                "rule_id": r.rule_id,
                "flagged": r.flagged,
                "p_yes": r.p_yes,
                "value": r.value,
                "threshold": r.threshold,
            }
            for c, r in examples.items()
        },
        "case_1210": None
        if case is None
        else {
            "session_id": case.session_id,
            "rep": case.rep,
            "flagged": case.flagged,
            "p_yes": case.p_yes,
            "model": case.model,
            "arbitration": arbitrate(case, hi, lo),
            "cause": cause(case, hi, lo)
            if comparable(case)
            and arbitrate(case, hi, lo) in ("rule_model_disagree", "model_uncertain")
            else None,
        },
    }


def table3(rows: list[Row]) -> list[dict[str, Any]]:
    by_rep: dict[tuple[str, int], list[Row]] = defaultdict(list)
    for r in rows:
        by_rep[(r.session_id, r.rep)].append(r)
    out = []
    for hi, lo in THRESHOLDS:
        meas = [r for r in rows if r.flagged is not None]
        arb = Counter(arbitrate(r, hi, lo) for r in meas)
        reps = Counter(rep_status(rs, hi, lo) for rs in by_rep.values())
        out.append(
            {
                "high": hi,
                "low": lo,
                "rows": len(meas),
                "undecidable_rows": sum(arb[k] for k in UNDECIDABLE),
                "disagree": arb["rule_model_disagree"],
                "uncertain": arb["model_uncertain"],
                "cannot_see": arb["model_cannot_see"],
                "rule_only": arb["rule_only"],
                "reps": sum(reps.values()),
                "reps_undecidable": reps["undecidable"],
                "reps_fix": reps["fix"],
                "reps_ok": reps["ok"],
            }
        )
    return out


def consistency(rows: list[Row]) -> dict[str, int]:
    """用報告自己的門檻重算 outcome，和報告存的比：對不上表示報告存的和 C8 重算的不同。"""
    n = bad = 0
    for r in rows:
        if r.stored_outcome is None:
            continue
        hi, lo = r.stored_thresholds or CURRENT
        n += 1
        bad += outcome(r, hi, lo) != r.stored_outcome
    return {"checked": n, "mismatch": bad}


def sample_counts(records: list[Any], rows: list[Row]) -> list[dict[str, Any]]:
    out = []
    for cat, ex in sorted(
        {(r.sample.category, r.session.get("exercise") or r.sample.exercise) for r in records}
    ):
        recs = [
            r
            for r in records
            if r.sample.category == cat and (r.session.get("exercise") or r.sample.exercise) == ex
        ]
        mine = [r for r in rows if r.category == cat and r.exercise == ex]
        labels = Counter(r.sample.label for r in recs if r.sample.label)
        out.append(
            {
                "category": cat,
                "exercise": ex,
                "videos": len(recs),
                "good": labels["good"],
                "bad": labels["bad"],
                "reps": len({(r.session_id, r.rep) for r in mine}),
                "rows": len(mine),
                "license": ", ".join(sorted({r.sample.license for r in recs if r.sample.license}))
                or "TBD",
            }
        )
    return out


# ---- 輸出 -------------------------------------------------------------------------------------


def _f(x: float | None) -> str:
    return "TBD" if x is None else f"{x:.2f}"


def _prf_cell(d: dict[str, Any] | None) -> str:
    if d is None:
        return "-"
    return (
        f"P {_f(d['precision'])} / R {_f(d['recall'])} / F1 {_f(d['f1'])} "
        f"(bad {d['n_bad']}, good {d['n_good']})"
    )


def _agree_cell(c: dict[str, int] | None) -> str:
    if not c or not c["compared"]:
        return "TBD (n=0)"
    return col.pct(c["agree"], c["compared"])


def render(res: dict[str, Any]) -> str:
    out: list[str] = []
    if res["fake"]:
        out += [
            "> **FAKE DATA — not evidence.** These sessions used a stub or a fake decision model: "
            + ", ".join(res["fake"]),
            "",
        ]
    meta = res["meta"]
    models = ", ".join(f"{k} ×{v}" for k, v in res["models"].items()) or "none"
    out += [
        f"Run `{meta.get('run_id', 'TBD')}` · commit at collection `{meta.get('commit', 'TBD')}` · "
        f"tables computed at `{res['commit']}` · decision model rows by provider/model: {models} · "
        f"Clef-flash provider lock: {res['clef']['state']}"
        + (f" ({', '.join(res['clef']['upstreams'])})" if res["clef"]["upstreams"] else "")
        + f" · rows excluded: {res['n_excluded']}.",
        "",
        "Arbitration check: outcomes recomputed with each report's own thresholds match the "
        f"stored `outcome` on {res['consistency']['checked'] - res['consistency']['mismatch']}"
        f"/{res['consistency']['checked']} rows"
        + (
            " (mismatches mean this table differs from D6b4's)."
            if res["consistency"]["mismatch"]
            else "."
        ),
        "",
    ]
    if res["mendeley_skipped"]:
        out += [
            "Mendeley videos left out: "
            + ", ".join(f"{k} {v}" for k, v in sorted(res["mendeley_skipped"].items()))
            + ".",
            "",
        ]
    out += [
        "**Samples** (videos and reps used, by source):",
        "",
        col.md_table(
            [
                "Source",
                "Exercise",
                "Videos",
                "Good",
                "Bad",
                "Counted reps",
                "Check rows",
                "License",
            ],
            [
                [
                    s["category"],
                    s["exercise"],
                    s["videos"],
                    s["good"],
                    s["bad"],
                    s["reps"],
                    s["rows"],
                    s["license"],
                ]
                for s in res["samples"]
            ]
            or [["TBD"] * 8],
        ),
        "",
        f"**Table 1 — Rule vs decision model on the same rep** (thresholds {CURRENT[0]}/{CURRENT[1]}; "
        "agreement = same answer / rows where the rule is measurable and the model gave a "
        "judgeable probability; Mendeley P/R/F1 is video level, bad = positive, a video is flagged "
        f"if any rep is — by the rule, or by the model with p(yes) ≥ {CURRENT[0]}; per-rep "
        "accuracy needs per-rep labels, which we do not have).",
        "",
        col.md_table(
            [
                "Exercise",
                "Rule",
                "Question",
                "Rows (rule measurable)",
                "Compared",
                "Agreement",
                "Opposite answers",
                "Model uncertain",
                "Model cannot see",
                "No model result",
                "Agreement by source",
                "Rule P/R/F1 (Mendeley video)",
                "Model P/R/F1 (Mendeley video)",
                "Per-rep accuracy",
            ],
            [
                [
                    t["exercise"],
                    t["rule_id"],
                    t["question_id"],
                    t["measurable"],
                    t["compared"],
                    _agree_cell(t),
                    t["disagree"],
                    t["uncertain"],
                    "-" if t["cannot_see"] is None else t["cannot_see"],
                    "-" if t["no_result"] is None else t["no_result"],
                    "; ".join(f"{c}: {_agree_cell(v)}" for c, v in t["by_category"].items()) or "-",
                    _prf_cell((t["mendeley_video"] or {}).get("rule")),
                    _prf_cell((t["mendeley_video"] or {}).get("model")),
                    "TBD (no per-rep labels)",
                ]
                for t in res["table1"]
            ]
            or [["TBD"] * 14],
        ),
        "",
    ]
    t2 = res["table2"]
    case = t2["case_1210"]
    case_row = [
        "First example — 12/10 real case: the rule flags torso swing on every rep, all three "
        "models answer no on rep 2 (X1a `raw/20261210_tmp-probe`)",
        "-",
        "-",
        "TBD (that video is not in this run)"
        if case is None
        else f"`{case['session_id']}` rep {case['rep']} trunk_swing: rule flagged "
        f"{case['flagged']}, {case['model']} p(yes) {_f(case['p_yes'])} → {case['arbitration']}"
        + (f", cause: {case['cause']}" if case["cause"] else ""),
    ]
    out += [
        f"**Table 2 — Why they disagree** ({t2['n']} rows with opposite answers or an uncertain "
        "model; each row goes to the first cause that holds, in the order below).",
        "",
        col.md_table(
            ["Cause", "Rows", "Share", "Example (session, rep, rule)"],
            [case_row]
            + [
                [
                    CAUSE_LABEL[c],
                    t2["counts"][c],
                    col.pct(t2["counts"][c], t2["n"]),
                    (lambda e: f"`{e['session_id']}` rep {e['rep']} {e['rule_id']}")(
                        t2["examples"][c]
                    )
                    if c in t2["examples"]
                    else "-",
                ]
                for c in CAUSES
            ],
        ),
        "",
        "**Table 3 — Share that becomes “cannot judge”** (rows: rule measurable; reps: rep colour "
        "per the 2026-12-11 PM rule — a measurable row that cannot be judged greys the rep "
        "unless another row says fix).",
        "",
        col.md_table(
            [
                "High / low",
                "Rows",
                "Undecidable rows",
                "…opposite",
                "…uncertain",
                "…cannot see",
                "Rule only (no model result)",
                "Reps",
                "Undecidable reps",
                "Fix reps",
                "OK reps",
            ],
            [
                [
                    f"{t['high']} / {t['low']}"
                    + (" (current)" if (t["high"], t["low"]) == CURRENT else ""),
                    t["rows"],
                    col.pct(t["undecidable_rows"], t["rows"]),
                    t["disagree"],
                    t["uncertain"],
                    t["cannot_see"],
                    t["rule_only"],
                    t["reps"],
                    col.pct(t["reps_undecidable"], t["reps"]),
                    t["reps_fix"],
                    t["reps_ok"],
                ]
                for t in res["table3"]
            ],
        ),
    ]
    return "\n".join(out)


def write_rows(path: Path, rows: list[Row]) -> None:
    hi, lo = CURRENT
    fields = [
        "category",
        "session_id",
        "exercise",
        "label",
        "rep",
        "rule_id",
        "question_id",
        "provider",
        "model",
        "flagged",
        "value",
        "threshold",
        "p_yes",
        "judgeable",
        "arbitration",
        "outcome",
        "cause",
        "excluded",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n", extrasaction="ignore")
        wr.writeheader()
        for r in rows:
            a = arbitrate(r, hi, lo)
            wr.writerow(
                {
                    **r.__dict__,
                    "arbitration": a,
                    "outcome": outcome(r, hi, lo),
                    "cause": cause(r, hi, lo)
                    if comparable(r) and a in ("rule_model_disagree", "model_uncertain")
                    else "",
                    "excluded": r.excluded or "",
                }
            )


def compute(run_dir: Path, records: list[Any], *, private: bool, exercises_dir: Path) -> dict:
    rules_cache: dict[str, Any] = {}
    rows: list[Row] = []
    for rec in records:
        ex = rec.session.get("exercise") or rec.sample.exercise
        if ex not in rules_cache:
            rules_cache[ex] = load_exercise(ex, exercises_dir)
        rows += rows_for(rec, rules_cache[ex])
    clef = clef_status(run_dir, private)
    mark_clef(rows, clef)
    kept = [r for r in rows if r.excluded is None]
    return {
        "_rows": rows,
        "meta": col.read_meta(run_dir),
        "commit": col.git_commit(),
        "models": dict(
            sorted(Counter(f"{r.provider}/{r.model}" for r in kept if r.has_model).items())
        ),
        "clef": clef,
        "n_excluded": len(rows) - len(kept),
        "consistency": consistency(kept),
        "samples": sample_counts(records, kept),
        "table1": table1(kept, mendeley_videos(records)),
        "table2": table2(kept),
        "table3": table3(kept),
    }


def run_tables(
    run_dir: Path, *, allow_fake: bool, result_md: Path | None, exercises_dir: Path
) -> tuple[str, str | None]:
    records = col.load_records(run_dir)
    fake = sorted({f"{r.session_id}: {'; '.join(r.fake)}" for r in records if r.fake})
    if fake and not allow_fake:
        records = [r for r in records if not r.fake]
    skipped = col.read_meta(run_dir).get("mendeley_skipped") or {}
    blocks: list[str | None] = []
    for private in (False, True):
        recs = [r for r in records if r.private == private]
        if private and not recs:
            blocks.append(None)
            continue
        res = compute(run_dir, recs, private=private, exercises_dir=exercises_dir)
        res["fake"] = fake if allow_fake else []
        res["mendeley_skipped"] = {} if private else skipped
        base = run_dir / "private" if private else run_dir
        write_rows(base / "rows.csv", res["_rows"])
        data = {k: v for k, v in res.items() if not k.startswith("_")}
        base.mkdir(parents=True, exist_ok=True)
        (base / "results.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        blocks.append(render(res))
    public, boss = blocks
    assert public is not None  # 公開的那一份一定會算（可能是空表）
    if result_md is not None:
        col.update_between(result_md, BEGIN, END, public)
        if boss is not None:  # Boss 的影片：只有數字，沒有逐列輸出
            col.update_between(result_md, BOSS_BEGIN, BOSS_END, _boss_summary(run_dir))
    return public, boss


def _boss_summary(run_dir: Path) -> str:
    data = json.loads((run_dir / "private" / "results.json").read_text("utf-8"))
    t3 = data["table3"][0]
    agree = [t for t in data["table1"] if t["rule_id"] == "(any rule)"]
    cells = "; ".join(f"{t['exercise']} agreement {_agree_cell(t)}" for t in agree) or "TBD"
    return (
        f"Boss videos (private, numbers only; run `{data['meta'].get('run_id', 'TBD')}`): "
        f"{sum(s['videos'] for s in data['samples'])} videos, "
        f"{sum(s['reps'] for s in data['samples'])} reps; {cells}; undecidable rows at "
        f"{t3['high']}/{t3['low']}: {col.pct(t3['undecidable_rows'], t3['rows'])}."
    )


def limit_per_group(samples: list[Any], n: int | None, key: Callable[[Any], Any]) -> list[Any]:
    """每組（key 一樣的）照原本順序留前 n 支；n=None 全留。"""
    if n is None:
        return list(samples)
    seen: Counter[Any] = Counter()
    out = []
    for s in samples:
        k = key(s)
        if seen[k] < n:
            out.append(s)
            seen[k] += 1
    return out


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="X11c rule vs decision model disagreement (ROY-686)")
    p.add_argument("--from-cache", action="store_true", help="只從 raw/ 重算，不打 API")
    p.add_argument("--api", help="服務網址（不加 --from-cache 時必填）")
    p.add_argument(
        "--samples",
        type=Path,
        action="append",
        default=[],
        help="期中 CC BY、Boss 的樣本清單（可給多次）",
    )
    p.add_argument("--video-dir", type=Path, default=None, help="預設 GC_VIDEO_DIR")
    p.add_argument("--mendeley-x0", type=Path, default=None, help="ROY-609 X0 的輸出資料夾")
    p.add_argument("--mendeley-root", type=Path, default=None, help="Mendeley 解壓後的根目錄")
    p.add_argument("--mendeley-split", choices=["all", "train", "test"], default="all")
    p.add_argument(
        "--limit",
        type=int,
        default=None,
        help="試跑用：每個來源最多跑幾支；Mendeley 是每個動作 × good/bad 各幾支",
    )
    p.add_argument("--machine", default=None)
    p.add_argument("--run", default=None)
    p.add_argument("--raw-dir", type=Path, default=RAW)
    p.add_argument("--result", type=Path, default=RESULT)
    p.add_argument("--no-result", action="store_true")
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
            samples: list[Any] = []
            skipped: dict[str, int] = {}
            listed: list[Any] = []
            for path in args.samples:
                listed += col.read_samples(path)
            samples += limit_per_group(listed, args.limit, lambda s: s.category)
            if args.mendeley_x0:
                if not args.mendeley_root:
                    raise GCError("給了 --mendeley-x0 也要給 --mendeley-root（影片在哪）")
                mend, skipped = mendeley_samples(args.mendeley_x0, split=args.mendeley_split)
                samples += limit_per_group(mend, args.limit, lambda s: (s.exercise, s.label))
            if not samples:
                raise GCError("沒有任何樣本：給 --samples 或 --mendeley-x0")
            run_dir = Path(args.raw_dir) / (args.run or col.new_run_id())
            dirs = {"*": args.video_dir or settings.resolved_video_dir}
            if args.mendeley_root:
                dirs["mendeley"] = args.mendeley_root
            with httpx.Client(base_url=args.api, timeout=120.0) as client:
                runner = col.ApiRunner(client, poll_s=args.poll_s, timeout_s=args.job_timeout_s)
                got = col.collect(
                    samples, runner, video_dirs=dirs, run_dir=run_dir, compare=False, lang="en"
                )
            logs = col.copy_call_logs(
                settings.runs_dir, run_dir, set(got["public"]), set(got["private"])
            )
            col.write_meta(
                run_dir,
                experiment="X11c",
                machine=col.machine_info(args.machine),
                samples=[p.name for p in args.samples]
                + (["mendeley manifest.csv"] if args.mendeley_x0 else []),
                n_samples=len(samples),
                n_ok=len(got["public"]) + len(got["private"]),
                n_failed=got["failed"],
                mendeley_split=args.mendeley_split,
                mendeley_skipped=skipped,
                call_logs=logs,
            )
        public, boss = run_tables(
            run_dir,
            allow_fake=args.allow_fake,
            result_md=None if args.no_result else args.result,
            exercises_dir=settings.exercises_dir,
        )
    except GCError as e:
        print(f"GCError: {e}", file=sys.stderr)
        return 2
    print(public)
    if boss is not None:
        print("\n# Boss videos (private, not in the public tables)\n")
        print(boss)
    shown = run_dir.relative_to(REPO_ROOT) if run_dir.is_relative_to(REPO_ROOT) else run_dir
    print(f"\nraw: {shown}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
