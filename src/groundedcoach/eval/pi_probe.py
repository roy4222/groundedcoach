"""Pi 量測小工具（brief §6、AC-47／48）：vcgencmd 溫度與節流旗標、bench CSV 一列。

沒有 vcgencmd（Mac／桌機）時 read_* 回 None，CLI 印 TBD（D10：沒量到不捏造）。
用法：python -m groundedcoach.eval.pi_probe temp | throttled | header | row ...
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

BENCH_FIELDS = [
    "video",
    "e2e_fps",
    "pose_ms_p50",
    "pose_ms_p95",
    "temp_before",
    "temp_after",
    "throttled",
    "spinning",
]
TBD = "TBD"

_TEMP_RE = re.compile(r"temp=(-?\d+(?:\.\d+)?)")
_THROTTLED_RE = re.compile(r"throttled=(0x[0-9a-fA-F]+)")


def parse_temp(text: str) -> float | None:
    """`temp=55.4'C` → 55.4。"""
    m = _TEMP_RE.search(text)
    return float(m.group(1)) if m else None


def parse_throttled(text: str) -> str | None:
    """`throttled=0x0` → `0x0`。"""
    m = _THROTTLED_RE.search(text)
    return m.group(1) if m else None


def _vcgencmd(*args: str) -> str | None:
    exe = shutil.which("vcgencmd")
    if exe is None:
        return None
    try:
        r = subprocess.run([exe, *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def raw_output(which: str) -> str | None:
    """vcgencmd 原始 stdout（去尾端換行）；`temp` 或 `throttled`。"""
    out = _vcgencmd("measure_temp" if which == "temp" else "get_throttled")
    return out.strip() if out else None


def read_temp() -> float | None:
    out = _vcgencmd("measure_temp")
    return parse_temp(out) if out else None


def read_throttled() -> str | None:
    out = _vcgencmd("get_throttled")
    return parse_throttled(out) if out else None


def bench_row(
    video: str,
    session: dict,
    temp_before: float | None,
    temp_after: float | None,
    throttled: str | None,
    spinning: int = 0,
) -> dict[str, str]:
    perf = session.get("perf", {})

    def f(v) -> str:
        return TBD if v is None else str(v)

    return {
        "video": video,
        "e2e_fps": f(perf.get("e2e_fps")),
        "pose_ms_p50": f(perf.get("pose_ms_p50")),
        "pose_ms_p95": f(perf.get("pose_ms_p95")),
        "temp_before": f(temp_before),
        "temp_after": f(temp_after),
        "throttled": f(throttled),
        "spinning": str(spinning),
    }


def _csv_line(values: list[str]) -> str:
    return ",".join(values)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("temp")
    sub.add_parser("throttled")
    sub.add_parser("header")
    rw = sub.add_parser("raw")
    rw.add_argument("which", choices=["temp", "throttled"])
    r = sub.add_parser("row")
    r.add_argument("--video", required=True)
    r.add_argument("--session", required=True, help="session JSON path")
    r.add_argument("--temp-before", default=TBD)
    r.add_argument("--temp-after", default=TBD)
    r.add_argument("--throttled", default=TBD)
    r.add_argument("--spinning", type=int, default=0)
    a = ap.parse_args(argv)

    if a.cmd == "temp":
        t = read_temp()
        print(TBD if t is None else t)
    elif a.cmd == "throttled":
        t = read_throttled()
        print(TBD if t is None else t)
    elif a.cmd == "raw":
        t = raw_output(a.which)
        print(TBD if t is None else t)
    elif a.cmd == "header":
        print(_csv_line(BENCH_FIELDS))
    else:
        session = json.loads(Path(a.session).read_text(encoding="utf-8"))
        row = bench_row(a.video, session, None, None, None, a.spinning)
        row["temp_before"], row["temp_after"], row["throttled"] = (
            a.temp_before,
            a.temp_after,
            a.throttled,
        )
        print(_csv_line([row[k] for k in BENCH_FIELDS]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
