"""X5：彎舉題庫實測（ROY-608）。

每支彎舉影片取 3 下、每下 3 張關鍵幀，用 bicep_curl/questions.json 問決策模型，
輸出對照頁（關鍵幀＋每題答案）和逐下紀錄表；人看完填「合理／不合理／看不出來」，再彙整成 RESULT.md 的表。

    run.py ask        影片 → gc analyze（關鍵幀：ROY-656）→ 挑 3 下 → 問模型（Form Judge 的 provider：ROY-606／607）
    run.py summarize  answers.jsonl＋填好的 review-<run>.csv → summary-<run>.md（--raw-out：原始資料進 repo）

用法、輸出、結束碼：見同資料夾 README.md。
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import dataclasses
import html
import json
import math
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

import cv2

from groundedcoach.config import REPO_ROOT, load_settings
from groundedcoach.errors import GCError
from groundedcoach.judge.models import FrameRef, is_visibility
from groundedcoach.judge.providers import get_provider
from groundedcoach.judge.settings import load_judge_settings
from groundedcoach.standards.loader import load_standards
from groundedcoach.standards.models import ExerciseStandards, Question

EXERCISE = "bicep_curl"
SOURCES_MD = REPO_ROOT / "docs" / "standards" / "SOURCES.md"
RESULT_DIR = Path(__file__).resolve().parent  # RESULT.md 在這裡；縮圖連結相對於它
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm"}
ROLES = ("bottom", "mid", "top")  # ROY-656 的 role；送給模型時照 t_sec 排
CANNOT_TELL = "cannot_tell"
PROB_TOL = 0.02  # 機率加總允許的誤差（同 judge/service.py）
MIN_REVIEWED = 20  # 票的驗收：至少 20 下的逐下紀錄
# 正式流程（judge/service.py 的 _judge）在可見性那一關怎麼處理這一下：
# judged＝判斷題照常判；not_visible＝可見性題「是」的機率 < visible_min，整下不判；
# bad_response＝可見性題的回答不合格，整下不判；error＝模型出錯或逾時（正式流程是 provider_error／timeout）
JUDGED, NOT_VISIBLE, BAD_RESPONSE, ERROR = "judged", "not_visible", "bad_response", "error"
STOPPED = (NOT_VISIBLE, BAD_RESPONSE)  # 有模型的答案、但正式流程整下不判
MARKS = {"合理": "合理", "不合理": "不合理", "看不出來": "看不出來"}
MARKS |= {"ok": "合理", "wrong": "不合理", "unsure": "看不出來"}
# 和 judge/service.py 的 _context 同一句（ROY-606）；這裡的關鍵幀照時間排，"in time order" 才是真的
CONTEXT = (
    "{n} keyframes ({roles}) of rep {rep} of a bicep curl set, in time order."
    " Answer each question about this rep as a whole."
)


@dataclass(frozen=True)
class Frame:
    id: str  # session.keyframes[].id，例 rep2_bottom
    role: str
    t_sec: float
    path: Path


@dataclass(frozen=True)
class Video:
    alias: str  # 進 RESULT.md 的名字；私人影片是 private1、private2…，不帶檔名
    license: str  # "CC BY" 或 "private"
    url: str | None = None
    author: str | None = None


@dataclass(frozen=True)
class PickedRep:
    video: Video
    rep: int
    view: str | None  # front／side／34；不知道是 None（全部題目都問）
    frames: tuple[Frame, ...]


# ask(frames, context, questions) → {"model", "upstream", "cost_usd", "answers": {題號: {"probabilities", "raw_confidence"}}}
Asker = Callable[[Sequence[Frame], str, Sequence[Question]], Awaitable[dict[str, Any]]]
Analyzer = Callable[[Path, Path], dict[str, Any]]  # (影片, runs 資料夾) → session JSON


class Judge(NamedTuple):
    """問模型要用的東西；門檻和逾時照 judge.settings（GC_JUDGE_*），實驗才和正式流程一樣。"""

    name: str  # provider 名
    yes_min: float
    no_max: float
    visible_min: float
    timeout_s: float
    ask: Asker


# ---- 影片與授權 ------------------------------------------------------------------------


def cc_by_videos(sources_md: Path = SOURCES_MD) -> dict[str, Video]:
    """SOURCES.md 表格裡的 bicep_curl CC BY 影片：檔名 → Video。"""
    out: dict[str, Video] = {}
    for line in sources_md.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 8 or not cells[0].startswith(f"{EXERCISE}/") or "CC BY" not in cells[7]:
            continue
        name = cells[0].split("/", 1)[1]
        alias = Path(name).stem.removeprefix(f"{EXERCISE}_")
        out[name] = Video(alias=alias, license="CC BY", url=cells[5], author=cells[6])
    return out


def list_videos(paths: Sequence[Path]) -> list[Path]:
    found: list[Path] = []
    for p in paths:
        if p.is_dir():
            found += sorted(f for f in p.iterdir() if f.suffix.lower() in VIDEO_EXT)
        elif p.is_file() and p.suffix.lower() in VIDEO_EXT:
            found.append(p)
        else:
            raise GCError(f"不是影片檔或資料夾：{p.name}")
    if not found:
        raise GCError("沒有找到影片（--videos）")
    return list(dict.fromkeys(found))


def name_videos(videos: Sequence[Path], cc: dict[str, Video]) -> dict[Path, Video]:
    """CC BY 的照 SOURCES.md 命名；其他一律當私人影片，編號命名，不留檔名。"""
    out: dict[Path, Video] = {}
    n = 0
    for v in videos:
        if v.name in cc:
            out[v] = cc[v.name]
        else:
            n += 1
            out[v] = Video(alias=f"private{n}", license="private")
    return out


# ---- 分析與挑下 ------------------------------------------------------------------------


def analyze_with_cli(video: Path, runs_dir: Path) -> dict[str, Any]:
    """照 ROY-656 的介面：gc analyze --json 印出的 session 頂層有 keyframes。"""
    gc = Path(sys.executable).with_name("gc")
    cmd = [str(gc), "analyze", str(video), "--exercise", EXERCISE, "--json"]
    r = subprocess.run(  # noqa: S603 — 參數都是本機路徑，不經 shell
        cmd, capture_output=True, text=True, env={**os.environ, "GC_RUNS_DIR": str(runs_dir)}
    )
    if r.returncode != 0:
        raise GCError(f"gc analyze 失敗（rc={r.returncode}）：{r.stderr.strip()[-300:]}")
    return json.loads(r.stdout)


def _rep_rows(session: dict[str, Any]) -> dict[int, dict[str, Any]]:
    reps = session.get("reps")
    if not isinstance(reps, list):
        return {}
    return {r["rep"]: r for r in reps if isinstance(r, dict) and isinstance(r.get("rep"), int)}


def rep_view(session: dict[str, Any], rep: int) -> str | None:
    """這一下的拍攝角度，和 judge/service.py 的 _rep_view 同一個做法（實驗才和正式流程一樣）。

    有這一下的 reps[] 列就用它的 view；整列都沒有才用 summary.dominant_view。unknown 或缺值算不知道（全部題目都問）。
    """
    row = _rep_rows(session).get(rep)
    summary = session.get("summary")
    if row is not None:
        view = row.get("view")
    else:
        view = summary.get("dominant_view") if isinstance(summary, dict) else None
    return view if view in ("front", "side", "34") else None


def pick_reps(session: dict[str, Any], n: int) -> list[int]:
    """有算進去、3 張關鍵幀都在的下，平均挑 n 下。

    開始和結束常有多餘動作：下數夠（≥ n+2）就去掉第一下和最後一下再挑；只多一下時去掉第一下。
    """
    roles: dict[int, set[str]] = {}
    for k in session.get("keyframes") or []:
        if isinstance(k, dict) and isinstance(k.get("rep"), int) and k.get("role") in ROLES:
            roles.setdefault(k["rep"], set()).add(k["role"])
    rows = _rep_rows(session)
    ok = sorted(
        r
        for r, have in roles.items()
        if set(ROLES) <= have and rows.get(r, {}).get("counted", True) is not False
    )
    pool = ok[1:-1] if len(ok) >= n + 2 else ok[1:] if len(ok) == n + 1 else ok
    if len(pool) <= n:
        return pool
    if n == 1:
        return [pool[len(pool) // 2]]
    return [pool[math.floor(i * (len(pool) - 1) / (n - 1) + 0.5)] for i in range(n)]


def rep_frames(session: dict[str, Any], rep: int, runs_dir: Path) -> tuple[Frame, ...]:
    root = runs_dir.resolve()
    frames = []
    for k in session["keyframes"]:
        if not isinstance(k, dict) or k.get("rep") != rep or k.get("role") not in ROLES:
            continue
        kid, ref, t = k.get("id"), k.get("ref"), k.get("t_sec")
        if not isinstance(kid, str) or isinstance(t, bool) or not isinstance(t, (int, float)):
            raise GCError(f"第 {rep} 下的關鍵幀缺 id 或 t_sec")
        path = (root / ref).resolve() if isinstance(ref, str) and ref else None
        if path is None or not path.is_relative_to(root) or not path.is_file():
            raise GCError(f"關鍵幀 {kid}：ref 要是 runs 資料夾底下存在的相對路徑")
        frames.append(Frame(id=kid, role=k["role"], t_sec=float(t), path=path))
    return tuple(sorted(frames, key=lambda f: f.t_sec))


def collect(
    videos: Sequence[Path], out: Path, per_video: int, analyze: Analyzer
) -> tuple[list[PickedRep], list[str]]:
    """回（挑到的下, 問題清單）。一支影片分析失敗或下數不夠只記下來，其他影片照跑。"""
    runs_dir = out / "runs"
    named = name_videos(videos, cc_by_videos())
    picked: list[PickedRep] = []
    problems: list[str] = []
    for video, meta in named.items():
        print(f"analyze {meta.alias} …", flush=True)
        try:
            session = analyze(video, runs_dir)
            if not session.get("keyframes"):
                raise GCError("session 沒有 keyframes（要有 ROY-656 的每下 3 張關鍵幀）")
            reps = pick_reps(session, per_video)
            got = [
                PickedRep(meta, r, rep_view(session, r), rep_frames(session, r, runs_dir))
                for r in reps
            ]
        except (GCError, ValueError) as e:  # ValueError：gc analyze 印出來的不是 JSON
            problems.append(f"{meta.alias}: {e}")
            print(f"  SKIP {meta.alias}: {e}", flush=True)
            continue
        if len(got) < per_video:
            problems.append(f"{meta.alias}: only {len(got)} usable reps")
        print(f"  {meta.alias}: reps {reps}", flush=True)
        picked += got
    if not picked:
        raise GCError("沒有挑到任何一下：" + "；".join(problems))
    return picked, problems


def save_reps(out: Path, reps: Sequence[PickedRep]) -> None:
    rows = [
        {
            "video": asdict(r.video),
            "rep": r.rep,
            "view": r.view,
            "frames": [{**asdict(f), "path": f.path.relative_to(out).as_posix()} for f in r.frames],
        }
        for r in reps
    ]
    (out / "reps.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf-8")


def load_reps(out: Path) -> list[PickedRep]:
    rows = json.loads((out / "reps.json").read_text(encoding="utf-8"))
    return [
        PickedRep(
            Video(**r["video"]),
            r["rep"],
            r["view"],
            tuple(Frame(**{**f, "path": out / f["path"]}) for f in r["frames"]),
        )
        for r in rows
    ]


# ---- 問模型 ----------------------------------------------------------------------------


def options(q: Question) -> tuple[str, ...]:
    return ("true", "false") if q.type == "noul" else tuple(str(o) for o in q.criteria)


def decide(q: Question, probs: dict[str, float], yes_min: float, no_max: float) -> dict[str, Any]:
    """同 judge/service.py 的 _decide：選中的機率 ≥ yes_min 才算；是非題「是」≤ no_max 算否。"""
    choice = max(probs, key=lambda o: (probs[o], -list(probs).index(o)))
    conf = probs[choice]
    if q.type == "noul":
        p = probs["true"]
        verdict = "true" if p >= yes_min else "false" if p <= no_max else CANNOT_TELL
    else:
        verdict = choice if conf >= yes_min else CANNOT_TELL
    return {"choice": choice, "confidence": conf, "verdict": verdict}


def valid_probs(q: Question, ans: Any) -> dict[str, float] | None:
    probs = ans.get("probabilities") if isinstance(ans, dict) else None
    if not isinstance(probs, dict) or set(probs) - set(options(q)):
        return None
    out = {o: probs.get(o, 0.0) for o in options(q)}
    if any(
        isinstance(p, bool) or not isinstance(p, (int, float)) or not 0.0 <= p <= 1.0
        for p in out.values()
    ):
        return None
    if not math.isclose(sum(out.values()), 1.0, abs_tol=PROB_TOL):
        return None
    return {o: float(p) for o, p in out.items()}


def judge_asker(provider_name: str | None) -> Judge:
    """Form Judge 的 provider（ROY-606 介面；主用模型的 openrouter provider 是 ROY-607）。"""
    s = load_judge_settings()
    if provider_name:
        s = dataclasses.replace(s, provider=provider_name)
    provider = get_provider(s)

    async def ask(frames, context, questions):
        refs = [FrameRef(id=f.id, role=f.role, path=f.path) for f in frames]
        reply = await provider.ask(refs, context, questions)
        return {
            "model": reply.model,
            "upstream": reply.upstream,
            "cost_usd": reply.cost_usd,
            "answers": {
                qid: {"probabilities": dict(a.probabilities), "raw_confidence": a.raw_confidence}
                for qid, a in reply.answers.items()
            },
        }

    return Judge(provider.name, s.yes_min, s.no_max, s.visible_min, s.timeout_s, ask)


def formal_outcome(row: dict[str, Any], asked: Sequence[Question], visible_min: float) -> str:
    """正式流程在可見性那一關怎麼處理這一下：整下判不判（judge/service.py 的 _judge 先看可見性題，順序同）。

    只管整下的那一關。單一判斷題回答不合格時，正式流程只有那一題不判（_judge 的 outcome 也寫 bad_response），
    這裡仍是 judged，那一格自己顯示 bad_response。
    實驗照樣留著判斷題的答案給人看；這個值讓對照頁和彙整分得出「正式流程整下不判」的下。
    """
    if row["error"]:
        return ERROR
    vis = [row["answers"].get(q.question_id, {}) for q in asked if is_visibility(q)]
    if any("probabilities" not in a for a in vis):
        return BAD_RESPONSE
    if any(a["probabilities"]["true"] < visible_min for a in vis):
        return NOT_VISIBLE
    return JUDGED


async def ask_one(
    rep: PickedRep,
    bank: ExerciseStandards,
    ask: Asker,
    *,
    yes_min: float,
    no_max: float,
    visible_min: float,
    timeout_s: float,
) -> dict[str, Any]:
    """問一下；模型出錯、逾時不丟錯，記在 error 欄（這一下照樣出現在對照頁）。

    formal 欄：正式流程在可見性那一關怎麼處理這一下（formal_outcome）。
    """
    asked = [q for q in bank.questions if rep.view is None or rep.view in q.applicable_views]
    context = CONTEXT.format(
        n=len(rep.frames), roles=", ".join(f.role for f in rep.frames), rep=rep.rep
    )
    row: dict[str, Any] = {
        "video": rep.video.alias,
        "license": rep.video.license,
        "rep": rep.rep,
        "view": rep.view,
        "frames": [f.id for f in rep.frames],
        "context": context,
        "question_ids": [q.question_id for q in bank.questions],  # 彙整照這一輪的題號
        "skipped": [q.question_id for q in bank.questions if q not in asked],
        "answers": {},
        "formal": None,
        "error": None,
        "model": None,
        "upstream": None,
        "cost_usd": None,
    }
    t0 = time.perf_counter()
    try:
        reply = await asyncio.wait_for(ask(rep.frames, context, asked), timeout=timeout_s)
    except Exception as e:  # noqa: BLE001 — 實驗要看到每一下，出錯也記下來
        row["error"] = type(e).__name__
        reply = None
    row["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    if reply is None:
        row["formal"] = ERROR
        return row
    row |= {k: reply.get(k) for k in ("model", "upstream", "cost_usd")}
    answers = reply.get("answers")
    if not isinstance(answers, dict):
        answers = {}
    for q in asked:
        ans = answers.get(q.question_id)
        probs = valid_probs(q, ans)
        if probs is None:
            row["answers"][q.question_id] = {"verdict": "bad_response"}
            continue
        raw_conf = ans.get("raw_confidence") if isinstance(ans, dict) else None
        row["answers"][q.question_id] = {
            "probabilities": probs,
            "raw_confidence": raw_conf,
            **decide(q, probs, yes_min, no_max),
        }
    row["formal"] = formal_outcome(row, asked, visible_min)
    return row


async def ask_all(
    reps: Sequence[PickedRep],
    bank: ExerciseStandards,
    out: Path,
    run_id: str,
    judge: Judge,
    max_cost_usd: float,
) -> list[dict[str, Any]]:
    """一個事件迴圈問完（provider 的連線不跨迴圈）；每一下寫一行 answers.jsonl。"""
    rows: list[dict[str, Any]] = []
    spent = 0.0
    with (out / "answers.jsonl").open("a", encoding="utf-8") as fh:
        for rep in reps:
            if spent >= max_cost_usd:
                print(f"STOP: 費用 {spent:.6f} 到上限 {max_cost_usd}", flush=True)
                break
            row = await ask_one(
                rep,
                bank,
                judge.ask,
                yes_min=judge.yes_min,
                no_max=judge.no_max,
                visible_min=judge.visible_min,
                timeout_s=judge.timeout_s,
            )
            row = {
                "run": run_id,
                "provider": judge.name,
                "questions_version": bank.questions_version,
                "yes_min": judge.yes_min,
                "no_max": judge.no_max,
                "visible_min": judge.visible_min,
                **row,
            }
            spent += row["cost_usd"] or 0.0
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            rows.append(row)
            print(
                f"{row['video']} rep={row['rep']} view={row['view']} model={row['model']}"
                f" error={row['error']} formal={row['formal']} latency_ms={row['latency_ms']} "
                + " ".join(f"{q}={a['verdict']}" for q, a in row["answers"].items()),
                flush=True,
            )
    print(f"total_cost_usd={spent:.8f}", flush=True)
    return rows


# ---- 對照頁、紀錄表 ---------------------------------------------------------------------


def cell(row: dict[str, Any], qid: str) -> str:
    """一題的答案寫成一格：'none 0.82'；中間機率 'cannot_tell (none 0.55)'；沒問 '—'。"""
    if qid in row["skipped"]:
        return "— (view)"
    if row["error"]:
        return f"error: {row['error']}"
    a = row["answers"].get(qid)
    if a is None or "choice" not in a:
        return "bad_response"
    top = f"{a['choice']} {a['confidence']:.2f}"
    return top if a["verdict"] == a["choice"] else f"{a['verdict']} ({top})"


def formal_label(row: dict[str, Any]) -> str:
    """對照頁、紀錄表、彙整共用的一格：「正式流程：not_visible」。"""
    return f"正式流程：{row.get('formal') or '—'}"


def write_sheet(out: Path, run_id: str, reps: Sequence[PickedRep], rows, bank) -> Path:
    by_key = {(r["video"], r["rep"]): r for r in rows}
    e = html.escape
    visible_min = rows[0]["visible_min"] if rows else "?"
    parts = [
        "<!doctype html><meta charset='utf-8'>",
        f"<title>X5 {e(run_id)}</title>",
        "<style>body{font-family:sans-serif}td{vertical-align:top;padding:4px}"
        "img{height:180px}small{color:#666}.stop{color:#b00}</style>",
        f"<h1>X5 bicep curl questions · run {e(run_id)}</h1>",
        f"<p>questions_version {e(str(bank.questions_version))}. 填 review-{e(run_id)}.csv。</p>",
        f"<p>可見性題「是」的機率 &lt; {e(str(visible_min))}（GC_JUDGE_VISIBLE_MIN）時，"
        "正式流程整下 not_visible、判斷題不判，標成<span class='stop'>紅字</span>；"
        "這裡照樣列出模型的答案，每題照樣要標。</p><ol>",
    ]
    parts += [f"<li><b>{e(q.question_id)}</b>: {e(q.instructions)}</li>" for q in bank.questions]
    parts.append("</ol><table border=1>")
    for rep in reps:
        row = by_key.get((rep.video.alias, rep.rep))
        if row is None:
            continue
        imgs = "".join(
            f"<img src='{e(f.path.relative_to(out).as_posix())}' title='{e(f.role)}'>"
            for f in rep.frames
        )
        answers = "".join(
            f"<div><b>{e(q.question_id)}</b>: {e(cell(row, q.question_id))}"
            f" <small>{e(json.dumps(row['answers'].get(q.question_id, {}).get('probabilities', {})))}</small></div>"
            for q in bank.questions
        )
        head = (
            f"{e(rep.video.alias)} rep {rep.rep} · view {e(str(rep.view))} · {e(rep.video.license)}"
        )
        stop = " class='stop'" if row.get("formal") in STOPPED else ""
        head += f" · <span{stop}>{e(formal_label(row))}</span>"
        parts.append(f"<tr><td><b>{head}</b><br>{imgs}</td><td>{answers}</td></tr>")
    parts.append("</table>")
    path = out / f"sheet-{run_id}.html"
    path.write_text("\n".join(parts), encoding="utf-8")
    return path


def write_review(out: Path, run_id: str, rows, bank: ExerciseStandards) -> Path:
    qids = [q.question_id for q in bank.questions]
    path = out / f"review-{run_id}.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as fh:  # BOM：Excel／Numbers 開中文不亂碼
        w = csv.writer(fh)
        w.writerow(
            [
                "video",
                "rep",
                "view",
                "formal",
                *qids,
                *(f"{q}_human" for q in qids),
                "reviewer",
                "notes",
            ]
        )
        for r in rows:
            w.writerow(
                [r["video"], r["rep"], r["view"] or "", formal_label(r)]
                + [cell(r, q) for q in qids]
                + [""] * len(qids)
                + ["", ""]
            )
    return path


# ---- 彙整 ------------------------------------------------------------------------------


def read_rows(out: Path, run_id: str | None) -> tuple[str, list[dict[str, Any]]]:
    path = out / "answers.jsonl"
    if not path.is_file():
        raise GCError(f"{out} 裡沒有 answers.jsonl：先跑 ask")
    rows = [json.loads(x) for x in path.read_text("utf-8").splitlines() if x]
    if not rows:
        raise GCError("answers.jsonl 是空的：先跑 ask")
    run_id = run_id or rows[-1]["run"]
    picked = [r for r in rows if r["run"] == run_id]
    if not picked:
        raise GCError(f"answers.jsonl 裡沒有 run {run_id}")
    return run_id, picked


def read_review(path: Path, qids: Sequence[str]) -> dict[tuple[str, int], dict[str, str]]:
    out: dict[tuple[str, int], dict[str, str]] = {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for i, rec in enumerate(csv.DictReader(fh), start=2):
            marks = {}
            for q in qids:
                raw = (rec.get(f"{q}_human") or "").strip()
                if raw and raw not in MARKS:
                    raise GCError(
                        f"{path.name} 第 {i} 行 {q}_human={raw!r}：只能填 合理／不合理／看不出來"
                    )
                if raw:
                    marks[q] = MARKS[raw]
            try:
                key = (rec["video"], int(rec["rep"]))
            except (KeyError, TypeError, ValueError):
                raise GCError(f"{path.name} 第 {i} 行：video、rep 欄不能改") from None
            out[key] = {
                **marks,
                "reviewer": (rec.get("reviewer") or "").strip(),
                "notes": (rec.get("notes") or "").strip(),
            }
    return out


def check_review(
    rows: Sequence[dict[str, Any]], review: dict[tuple[str, int], dict[str, str]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """回（看完的下, 動過但不算看完的下的原因）。

    看完＝填了 reviewer、模型沒出錯、每個有問的題（不是 `— (view)`）都有標記。
    沒問的題填了標記算填錯（GCError，結束碼 2）：多半是填錯欄。
    """
    done: list[dict[str, Any]] = []
    not_counted: list[str] = []
    for r in rows:
        rv = review.get((r["video"], r["rep"]), {})
        name = f"{r['video']} rep {r['rep']}"
        extra = [q for q in r["skipped"] if q in rv]
        if extra:
            raise GCError(f"{name}：{', '.join(extra)} 這個角度沒問（— (view)），標記要留白")
        marked = [q for q in r["question_ids"] if q in rv]
        if not rv.get("reviewer"):
            if marked:
                not_counted.append(f"{name}: reviewer is empty")
            continue
        if r["error"]:
            not_counted.append(f"{name}: model error ({r['error']}), nothing to review")
            continue
        missing = [q for q in r["question_ids"] if q not in r["skipped"] and q not in rv]
        if missing:
            not_counted.append(f"{name}: no mark for {', '.join(missing)}")
            continue
        done.append(r)
    return done, not_counted


def distribution(
    rows: Sequence[dict[str, Any]],
    qids: Sequence[str],
    review: dict[tuple[str, int], dict[str, str]],
) -> list[str]:
    """每題一列：判定、門檻前的最高選項（平均機率）、人看的結果。"""
    if not rows:
        return ["- none"]
    md = [
        "| Question | Verdicts | Top choice (mean p) | Human: 合理 / 不合理 / 看不出來 |",
        "|---|---|---|---|",
    ]
    for q in qids:
        verdicts = Counter(
            "— (view)"
            if q in r["skipped"]
            else r["answers"].get(q, {}).get("verdict", "bad_response")
            for r in rows
        )
        top: dict[str, list[float]] = {}
        for r in rows:
            a = r["answers"].get(q, {})
            if "choice" in a:
                top.setdefault(a["choice"], []).append(a["confidence"])
        marks = Counter(review.get((r["video"], r["rep"]), {}).get(q) for r in rows)
        md.append(
            f"| `{q}` | "
            + ", ".join(f"{v} {n}" for v, n in sorted(verdicts.items()))
            + " | "
            + (
                ", ".join(
                    f"{c} {len(ps)} ({sum(ps) / len(ps):.2f})" for c, ps in sorted(top.items())
                )
                or "—"
            )
            + f" | {marks['合理']} / {marks['不合理']} / {marks['看不出來']} |"
        )
    return md


def write_raw(dest: Path, out: Path, run_id: str) -> list[str]:
    """這一輪的原始資料複製到 dest（experiments/README.md：原始資料放實驗資料夾、RESULT.md 列檔名）。

    answers.jsonl 只留這一輪的行、原樣複製，存成 answers-<run>.jsonl；review-<run>.csv 照原檔名。
    reps.json、sheet-*.html、runs/ 不複製（關鍵幀路徑、影格只在本機）。回複製的檔名。
    """
    dest.mkdir(parents=True, exist_ok=True)
    lines = [
        x
        for x in (out / "answers.jsonl").read_text("utf-8").splitlines()
        if x and json.loads(x)["run"] == run_id
    ]
    answers = dest / f"answers-{run_id}.jsonl"
    answers.write_text("".join(x + "\n" for x in lines), encoding="utf-8")
    names = [answers.name]
    review = out / f"review-{run_id}.csv"
    if review.is_file():
        shutil.copyfile(review, dest / review.name)
        names.append(review.name)
    return names


def summarize(
    out: Path, run_id: str | None, frames_out: Path | None, raw_out: Path | None = None
) -> tuple[Path, int, list[str]]:
    """回（summary 路徑, 看完的下數, 動過但不算看完的下）。

    題號照這一輪問的時候的題庫，不照現在的 questions.json。
    """
    run_id, rows = read_rows(out, run_id)
    if any("formal" not in r for r in rows):
        raise GCError(
            f"run {run_id} 是舊版 run.py 問的，沒記正式流程的結果（formal）：用新版重跑 ask"
        )
    qids = rows[0]["question_ids"]
    review_path = out / f"review-{run_id}.csv"
    filled = read_review(review_path, qids) if review_path.is_file() else {}
    reps = {(r.video.alias, r.rep): r for r in load_reps(out)}
    reviewed, not_counted = check_review(rows, filled)
    # 之後的表只用看完的下的標記；沒看完的只出現在 Not counted
    review = {(r["video"], r["rep"]): filled[(r["video"], r["rep"])] for r in reviewed}
    md: list[str] = [f"<!-- X5 summary of run {run_id}; generated by run.py summarize -->", ""]

    models = Counter(r["model"] for r in rows)
    cost = sum(r["cost_usd"] or 0.0 for r in rows)
    errors = [r for r in rows if r["error"]]
    stopped = [r for r in rows if not r["error"] and r["formal"] in STOPPED]
    judged = [r for r in rows if not r["error"] and r["formal"] not in STOPPED]
    who = ", ".join(sorted({review[(r["video"], r["rep"])]["reviewer"] for r in reviewed}))
    md += [
        f"Run `{run_id}` · provider `{rows[0]['provider']}` · models "
        + ", ".join(f"`{m}`×{n}" for m, n in models.items())
        + f" · questions_version `{rows[0]['questions_version']}`"
        + f" · thresholds yes ≥ {rows[0]['yes_min']}, no ≤ {rows[0]['no_max']},"
        + f" visible ≥ {rows[0]['visible_min']}"
        + f" · {len({r['video'] for r in rows})} videos, {len(rows)} reps"
        + f" · formal flow: judged {len(judged)}, not judged {len(stopped)}"
        + f" · errors {len(errors)} · total cost {cost:.6f} USD",
        "",
        f"Reviewed reps: {len(reviewed)} by {who or 'nobody yet'}",
        "",
        "A rep counts as reviewed only when the reviewer is named and every question asked"
        " at that view has a mark. Reps with a model error have nothing to review."
        " Human marks below come from reviewed reps only.",
    ]
    if not_counted:
        md += ["", "Not counted:", "", *(f"- {x}" for x in not_counted)]
    md += [
        "",
        "### Answer distribution per question",
        "",
        "Verdicts use the thresholds above (`— (view)`: not asked at that camera view)."
        " Top choice: the option with the highest probability, before thresholds,"
        " with its mean probability.",
        "",
        f"#### Judged by the formal flow: {len(judged)} reps",
        "",
        *distribution(judged, qids, review),
        "",
        f"#### Not judged by the formal flow (`not_visible`, `bad_response`): {len(stopped)} reps",
        "",
        "The visibility question stopped these reps: its yes probability was below the"
        " visible threshold (`not_visible`) or its answer was malformed (`bad_response`)."
        " The Form Judge would mark the whole rep not judgeable; the model's other answers"
        " are kept here for review only.",
        "",
        *distribution(stopped, qids, review),
        "",
        f"Model errors ({len(errors)} reps) are in neither table; see the per-rep record.",
    ]

    md += [
        "",
        "### Per-rep record",
        "",
        "| Video | Rep | View | Formal flow | "
        + " | ".join(f"`{q}`" for q in qids)
        + " | Reviewer | Notes |",
    ]
    md.append("|---|---|---|---|" + "---|" * len(qids) + "---|---|")
    for r in rows:
        rv = review.get((r["video"], r["rep"]), {})
        cells = [f"{cell(r, q)}" + (f" → {rv[q]}" if q in rv else "") for q in qids]
        md.append(
            f"| {r['video']} | {r['rep']} | {r['view'] or '—'} | {r.get('formal') or '—'} | "
            + " | ".join(cells)
            + f" | {rv.get('reviewer', '')} | {rv.get('notes', '').replace('|', '/')} |"
        )

    bad = [
        (r, q)
        for r in rows
        for q in qids
        if review.get((r["video"], r["rep"]), {}).get(q) == "不合理"
    ]
    md += ["", "### Marked 不合理", ""]
    md += [
        f"- {r['video']} rep {r['rep']} `{q}`: model `{cell(r, q)}` ({formal_label(r)}); "
        f"note: {review[(r['video'], r['rep'])].get('notes') or '—'}"
        for r, q in bad
    ] or ["- none"]

    if frames_out is not None:
        md += ["", "### Frames (CC BY only; links are relative to RESULT.md)", ""]
        md += copy_frames(
            frames_out,
            [reps[(r["video"], r["rep"])] for r, _ in bad if (r["video"], r["rep"]) in reps],
        )
    if raw_out is not None:
        if raw_out.is_relative_to(RESULT_DIR):
            where = f"`{raw_out.relative_to(RESULT_DIR).as_posix()}/`, relative to RESULT.md"
        else:
            where = f"`{raw_out}`, outside the experiment folder: not committed"
        md += ["", f"### Raw files (in {where})", ""]
        md += [f"- `{name}`" for name in write_raw(raw_out, out, run_id)]
    path = out / f"summary-{run_id}.md"
    path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return path, len(reviewed), not_counted


def copy_frames(dest: Path, reps: Sequence[PickedRep], height: int = 180) -> list[str]:
    """只複製 CC BY 影片的關鍵幀（縮到 height 高）；私人影片只留文字。

    回 Markdown 行；圖的連結相對於 RESULT.md（貼進去就能看），不是相對於 summary 檔。
    """
    dest.mkdir(parents=True, exist_ok=True)
    lines = []
    for rep in dict.fromkeys(reps):
        if rep.video.license != "CC BY":
            continue
        names = []
        for f in rep.frames:
            img = cv2.imread(str(f.path))
            if img is None:
                raise GCError(f"讀不到關鍵幀 {f.id}（{rep.video.alias}）")
            w = round(img.shape[1] * height / img.shape[0])
            name = f"{rep.video.alias}_rep{rep.rep}_{f.role}.jpg"
            cv2.imwrite(
                str(dest / name), cv2.resize(img, (w, height)), [cv2.IMWRITE_JPEG_QUALITY, 80]
            )
            link = Path(os.path.relpath(dest / name, RESULT_DIR)).as_posix()
            names.append(f"![{rep.video.alias} rep {rep.rep} {f.role}]({link})")
        lines.append(
            f"{rep.video.alias} rep {rep.rep}: "
            + " ".join(names)
            + f" — {rep.video.author}, <{rep.video.url}>, CC BY"
        )
    return lines


# ---- 指令 ------------------------------------------------------------------------------


def cmd_ask(args, analyze: Analyzer = analyze_with_cli, provider=None) -> int:
    out = Path(args.out).expanduser() if args.out else None
    if out is None:
        out = load_settings().runs_dir / "X5_questions" / datetime.now().strftime("%Y%m%dT%H%M%S")
    out = out.resolve()  # 關鍵幀路徑是 resolve 過的，relative_to 要兩邊一致
    out.mkdir(parents=True, exist_ok=True)
    bank = load_standards(EXERCISE, load_settings().exercises_dir)
    provider = provider or judge_asker(args.provider)  # 先確定問得了模型，再花時間分析影片
    problems: list[str] = []
    if (out / "reps.json").is_file():
        reps = load_reps(out)  # 改措辭後重問同一批下，不重跑分析
        print(f"reuse {out / 'reps.json'}: {len(reps)} reps", flush=True)
    else:
        default = load_settings().resolved_video_dir / EXERCISE
        videos = list_videos([Path(v).expanduser() for v in args.videos] or [default])
        reps, problems = collect(videos, out, args.reps_per_video, analyze)
        save_reps(out, reps)
    run_id = datetime.now().strftime("%Y%m%dT%H%M%S")
    rows = asyncio.run(ask_all(reps, bank, out, run_id, provider, args.max_cost_usd))
    print(f"sheet: {write_sheet(out, run_id, reps, rows, bank)}")
    print(f"review: {write_review(out, run_id, rows, bank)}")
    answered = sum(not r["error"] for r in rows)
    for p in problems:
        print(f"WARN {p}")
    print(f"X5 ask: {answered}/{len(reps)} reps answered, {len(problems)} video problem(s)")
    return 0 if answered == len(reps) and not problems else 1


def cmd_summarize(args) -> int:
    frames_out = Path(args.frames_out).expanduser().resolve() if args.frames_out else None
    raw_out = Path(args.raw_out).expanduser().resolve() if args.raw_out else None
    path, n, not_counted = summarize(
        Path(args.out).expanduser().resolve(), args.run, frames_out, raw_out
    )
    print(f"summary: {path}")
    for x in not_counted:
        print(f"NOT COUNTED {x}")
    if n < MIN_REVIEWED:
        print(f"X5 summarize: reviewed {n} reps < {MIN_REVIEWED}")
        return 1
    print(f"X5 summarize: reviewed {n} reps")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask", help="analyze videos, pick reps, ask the decision model")
    a.add_argument(
        "--videos", nargs="*", default=[], help="影片檔或資料夾（預設 $GC_VIDEO_DIR/bicep_curl）"
    )
    a.add_argument("--reps-per-video", type=int, default=3)
    a.add_argument("--provider", default=None, help="Form Judge provider（預設 GC_JUDGE_PROVIDER）")
    a.add_argument("--out", default=None, help="輸出資料夾；裡面已有 reps.json 就重用、不重跑分析")
    a.add_argument("--max-cost-usd", type=float, default=0.05)
    s = sub.add_parser("summarize", help="answers + filled review CSV → summary markdown")
    s.add_argument("--out", required=True)
    s.add_argument("--run", default=None, help="run id（預設最後一次）")
    s.add_argument("--frames-out", default=None, help="把標「不合理」的 CC BY 關鍵幀縮圖複製到這裡")
    s.add_argument(
        "--raw-out",
        default=None,
        help="把這一輪的 answers、review 複製到這裡（進 repo 的原始資料）",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "ask":
            if args.reps_per_video < 1 or args.max_cost_usd <= 0:
                raise GCError("--reps-per-video 要 ≥ 1、--max-cost-usd 要 > 0")
            return cmd_ask(args)
        return cmd_summarize(args)
    except GCError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
