r"""X11b、X11c 共用：經公開 API 跑影片，把 session、報告、呼叫紀錄存進 raw/<run_id>/，再讀回來。

只走 API（合約 C1：POST /api/jobs、GET /api/jobs/{job_id}、GET /api/sessions/{session_id}、
GET /api/sessions/{session_id}/report），不直接叫 Coach、Verifier 的內部函式。

raw/<run_id>/ 的樣子：

    meta.json              時間、機器（角色與平台，不寫主機名、IP）、commit、指令、樣本數、模型設定
    samples.csv            這一輪用的影片（只有公開的）
    sessions/<sid>/        sample.json、job.json、session.json、report.json
    failures.jsonl         沒跑成的影片與原因
    llm_calls.jsonl        這幾場的 LLM 呼叫紀錄（從 GC_RUNS_DIR 依 session_id 篩出來）
    judge_calls.jsonl      這幾場的決策模型呼叫紀錄（同上）
    private/               Boss 的影片：同樣的結構；raw/.gitignore 擋掉，不進 repo

影片本身、關鍵幀影像都不存；session 與報告裡只有關鍵幀的代號。
"""

from __future__ import annotations

import csv
import json
import platform
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from groundedcoach.errors import GCError

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_FIELDS = (
    "video",
    "exercise",
    "category",
    "license",
    "source_url",
    "label",
    "split",
    "subject",
)
CATEGORIES = ("midterm_cc", "mendeley", "boss")
PRIVATE_CATEGORIES = ("boss",)  # 結果不進 repo，只在結果頁寫數字
USER_ID = "x11-eval"
JOB_DONE = ("done", "failed")


@dataclass(frozen=True)
class Sample:
    video: str  # 相對影片根目錄（midterm_cc、boss：GC_VIDEO_DIR；mendeley：資料集根目錄）
    exercise: str
    category: str
    license: str = ""
    source_url: str = ""
    label: str = ""  # Mendeley 影片級的 good／bad；其他留空
    split: str = ""  # Mendeley 依受試者切的 train／test
    subject: str = ""

    @property
    def private(self) -> bool:
        return self.category in PRIVATE_CATEGORIES


