"""X1a：三家決策模型的連線測試（OpenRouter Decisions API）。一個指令重跑，結果表跟著更新。

用法、輸出格式、怎麼算過：見同資料夾 README.md。
金鑰只從環境檔載入成 OPENROUTER_API_KEY，只放進 Authorization 標頭；不印、不寫進任何檔。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import cv2
import httpx
import numpy as np
from dotenv import dotenv_values

HERE = Path(__file__).resolve().parent
API_URL = "https://openrouter.ai/api/alpha/decisions"
MODELS = ("typesafe/jev-1.14", "cloudflare/clef-flash", "google/gemini-decision-1")
HOME_ENV_FILE = "~/.config/groundedcoach/.env"  # 找金鑰的最後一站（Mac mini 放這裡）
RESULT_MARKER = "<!-- X1a: run.py inserts new rows above this line; do not delete it -->"
TIMEOUT_S = 60.0
MIN_SIDE, MAX_SIDE = 256, 1568  # Jev：每邊 256–1,568 px，太小回 400、太大回 413
MAX_IMAGE_BYTES = 300_000  # Clef-flash：編碼前超過約 300 KB 回 413
MAGIC = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"))  # Jev 只收這兩種

# 題目和 12/10 那次一字不差，前後量測才比得起來。這裡不比準確度（那是 X1b）。
STATE_TEXT = (
    "A single video frame of a person doing a standing dumbbell bicep curl,"
    " side or three-quarter view."
)
QUESTIONS = {
    "arm_visible": {
        "type": "noul",
        "instructions": "Is the working arm (shoulder, elbow and wrist) fully visible in the frame?",
    },
    "upper_arm_swing": {
        "type": "choice",
        "instructions": "Is the upper arm swinging forward away from the torso?",
        "criteria": {
            "none": "Upper arm stays close to the torso",
            "slight": "Upper arm moves forward a little",
            "large": "Upper arm clearly swings forward",
            "unclear": "Cannot tell from this frame",
        },
    },
    "torso_lean_back": {
        "type": "noul",
        "instructions": "Is the torso clearly leaning backward to help lift the weight?",
    },
    "form_score": {
        "type": "score",
        "instructions": "Overall how standard is the curl form in this frame?",
        "criteria": ["poor", "acceptable", "standard"],
    },
}


class UsageError(Exception):
    """參數、圖片、結果檔或金鑰有問題：還沒打 API 就停，結束碼 2。"""


@dataclass
class Call:
    run: int
    model: str
    status: int
    wall_s: float
    answers: int
    input_tokens: int | None
    cost_usd: float | None
    provider: str | None
    raw: str  # 相對於 RESULT.md 所在資料夾

    @property
    def ok(self) -> bool:
        return self.status == 200 and self.answers == len(QUESTIONS)

    def line(self) -> str:
        return (
            f"run={self.run} model={self.model} status={self.status} wall_s={self.wall_s:.3f}"
            f" answers={self.answers}/{len(QUESTIONS)} input_tokens={self.input_tokens}"
            f" cost_usd={usd(self.cost_usd)} raw={self.raw} provider={self.provider}"
        )


def usd(x: float | None) -> str:
    return "—" if x is None else f"{x:.8f}"


def load_api_key(env_file: str | None) -> str:
    """環境變數有非空值就用；否則從環境檔只取 OPENROUTER_API_KEY（其他變數不帶進來）。

    給了 --env-file 就只看那個檔；沒給就依序找 GC_ENV_FILE → ./.env → HOME_ENV_FILE。
    """
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if key:
        return key
    if env_file and not Path(env_file).expanduser().is_file():
        raise UsageError("--env-file 指到的檔不存在")
    candidates = [env_file] if env_file else [os.environ.get("GC_ENV_FILE"), ".env", HOME_ENV_FILE]
    for c in candidates:
        if c and Path(c).expanduser().is_file():
            key = (dotenv_values(Path(c).expanduser()).get("OPENROUTER_API_KEY") or "").strip()
            if key:
                return key
    raise UsageError("找不到 OPENROUTER_API_KEY：用 --env-file 或 GC_ENV_FILE 指到環境檔")


def load_image(path: Path) -> tuple[bytes, str, int, int]:
    """格式看檔頭，不看副檔名。"""
    if not path.is_file():
        raise UsageError(f"找不到圖片：{path.name}")
    data = path.read_bytes()
    mime = next((m for magic, m in MAGIC if data.startswith(magic)), None)
    if mime is None:
        raise UsageError("圖片要是 JPEG 或 PNG（Jev 只收這兩種）")
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise UsageError(f"圖片讀不出來：{path.name}")
    h, w = img.shape[:2]
    if min(w, h) < MIN_SIDE or max(w, h) > MAX_SIDE:
        raise UsageError(f"圖片 {w}×{h}：每邊要在 {MIN_SIDE}–{MAX_SIDE} px（Jev 的限制）")
    if len(data) > MAX_IMAGE_BYTES:
        raise UsageError(f"圖片 {len(data)} bytes：要小於 {MAX_IMAGE_BYTES}（Clef-flash 的限制）")
    return data, mime, w, h


def build_body(model: str, data_url: str) -> dict:
    """圖片放在最上層 state 陣列；最上層 images 欄位會被 400 拒絕。"""
    image_part = {"type": "image_url", "image_url": {"url": data_url}}
    return {"model": model, "state": [STATE_TEXT, image_part], "questions": QUESTIONS}


def post_once(
    body: dict, key: str, transport: httpx.BaseTransport | None
) -> tuple[int, float, str]:
    """每次新開連線（含 TLS 握手），和 12/10 的量法一樣。網路錯誤或逾時回 status=-1。"""
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    with httpx.Client(transport=transport, timeout=TIMEOUT_S) as client:
        t0 = time.perf_counter()
        try:
            r = client.post(API_URL, json=body, headers=headers)
            status, text = r.status_code, r.text
        except httpx.HTTPError as e:
            status, text = -1, json.dumps({"error": type(e).__name__})
        return status, time.perf_counter() - t0, text


def _dict(x: object) -> dict:
    return x if isinstance(x, dict) else {}


def to_call(run: int, model: str, status: int, wall_s: float, text: str, raw: str) -> Call:
    try:
        d = _dict(json.loads(text))
    except ValueError:
        d = {}
    usage, answers = _dict(d.get("usage")), _dict(d.get("answers"))
    cost = usage.get("cost")
    return Call(
        run=run,
        model=model,
        status=status,
        wall_s=wall_s,
        answers=sum(q in answers for q in QUESTIONS),
        input_tokens=tokens if isinstance(tokens := usage.get("input_tokens"), int) else None,
        cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
        provider=prov if isinstance(prov := d.get("provider"), str) else None,
        raw=raw,
    )


def _same_or_list(values: list, fmt) -> str:
    return fmt(values[0]) if len(set(values)) == 1 else ", ".join(fmt(v) for v in values)


def summary_rows(calls: list[Call], label: str, raw_dir: str) -> list[str]:
    """每家一列：成功次數、各次耗時、中位數、輸入 token、每次費用、小計、供應商。"""
    rows = []
    for model in dict.fromkeys(c.model for c in calls):
        cs = [c for c in calls if c.model == model]
        walls = [c.wall_s for c in cs]
        providers = Counter(c.provider or "—" for c in cs)
        cells = [
            label,
            model,
            f"{sum(c.ok for c in cs)}/{len(cs)}",
            ", ".join(f"{w:.2f}" for w in walls),
            f"{statistics.median(walls):.2f}",
            _same_or_list([c.input_tokens for c in cs], str),
            _same_or_list([c.cost_usd for c in cs], usd),
            usd(sum(c.cost_usd or 0.0 for c in cs)),
            ", ".join(f"{p}×{n}" for p, n in providers.most_common()),
            f"`{raw_dir}/`",
        ]
        rows.append("| " + " | ".join(cells) + " |")
    return rows


def new_run_dir(base: Path) -> Path:
    """建 raw/<開始時間>/；同一秒已有就加 -2、-3…，不覆蓋舊的。"""
    for n in range(1, 100):
        d = base if n == 1 else base.with_name(f"{base.name}-{n}")
        try:
            d.mkdir(parents=True)
            return d
        except FileExistsError:
            continue
    raise UsageError(f"{base.name} 開頭的資料夾太多了")


def git_commit() -> str:
    def git(*args: str) -> str:
        r = subprocess.run(["git", "-C", str(HERE), *args], capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else ""

    sha = git("rev-parse", "--short", "HEAD") or "unknown"
    return sha + ("-dirty" if git("status", "--porcelain", "--", str(HERE / "run.py")) else "")


def machine_label() -> str:
    if os.environ.get("GC_MACHINE_LABEL"):
        return os.environ["GC_MACHINE_LABEL"]
    if sys.platform == "darwin":
        r = subprocess.run(["sysctl", "-n", "hw.model"], capture_output=True, text=True)
        return f"{r.stdout.strip()} macOS {platform.mac_ver()[0]} {platform.machine()}".strip()
    return f"{platform.system()} {platform.release()} {platform.machine()}"


def main(argv: list[str] | None = None, transport: httpx.BaseTransport | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--image", type=Path, required=True, help="CC BY 影格（JPEG／PNG）")
    ap.add_argument("--runs", type=int, default=5, help="每家打幾次（1–20，預設 5）")
    ap.add_argument("--models", default=",".join(MODELS), help="逗號分隔的 model id")
    ap.add_argument("--env-file", help="放 OPENROUTER_API_KEY 的環境檔（找法見 README）")
    ap.add_argument("--max-cost-usd", type=float, default=0.05, help="累計費用到這裡就停")
    ap.add_argument("--machine", help="結果表的機器欄（預設自動）")
    ap.add_argument("--raw-dir", type=Path, default=HERE / "raw")
    ap.add_argument("--result", type=Path, default=HERE / "RESULT.md")
    args = ap.parse_args(argv)
    models = list(dict.fromkeys(m.strip() for m in args.models.split(",") if m.strip()))
    try:
        if not 1 <= args.runs <= 20 or not models:
            raise UsageError("--runs 要在 1–20，--models 不能空")
        if not args.result.is_file() or RESULT_MARKER not in args.result.read_text("utf-8"):
            raise UsageError(f"{args.result.name} 不存在或少了插入標記那一行")
        image, mime, w, h = load_image(args.image)
        key = load_api_key(args.env_file)
    except UsageError as e:
        print(f"run.py: {e}", file=sys.stderr)
        return 2

    started = datetime.now().astimezone()
    out = new_run_dir(args.raw_dir / started.strftime("%Y%m%dT%H%M%S"))
    out_rel = Path(os.path.relpath(out, args.result.parent)).as_posix()
    machine, commit = args.machine or machine_label(), git_commit()
    sha = hashlib.sha256(image).hexdigest()
    print(
        f"X1a: image={args.image.name} {w}x{h} sha256={sha[:12]} machine={machine} commit={commit}"
    )
    data_url = f"data:{mime};base64,{base64.b64encode(image).decode()}"

    calls: list[Call] = []
    total, stopped, leaked, no_cost = 0.0, False, False, False
    for i in range(1, args.runs + 1):
        for model in models:
            if total >= args.max_cost_usd:
                stopped = True
                break
            status, wall_s, text = post_once(build_body(model, data_url), key, transport)
            if key in text:  # 不該發生；真的發生就遮掉，不寫進檔
                text, leaked = (
                    json.dumps({"error": "response contained the API key; redacted"}),
                    True,
                )
            raw = out / f"{model.replace('/', '_')}_{i}.json"
            raw.write_text(text, encoding="utf-8")
            call = to_call(i, model, status, wall_s, text, f"{out_rel}/{raw.name}")
            total += call.cost_usd or 0.0
            calls.append(call)
            print(call.line(), flush=True)
            if status == 200 and call.cost_usd is None:  # 花費算不出來，上限就擋不住：停
                stopped = no_cost = True
                break
        if stopped:
            break

    meta = {
        "started_at": started.isoformat(timespec="seconds"),
        "machine": machine,
        "commit": commit,
        "api_url": API_URL,
        "args": {"image": args.image.name, "runs": args.runs, "models": models},
        "image": {"sha256": sha, "width": w, "height": h, "bytes": len(image), "mime": mime},
        "connection": f"每次新開 httpx 連線（含 TLS 握手），逾時 {TIMEOUT_S:.0f} 秒",
        "state": STATE_TEXT,
        "questions": QUESTIONS,
        "calls": [asdict(c) | {"ok": c.ok} for c in calls],
        "total_cost_usd": total,
        "stopped_by_budget": stopped,
    }
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", "utf-8")
    if leaked:
        print("run.py: 回應裡出現金鑰（已遮蔽），不更新結果表", file=sys.stderr)
        return 3
    label = f"{started:%Y-%m-%d %H:%M} · {machine} · {commit}"
    text = args.result.read_text("utf-8")
    rows = "\n".join(summary_rows(calls, label, out_rel))
    args.result.write_text(text.replace(RESULT_MARKER, f"{rows}\n{RESULT_MARKER}", 1), "utf-8")

    n_ok, n_all = sum(c.ok for c in calls), args.runs * len(models)
    print(f"total_cost_usd={usd(total)} ok={n_ok}/{n_all} raw={out_rel}/ result={args.result.name}")
    if no_cost:
        print("run.py: 200 回應裡沒有 usage.cost，花費無法累計，後面的呼叫沒打", file=sys.stderr)
    elif stopped:
        print(f"run.py: 累計費用到上限 {args.max_cost_usd} 美元，後面的呼叫沒打", file=sys.stderr)
    passed = n_ok == n_all
    print(f"X1a: {'PASS' if passed else 'FAIL'}（{n_ok}/{n_all} 次 status=200 且 4 題都有答案）")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
