"""mock 資料產生器（ROY-667 D5b1）：同一個 seed 輸出一樣、每份都合合約且標 mock、錯誤分布像真的。"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from groundedcoach import contracts
from groundedcoach.config import REPO_ROOT
from groundedcoach.counting import rep_metrics, set_metrics
from groundedcoach.schema.profile import DEMO_USER_IDS
from groundedcoach.store import mockgen
from groundedcoach.store.profiles import ProfileStore
from groundedcoach.store.sessions import SessionStore
from groundedcoach.store.settings import StoreSettings
from groundedcoach.store.weekly import session_weekly_stats
from tests.store._contract import all_files
from tests.store.test_weekly import history_rule_problems, weekly_rule_problems

END = date(2026, 12, 13)  # 固定最後一天：測試不隨今天變
ARGS = ["--users", "3", "--weeks", "4", "--end", END.isoformat()]


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "groundedcoach.store.mockgen", *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=120,
    )


def _file_hashes(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture(scope="module")
def generated(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("mock") / "out"
    mockgen.generate(out, users=3, weeks=4, seed=7, end=END)
    return out


def _settings(out: Path) -> StoreSettings:
    return StoreSettings(data_dir=out, runs_dir=out)


def test_same_seed_same_bytes_and_other_seed_differs(tmp_path):
    """驗收 1：結束碼 0；同一個 seed 跑兩次，每個輸出檔的 sha256 都一樣。"""
    a = _run(*ARGS, "--seed", "7", "--out", str(tmp_path / "a"))
    b = _run(*ARGS, "--seed", "7", "--out", str(tmp_path / "b"))
    c = _run(*ARGS, "--seed", "8", "--out", str(tmp_path / "c"))
    assert (a.returncode, b.returncode, c.returncode) == (0, 0, 0), a.stderr + b.stderr + c.stderr
    ha, hb = _file_hashes(tmp_path / "a"), _file_hashes(tmp_path / "b")
    assert len(ha) > 100 and ha == hb
    assert a.stdout.splitlines()[-1] == b.stdout.splitlines()[-1]  # 印出的 tree sha256 也一樣
    assert a.stdout.splitlines()[-1] == f"tree sha256: {mockgen.tree_sha256(tmp_path / 'a')}"
    assert _file_hashes(tmp_path / "c") != ha  # 種子真的有用，不是寫死的一份


def test_every_session_and_report_passes_the_contract_and_says_mock(generated):
    """驗收 2：每份 session、報告各自合合約；每份都標 mock。"""
    sessions = sorted((generated / "sessions").glob("*.json"))
    reports = sorted(generated.glob("users/*/reports/*.json"))
    assert len(sessions) == len(reports) > 0
    for path in sessions:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert contracts.validate("session", data) == [], path.name
        assert data["source"]["type"] == "mock", path.name
        assert path.stem.startswith("mock-")
    for path in reports:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert contracts.validate("report", data) == [], path.name
        assert data["meta"]["source"] == "mock", path.name
        assert "mock" in data["summary"]


def test_seeds_are_the_contract_demo_users(generated):
    """種子 3 份＝合約 fixtures/user_profile/ 的 3 位示範使用者；產生後 D5a 讀得到同一份背景。"""
    seeds = sorted(p.stem for p in mockgen.SEED_DIR.glob("*.json"))
    assert seeds == sorted(DEMO_USER_IDS)
    for user_id in DEMO_USER_IDS:
        contract = REPO_ROOT / "contracts" / "fixtures" / "user_profile" / f"{user_id}.json"
        seed = mockgen.load_seed(user_id)
        assert seed == json.loads(contract.read_text(encoding="utf-8"))
        assert ProfileStore(_settings(generated)).get(user_id) == seed


def test_history_and_weekly_from_mock_data_pass_the_contract(generated):
    store = SessionStore(_settings(generated))
    for user_id in DEMO_USER_IDS:
        history = {"user_id": user_id, **store.list_sessions(user_id, 200)}
        assert contracts.validate("history", history) == []
        assert history_rule_problems(history) == []
        assert history["sessions"] and all(s["report_available"] for s in history["sessions"])
        weekly = session_weekly_stats(user_id, 4, today=END, settings=_settings(generated))
        assert contracts.validate("weekly_stats", weekly) == []
        assert weekly_rule_problems(weekly) == []
        assert [w["week_start"] for w in weekly["weeks"]] == [
            "2026-11-16",
            "2026-11-23",
            "2026-11-30",
            "2026-12-07",
        ]
        assert all(w["sets"] >= w["sessions"] >= 1 for w in weekly["weeks"])  # 每週至少練 1 天


def _zod_ready() -> bool:
    """跑得動合約的 Zod：node 22.18 以上（直接跑 .ts）且裝過 npm --prefix contracts ci。"""
    node = shutil.which("node")
    if not node or not (REPO_ROOT / "contracts" / "node_modules" / "zod").is_dir():
        return False
    out = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    major, minor = (int(x) for x in out.strip().lstrip("v").split(".")[:2])
    return (major, minor) >= (22, 18)


@pytest.mark.skipif(not _zod_ready(), reason="沒有 node 22.18+ 或沒跑 npm --prefix contracts ci")
def test_zod_cross_field_rules_on_a_sample(generated, tmp_path):
    """JSON Schema 驗不到的跨欄位規則（例：summary 下數和 reps 對得上、check_id 在清單裡）用 Zod 驗：
    每位使用者最新一組的 session 與報告，加上紀錄與每週彙總。"""
    settings = _settings(generated)
    store = SessionStore(settings)
    files = []
    for u in DEMO_USER_IDS:
        sid = store.list_sessions(u, 1)["sessions"][0]["session_id"]
        files += [
            ("session", generated / "sessions" / f"{sid}.json"),
            ("report", generated / "users" / u / "reports" / f"{sid}.json"),
        ]
        bodies = {
            "history": {"user_id": u, **store.list_sessions(u, 200)},
            "weekly_stats": session_weekly_stats(u, 4, today=END, settings=settings),
        }
        for name, body in bodies.items():
            path = tmp_path / f"{u}_{name}.json"
            path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
            files.append((name, path))
    for name, path in files:
        r = subprocess.run(
            ["node", "scripts/validate.ts", name, str(path)],
            cwd=REPO_ROOT / "contracts",
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert r.returncode == 0, r.stdout + r.stderr


def _errors_per_rep(week: dict) -> float:
    return sum(e["count"] for e in week["top_errors"]) / week["reps"]


def test_error_pattern_looks_real_novice_many_and_falling(generated):
    """新手錯多、逐週變少；老手錯少（比的是每下的錯誤數，不是總數：老手練得多）。"""
    settings = _settings(generated)
    weeks = {
        u: session_weekly_stats(u, 4, today=END, settings=settings)["weeks"] for u in DEMO_USER_IDS
    }
    novice = [_errors_per_rep(w) for w in weeks["demo_novice"]]
    advanced = [_errors_per_rep(w) for w in weeks["demo_advanced"]]
    assert novice[0] > novice[-1]
    assert sum(novice[:2]) > sum(novice[2:])
    assert all(n > a for n, a in zip(novice, advanced, strict=True))
    # 頻率照背景：老手每週練的天數比新手多
    assert sum(w["sessions"] for w in weeks["demo_advanced"]) > sum(
        w["sessions"] for w in weeks["demo_novice"]
    )


def test_metrics_follow_d13_and_agree_with_the_rep_row(generated):
    """D13 的指標：鍵和 metrics_meta 照註冊表；和同一下的其他欄對得上；側拍沒有左右差。"""
    assert set(mockgen.MOCK_REP_METRICS) == {m.name for m in rep_metrics.registry()}
    assert set(mockgen.MOCK_SET_METRICS) == {m.name for m in set_metrics.registry()}
    for path in sorted((generated / "sessions").glob("*.json")):
        s = json.loads(path.read_text(encoding="utf-8"))
        meta = {m["key"]: m for m in s["metrics_meta"]}
        assert set(meta) == set(mockgen.MOCK_REP_METRICS) | set(mockgen.MOCK_SET_METRICS)
        assert meta["lr_diff_deg"]["null_reason"] == "view_not_front"
        for row in s["reps"]:
            m = row["metrics"]
            ecc = next(c["value"] for c in row["rule_checks"] if c["feature"] == "eccentric_sec")
            assert m["tempo_eccentric_sec"] == ecc  # 被標 eccentric_fast 的那下離心就是短
            assert (
                m["tempo_eccentric_sec"] + m["tempo_concentric_sec"] < row["t_end"] - row["t_start"]
            )
            assert m["rom_deg"] == round(row["max_elbow"] - row["min_elbow"], 1)
            assert m["lr_diff_deg"] is None
        assert s["reps"][0]["metrics"]["rom_pct_of_first"] == 100.0
        assert s["set_metrics"]["velocity_loss_pct"] > 0  # 速度在一組裡往下掉


def test_weekly_metrics_are_filled_from_mock_sessions(generated):
    """每週的 tempo_eccentric_sec 有值（D13 已合併）；左右差要正面拍，mock 是側拍所以是 null。"""
    for u in DEMO_USER_IDS:
        weeks = session_weekly_stats(u, 4, today=END, settings=_settings(generated))["weeks"]
        assert all(isinstance(w["metrics"]["tempo_eccentric_sec"], float) for w in weeks)
        assert all(w["metrics"]["lr_diff_deg"] is None for w in weeks)


def test_refuses_non_empty_folder_and_bad_counts(tmp_path):
    used = tmp_path / "used"
    used.mkdir()
    (used / "keep.txt").write_text("real data", encoding="utf-8")
    r = _run(*ARGS, "--seed", "7", "--out", str(used))
    assert r.returncode == 2 and "不是空資料夾" in r.stderr
    assert all_files(used) == ["keep.txt"]
    for bad in (["--users", "4"], ["--users", "0"], ["--weeks", "0"], ["--weeks", "53"]):
        out = tmp_path / f"out{'_'.join(bad)}"
        r = _run(*ARGS, *bad, "--seed", "7", "--out", str(out))
        assert r.returncode == 2, bad
        assert not out.exists()