def read_samples(path: Path) -> list[Sample]:
    with Path(path).open(newline="", encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        missing = [k for k in ("video", "exercise", "category") if k not in (rd.fieldnames or [])]
        if missing:
            raise GCError(f"{path}: 少欄位 {missing}")
        out = []
        for i, row in enumerate(rd, 2):
            s = Sample(**{k: (row.get(k) or "").strip() for k in SAMPLE_FIELDS})
            if s.category not in CATEGORIES:
                raise GCError(
                    f"{path}:{i}: category 要是 {'｜'.join(CATEGORIES)}，收到 {s.category!r}"
                )
            if s.label not in ("", "good", "bad"):
                raise GCError(f"{path}:{i}: label 只能是 good、bad 或空白，收到 {s.label!r}")
            if not s.video or not s.exercise:
                raise GCError(f"{path}:{i}: video 與 exercise 不能空白")
            if Path(s.video).is_absolute() or ".." in Path(s.video).parts:
                raise GCError(f"{path}:{i}: video 要是相對影片根目錄的路徑（不放主機路徑）")
            out.append(s)
    return out


def write_samples(path: Path, samples: Iterable[Sample], *, append: bool = False) -> None:
    """append：檔案已有就接在後面（同一輪分幾批跑）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not (append and path.is_file() and path.stat().st_size > 0)
    with path.open("w" if new else "a", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=SAMPLE_FIELDS, lineterminator="\n")
        if new:
            wr.writeheader()
        for s in samples:
            wr.writerow(asdict(s))


# ---- 真的還是假的 ----------------------------------------------------------------------------


def _fake_model(name: Any) -> bool:
    return isinstance(name, str) and (name == "fake" or name.startswith("fake"))


def fake_reasons(job: dict, report: dict) -> list[str]:
    """這一場用了假站、假語言模型或假決策模型 ⇒ 列出原因；空清單才算真的（票：FakeClient 不算證據）。"""
    out: list[str] = []
    for st in job.get("stages") or []:
        for tc in st.get("tool_calls") or []:
            if isinstance(tc, dict) and tc.get("stub"):
                out.append(f"stub tool {tc.get('name')}")
    meta = report.get("meta") or {}
    if meta.get("source") != "coach":
        out.append(f"meta.source={meta.get('source')}")
    if meta.get("verified_by") != "verifier":
        out.append(f"meta.verified_by={meta.get('verified_by')}")
    s1 = report.get("system1")
    if isinstance(s1, dict) and _fake_model(s1.get("model")):
        out.append(f"system1 model {s1.get('model')}")
    for rep in report.get("reps") or []:
        for c in rep.get("checks") or []:
            m = c.get("model") if isinstance(c, dict) else None
            if isinstance(m, dict) and (m.get("provider") == "fake" or _fake_model(m.get("model"))):
                out.append(f"judge model {m.get('provider')}/{m.get('model')}")
    return list(dict.fromkeys(out))


# ---- API --------------------------------------------------------------------------------------


class ApiRunner:
    """照合約 C1 上傳一支影片、等到做完、拿 session 與報告。"""

    def __init__(
        self,
        client: httpx.Client,
        *,
        poll_s: float = 2.0,
        timeout_s: float = 900.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.client = client
        self.poll_s = poll_s
        self.timeout_s = timeout_s
        self.sleep = sleep

    def _get(self, path: str) -> dict:
        r = self.client.get(path)
        if r.status_code != 200:
            raise GCError(f"GET {path} → HTTP {r.status_code}")
        return r.json()

    def run(self, video: Path, exercise: str, *, compare: bool, lang: str) -> dict[str, Any]:
        with video.open("rb") as fh:
            r = self.client.post(
                "/api/jobs",
                files={"video": (video.name, fh, "application/octet-stream")},
                data={
                    "exercise": exercise,
                    "user_id": USER_ID,
                    "lang": lang,
                    "consent_cloud": "true",
                    "compare": "true" if compare else "false",
                },
            )
        if r.status_code != 202:
            raise GCError(f"POST /api/jobs → HTTP {r.status_code}")
        job_id = r.json()["job_id"]
        waited = 0.0
        while True:
            job = self._get(f"/api/jobs/{job_id}")
            if job.get("state") in JOB_DONE:
                break
            if waited >= self.timeout_s:
                raise GCError(f"job {job_id} 超過 {self.timeout_s:.0f} 秒還沒做完")
            self.sleep(self.poll_s)
            waited += self.poll_s
        if job["state"] == "failed":
            raise JobFailed(job_id, failure_codes(job))
        sid = job["session_id"]
        return {
            "job": job,
            "session": self._get(f"/api/sessions/{sid}"),
            "report": self._get(f"/api/sessions/{sid}/report"),
        }


class JobFailed(GCError):
    """工作失敗；codes 是工作和失敗的站各自的 error.code（例：出站守門的 grounding_below_100）。"""

    def __init__(self, job_id: str, codes: list[str]):
        self.codes = codes
        super().__init__(f"job {job_id} failed: {', '.join(codes) or 'unknown'}")


def failure_codes(job: dict) -> list[str]:
    """工作的 error.code，加上失敗或逾時的站的 error.code（去重、照出現順序）。"""
    codes: list[str] = []
    errors = [job.get("error")] + [
        st.get("error")
        for st in job.get("stages") or []
        if isinstance(st, dict) and st.get("state") in ("failed", "timeout")
    ]
    for err in errors:
        code = err.get("code") if isinstance(err, dict) else None
        if code and str(code) not in codes:
            codes.append(str(code))
    return codes


# ---- raw/ -------------------------------------------------------------------------------------


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def git_commit() -> str:
    def git(*args: str) -> str:
        p = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else ""

    sha = git("rev-parse", "--short", "HEAD") or "unknown"
    return sha + ("+dirty" if git("status", "--porcelain") else "")


def machine_info(label: str | None) -> dict[str, str]:
    """只寫角色與平台，不寫主機名、IP、帳號。"""
    return {
        "label": label or "TBD",
        "os": f"{platform.system()} {platform.release()}",
        "arch": platform.machine(),
        "python": platform.python_version(),
    }


def _dump(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _base(run_dir: Path, private: bool) -> Path:
    return run_dir / "private" if private else run_dir


def save_session(run_dir: Path, sample: Sample, got: dict[str, Any]) -> Path:
    sid = got["report"].get("session_id") or got["job"]["session_id"]
    folder = _base(run_dir, sample.private) / "sessions" / sid
    _dump(folder / "sample.json", asdict(sample))
    for name in ("job", "session", "report"):
        _dump(folder / f"{name}.json", got[name])
    return folder


def _append_jsonl(path: Path, rows: Iterable[dict]) -> int:
    rows = list(rows)
    if not rows:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return len(rows)


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                out.append(row)
    return out


def copy_call_logs(runs_dir: Path, run_dir: Path, public: set[str], private: set[str]) -> dict:
    """GC_RUNS_DIR 的 llm_calls.jsonl、judge_calls.jsonl → 依 session_id 篩進 raw/（Boss 的進 private/）。"""
    counts = {}
    for name in ("llm_calls.jsonl", "judge_calls.jsonl"):
        rows = read_jsonl(Path(runs_dir) / name)
        counts[name] = {
            "public": _append_jsonl(
                run_dir / name, (r for r in rows if r.get("session_id") in public)
            ),
            "private": _append_jsonl(
                run_dir / "private" / name, (r for r in rows if r.get("session_id") in private)
            ),
        }
    return counts


def collect(
    samples: list[Sample],
    runner: ApiRunner,
    *,
    video_dirs: Mapping[str, Path],
    run_dir: Path,
    compare: bool,
    lang: str,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """每支影片跑一次；失敗記在 failures.jsonl，不中斷。回 {public, private, failed} 的 session_id。

    video_dirs：category → 影片根目錄（"*" 是其他類）。sample.video 是相對路徑，raw/ 裡不留主機路徑。
    """
    public: list[str] = []
    private: list[str] = []
    failed = 0
    for i, s in enumerate(samples, 1):
        name = f"boss#{i}" if s.private else s.video  # Boss 的檔名不印、不記
        path = Path(video_dirs.get(s.category) or video_dirs["*"]) / s.video
        if not path.is_file():
            failed += 1
            _append_jsonl(
                _base(run_dir, s.private) / "failures.jsonl",
                [{"video": name, "category": s.category, "error": "video not found"}],
            )
            log(f"[{i}/{len(samples)}] SKIPPED: {name} not found")
            continue
        try:
            got = runner.run(path, s.exercise, compare=compare, lang=lang)
        except (GCError, httpx.HTTPError, KeyError, ValueError) as e:
            failed += 1
            _append_jsonl(
                _base(run_dir, s.private) / "failures.jsonl",
                [
                    {
                        "video": name,
                        "category": s.category,
                        "error": f"{type(e).__name__}: {e}",
                        "codes": list(getattr(e, "codes", [])),
                    }
                ],
            )
            log(f"[{i}/{len(samples)}] FAILED: {name}: {type(e).__name__}")
            continue
        folder = save_session(run_dir, s, got)
        (private if s.private else public).append(folder.name)
        fake = fake_reasons(got["job"], got["report"])
        log(f"[{i}/{len(samples)}] ok: {name} → {folder.name}" + (f" FAKE: {fake}" if fake else ""))
    write_samples(run_dir / "samples.csv", [s for s in samples if not s.private], append=True)
    return {"public": public, "private": private, "failed": failed}


SECRET_FLAGS = ("--api",)  # 服務位址：可能是內網 IP 或通道網址，不寫進 repo


def _safe_value(flag: str | None, value: str) -> str:
    if flag in SECRET_FLAGS:
        return "<api>"
    if "://" in value:
        return "<url>"
    if "/" in value or "\\" in value:
        return Path(value.replace("\\", "/")).name  # 路徑只留檔名（機器上的資料夾名不進 repo）
    return value


def safe_argv(argv: Iterable[str]) -> list[str]:
    """寫進 meta.json 的指令：API 位址換成 <api>、網址換成 <url>、路徑只留檔名；--a=b 和 --a b 都管。"""
    out: list[str] = []
    prev: str | None = None
    for arg in argv:
        if arg.startswith("--") and "=" in arg:
            flag, value = arg.split("=", 1)
            out.append(f"{flag}={_safe_value(flag, value)}")
            prev = None
        elif arg.startswith("--"):
            out.append(arg)
            prev = arg
        else:
            out.append(_safe_value(prev, arg))
            prev = None
    return out


def write_meta(run_dir: Path, **extra: Any) -> None:
    """第一次跑寫整份；同一輪再跑一批（例：Boss 的影片分開跑）只接在 passes 後面，不蓋掉第一批。"""
    entry = {
        "date_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": git_commit(),
        "command": " ".join(["python", *safe_argv(sys.argv)]),
        **extra,
    }
    meta = read_meta(run_dir)
    if meta:
        meta.setdefault("passes", []).append(entry)
    else:
        meta = {"run_id": run_dir.name, **entry, "passes": []}
    _dump(run_dir / "meta.json", meta)


@dataclass
class Record:
    """raw/ 裡的一場。"""

    session_id: str
    sample: Sample
    job: dict
    session: dict
    report: dict
    private: bool

    @property
    def fake(self) -> list[str]:
        return fake_reasons(self.job, self.report)


def _load(folder: Path, private: bool) -> Record:
    def read(name: str) -> dict:
        p = folder / f"{name}.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}

    return Record(
        session_id=folder.name,
        sample=Sample(**{k: str(v) for k, v in read("sample").items() if k in SAMPLE_FIELDS}),
        job=read("job"),
        session=read("session"),
        report=read("report"),
        private=private,
    )


def load_records(run_dir: Path) -> list[Record]:
    """公開的在前，Boss 的（private/）在後；各自照 session_id 排。"""
    out = []
    for private in (False, True):
        root = _base(run_dir, private) / "sessions"
        if root.is_dir():
            out += [_load(d, private) for d in sorted(root.iterdir()) if d.is_dir()]
    return out


def find_run(raw_dir: Path, run_id: str | None) -> Path:
    if run_id:
        p = Path(raw_dir) / run_id
        if not (p / "sessions").is_dir() and not (p / "private" / "sessions").is_dir():
            raise GCError(f"{p} 沒有 sessions/；先不加 --from-cache 跑一次")
        return p
    runs = sorted(
        d
        for d in Path(raw_dir).glob("*")
        if d.is_dir() and ((d / "sessions").is_dir() or (d / "private" / "sessions").is_dir())
    )
    if not runs:
        raise GCError(f"{raw_dir} 沒有任何一輪的資料；先不加 --from-cache 跑一次")
    return runs[-1]


def read_meta(run_dir: Path) -> dict:
    p = run_dir / "meta.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


# ---- 結果頁 -----------------------------------------------------------------------------------


def update_between(path: Path, begin: str, end: str, block: str) -> None:
    """把 RESULT.md 兩個標記之間換成 block；標記不見 ⇒ GCError（不默默蓋掉手寫的段落）。"""
    text = path.read_text(encoding="utf-8")
    i, j = text.find(begin), text.find(end)
    if i < 0 or j < 0 or j < i:
        raise GCError(f"{path} 找不到標記 {begin!r} … {end!r}")
    path.write_text(text[: i + len(begin)] + "\n" + block.rstrip() + "\n" + text[j:], "utf-8")


def pct(num: int, den: int) -> str:
    return "TBD (n=0)" if den == 0 else f"{100 * num / den:.1f}% ({num}/{den})"


def md_table(head: list[str], rows: list[list[Any]]) -> str:
    def cell(v: Any) -> str:
        return str(v).replace("|", "\\|").replace("\n", " ")

    lines = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    lines += ["| " + " | ".join(cell(v) for v in r) + " |" for r in rows]
    return "\n".join(lines)
