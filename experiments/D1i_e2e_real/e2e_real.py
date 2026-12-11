"""D1i 步驟 1（ROY-681）展示路線全真走通：每支影片走 HTTP API 上傳到報告，逐項檢查並記各步毫秒。

只走 API（POST /api/jobs → 輪詢 → GET report／session），不直接叫內部函式；次數另用
`gc analyze --json` 對同一支片算一次來比。入口是 scripts/e2e_real.sh（匯出 GC_API_OPEN=1）。

每支影片的檢查（票面驗收 2）：
  contract        報告過合約（有 scripts/contract_check.py 用它，否則用 contracts/schema/report.schema.json）
  source          meta.source＝coach、meta.verified_by＝verifier、meta.llm_fallback 是 false
  reps_vs_analyze 報告 overview.reps_counted＝同一支片 gc analyze 的 summary.reps_counted
  grounding       根據率 100%（D6b3 的定義：to_fix／did_well 的 form／tempo 句都帶規則或模型機率＋evidence）
  model_basis     至少一句的根據帶模型機率（basis.model.probabilities）
  sections        四段齊全，next_set.rest_sec 有值
  rep_checks      reps 筆數＝計入的下數，每下至少一列 checks（D6b5）
  real_parts      （真跑）session.model.pose 不是 fake；LLM、決策模型呼叫紀錄不是假的
--broken 另跑三個已知會壞的輸入（驗收 3）；GC_FIXED_CLIP 有檔就多跑一次（驗收 4）。
結束碼：0 全過；1 有檢查沒過；2 設定錯（找不到影片、API 起不來、清單檔壞掉）。
--allow-fake：沒有影片、模型、金鑰時只驗驅動本身（合成影片＋假站），印 MOCK，不是證據。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from groundedcoach.config import REPO_ROOT, load_settings
from groundedcoach.errors import GCError
from groundedcoach.eval.flaw_cases import clip_credit
from groundedcoach.eval.flaw_run import (
    FAKE_ENV,
    ApiClient,
    ApiServer,
    JobRun,
    api_env,
    git_commit,
    machine,
    now_stamp,
    rel,
    synthetic_video,
)
from groundedcoach.eval.vlog_md import assert_publishable

HERE = Path(__file__).resolve().parent
DEFAULT_VIDEOS = HERE / "videos.txt"
REPORT_SCHEMA = REPO_ROOT / "contracts" / "schema" / "report.schema.json"
CONTRACT_CHECK = REPO_ROOT / "scripts" / "contract_check.py"
EXERCISE = "bicep_curl"
FIXED_SKIP = "SKIPPED: fixed clip not found"
# 驗收 3(a)：決策模型設成不存在的 model（不准備援、不讀快取；可用 E2E_BROKEN_JUDGE_ENV 換）。
# ROY-607 的 GC_JUDGE_OPENROUTER_MODEL 只收別名（gemini｜jev｜clef），這裡給一個不認得的值。
BROKEN_JUDGE_ENV = (
    "GC_JUDGE_PROVIDER=openrouter GC_JUDGE_OPENROUTER_MODEL=does-not-exist/model-404 "
    "GC_JUDGE_OPENROUTER_FALLBACK=none GC_JUDGE_CACHE=off"
)
GROUNDED_SECTIONS = ("to_fix", "did_well")
GROUNDED_TYPES = ("form", "tempo")


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class VideoRun:
    label: str
    video: str  # 檔名（不寫主機路徑）
    job_id: str = ""
    session_id: str = ""
    state: str = ""
    checks: list[Check] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)  # {id, state, ms}
    total_ms: Any = None
    wall_ms: int = 0
    reps_report: Any = None
    reps_analyze: Any = None
    llm: list[dict] = field(default_factory=list)
    judge: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    report: dict | None = None
    session: dict | None = None
    credit: str = ""  # 出處與授權（CC BY 要附；PM 代 Boss 12/11）

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)


# ---------------------------------------------------------------- 純檢查（測試直接叫）


def grounding(report: dict) -> tuple[int, int, list[str]]:
    """D6b3 根據率：分母＝to_fix／did_well 的 form／tempo 句；分子＝帶 rule_id 或 basis.model，且有 evidence。"""
    total, ok, bad = 0, 0, []
    for s in report.get("claims") or []:
        if s.get("section") not in GROUNDED_SECTIONS or s.get("type") not in GROUNDED_TYPES:
            continue
        total += 1
        basis = s.get("basis") or {}
        if (s.get("rule_id") or basis.get("model")) and s.get("evidence"):
            ok += 1
        else:
            bad.append(str(s.get("id")))
    return ok, total, bad


def contract_errors(report_path: Path) -> list[str]:
    """報告合約：有 D1c 的 contract_check.py 就用它（含跨欄位規則），否則只用 JSON Schema。"""
    if CONTRACT_CHECK.is_file():
        p = subprocess.run(
            [
                sys.executable,
                str(CONTRACT_CHECK),
                "--strict",
                "--schema",
                "report",
                str(report_path),
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )
        return [] if p.returncode == 0 else [(p.stdout + p.stderr).strip()[-400:]]
    import jsonschema

    schema = json.loads(REPORT_SCHEMA.read_text(encoding="utf-8"))
    cls = jsonschema.validators.validator_for(schema)
    errors = sorted(
        cls(schema).iter_errors(json.loads(report_path.read_text(encoding="utf-8"))),
        key=lambda e: list(e.path),
    )
    return [f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message[:200]}" for e in errors[:5]]


def check_report(report: dict, analyze_reps: int | None, *, real: bool) -> list[Check]:
    """驗收 2 的內容檢查（合約另由 contract_errors 查）。"""
    meta = report.get("meta") or {}
    sections = report.get("sections") or {}
    overview = sections.get("overview") or {}
    next_set = sections.get("next_set") or {}
    reps_counted = overview.get("reps_counted")
    reps = report.get("reps") or []
    ok_g, total_g, bad_g = grounding(report)
    model_sents = [
        s.get("id")
        for s in report.get("claims") or []
        if ((s.get("basis") or {}).get("model") or {}).get("probabilities")
    ]
    out = [
        Check(
            "source",
            meta.get("source") == "coach"
            and meta.get("verified_by") == "verifier"
            and (meta.get("llm_fallback") is False or not real),
            f"source={meta.get('source')} verified_by={meta.get('verified_by')} "
            f"llm_fallback={meta.get('llm_fallback')}",
        ),
        Check(
            "reps_vs_analyze",
            analyze_reps is not None and reps_counted == analyze_reps,
            f"report {reps_counted} vs gc analyze {analyze_reps}",
        ),
        Check(
            "grounding",
            ok_g == total_g,
            f"{ok_g}/{total_g}" + (f" ungrounded: {', '.join(bad_g)}" if bad_g else ""),
        ),
        Check("model_basis", bool(model_sents), f"sentences with model probability: {model_sents}"),
        Check(
            "sections",
            all(k in sections for k in ("overview", "to_fix", "did_well", "next_set"))
            and next_set.get("rest_sec") is not None,
            f"keys={sorted(sections)} rest_sec={next_set.get('rest_sec')}",
        ),
        Check(
            "rep_checks",
            len(reps) == reps_counted and all(r.get("checks") for r in reps),
            f"reps={len(reps)} counted={reps_counted} "
            f"empty={[r.get('rep') for r in reps if not r.get('checks')]}",
        ),
    ]
    return out


def real_parts(session: dict | None, llm: list[dict], judge: list[dict]) -> Check:
    """這一場叫到的姿勢模型、LLM、決策模型都不是假的（D1f --require-real 的同一套看法）。"""
    fake = []
    pose = ((session or {}).get("model") or {}).get("pose")
    if not pose or "fake" in str(pose).lower():
        fake.append(f"session.model.pose={pose!r}")
    if not llm:
        fake.append("no LLM call rows")
    elif any(str(r.get("model")).lower() == "fake" for r in llm):
        fake.append("LLM rows from FakeClient")
    if not judge:
        fake.append("no judge call rows")
    elif any("fake" in f"{r.get('provider')}/{r.get('model')}".lower() for r in judge):
        fake.append("judge rows from a fake provider")
    return Check("real_parts", not fake, "; ".join(fake) or "pose, LLM, judge are real")


def read_videos(path: Path, video_dir: Path) -> list[Path]:
    if not path.is_file():
        raise GCError(f"video list not found: {rel(path)}")
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.split("#", 1)[0].strip()
        if s:
            p = Path(s).expanduser()
            out.append(p if p.is_absolute() else video_dir / p)
    if not out:
        raise GCError(f"video list is empty: {rel(path)}")
    return out


# ---------------------------------------------------------------- 外部步驟（測試可換）


def analyze_reps(video: Path, env: dict[str, str]) -> tuple[int | None, str]:
    """`gc analyze <影片> --exercise bicep_curl --json` 的 summary.reps_counted。"""
    p = subprocess.run(
        [sys.executable, "-m", "groundedcoach.cli", "analyze", str(video)]
        + ["--exercise", EXERCISE, "--json"],
        capture_output=True,
        text=True,
        env=env,
        cwd=REPO_ROOT,
    )
    if p.returncode != 0:
        tail = (p.stderr or p.stdout).strip().splitlines()
        return None, (tail[-1][:200] if tail else f"rc={p.returncode}")
    try:
        return int(json.loads(p.stdout)["summary"]["reps_counted"]), ""
    except (ValueError, KeyError, TypeError) as e:
        return None, f"cannot read reps_counted: {e}"


def no_person_video(path: Path) -> Path:
    """驗收 3(c)：沒有人的影片（彩色背景＋移動方塊）。"""
    return synthetic_video(path, seconds=3)


# ---------------------------------------------------------------- 執行


class Runner:
    def __init__(self, args: argparse.Namespace):
        self.a = args
        self.settings = load_settings()
        self.mock = args.allow_fake
        stamp = now_stamp()
        self.out = Path(args.out) if args.out else REPO_ROOT / "runs" / "e2e_real" / stamp
        self.runs = Path(args.runs_dir) if args.runs_dir else self.out.parent / f"{stamp}.runs"
        self.runs.mkdir(parents=True, exist_ok=True)
        self.out.mkdir(parents=True, exist_ok=True)
        self.results: list[VideoRun] = []
        # API 與 gc analyze 用同一個姿勢後端，次數才比得起來（GC_POSE_MODEL 清空，擋掉 .env 的舊值）
        self.pose = os.environ.get("GC_POSE_BACKEND") or args.pose_backend
        self.pose_env = (
            dict(FAKE_ENV) if self.mock else {"GC_POSE_BACKEND": self.pose, "GC_POSE_MODEL": ""}
        )

    # 寫進 out 的東西：在 repo 裡就先過守門（主機路徑、金鑰）
    def write(self, name: str, obj: Any) -> None:
        text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
        path = self.out / name
        if path.resolve().is_relative_to(REPO_ROOT.resolve()):
            assert_publishable({name: text}, [self.settings.api_key])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def env(self, extra: dict[str, str] | None = None, *, drop_keys: bool = False) -> dict:
        base = {"GC_RUNS_DIR": str(self.runs), **self.pose_env}
        return api_env({**base, **(extra or {})}, drop_keys=drop_keys or self.mock)

    def _log_len(self, name: str) -> int:
        p = self.runs / name
        return len(p.read_text(encoding="utf-8").splitlines()) if p.is_file() else 0

    def _log_rows(self, name: str, start: int) -> list[dict]:
        p = self.runs / name
        if not p.is_file():
            return []
        rows = p.read_text(encoding="utf-8").splitlines()[start:]
        return [json.loads(x) for x in rows if x.strip()]

    def one(self, api: ApiClient, label: str, video: Path, *, analyze: bool = True) -> VideoRun:
        vr = VideoRun(label, video.name, credit=clip_credit(video.name))
        llm0, judge0 = self._log_len("llm_calls.jsonl"), self._log_len("judge_calls.jsonl")
        try:
            jr: JobRun = api.run_job(video, exercise=EXERCISE, lang=self.a.lang)
        except GCError as e:
            vr.checks.append(Check("job", False, str(e)))
            return vr
        vr.job_id, vr.state, vr.wall_ms = jr.job_id, str(jr.job.get("state")), jr.wall_ms
        vr.session_id = str(jr.job.get("session_id") or "")
        vr.steps = [
            {"id": s.get("id"), "state": s.get("state"), "ms": s.get("ms")}
            for s in jr.job.get("stages") or []
        ]
        vr.llm = self._log_rows("llm_calls.jsonl", llm0)
        vr.judge = self._log_rows("judge_calls.jsonl", judge0)
        d = f"{label}/"
        self.write(d + "job.json", jr.job)
        self.write(d + "events.json", jr.events)
        self.write(d + "llm_calls.jsonl", "".join(json.dumps(r) + "\n" for r in vr.llm))
        self.write(d + "judge_calls.jsonl", "".join(json.dumps(r) + "\n" for r in vr.judge))
        vr.checks.append(Check("job", jr.report is not None, jr.error or f"state={vr.state}"))
        if jr.report is None:
            return vr
        self.write(d + "report.json", jr.report)
        vr.total_ms = (jr.report.get("trace") or {}).get("total_ms")
        vr.reps_report = ((jr.report.get("sections") or {}).get("overview") or {}).get(
            "reps_counted"
        )
        errs = contract_errors(self.out / d / "report.json")
        vr.checks.append(Check("contract", not errs, "; ".join(errs) or "report passes"))
        vr.report, vr.session = jr.report, jr.session
        if analyze:
            env = {**os.environ, **self.pose_env}
            vr.reps_analyze, why = analyze_reps(video, env)
            if why:
                vr.notes.append(f"gc analyze: {why}")
            vr.checks += check_report(jr.report, vr.reps_analyze, real=not self.mock)
            if not self.mock:
                vr.checks.append(real_parts(jr.session, vr.llm, vr.judge))
        return vr

    def main_videos(self) -> None:
        vids = read_videos(Path(self.a.videos), self.settings.resolved_video_dir)
        missing = [v for v in vids if not v.is_file()]
        if missing and not self.mock:
            names = ", ".join(v.name for v in missing)
            raise GCError(f"video not found under GC_VIDEO_DIR: {names}")
        with ApiServer(self.env(), self.runs / "api.log") as base:
            api = ApiClient(base, job_timeout_s=self.a.timeout)
            try:
                for i, v in enumerate(vids, 1):
                    if not v.is_file():
                        v = synthetic_video(self.runs / f"mock_{i}.mp4")
                    self.results.append(self.one(api, f"video{i}", v))
                if self.a.broken:
                    self.broken_no_person(api)
                self.fixed_clip(api)
            finally:
                api.close()
        if self.a.broken:
            self.broken_restart("broken_judge", self._judge_env(), drop_keys=False)
            self.broken_restart("broken_no_llm_key", {}, drop_keys=True)

    def _judge_env(self) -> dict[str, str]:
        raw = os.environ.get("E2E_BROKEN_JUDGE_ENV") or BROKEN_JUDGE_ENV
        return dict(t.split("=", 1) for t in shlex.split(raw))

    def broken_no_person(self, api: ApiClient) -> None:
        video = no_person_video(self.runs / "no_person.mp4")
        vr = self.one(api, "broken_no_person", video, analyze=False)
        vr.credit = "synthetic clip generated by the driver (no person)"
        rep = vr.report or {}
        overview = (rep.get("sections") or {}).get("overview") or {}
        said = rep.get("errors") or rep.get("cannot_judge") or []
        vr.checks += [
            Check("zero_reps", overview.get("reps_counted") == 0, f"reps={overview.get('reps_counted')}"),
            Check("says_no_person", bool(said), json.dumps(said, ensure_ascii=False)[:300]),
        ]  # fmt: skip
        self.results.append(vr)

    def broken_restart(self, label: str, extra: dict[str, str], *, drop_keys: bool) -> None:
        """壞掉的設定要另起一個 API（環境變數在啟動時讀）。"""
        vids = read_videos(Path(self.a.videos), self.settings.resolved_video_dir)
        video = vids[0] if vids[0].is_file() else synthetic_video(self.runs / "mock_1.mp4")
        with ApiServer(self.env(extra, drop_keys=drop_keys), self.runs / f"{label}.log") as base:
            api = ApiClient(base, job_timeout_s=self.a.timeout)
            try:
                vr = self.one(api, label, video, analyze=False)
            finally:
                api.close()
        rep = vr.report or {}
        if label == "broken_no_llm_key":
            fb = (rep.get("meta") or {}).get("llm_fallback")
            vr.checks.append(Check("llm_fallback", fb is True, f"meta.llm_fallback={fb}"))
        else:
            rows = [c for r in rep.get("reps") or [] for c in r.get("checks") or []]
            usable = [c["check_id"] for c in rows if (c.get("model") or {}).get("judgeable")]
            why = [
                (c.get("cross_check") or {}).get("reason_code")
                for c in rows
                if (c.get("cross_check") or {}).get("reason_code")
            ]
            why += [e.get("code") for e in rep.get("errors") or []]
            vr.checks += [
                Check("no_model_answer", bool(rows) and not usable, f"judgeable rows: {usable}"),
                Check("reason_shown", bool(why), f"reasons: {sorted(set(map(str, why)))}"),
            ]
        self.results.append(vr)

    def fixed_clip(self, api: ApiClient) -> None:
        raw = os.environ.get("GC_FIXED_CLIP", "")
        clip = Path(raw).expanduser() if raw else None
        if clip is None or not clip.is_file():
            print(FIXED_SKIP)
            return
        vr = self.one(api, "fixed_clip", clip)
        vr.video = "GC_FIXED_CLIP"  # 不公開的片：不寫檔名
        vr.credit = "private clip, not published"
        want = int(os.environ.get("E2E_FIXED_REPS", "6"))
        sess = vr.session or {}
        framing = sess.get("framing") or {}
        vr.notes.append(f"framing ok={framing.get('ok')} hint={framing.get('hint_code')}")
        vr.checks.append(Check("fixed_reps", vr.reps_report == want, f"{vr.reps_report} vs {want}"))
        self.results.append(vr)


def summarize(results: list[VideoRun], *, mock: bool) -> dict:
    def cost(rows: list[dict]) -> float:
        return round(sum(float(r.get("cost_usd") or 0) for r in rows), 6)

    return {
        "mock": mock,
        "commit": git_commit(),
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "machine": machine(),
        "python": platform.python_version(),
        "network": os.environ.get("E2E_NETWORK") or "TBD",
        "videos": [
            {
                "label": r.label,
                "video": r.video,
                "credit": r.credit,
                "job_id": r.job_id,
                "session_id": r.session_id,
                "state": r.state,
                "steps": r.steps,
                "total_ms": r.total_ms,
                "wall_ms": r.wall_ms,
                "reps_report": r.reps_report,
                "reps_analyze": r.reps_analyze,
                "llm_calls": len(r.llm),
                "llm_cost_usd": cost(r.llm),
                "judge_calls": len(r.judge),
                "judge_cost_usd": cost(r.judge),
                "keyframes_sent": sum(len(j.get("keyframe_ids") or []) for j in r.judge),
                "checks": [c.__dict__ for c in r.checks],
                "notes": r.notes,
            }
            for r in results
        ],
    }


def result_rows(summary: dict) -> str:
    """貼進 RESULT.md 的表（沒量到寫 TBD）。"""
    tbd = lambda v: "TBD" if v in (None, "") else v  # noqa: E731
    lines = [
        "| Run | Video | Steps (ms, as in the job) | Total ms | Wall ms | Reps (report / gc analyze) "
        "| Judge calls / USD | LLM calls / USD | Keyframes sent | Checks |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for v in summary["videos"]:
        steps = ", ".join(f"{s['id']} {tbd(s['ms'])}" for s in v["steps"]) or "TBD"
        bad = [c["name"] for c in v["checks"] if not c["ok"]]
        lines.append(
            f"| {v['label']} | {v['video']} | {steps} | {tbd(v['total_ms'])} | {v['wall_ms']} "
            f"| {tbd(v['reps_report'])} / {tbd(v['reps_analyze'])} "
            f"| {v['judge_calls']} / {v['judge_cost_usd']} | {v['llm_calls']} / {v['llm_cost_usd']} "
            f"| {v['keyframes_sent']} | {'PASS' if not bad else 'FAIL: ' + ', '.join(bad)} |"
        )
    lines += ["", "Clip sources and licenses (credit them in the report and the slides):", ""]
    for credit in dict.fromkeys(v["credit"] for v in summary["videos"] if v["credit"]):
        lines.append(f"- {credit}")
    lines.append("")
    lines.append(
        f"Commit `{summary['commit']}`, {summary['date']}, {summary['machine']}, "
        f"Python {summary['python']}, network {summary['network']}."
    )
    return "\n".join(lines) + "\n"


def print_run(r: VideoRun) -> None:
    print(f"== {r.label} ({r.video}) job={r.job_id} session={r.session_id} state={r.state}")
    if r.steps:
        print(f"   {'step':<20}{'state':<10}{'ms':>8}")
        for s in r.steps:
            print(f"   {str(s['id']):<20}{str(s['state']):<10}{str(s['ms']):>8}")
        print(f"   total_ms={r.total_ms} wall_ms={r.wall_ms}")
    for row in r.llm:
        fb = f" fallback_from={row.get('fallback_from')}" if row.get("fallback_from") else ""
        print(
            f"   llm: role={row.get('role')} model={row.get('model')} provider={row.get('provider')}"
            f"{fb} cost_usd={row.get('cost_usd')} latency_ms={row.get('latency_ms')}"
        )
    if r.judge:
        print(
            f"   judge: {len(r.judge)} call(s), outcomes {sorted({str(j.get('outcome')) for j in r.judge})}"
        )
    for c in r.checks:
        print(f"   {'PASS' if c.ok else 'FAIL'}  {c.name}: {c.detail}")
    for n in r.notes:
        print(f"   note: {n}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--videos", default=str(DEFAULT_VIDEOS), help="list file, one clip per line")
    ap.add_argument("--out", default=None, help="evidence folder (default runs/e2e_real/<ts>)")
    ap.add_argument(
        "--runs-dir", default=None, help="GC_RUNS_DIR for the API (default next to --out)"
    )
    ap.add_argument("--broken", action="store_true", help="also run the three known-broken inputs")
    ap.add_argument("--allow-fake", action="store_true", help="MOCK: synthetic clips, fake parts")
    ap.add_argument(
        "--pose-backend", default="mediapipe", help="pose backend for the API and gc analyze"
    )
    ap.add_argument("--lang", default="en", choices=["en", "zh"])
    ap.add_argument("--timeout", type=float, default=600.0, help="seconds per job")
    a = ap.parse_args(argv)
    try:
        runner = Runner(a)
        print(
            f"e2e_real: commit={git_commit()} machine={machine()} mock={a.allow_fake} "
            f"out={rel(runner.out)}"
        )
        runner.main_videos()
        summary = summarize(runner.results, mock=a.allow_fake)
        runner.write("summary.json", summary)
        runner.write("result_rows.md", result_rows(summary))
    except GCError as e:
        print(f"e2e_real: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    for r in runner.results:
        print_run(r)
    failed = [r.label for r in runner.results if not r.ok]
    if a.allow_fake:
        print("e2e_real: MOCK RUN (--allow-fake): driver check only, not evidence")
    if failed:
        print(f"e2e_real: FAIL ({', '.join(failed)})")
        return 1
    print("e2e_real: PASS" + (" (mock)" if a.allow_fake else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
