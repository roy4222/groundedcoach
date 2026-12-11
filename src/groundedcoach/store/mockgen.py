"""3 位示範使用者的 mock 訓練資料（ROY-667 D5b1），給訓練紀錄與每週分析展示用。

  uv run python -m groundedcoach.store.mockgen --users 3 --weeks 4 --seed 7 --out <資料夾> [--end YYYY-MM-DD]

數字是編的：每份 session 的 source.type、每份報告的 meta.source 都是 "mock"，報告摘要開頭也寫明。
報告與簡報引用時一律標 mock，不能拿來說使用者有進步。

重現：輸出只由 --users、--weeks、--seed、--end 決定，同樣的參數跑兩次每個檔都一樣；最後一行印
全部檔的 tree sha256。--end（最後一天）不給是今天，要跨日重現就把 --end 寫上。

使用者：store/mock_seed/ 的 3 份背景，和合約 fixtures/user_profile/ 的示範使用者是同一份；
--users N 取前 N 位（demo_novice、demo_injured、demo_advanced）。每週練幾天照背景的
weekly_frequency（±1 天，至少 1 天）；錯誤率照程度（HABITS）：新手錯多、逐週變少。
目前只產生彎舉（規則來自 exercises/bicep_curl/rules.json），側面拍，只要正面的規則記看不到。
每一下也有 D13 的指標（鍵和說明照 D13 的註冊表，數字是編的，見 _add_metrics）；左右差只在正面算，
所以是 null。

輸出（資料夾要是空的或不存在）。這個資料夾同時當 GC_DATA_DIR 和 GC_RUNS_DIR 用：
  sessions/<session_id>.json                  分析輸出（合約 Session）
  users/<user_id>/profile.json                背景（D5a ProfileStore 讀得到）
  users/<user_id>/reports/<session_id>.json   報告（合約 Report；經 D5a 的 save_report 存）
  users/<user_id>/index.json、session_owners/  D5a 的索引與擁有者
  GC_DATA_DIR=<out> GC_RUNS_DIR=<out> uv run python -m groundedcoach.api   就能查到
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import statistics
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting import rep_metrics as d13_rep
from groundedcoach.counting import set_metrics as d13_set
from groundedcoach.counting.rules import ExerciseRules, load_exercise
from groundedcoach.errors import GCError
from groundedcoach.schema.profile import DEMO_USER_IDS
from groundedcoach.store.json_store import JsonStore
from groundedcoach.store.profiles import PROFILE_KEY
from groundedcoach.store.sessions import SessionStore
from groundedcoach.store.settings import StoreSettings
from groundedcoach.store.weekly import DEFAULT_WEEKS, MAX_WEEKS, monday

SEED_DIR = Path(__file__).parent / "mock_seed"
SCHEMA_VERSION = "1.0"  # 合約 contracts/src/common.ts 的 SCHEMA_VERSION
EXERCISE = "bicep_curl"
VIEW = "side"
TZ = "+08:00"
VISIBLE_JOINTS = ["right_shoulder", "right_elbow", "right_wrist", "right_hip"]


@dataclass(frozen=True)
class Habit:
    """一種程度的練習習慣與錯誤率（編的）。error_rate：第 1 週每一下被標的機率，之後每週乘 decay。"""

    sets_per_day: tuple[int, int]
    reps_per_set: tuple[int, int]
    start_hour: int
    error_rate: dict[str, float]
    decay: float


HABITS = {
    "beginner": Habit(
        (2, 3),
        (6, 10),
        20,
        {"upper_arm_swing": 0.5, "trunk_swing": 0.4, "eccentric_fast": 0.45},
        0.7,
    ),
    "intermediate": Habit(
        (3, 4),
        (8, 12),
        19,
        {"upper_arm_swing": 0.15, "trunk_swing": 0.25, "eccentric_fast": 0.3},
        0.85,
    ),
    "advanced": Habit(
        (3, 4),
        (8, 12),
        7,
        {"upper_arm_swing": 0.04, "trunk_swing": 0.06, "eccentric_fast": 0.1},
        0.95,
    ),
}

TEXT = {
    "en": {
        "summary": "Demo data (mock): {n} reps counted; {k} form issue(s) flagged.",
        "on_reps": " (reps {reps})",
        "did_well": "Every rep passed the {label} check.",
        "next_focus": "Next set: {msg}",
        "next_keep": "Next set: keep the same form.",
        "needs_view": "Needs a {views} view; this set was filmed from the side.",
        "no_rest": "Rest advice is not part of the mock data.",
    },
    "zh": {
        "summary": "示範資料（mock）：這組計入 {n} 下，{k} 項動作要注意。",
        "on_reps": "（第 {reps} 下）",
        "did_well": "每一下都通過 {label} 檢查。",
        "next_focus": "下一組：{msg}",
        "next_keep": "下一組：保持一樣的動作。",
        "needs_view": "要 {views} 視角才看得到，這組是側面拍的。",
        "no_rest": "mock 資料不含休息建議。",
    },
}


# ---- 一組（session）與它的報告 -------------------------------------------------------------


def _feature_value(rng: random.Random, check: dict, flagged: bool) -> float:
    """門檻那一側的值：被標的超過門檻，沒被標的在安全那一側。"""
    thr = float(check["value"])
    if check["op"] in (">", ">="):
        lo, hi = (1.05, 1.5) if flagged else (0.3, 0.85)
    else:
        lo, hi = (0.5, 0.95) if flagged else (1.15, 2.5)
    return round(thr * rng.uniform(lo, hi), 2)


def _unit(feature: str) -> str:
    if feature.endswith("_deg"):
        return "deg"
    if feature.endswith("_sec"):
        return "sec"
    return "torso_len" if "_norm" in feature else "ratio"


def _observable(rules: ExerciseRules) -> list[dict]:
    return [fc for fc in rules.form_checks if VIEW in fc["required_view"]]


# ---- D13 的指標（數字是編的） --------------------------------------------------------------

MIN_CONCENTRIC = 0.6
FRONT_ONLY = {"lr_diff_deg": d13_rep.VIEW_NOT_FRONT}  # 正面才算（D13 symmetry.py）；mock 是側拍
MOCK_REP_METRICS = (
    "rom_deg",
    "rom_pct_of_first",
    "lr_diff_deg",
    "tempo_concentric_sec",
    "tempo_eccentric_sec",
    "peak_velocity_deg_s",
    "peak_velocity_pct_of_first",
)
MOCK_SET_METRICS = ("velocity_loss_pct", "mean_rep_sec")


def _add_metrics(session_id: str, rows: list[dict[str, Any]]) -> tuple[dict, list[dict]]:
    """每一下的 metrics、這組的 set_metrics 與 metrics_meta，鍵和說明照 D13 的註冊表。

    和同一下的其他欄一致：rom_deg＝max_elbow−min_elbow；tempo_eccentric_sec＝規則檢查的
    eccentric_sec（被標 eccentric_fast 的那下離心就是短）；兩段節奏加起來比這一下短；
    速度在一組裡往下掉。用另一個亂數源，不動到計次與錯誤：同 seed 的次數、錯誤和沒加指標時一樣。
    """
    rng = random.Random(f"{session_id}:metrics")
    n = len(rows)
    base_v = rng.uniform(260.0, 380.0)
    fatigue = rng.uniform(0.08, 0.3)
    first_rom = first_v = None
    for i, row in enumerate(rows):
        dur = row["t_end"] - row["t_start"]
        ecc = next(
            (c["value"] for c in row["rule_checks"] if c["feature"] == "eccentric_sec"), None
        )
        rom = round(row["max_elbow"] - row["min_elbow"], 1)
        conc = None
        if ecc is not None:
            conc = round(rng.uniform(MIN_CONCENTRIC, max(MIN_CONCENTRIC, dur - ecc - 0.3)), 2)
        v = round(base_v * (1 - fatigue * i / max(1, n - 1)) * rng.uniform(0.96, 1.04), 1)
        first_rom = first_rom or rom
        first_v = first_v or v
        values = {
            "rom_deg": rom,
            "rom_pct_of_first": round(rom / first_rom * 100, 1),
            "lr_diff_deg": None,
            "tempo_concentric_sec": conc,
            "tempo_eccentric_sec": ecc,
            "peak_velocity_deg_s": v,
            "peak_velocity_pct_of_first": round(v / first_v * 100, 1),
        }
        row["metrics"] = {m.name: values.get(m.name) for m in d13_rep.registry()}
    vs = [r["metrics"].get("peak_velocity_deg_s") for r in rows]
    set_values = {
        "velocity_loss_pct": round((vs[0] - vs[-1]) / vs[0] * 100, 1) if n >= 3 else None,
        "mean_rep_sec": round(statistics.mean(r["t_end"] - r["t_start"] for r in rows), 2),
    }
    set_metrics = {m.name: set_values.get(m.name) for m in d13_set.registry()}
    meta = [m.meta(FRONT_ONLY.get(m.name)) for m in d13_rep.registry()]
    meta += [
        m.meta(d13_rep.TOO_FEW_REPS if set_metrics[m.name] is None else None)
        for m in d13_set.registry()
    ]
    return set_metrics, meta


def make_session(
    rng: random.Random,
    rules: ExerciseRules,
    *,
    session_id: str,
    user_id: str,
    created_at: str,
    n_reps: int,
    error_rate: dict[str, float],
) -> dict:
    rows: list[dict[str, Any]] = []
    t = round(rng.uniform(0.8, 2.0), 2)
    for i in range(1, n_reps + 1):
        checks, flags, by_feature = [], [], {}
        for fc in rules.form_checks:
            status, value = "unobservable", None
            if VIEW in fc["required_view"]:
                flagged = rng.random() < error_rate.get(fc["id"], 0.0)
                status, value = ("flagged" if flagged else "ok"), _feature_value(rng, fc, flagged)
                by_feature[fc["feature"]] = value
                if flagged:
                    flags.append(fc["id"])
            checks.append(
                {
                    "rule_id": fc["id"],
                    "status": status,
                    "reason": "view_not_supported" if status == "unobservable" else None,
                    "feature": fc["feature"],
                    "op": fc["op"],
                    "threshold": fc["value"],
                    "value": value,
                    "triggered_by": "primary" if status == "flagged" else None,
                }
            )
        dur = rng.uniform(2.0, 3.2)
        ecc = by_feature.get("eccentric_sec")
        if ecc is not None:  # 這一下要放得下離心段＋向心段（D13 的節奏指標）
            dur = max(dur, ecc + MIN_CONCENTRIC + 0.3)
        t_end = round(t + dur, 2)
        rows.append(
            {
                "rep": i,
                "exercise": rules.exercise,
                "side": "right",
                "t_start": t,
                "t_end": t_end,
                "counted": True,
                "reject_reason": None,
                "min_elbow": round(rng.uniform(38, 55), 1),
                "max_elbow": round(rng.uniform(152, 168), 1),
                "shoulder_rise": round(rng.uniform(0.0, 0.05), 2),
                "trunk_swing_deg": by_feature.get("trunk_swing_deg", round(rng.uniform(2, 6), 1)),
                "body_line_deg": None,
                "min_knee": None,
                "keypoint_conf": round(rng.uniform(0.72, 0.93), 2),
                "view": VIEW,
                "view_confidence": round(rng.uniform(0.8, 0.95), 2),
                "visible_joints": list(VISIBLE_JOINTS),
                "flags": flags,
                "metrics": {},  # 下面 _add_metrics 填（D13 的鍵）
                "rule_checks": checks,
            }
        )
        t = round(t_end + rng.uniform(0.1, 0.5), 2)
    set_metrics, metrics_meta = _add_metrics(session_id, rows)
    conf = [r["keypoint_conf"] for r in rows]
    return {
        "session_id": session_id,
        "source": {"type": "mock", "path_or_url": None, "license": None},
        "exercise": rules.exercise,
        "model": {"pose": "mock", "onnx": None, "threads": None},
        "rules_version": rules.rules_version,
        "counter_mode": rules.counter["mode"],
        "summary": {
            "reps_counted": n_reps,
            "reps_rejected": 0,
            "duration_sec": round(rows[-1]["t_end"] + 1.0, 2),
            "dominant_view": VIEW,
            "mean_keypoint_conf": round(sum(conf) / len(conf), 2),
        },
        "reps": rows,
        "unobservable": list(rules.unobservable),
        "perf": {"e2e_fps": None, "pose_ms_p50": None, "pose_ms_p95": None},
        "schema_version": SCHEMA_VERSION,
        "user_id": user_id,
        "created_at": created_at,
        "keyframes": [],
        "set_metrics": set_metrics,
        "metrics_meta": metrics_meta,
        "framing": None,
        "set_bounds": None,
        "series_ref": None,
        "media": {"video_url": None, "expires_at": None},
    }


VERIFIED = {
    "status": "verified",
    "inner_verdict": "supported",
    "reason": None,
    "reason_code": None,
    "original_text": None,
}


def _rule_basis(fc: dict, value: float | None, *, triggered: bool) -> dict:
    return {
        "rule_id": fc["id"],
        "feature": fc["feature"],
        "op": fc["op"],
        "threshold": fc["value"],
        "value": value,
        "triggered_by": "primary" if triggered else None,  # mock 的值都由主條件決定
        "value_status": fc["value_status"],
        "source_url": fc.get("source"),
    }


def _sentence(sid: str, text: str, type_: str, section: str, basis: dict, **kw: Any) -> dict:
    return {
        "id": sid,
        "text": text,
        "type": type_,
        "evidence": kw.get("evidence", []),
        "rule_id": kw.get("rule_id"),
        "joint": None,
        "required_view": kw.get("required_view"),
        "section": section,
        "check_ids": kw.get("check_ids", []),
        "basis": basis,
        "keyframes": [],
        "certainty": kw.get("certainty", "firm"),
        "rank_reason": kw.get("rank_reason"),
        "verifier": {**VERIFIED, "check": kw.get("check", "rule_exists")},
    }


def make_report(session: dict, profile: dict, rules: ExerciseRules) -> dict:
    """照合約 Report 的四段＋逐下檢查清單；只用規則（mock 不問模型）。"""
    lang = profile["lang"] if profile.get("lang") in TEXT else "en"
    text = TEXT[lang]
    level = profile["level"]
    max_to_fix = 2 if level == "beginner" else 3
    observable = _observable(rules)
    by_id = {fc["id"]: fc for fc in observable}
    hits: dict[str, list[tuple[int, float]]] = {fc["id"]: [] for fc in observable}
    rep_checks = []
    for row in session["reps"]:
        results = {c["rule_id"]: c for c in row["rule_checks"]}
        checks = []
        for fc in observable:
            c = results[fc["id"]]
            flagged = c["status"] == "flagged"
            if flagged:
                hits[fc["id"]].append((row["rep"], c["value"]))
            checks.append(
                {
                    "check_id": f"r{row['rep']}:{fc['id']}",
                    "rep": row["rep"],
                    "rule_id": fc["id"],
                    "label": fc["id"].replace("_", " ").capitalize(),
                    "rule": {
                        "feature": fc["feature"],
                        "op": fc["op"],
                        "threshold": fc["value"],
                        "value": c["value"],
                        "unit": _unit(fc["feature"]),
                        "value_status": fc["value_status"],
                        "flagged": flagged,
                        "triggered_by": c["triggered_by"],
                        "null_reason": None,
                    },
                    "model": None,
                    "cross_check": {"status": "rule_only", "reason_code": None, "can_say": True},
                    "outcome": "fix" if flagged else "ok",
                    "source": None,
                    "keyframes": [],
                }
            )
        n_fix = sum(c["outcome"] == "fix" for c in checks)
        rep_checks.append(
            {
                "rep": row["rep"],
                "status": "fix" if n_fix else "ok",
                "n_issues": n_fix,
                "checks": checks,
            }
        )

    order = {fc["id"]: i for i, fc in enumerate(observable)}
    ranked = sorted((r for r in hits if hits[r]), key=lambda r: (-len(hits[r]), order[r]))
    n = session["summary"]["reps_counted"]
    claims = [
        _sentence(
            "s1",
            text["summary"].format(n=n, k=len(ranked)),  # 合約：summary＝概況句
            "count",
            "overview",
            {"kind": "count", "rule": None, "model": None},
            check="count",
        )
    ]
    to_fix = []
    for rule_id in ranked[:max_to_fix]:
        fc, rule_hits = by_id[rule_id], hits[rule_id]
        worst = (max if fc["op"] in (">", ">=") else min)(v for _, v in rule_hits)
        sid = f"s{len(claims) + 1}"
        claims.append(
            _sentence(
                sid,
                fc["message"][lang]
                + text["on_reps"].format(reps=", ".join(str(r) for r, _ in rule_hits)),
                "tempo" if _unit(fc["feature"]) == "sec" else "form",
                "to_fix",
                {"kind": "rule", "rule": _rule_basis(fc, worst, triggered=True), "model": None},
                evidence=[{"rep": r, "field": fc["feature"], "value": v} for r, v in rule_hits],
                rule_id=rule_id,
                required_view=list(fc["required_view"]),
                check_ids=[f"r{r}:{rule_id}" for r, _ in rule_hits],
                certainty="suggestion",
                rank_reason={
                    "severity": "medium",
                    "n_reps": len(rule_hits),
                    "priority_joint": False,
                },
            )
        )
        to_fix.append(sid)
    did_well = None
    clean = [fc for fc in observable if not hits[fc["id"]]]
    if clean:
        fc = clean[0]
        values = [
            c["rule"]["value"]
            for rep in rep_checks
            for c in rep["checks"]
            if c["rule_id"] == fc["id"]
        ]
        did_well = f"s{len(claims) + 1}"
        claims.append(
            _sentence(
                did_well,
                text["did_well"].format(label=fc["id"].replace("_", " ")),
                "encouragement",
                "did_well",
                {
                    "kind": "rule",
                    "rule": _rule_basis(
                        fc, (max if fc["op"] in (">", ">=") else min)(values), triggered=False
                    ),
                    "model": None,
                },
                rule_id=fc["id"],
                check_ids=[f"r{rep['rep']}:{fc['id']}" for rep in rep_checks],
            )
        )
    return {
        "summary": claims[0]["text"],
        "claims": claims,
        "cannot_judge": [
            {
                "topic": fc["id"],
                "reason": text["needs_view"].format(views="/".join(fc["required_view"])),
            }
            for fc in rules.form_checks
            if fc["id"] not in by_id
        ],
        "next_set_tip": text["next_focus"].format(msg=by_id[ranked[0]]["message"][lang])
        if ranked
        else text["next_keep"],
        "lang": lang,
        "schema_version": SCHEMA_VERSION,
        "session_id": session["session_id"],
        "user_id": session["user_id"],
        "exercise": session["exercise"],
        "trace": {"job_id": f"mock-{session['session_id']}", "total_ms": 0, "stages": []},
        "system1": None,
        "removed": [],
        "omitted": [
            {
                "rule_id": r,
                "check_ids": [f"r{rep}:{r}" for rep, _ in hits[r]],
                "reason": "over_quota",
            }
            for r in ranked[max_to_fix:]
        ],
        "errors": [],
        "meta": {"source": "mock", "verified_by": None, "prompt_ref": None, "llm_fallback": False},
        "policy": {"level": level, "max_to_fix": max_to_fix},
        "sections": {
            "overview": {
                "sentence_id": "s1",
                "reps_counted": n,
                "reps_rejected": session["summary"]["reps_rejected"],
                "view": VIEW,
                "duration_sec": session["summary"]["duration_sec"],
                "framing_ok": None,
            },
            "to_fix": to_fix,
            "did_well": did_well,
            "next_set": {
                "sentence_id": None,
                "focus_rule_id": ranked[0] if ranked else None,
                "rest_sec": None,
                "rest_basis": text["no_rest"],
            },
        },
        "reps": rep_checks,
    }


# ---- 一位使用者的幾週 ---------------------------------------------------------------------


def load_seed(user_id: str) -> dict:
    return json.loads((SEED_DIR / f"{user_id}.json").read_text(encoding="utf-8"))


def _training_days(rng: random.Random, frequency: int, week_start: date, end: date) -> list[date]:
    days = [week_start + timedelta(days=d) for d in range(7)]
    days = [d for d in days if d <= end]
    k = min(len(days), max(1, frequency + rng.randint(-1, 1)))
    return sorted(rng.sample(days, k))


def generate_user(
    profile: dict, rules: ExerciseRules, *, weeks: int, seed: int, end: date
) -> list[tuple[dict, dict]]:
    """回 [(session, report)]，時間舊到新。每位使用者各用一個亂數源（seed＋user_id）。"""
    user_id = profile["user_id"]
    rng = random.Random(f"{seed}:{user_id}")  # 字串當種子：跨程序、跨機器都一樣
    habit = HABITS[profile["level"]]
    frequency = profile.get("weekly_frequency") or 1
    out = []
    first = monday(end) - timedelta(weeks=weeks - 1)
    for w in range(weeks):
        rate = {r: p * habit.decay**w for r, p in habit.error_rate.items()}
        for day in _training_days(rng, frequency, first + timedelta(weeks=w), end):
            minute = rng.randint(0, 30)
            for k in range(1, rng.randint(*habit.sets_per_day) + 1):
                hh, mm = divmod(habit.start_hour * 60 + minute + (k - 1) * 4, 60)
                session = make_session(
                    rng,
                    rules,
                    session_id=f"mock-{user_id}-{day:%Y%m%d}-{k}",
                    user_id=user_id,
                    created_at=f"{day.isoformat()}T{hh:02d}:{mm:02d}:00{TZ}",
                    n_reps=rng.randint(*habit.reps_per_set),
                    error_rate=rate,
                )
                out.append((session, make_report(session, profile, rules)))
    return out


def generate(out_dir: Path, *, users: int, weeks: int, seed: int, end: date) -> list[dict]:
    """寫進 out_dir（要是空的或不存在），回每位使用者的摘要。"""
    if not 1 <= users <= len(DEMO_USER_IDS):
        raise GCError(
            f"--users 要是 1–{len(DEMO_USER_IDS)}（只有 {len(DEMO_USER_IDS)} 位示範使用者）"
        )
    if not 1 <= weeks <= MAX_WEEKS:
        raise GCError(f"--weeks 要是 1–{MAX_WEEKS}")
    if out_dir.exists() and (not out_dir.is_dir() or any(out_dir.iterdir())):
        raise GCError(f"{out_dir} 不是空資料夾；mock 資料不和其他資料混在一起，換一個資料夾")
    settings = StoreSettings(data_dir=out_dir, runs_dir=out_dir)
    store = SessionStore(settings)
    sessions_dir = JsonStore(settings.sessions_dir)
    owners = JsonStore(settings.owners_dir)
    rules = load_exercise(EXERCISE, EXERCISES_DIR)
    summary = []
    for user_id in DEMO_USER_IDS[:users]:
        profile = load_seed(user_id)
        JsonStore(settings.users_dir / user_id).write(PROFILE_KEY, profile)
        sets = generate_user(profile, rules, weeks=weeks, seed=seed, end=end)
        for session, report in sets:
            sid = session["session_id"]
            sessions_dir.write(sid, session)
            # 擁有者先登記、時間用這組的 created_at：save_report 不會再蓋一個「現在」的時間
            owners.write(sid, {"user_id": user_id, "claimed_at": session["created_at"]})
            store.save_report(user_id, sid, report)
        summary.append(
            {
                "user_id": user_id,
                "level": profile["level"],
                "days": len({s["created_at"][:10] for s, _ in sets}),
                "sets": len(sets),
                "reps": sum(s["summary"]["reps_counted"] for s, _ in sets),
            }
        )
    return summary


def tree_sha256(root: Path) -> str:
    """root 底下每個檔（相對路徑＋內容的 sha256）合起來的 sha256。"""
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            h.update(f"{p.relative_to(root).as_posix()}\0{digest}\n".encode())
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m groundedcoach.store.mockgen",
        description="產生示範使用者的 mock 訓練資料（數字是編的，全部標 mock）",
    )
    p.add_argument("--users", type=int, default=len(DEMO_USER_IDS), help="幾位（1–3）")
    p.add_argument("--weeks", type=int, default=DEFAULT_WEEKS, help=f"幾週（1–{MAX_WEEKS}）")
    p.add_argument("--seed", type=int, default=7, help="亂數種子；同樣的參數輸出一樣")
    p.add_argument("--out", type=Path, required=True, help="輸出資料夾（空的或不存在）")
    p.add_argument(
        "--end", type=date.fromisoformat, default=None, help="最後一天 YYYY-MM-DD；不給是今天"
    )
    args = p.parse_args(argv)
    end = args.end or date.today()
    try:
        summary = generate(args.out, users=args.users, weeks=args.weeks, seed=args.seed, end=end)
    except GCError as e:
        print(f"mockgen: {e}", file=sys.stderr)
        return 2
    for s in summary:
        print(
            f"{s['user_id']:<14} {s['level']:<12} days={s['days']:<3} sets={s['sets']:<3} reps={s['reps']}"
        )
    n_files = sum(1 for f in args.out.rglob("*") if f.is_file())
    print(
        f"mockgen: wrote {n_files} files to {args.out} (users={args.users} weeks={args.weeks} "
        f"seed={args.seed} end={end.isoformat()}; all data is mock)"
    )
    print(f"tree sha256: {tree_sha256(args.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
