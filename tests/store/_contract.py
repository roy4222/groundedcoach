"""D5a 測試共用：合約資料夾、示範資料、跑子程序的小工具。

contracts_copy(dst)：複製 repo 的 contracts/（schema、fixtures、mcp、README），真的合約沒有的檔
才從 _provisional_contract/ 補（C1c 合併前的 UserProfile）。測試把 GC_CONTRACTS_DIR 指到這份。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from groundedcoach.config import REPO_ROOT

PROVISIONAL = Path(__file__).parent / "_provisional_contract"
REAL = REPO_ROOT / "contracts"
FIXTURES = REPO_ROOT / "tests" / "fixtures"
MIDTERM_SESSION_ID = "sample-bicep-0001"  # tests/fixtures/mcp/runs/sessions/ 的期中範例


def contracts_copy(dst: Path) -> Path:
    shutil.copytree(REAL, dst, ignore=shutil.ignore_patterns("node_modules", "*.ts", "tests"))
    if (REAL / "schema" / "user_profile.schema.json").is_file():
        return dst  # C1c 已合併：範例檔也以真的為準，不混臨時的
    for src in sorted(PROVISIONAL.rglob("*.json")):
        target = dst / src.relative_to(PROVISIONAL)
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
    return dst


def profile_example(name: str, contracts_dir: Path) -> dict:
    """合約的背景範例檔（fixtures/user_profile/<name>.json）。"""
    path = contracts_dir / "fixtures" / "user_profile" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def default_profile_example(contracts_dir: Path) -> dict:
    """合約裡 is_default 是 true 的那份範例（沒填背景的預設）。"""
    for path in sorted((contracts_dir / "fixtures" / "user_profile").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("is_default") is True:
            return data
    raise AssertionError("合約的 fixtures/user_profile/ 沒有 is_default: true 的範例")


def env_for(data_dir: Path, runs_dir: Path, contracts_dir: Path, **extra: str) -> dict[str, str]:
    """子程序用的環境變數：資料、分析輸出、合約都指到暫存資料夾；不讀 repo 的 .env。"""
    return {
        **os.environ,
        "GC_DATA_DIR": str(data_dir),
        "GC_RUNS_DIR": str(runs_dir),
        "GC_CONTRACTS_DIR": str(contracts_dir),
        "GC_ENV_FILE": os.devnull,
        **extra,
    }


def runs_with_midterm_session(runs_dir: Path) -> Path:
    """runs/sessions/ 放期中的範例 session（內容同 tests/fixtures/session_sample.json）。"""
    (runs_dir / "sessions").mkdir(parents=True, exist_ok=True)
    src = FIXTURES / "mcp" / "runs" / "sessions" / f"{MIDTERM_SESSION_ID}.json"
    shutil.copy2(src, runs_dir / "sessions" / src.name)
    return runs_dir


def sha256_json(obj) -> str:
    """內容的 sha256（鍵排序、不轉義），比對存進去和拿回來是不是同一份。"""
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def all_files(root: Path) -> list[str]:
    """root 底下所有檔（相對路徑），確認被擋的輸入沒有寫檔。"""
    if not root.exists():
        return []
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def sample_report(user_id: str, session_id: str, *, flagged: tuple[str, ...] = ()) -> dict:
    """形狀照合約 C1 步驟 2 的 Report（合成數值）；flagged 的規則在第 1 下標 fix。"""
    checks = [
        {"check_id": f"r1:{rule}", "rep": 1, "rule_id": rule, "outcome": "fix"} for rule in flagged
    ]
    return {
        "summary": "6 reps counted; elbows stayed close to the body.",
        "claims": [],
        "cannot_judge": [],
        "next_set_tip": "Keep the same tempo on the next set.",
        "lang": "en",
        "schema_version": "1.0.0",
        "session_id": session_id,
        "user_id": user_id,
        "exercise": "bicep_curl",
        "trace": {"job_id": "job_example", "total_ms": 1234, "stages": []},
        "system1": None,
        "removed": [],
        "omitted": [],
        "errors": [],
        "meta": {
            "source": "fixture",
            "verified_by": "rules",
            "prompt_ref": None,
            "llm_fallback": False,
        },
        "policy": {"level": "beginner", "max_to_fix": 2},
        "sections": {"overview": None, "to_fix": [], "did_well": None, "next_set": None},
        "reps": [
            {
                "rep": i,
                "status": "fix" if (i == 1 and flagged) else "ok",
                "n_issues": 0,
                "checks": checks if i == 1 else [],
            }
            for i in range(1, 7)
        ],
    }
