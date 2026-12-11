"""D1i 步驟 2（ROY-681）案例檔 docs/verification/cases/<案例>.md（英文）與寫入前的守門。

守門：任何一欄含主機絕對路徑、金鑰樣式或這台的真金鑰 ⇒ 拒寫（UnsafeContent），訊息只說是哪一欄、
哪一種，不印內容。案例檔與複製進 docs 的原始輸出都走這一道；之後再由 scripts/scan_public.sh 掃一次。
這裡只排版，不判斷重現與否（那在 eval/flaw_run.py）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from groundedcoach.errors import GCError

# 主機絕對路徑：macOS／Linux 家目錄、外接碟、暫存，以及 Windows 磁碟代號
HOST_PATH = re.compile(
    r"(?<![\w.~-])/(?:Users|home|Volumes|private/var|private/tmp|var/folders|mnt|media|root|tmp)/"
    r"|\b[A-Za-z]:\\"
)
KEY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("OpenRouter key", re.compile(r"sk-or-v1-[0-9A-Za-z]{16,}")),
    ("sk- style key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer token", re.compile(r"\bBearer\s+[A-Za-z0-9._-]{20,}")),
)


class UnsafeContent(GCError):
    """案例內容含主機路徑或金鑰樣式；訊息只帶欄位名。"""


def assert_publishable(fields: Mapping[str, str], secrets: Iterable[str | None] = ()) -> None:
    """每一欄都不能含主機絕對路徑、金鑰樣式或 secrets 裡的任一值；違反就丟 UnsafeContent。"""
    keys = [s for s in secrets if s]
    for name, value in fields.items():
        text = "" if value is None else str(value)
        if any(k in text for k in keys):
            raise UnsafeContent(f"refusing to write: field {name!r} contains the API key")
        if HOST_PATH.search(text):
            raise UnsafeContent(f"refusing to write: field {name!r} contains an absolute host path")
        for label, pat in KEY_PATTERNS:
            if pat.search(text):
                raise UnsafeContent(f"refusing to write: field {name!r} looks like a {label}")


@dataclass
class RunView:
    """一次重跑（attempt）要上案例檔的內容。"""

    n: int
    reproduced: bool
    session_id: str
    job_id: str
    before: str  # 修前原文（逐字）
    before_source: str  # 例：System 1 (report system1.text)
    blocked: list[dict] = field(default_factory=list)  # {sentence, check, reason_code, status}
    system2: list[dict] = field(default_factory=list)  # {id, section, status, reason_code, text}
    llm: list[str] = field(default_factory=list)  # "role: model @ provider (fallback from x)"
    judge: list[str] = field(default_factory=list)  # "provider/model"
    raw_dir: str = ""  # 相對 repo 根
    note: str = ""
    error: str = ""


@dataclass
class CaseView:
    case_id: str
    title: str
    category: str
    midterm: str
    checks: tuple[str, ...]
    reasons: tuple[str, ...]
    fake: bool
    runs: list[RunView]
    commit: str
    date: str
    machine: str
    rerun: str  # 一行重跑指令（相對 repo 根）
    needs: str = ""  # 重跑要先設的環境
    credit: str = ""  # 輸入影片的出處與授權（CC BY 要附）

    @property
    def n_reproduced(self) -> int:
        return sum(r.reproduced for r in self.runs)

    @property
    def counted(self) -> bool:
        """算進「至少 3 個」：真跑、至少 3 次、重現至少 2 次。"""
        return not self.fake and len(self.runs) >= 3 and self.n_reproduced >= 2


def _cell(text: object) -> str:
    s = "" if text is None else str(text)
    return s.replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def _fence(text: str) -> str:
    fence = "~~~~" if "```" in text else "```"
    return f"{fence}text\n{text}\n{fence}"


def render_case(v: CaseView) -> str:
    total = len(v.runs)
    mode = "FAKE (flow check only, not evidence)" if v.fake else "real models"
    counted = "yes" if v.counted else "no (needs a real run with at least 2 of 3 reproduced)"
    reasons = ", ".join(v.reasons) if v.reasons else "any"
    out = [
        f"# {v.case_id}: {v.title}",
        "",
        "| Item | Value |",
        "|---|---|",
        f"| Category | {v.category} |",
        f"| Midterm case | {_cell(v.midterm) or 'none (new case)'} |",
        f"| Input clip (source, license) | {_cell(v.credit) or 'TBD'} |",
        f"| Blocking check | {', '.join(v.checks)} (reason codes: {reasons}) |",
        f"| Reproduced | {v.n_reproduced} / {total} runs |",
        f"| Counts toward the 3-case minimum | {counted} |",
        f"| Mode | {mode} |",
        "",
        "## Before: what the unchecked output said (verbatim)",
        "",
    ]
    for r in v.runs:
        out.append(f"Run {r.n}: {_cell(r.before_source)}")
        out.append("")
        out.append(_fence(r.before) if r.before else "(no text: see the error below)")
        out.append("")
    out += [
        "## Blocked by",
        "",
        "| Run | Sentence | Check | Reason code | Status after check |",
        "|---|---|---|---|---|",
    ]
    any_block = False
    for r in v.runs:
        for b in r.blocked:
            any_block = True
            out.append(
                f"| {r.n} | {_cell(b.get('sentence'))} | {_cell(b.get('check'))} "
                f"| {_cell(b.get('reason_code'))} | {_cell(b.get('status'))} |"
            )
    if not any_block:
        out.append("| - | nothing matched this case | - | - | - |")
    out += ["", "## After: System 2 output", ""]
    for r in v.runs:
        out.append(f"Run {r.n} (session `{_cell(r.session_id)}`)")
        out.append("")
        if r.system2:
            out += ["| Sentence | Section | Status | Reason code | Text |", "|---|---|---|---|---|"]
            for s in r.system2:
                out.append(
                    f"| {_cell(s.get('id'))} | {_cell(s.get('section'))} | {_cell(s.get('status'))} "
                    f"| {_cell(s.get('reason_code'))} | {_cell(s.get('text'))} |"
                )
        else:
            out.append("(no System 2 sentences in this run)")
        out.append("")
    out += [
        "## Provenance",
        "",
        "| Run | session_id | job_id | LLM calls (role: model @ provider) | Decision models | Note |",
        "|---|---|---|---|---|---|",
    ]
    for r in v.runs:
        note = "; ".join(x for x in (r.note, r.error and f"error: {r.error}") if x)
        out.append(
            f"| {r.n} | {_cell(r.session_id)} | {_cell(r.job_id)} | {_cell('; '.join(r.llm)) or '-'} "
            f"| {_cell(', '.join(r.judge)) or '-'} | {_cell(note) or '-'} |"
        )
    out += [
        "",
        f"Commit `{_cell(v.commit)}`, date {_cell(v.date)}, machine {_cell(v.machine)}.",
        "",
        "## Rerun",
        "",
        "Run from the repository root:",
        "",
        f"```sh\n{v.rerun}\n```",
    ]
    if v.needs:
        out += ["", v.needs]
    out += ["", "## Raw outputs", ""]
    for r in v.runs:
        out.append(f"- Run {r.n}: `{_cell(r.raw_dir) or '-'}`")
    return "\n".join(out) + "\n"


def case_fields(v: CaseView) -> dict[str, str]:
    """守門要看的每一欄（欄位名會出現在拒寫訊息裡）。"""
    fields: dict[str, str] = {
        "title": v.title,
        "midterm": v.midterm,
        "commit": v.commit,
        "date": v.date,
        "machine": v.machine,
        "rerun": v.rerun,
        "needs": v.needs,
        "credit": v.credit,
    }
    for r in v.runs:
        p = f"run{r.n}."
        fields.update(
            {
                p + "before": r.before,
                p + "before_source": r.before_source,
                p + "session_id": r.session_id,
                p + "job_id": r.job_id,
                p + "blocked": repr(r.blocked),
                p + "system2": repr(r.system2),
                p + "llm": "; ".join(r.llm),
                p + "judge": ", ".join(r.judge),
                p + "raw_dir": r.raw_dir,
                p + "note": r.note,
                p + "error": r.error,
            }
        )
    return fields


def write_case(path: Path, v: CaseView, secrets: Iterable[str | None] = ()) -> Path:
    """先守門再寫；被擋就丟 UnsafeContent，檔案不動。"""
    assert_publishable(case_fields(v), secrets)
    text = render_case(v)
    assert_publishable({"rendered": text}, secrets)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
