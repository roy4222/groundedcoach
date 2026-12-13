"""到期清理的指令（ROY-634 步驟 1，驗收 1、2、4）。

每個測試都先在暫存的 runs 目錄放好檔，再用子程序跑真的 `python -m groundedcoach.ingest.retention`，
清完比對前後的檔案清單：上傳檔、正規化檔、關鍵幀消失；工作狀態、報告、session 還在而且內容不變。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from groundedcoach.ingest import retention
from tests.ingest_retention._helpers import HOUR, add_job, set_age, snapshot, write

# ── 驗收 1：--dry-run 只列檔；實跑刪上傳、正規化、關鍵幀，報告與 session 留著 ──────────


def test_dry_run_lists_then_real_run_deletes_only_videos_and_keyframes(runs, cli):
    a = add_job(runs, "job-a", "sess-a", age_s=2 * HOUR)
    b = add_job(runs, "job-b", "sess-b", age_s=60)
    other = [write(runs / "notes.txt", "keep\n"), write(runs / "users/u1.json", "{}\n")]
    before = snapshot(runs)
    print("== 清理前 find runs -type f | sort", *before, sep="\n")  # pytest -s 看得到
    cleanable = sorted(a["cleanable"] + b["cleanable"])
    kept = sorted(a["kept"] + b["kept"] + [p.relative_to(runs).as_posix() for p in other])
    assert sorted(before) == sorted(cleanable + kept)

    dry = cli("--older-than", "0s", "--dry-run")
    print("== --older-than 0s --dry-run", dry.stdout + dry.stderr, sep="\n")
    assert dry.rc == 0, dry.stderr
    assert snapshot(runs) == before  # dry-run 一個檔都沒動
    listed_files = [ln for ln in dry.lines if not ln.endswith("/")]
    assert sorted(listed_files) == cleanable
    assert sorted(ln for ln in dry.lines if ln.endswith("/")) == [
        "keyframes/sess-a/",
        "keyframes/sess-b/",
        "uploads/job-a/",
        "uploads/job-b/",
    ]
    assert "dry-run" in dry.stderr

    real = cli("--older-than", "0s")
    assert real.rc == 0, real.stderr
    assert real.lines == dry.lines  # 實跑和 dry-run 列的是同一份清單
    after = snapshot(runs)
    print("== 清理後 find runs -type f | sort", *after, sep="\n")  # pytest -s 看得到
    assert sorted(after) == kept
    assert after == {k: before[k] for k in kept}  # 報告、session、工作狀態內容沒變
    # 上傳與關鍵幀的資料夾本身留著，裡面清空
    assert sorted(os.listdir(runs / "uploads")) == []
    assert sorted(os.listdir(runs / "keyframes")) == []


# ── 驗收 2：守門（先紅後綠）。不是 runs 目錄就結束碼 2，一個檔都不刪 ──────────────────


@pytest.fixture
def decoy(tmp_path: Path) -> Path:
    """runs 目錄以外、長得像 runs 的資料夾；守門沒擋的話，它的影片會被刪。"""
    d = tmp_path / "elsewhere"
    add_job(d, "job-x", "sess-x", age_s=2 * HOUR)
    return d


def _bad_roots(tmp_path: Path, runs: Path, decoy: Path) -> dict[str, tuple[str, dict[str, str]]]:
    link = tmp_path / "link-to-elsewhere"
    link.symlink_to(decoy, target_is_directory=True)
    return {
        "slash": ("/", {}),
        "parent_of_runs": (str(tmp_path), {}),
        "other_dir": (str(decoy), {}),
        "inside_runs": (str(runs / "uploads"), {}),
        "symlink_out": (str(link), {}),
        "dotdot_out": (f"{runs}/../elsewhere", {}),
        "runs_dir_is_slash": ("/", {"GC_RUNS_DIR": "/"}),
    }


@pytest.mark.parametrize(
    "case",
    [
        "slash",
        "parent_of_runs",
        "other_dir",
        "inside_runs",
        "symlink_out",
        "dotdot_out",
        "runs_dir_is_slash",
    ],
)
def test_root_outside_runs_dir_is_refused(case, tmp_path, runs, decoy, cli):
    add_job(runs, "job-a", "sess-a", age_s=2 * HOUR)
    before_runs, before_decoy = snapshot(runs), snapshot(decoy)
    root, env = _bad_roots(tmp_path, runs, decoy)[case]

    # 先 dry-run：守門沒擋的話在這裡就紅，不會真的去刪 / 底下的東西
    dry = cli("--older-than", "0s", "--dry-run", "--root", root, env=env)
    assert dry.rc == 2, f"dry-run 沒被擋：rc={dry.rc}\n{dry.stdout}{dry.stderr}"
    assert dry.stdout == ""

    real = cli("--older-than", "0s", "--root", root, env=env)
    assert real.rc == 2, f"實跑沒被擋：rc={real.rc}\n{real.stdout}{real.stderr}"
    assert real.stdout == ""
    assert "一個檔都不刪" in real.stderr
    assert snapshot(runs) == before_runs
    assert snapshot(decoy) == before_decoy


def test_root_pointing_at_runs_dir_runs(tmp_path, runs, decoy, cli):
    job = add_job(runs, "job-a", "sess-a", age_s=2 * HOUR)
    before_decoy = snapshot(decoy)
    for root in (str(runs), f"{tmp_path}/./runs", str(tmp_path / "elsewhere/../runs")):
        add_job(runs, "job-a", "sess-a", age_s=2 * HOUR)
        res = cli("--older-than", "1h", "--root", root)
        assert res.rc == 0, res.stderr
        assert sorted(snapshot(runs)) == sorted(job["kept"])
    assert snapshot(decoy) == before_decoy


def test_home_dir_is_refused_even_when_runs_dir_points_there(tmp_path, monkeypatch):
    home = tmp_path / "home"
    add_job(home, "job-a", "sess-a", age_s=2 * HOUR)
    before = snapshot(home)
    monkeypatch.setenv("HOME", str(home))
    with pytest.raises(retention.RetentionError, match="家目錄"):
        retention.sweep(home, retention.parse_duration("0s"), runs_dir=home)
    assert snapshot(home) == before


def test_missing_runs_dir_is_refused(tmp_path, cli):
    res = cli("--older-than", "0s", env={"GC_RUNS_DIR": str(tmp_path / "nope")})
    assert res.rc == 2
    assert "不存在" in res.stderr


# ── 驗收 4：預設期限 24 小時（改檔案時間）；GC_RETENTION_HOURS 會改期限 ─────────────


def test_default_is_24_hours(runs, cli):
    young = add_job(runs, "job-23h", "sess-23h", age_s=23 * HOUR)
    old = add_job(runs, "job-25h", "sess-25h", age_s=25 * HOUR)

    res = cli()  # 不帶任何參數，也沒設 GC_RETENTION_HOURS
    assert res.rc == 0, res.stderr
    assert sorted(ln for ln in res.lines if not ln.endswith("/")) == sorted(old["cleanable"])
    after = set(snapshot(runs))
    assert set(young["cleanable"]) <= after  # 23 小時前的還在
    assert not set(old["cleanable"]) & after  # 25 小時前的被清
    assert set(young["kept"] + old["kept"]) <= after  # 報告與 session 都在
    assert "86400s" in res.stderr


def test_retention_hours_env_changes_the_default(runs, cli):
    young = add_job(runs, "job-1h", "sess-1h", age_s=1 * HOUR)
    old = add_job(runs, "job-3h", "sess-3h", age_s=3 * HOUR)
    res = cli(env={"GC_RETENTION_HOURS": "2"})
    assert res.rc == 0, res.stderr
    after = set(snapshot(runs))
    assert set(young["cleanable"]) <= after
    assert not set(old["cleanable"]) & after


@pytest.mark.parametrize(
    ("args", "env"),
    [
        (("--older-than", "24"), {}),  # 沒有單位
        (("--older-than", "-1h"), {}),
        (("--older-than", "1w"), {}),
        (("--older-than", ""), {}),
        ((), {"GC_RETENTION_HOURS": "0"}),
        ((), {"GC_RETENTION_HOURS": "-3"}),
        ((), {"GC_RETENTION_HOURS": "nan"}),
        ((), {"GC_RETENTION_HOURS": "24h"}),
        # 超大期限：timedelta 放不下，以前印 traceback、結束碼 1（第 1 輪審查的建議修）
        (("--older-than", "99999999999d"), {}),
        (("--older-than", "1" + "0" * 400 + "s"), {}),  # float 變 inf
        ((), {"GC_RETENTION_HOURS": "1e300"}),
        ((), {"GC_RETENTION_HOURS": "1e20"}),
    ],
)
def test_bad_retention_values_exit_2_and_delete_nothing(args, env, runs, cli):
    add_job(runs, "job-a", "sess-a", age_s=30 * HOUR)
    before = snapshot(runs)
    res = cli(*args, env=env)
    assert res.rc == 2, res.stderr
    assert res.stdout == ""
    assert "Traceback" not in res.stderr
    assert snapshot(runs) == before


# ── 其他會刪錯的地方 ─────────────────────────────────────────────────────────────────


def test_symlinks_are_never_followed_or_deleted(tmp_path, runs, cli):
    outside = tmp_path / "outside"
    target = write(outside / "precious.mp4", "precious\n", age_s=48 * HOUR)
    job = add_job(runs, "job-a", "sess-a", age_s=48 * HOUR)
    file_link = runs / "uploads/job-a/link.mp4"
    file_link.symlink_to(target)
    dir_link = runs / "keyframes/sess-link"
    dir_link.symlink_to(outside, target_is_directory=True)

    res = cli("--older-than", "1h")
    assert res.rc == 0, res.stderr
    assert target.read_text() == "precious\n"
    assert file_link.is_symlink() and dir_link.is_symlink()
    assert (runs / "uploads/job-a").is_dir()  # 裡面還有連結，資料夾不刪
    assert not set(job["cleanable"]) & set(snapshot(runs))
    assert "符號連結" in res.stderr


def test_symlinked_uploads_dir_is_skipped_entirely(tmp_path, runs, cli):
    outside = tmp_path / "outside"
    add_job(outside, "job-x", "sess-x", age_s=48 * HOUR)
    before = snapshot(outside)
    (runs / "uploads").symlink_to(outside / "uploads", target_is_directory=True)
    res = cli("--older-than", "0s")
    assert res.rc == 0, res.stderr
    assert snapshot(outside) == before
    assert "整個跳過" in res.stderr


def test_fresh_file_keeps_its_folder(runs, cli):
    job = add_job(runs, "job-a", "sess-a", age_s=48 * HOUR)
    fresh = write(runs / "uploads/job-a/normalized.tmp", "in progress\n")
    res = cli("--older-than", "24h")
    assert res.rc == 0, res.stderr
    assert fresh.exists()
    assert "uploads/job-a/" not in res.lines
    assert not set(job["cleanable"]) & set(snapshot(runs))


def test_file_touched_between_plan_and_delete_is_kept(runs):
    job = add_job(runs, "job-a", "sess-a", age_s=48 * HOUR)
    plan = retention.plan_sweep(runs.resolve(), retention.parse_duration("24h"))
    touched = runs / job["cleanable"][0]
    set_age(touched, 0)  # 列完清單後有人改了它
    result = retention.execute(plan)
    assert touched.exists()
    assert any("被改過" in k for k in result.kept)
    assert len(result.deleted) == len(job["cleanable"]) - 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root 不受權限限制")
def test_unreadable_folder_is_skipped_not_crashed(runs, cli):
    job = add_job(runs, "job-a", "sess-a", age_s=48 * HOUR)
    locked = runs / "uploads/job-locked"
    write(locked / "source.mov", "locked\n", age_s=48 * HOUR)
    locked.chmod(0)
    try:
        res = cli("--older-than", "1h")
    finally:
        locked.chmod(0o755)
    assert res.rc == 0, res.stderr
    assert "讀不到" in res.stderr
    assert (locked / "source.mov").exists()
    assert not set(job["cleanable"]) & set(snapshot(runs))
