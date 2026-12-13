"""T10 pi_probe（AC-47）：沒 vcgencmd 回 None／TBD；解析與 CSV 列。"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from groundedcoach.config import REPO_ROOT
from groundedcoach.eval import pi_probe
from tests.test_pipeline import make_synthetic_video


def test_parse_vcgencmd_output():
    assert pi_probe.parse_temp("temp=55.4'C\n") == 55.4
    assert pi_probe.parse_throttled("throttled=0x50005\n") == "0x50005"
    assert pi_probe.parse_temp("garbage") is None
    assert pi_probe.parse_throttled("") is None


def test_read_without_vcgencmd_returns_none(monkeypatch):
    monkeypatch.setattr(pi_probe.shutil, "which", lambda _: None)
    assert pi_probe.read_temp() is None
    assert pi_probe.read_throttled() is None


def test_read_with_fake_vcgencmd(monkeypatch):
    monkeypatch.setattr(pi_probe.shutil, "which", lambda _: "/bin/vcgencmd")

    def run(cmd, **kw):
        out = "temp=48.8'C\n" if cmd[1] == "measure_temp" else "throttled=0x0\n"
        return subprocess.CompletedProcess(cmd, 0, stdout=out)

    monkeypatch.setattr(pi_probe.subprocess, "run", run)
    assert pi_probe.read_temp() == 48.8
    assert pi_probe.read_throttled() == "0x0"


def test_bench_row_tbd_when_missing():
    sess = {"perf": {"e2e_fps": 12.5, "pose_ms_p50": 30.0, "pose_ms_p95": 41.2}}
    row = pi_probe.bench_row("a.mp4", sess, None, 55.4, None)
    assert list(row) == pi_probe.BENCH_FIELDS
    assert row["temp_before"] == "TBD" and row["temp_after"] == "55.4"
    assert row["throttled"] == "TBD" and row["spinning"] == "0" and row["e2e_fps"] == "12.5"


def test_pi_bench_script_dry_run_and_csv(tmp_path: Path):
    env = {k: v for k, v in os.environ.items() if k != "OPENROUTER_API_KEY"}
    env.update(GC_POSE_MODEL="fake", GC_RUNS_DIR=str(tmp_path), GC_ENV_FILE="/nonexistent")
    script = str(REPO_ROOT / "scripts" / "pi_bench.sh")
    r = subprocess.run(["bash", script, "--dry-run"], env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "analyze" in r.stdout and not (tmp_path / "pi_bench").exists()

    video = make_synthetic_video(tmp_path / "synthetic.mp4", seconds=4.0)
    env["GC_PYTHON"] = sys.executable
    r = subprocess.run(
        ["bash", script, "--videos", str(video)],  # AC-47 原文：不加 --exercise
        env=env,
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert r.returncode == 0, r.stderr
    assert "推不出動作，用 squat" in r.stderr
    (out,) = (tmp_path / "pi_bench").glob("*.csv")
    rows = list(csv.DictReader(out.open()))
    assert list(rows[0]) == pi_probe.BENCH_FIELDS
    assert len(rows) == 1 and rows[0]["spinning"] == "0"
    assert float(rows[0]["e2e_fps"]) > 0
    if pi_probe.read_temp() is None:
        assert rows[0]["temp_before"] == rows[0]["temp_after"] == rows[0]["throttled"] == "TBD"


def _run(script, args, env, **kw):
    return subprocess.run(["bash", str(REPO_ROOT / "scripts" / script), *args], env=env,
                          capture_output=True, text=True, **kw)  # fmt: skip


def test_pi_bench_infers_exercise_and_logs_vcgencmd_raw(tmp_path: Path):
    home = tmp_path / "home"
    (home / "bin").mkdir(parents=True)
    vc = home / "bin" / "vcgencmd"
    vc.write_text(
        "#!/bin/sh\n"
        + """[ "$1" = measure_temp ] && echo "temp=51.2'C" || echo "throttled=0x0"\n"""
    )
    vc.chmod(0o755)
    vids = tmp_path / "v"
    (vids / "bicep_curl").mkdir(parents=True)
    video = make_synthetic_video(vids / "bicep_curl" / "x.mp4", seconds=2.0)
    env = {k: v for k, v in os.environ.items() if k != "OPENROUTER_API_KEY"}
    env.update(GC_POSE_MODEL="fake", GC_RUNS_DIR=str(tmp_path / "r"), GC_ENV_FILE="/nonexistent",
               GC_PYTHON=sys.executable, PATH=f"{home / 'bin'}:{os.environ['PATH']}")  # fmt: skip
    r = _run("pi_bench.sh", ["--videos", str(video)], env, cwd=REPO_ROOT)
    assert r.returncode == 0, r.stderr
    assert "推不出動作" not in r.stderr  # 資料夾名 bicep_curl 命中
    (out,) = (tmp_path / "r" / "pi_bench").glob("*.csv")
    row = list(csv.DictReader(out.open()))[0]
    assert row["temp_before"] == "51.2" and row["throttled"] == "0x0"
    (raw,) = (tmp_path / "r" / "pi_bench").glob("*.vcgencmd.txt")
    text = raw.read_text()
    assert text.count("measure_temp: temp=51.2'C") == 2 and text.count("throttled=0x0") == 2


# ---- ROY-668 步驟 2：新欄位、/proc 讀取、--backends／--cores／代稱 ----

OLD_FIELDS = [
    "video", "e2e_fps", "pose_ms_p50", "pose_ms_p95",
    "temp_before", "temp_after", "throttled", "spinning",
]  # fmt: skip
NEW_FIELDS = ["backend", "variant", "threads", "cpu_pct", "rss_mb"]


def test_bench_fields_only_appended():
    assert pi_probe.BENCH_FIELDS == OLD_FIELDS + NEW_FIELDS


def test_split_pose_name():
    assert pi_probe.split_pose_name("mediapipe_full") == ("mediapipe", "full")
    assert pi_probe.split_pose_name("movenet_thunder") == ("movenet", "thunder")
    assert pi_probe.split_pose_name("fake_sine") == ("fake", "sine")
    assert pi_probe.split_pose_name("custom") == ("custom", None)
    assert pi_probe.split_pose_name(None) == (None, None)


def _fake_proc(root: Path, pid: int, *, utime: int, stime: int, hwm_kb: int, cpus: str) -> None:
    d = root / str(pid)
    d.mkdir(parents=True)
    # comm 含空白與右括號也要解析對（欄位從最後一個 ")" 之後數）
    rest = ["S"] + ["0"] * 10 + [str(utime), str(stime)] + ["0"] * 30
    (d / "stat").write_text(f"{pid} (py thon) x) " + " ".join(rest) + "\n")
    (d / "status").write_text(
        f"Name:\tpython\nVmRSS:\t  1000 kB\nVmHWM:\t {hwm_kb} kB\nCpus_allowed_list:\t{cpus}\n"
    )


def test_proc_readers_parse_fake_proc(tmp_path: Path):
    _fake_proc(tmp_path, 42, utime=250, stime=50, hwm_kb=204800, cpus="0-1")
    assert pi_probe.read_proc_cpu_sec(42, proc_root=tmp_path, clk_tck=100) == 3.0
    assert pi_probe.read_proc_rss_peak_mb(42, proc_root=tmp_path) == 200.0
    assert pi_probe.read_proc_cores(42, proc_root=tmp_path) == 2
    assert pi_probe.read_proc_cpu_sec(7, proc_root=tmp_path) is None  # 程序不存在
    assert pi_probe.read_proc_rss_peak_mb(7, proc_root=tmp_path) is None
    assert pi_probe.count_cpu_list("0-3,6") == 5 and pi_probe.count_cpu_list("2") == 1
    assert pi_probe.count_cpu_list("") is None


def test_system_cpu_idle_pct(tmp_path: Path):
    # cpu  user nice system idle iowait irq softirq steal（guest 欄已算在 user 裡，不重複加）
    (tmp_path / "stat").write_text("cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1 1 1 1\n")
    a = pi_probe.read_system_cpu(proc_root=tmp_path)
    assert a == (1000, 800)
    (tmp_path / "stat").write_text("cpu  400 0 200 1300 100 0 0 0 0 0\n")
    b = pi_probe.read_system_cpu(proc_root=tmp_path)
    assert pi_probe.idle_pct(a, b) == 60.0  # (2000-1000) 裡 idle 增加 600
    assert pi_probe.idle_pct(None, b) is None and pi_probe.idle_pct(a, a) is None
    assert pi_probe.read_system_cpu(proc_root=tmp_path / "nope") is None


def test_bench_row_new_fields():
    sess = {
        "perf": {"e2e_fps": 15.1, "pose_ms_p50": 40.0, "pose_ms_p95": 60.0},
        "model": {"pose": "movenet_thunder", "onnx": "115T/model_float32.onnx", "threads": 2},
    }
    stats = {"cpu_pct": 180.4, "rss_mb": 230.5, "cores": 4, "wall_s": 90.0}
    row = pi_probe.bench_row("fixed_clip", sess, 50.0, 55.0, "0x0", stats=stats)
    assert list(row) == pi_probe.BENCH_FIELDS
    assert (row["backend"], row["variant"], row["threads"]) == ("movenet", "thunder", "2")
    assert (row["cpu_pct"], row["rss_mb"]) == ("180.4", "230.5")
    # MediaPipe 沒有執行緒設定（threads=None）⇒ 用程序能用的核心數
    sess["model"] = {"pose": "mediapipe_full", "onnx": "mediapipe/x.task", "threads": None}
    row = pi_probe.bench_row("fixed_clip", sess, None, None, None, stats=stats)
    assert (row["backend"], row["variant"], row["threads"]) == ("mediapipe", "full", "4")
    # 沒量到 ⇒ TBD，不捏造
    row = pi_probe.bench_row("fixed_clip", {"perf": {}}, None, None, None)
    assert [row[k] for k in NEW_FIELDS] == ["TBD"] * 5


def test_watch_command_propagates_rc_and_writes_stats(tmp_path: Path):
    stats_path = tmp_path / "stats.json"
    code = "import sys, time\nt = time.process_time()\nwhile time.process_time() - t < 0.4: pass\nsys.exit(3)"
    rc = pi_probe.main(["exec", "--stats", str(stats_path), "--", sys.executable, "-c", code])
    assert rc == 3
    stats = json.loads(stats_path.read_text())
    assert set(stats) >= {"wall_s", "cpu_pct", "rss_mb", "cores", "rc"} and stats["rc"] == 3
    assert stats["wall_s"] >= 0.4
    if Path("/proc/self/stat").exists():  # Linux：真的從 /proc 讀到
        assert 50 <= stats["cpu_pct"] <= 400 and stats["rss_mb"] > 1 and stats["cores"] >= 1
    else:  # Mac：沒有 /proc ⇒ TBD
        assert stats["cpu_pct"] == stats["rss_mb"] == stats["cores"] == "TBD"


def test_video_info_prints_label_and_hash_not_path(tmp_path: Path, capsys):
    video = make_synthetic_video(tmp_path / "secret_name_abc.mp4", seconds=1.0)
    assert pi_probe.main(["video-info", str(video), "--label", "clip_a"]) == 0
    out = capsys.readouterr().out
    assert "label=clip_a" in out and "sha256=" in out and "frames=30" in out
    assert "secret_name_abc" not in out and str(tmp_path) not in out


def _bench_env(tmp_path: Path, **extra) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("OPENROUTER_API_KEY",)}
    for k in ("GC_BENCH_VIDEO", "GC_BENCH_VIDEOS", "GC_BENCH_LABEL", "GC_POSE_BACKEND"):
        env.pop(k, None)
    env.update(GC_POSE_MODEL="fake", GC_RUNS_DIR=str(tmp_path / "r"), GC_ENV_FILE="/nonexistent",
               GC_BENCH_ENV="/nonexistent", GC_PYTHON=sys.executable)  # fmt: skip
    env.update(extra)
    return env


def test_pi_bench_backends_cores_and_labels(tmp_path: Path):
    video = make_synthetic_video(tmp_path / "private_name_xyz.mp4", seconds=2.0)
    env = _bench_env(tmp_path)
    args = ["--videos", f"clip_a={video}", "--exercise", "bicep_curl",
            "--backends", "fake", "--cores", "1,2"]  # fmt: skip
    r = _run("pi_bench.sh", args, env, cwd=REPO_ROOT)
    assert r.returncode == 0, r.stderr
    (out,) = (tmp_path / "r" / "pi_bench").glob("*.csv")
    rows = list(csv.DictReader(out.open()))
    assert [row["video"] for row in rows] == ["clip_a", "clip_a"]
    assert [row["backend"] for row in rows] == ["fake", "fake"]
    assert [row["threads"] for row in rows] == ["1", "2"]  # --cores 設 GC_ORT_THREADS
    assert all(float(row["e2e_fps"]) > 0 for row in rows)
    raw_dir = tmp_path / "r" / "pi_bench"
    texts = [p.read_text() for p in raw_dir.iterdir() if p.is_file()]
    assert not any("private_name_xyz" in t for t in texts)  # 檔名不進任何輸出檔
    (vids,) = raw_dir.glob("*.videos.txt")
    assert "label=clip_a" in vids.read_text() and "sha256=" in vids.read_text()
    assert "run: video=clip_a backend=fake" in r.stdout and "e2e_fps=" in r.stdout


def test_pi_bench_videos_flag_with_empty_value_falls_back_to_env(tmp_path: Path):
    """`--videos $GC_BENCH_VIDEO` 在遠端展開成空字串時，--videos 不能吃掉下一個參數。"""
    video = make_synthetic_video(tmp_path / "v.mp4", seconds=2.0)
    env = _bench_env(tmp_path, GC_BENCH_VIDEO=str(video), GC_BENCH_LABEL="fixed_clip")
    r = _run("pi_bench.sh", ["--videos", "--exercise", "bicep_curl"], env, cwd=REPO_ROOT)
    assert r.returncode == 0, r.stderr
    (out,) = (tmp_path / "r" / "pi_bench").glob("*.csv")
    assert [row["video"] for row in csv.DictReader(out.open())] == ["fixed_clip"]


def test_pi_bench_reads_private_bench_env(tmp_path: Path):
    video = make_synthetic_video(tmp_path / "v.mp4", seconds=2.0)
    benv = tmp_path / "bench.env"
    benv.write_text(f"GC_BENCH_VIDEO={video}\nGC_BENCH_LABEL=from_env_file\n")
    env = _bench_env(tmp_path, GC_BENCH_ENV=str(benv))
    r = _run("pi_bench.sh", ["--exercise", "bicep_curl"], env, cwd=REPO_ROOT)
    assert r.returncode == 0, r.stderr
    (out,) = (tmp_path / "r" / "pi_bench").glob("*.csv")
    assert [row["video"] for row in csv.DictReader(out.open())] == ["from_env_file"]


def test_pi_bench_usage_errors(tmp_path: Path):
    env = _bench_env(tmp_path)
    r = _run("pi_bench.sh", ["--exercise", "bicep_curl"], env, cwd=REPO_ROOT)
    assert r.returncode == 2 and "no video" in r.stderr  # 沒有預設影片（不寫死別人的檔名）
    video = make_synthetic_video(tmp_path / "v.mp4", seconds=1.0)
    for bad in (["--backends", "movenet:heavy"], ["--backends", "nope"], ["--cores", "0"]):
        r = _run("pi_bench.sh", ["--videos", str(video), *bad], env, cwd=REPO_ROOT)
        assert r.returncode == 2, (bad, r.stderr)
    assert not (tmp_path / "r" / "pi_bench").exists()


def test_pi_bench_dry_run_lists_each_backend_and_core(tmp_path: Path):
    env = _bench_env(tmp_path)
    args = ["--dry-run", "--videos", "a=/x/a.mp4", "--backends", "mediapipe:heavy,movenet",
            "--cores", "2,4"]  # fmt: skip
    r = _run("pi_bench.sh", args, env, cwd=REPO_ROOT)
    assert r.returncode == 0, r.stderr
    lines = [ln for ln in r.stdout.splitlines() if "groundedcoach.cli analyze" in ln]
    assert len(lines) == 4
    assert "GC_POSE_BACKEND=mediapipe GC_MEDIAPIPE_MODEL=heavy" in lines[0]
    assert "GC_ORT_THREADS=2" in lines[0] and "GC_ORT_THREADS=4" in lines[1]
    assert "GC_POSE_BACKEND=movenet" in lines[2]


def test_csv_line_quotes_only_when_needed():
    assert pi_probe._csv_line(["a", "1.5", "TBD"]) == "a,1.5,TBD"
    line = pi_probe._csv_line(['my "q",x.mp4', "2"])
    assert next(csv.reader([line])) == ['my "q",x.mp4', "2"]


def test_pi_bench_label_with_quote_stays_parseable(tmp_path: Path):
    """沒給代稱時代稱是檔名；檔名有引號，proc.jsonl 仍是合法 JSON、CSV 仍讀得回來。

    （逗號是 --videos 的分隔字元，含逗號的路徑傳不進來；CSV 的逗號規則見上一條。）
    """
    video = make_synthetic_video(tmp_path / 'my "q" x.mp4', seconds=1.0)
    env = _bench_env(tmp_path, GC_BENCH_VIDEO=str(video))
    r = _run("pi_bench.sh", ["--exercise", "bicep_curl"], env, cwd=REPO_ROOT)
    assert r.returncode == 0, r.stderr
    raw = tmp_path / "r" / "pi_bench"
    (out,) = raw.glob("*.csv")
    assert [row["video"] for row in csv.DictReader(out.open())] == ['my "q" x.mp4']
    (proc,) = raw.glob("*.proc.jsonl")
    rec = json.loads(proc.read_text().splitlines()[0])
    assert rec["video"] == 'my "q" x.mp4' and "cpu_pct" in rec["stats"]


# ---- ROY-668 步驟 2：連跑（--soak-min）、程序樹、計次欄 ----


def _proc_entry(root: Path, pid: int, ppid: int, *, ticks: tuple[int, int, int, int], rss_kb: int):
    d = root / str(pid)
    d.mkdir(parents=True)
    # 第 3 欄起：state ppid … utime stime cutime cstime（全行第 14–17 欄）
    rest = ["S", str(ppid)] + ["0"] * 9 + [str(t) for t in ticks] + ["0"] * 30
    (d / "stat").write_text(f"{pid} (gc worker) " + " ".join(rest) + "\n")
    (d / "status").write_text(f"Name:\tpython\nVmRSS:\t {rss_kb} kB\nVmHWM:\t {rss_kb} kB\n")


def test_read_tree_sums_backend_and_descendants(tmp_path: Path):
    _proc_entry(tmp_path, 10, 1, ticks=(100, 50, 30, 20), rss_kb=102400)  # 後端（含已回收的子程序）
    _proc_entry(tmp_path, 11, 10, ticks=(200, 0, 0, 0), rss_kb=51200)  # MCP server
    _proc_entry(tmp_path, 12, 11, ticks=(0, 100, 0, 0), rss_kb=10240)  # 孫程序
    _proc_entry(tmp_path, 13, 1, ticks=(999, 999, 0, 0), rss_kb=999999)  # 不相干
    (tmp_path / "self").mkdir()  # 非數字的項目跳過
    tree = pi_probe.read_tree(10, proc_root=tmp_path, clk_tck=100)
    assert tree == {"cpu_sec": 5.0, "rss_mb": 160.0, "procs": 3}
    assert pi_probe.read_tree(99, proc_root=tmp_path) is None


@pytest.fixture
def fixture_api(tmp_path, monkeypatch):
    """真的開埠的後端（fixture runner：每站都是 stub），給連跑打。"""
    from groundedcoach.api.app import create_app
    from groundedcoach.api.settings import ApiSettings
    from groundedcoach.config import EXERCISES_DIR
    from tests.api import fake_report_store
    from tests.api.conftest import LiveServer

    monkeypatch.setenv("GC_API_OPEN", "1")
    monkeypatch.setenv("GC_DATA_DIR", str(tmp_path / "data"))
    for name, mod in fake_report_store.modules().items():
        monkeypatch.setitem(sys.modules, name, mod)
    settings = ApiSettings(runs_dir=tmp_path / "runs", exercises_dir=EXERCISES_DIR, open=True,
                           contracts_dir=REPO_ROOT / "contracts")  # fmt: skip
    with LiveServer(create_app(settings)) as srv:
        yield srv.url


def test_run_soak_against_real_api(tmp_path: Path, fixture_api):
    video = make_synthetic_video(tmp_path / "private_name_xyz.mp4", seconds=1.0)
    client = pi_probe.ApiClient(fixture_api)
    paths = {k: tmp_path / f"s.{k}" for k in ("samples", "jobs", "raw")}
    res = pi_probe.run_soak(
        client, video, exercise="bicep_curl", minutes=0.01, interval=0.2,
        samples_path=paths["samples"], jobs_path=paths["jobs"], raw_path=paths["raw"],
        pid=os.getpid(), poll_every=0.02,
    )  # fmt: skip
    assert res["ok"] and res["minutes"] >= 0.01 and res["jobs"] == res["done"] >= 1, res
    jobs = list(csv.DictReader(paths["jobs"].open()))
    assert list(jobs[0]) == pi_probe.SOAK_JOB_FIELDS
    assert all(j["state"] == "done" for j in jobs)
    assert "judge:" in jobs[0]["stub_calls"]  # fixture runner 的每站都標 stub，表頭要寫明
    assert jobs[0]["stages_ms"].startswith("upload:")
    samples = list(csv.DictReader(paths["samples"].open()))
    assert list(samples[0]) == pi_probe.SOAK_SAMPLE_FIELDS
    assert len(samples) >= 3  # 開始一筆、中間至少一筆、結束一筆
    assert samples[0]["backend_cpu_pct"] == "TBD"  # 第一筆沒有前一筆可以減
    assert float(samples[-1]["backend_cpu_pct"]) >= 0 and float(samples[-1]["backend_rss_mb"]) > 0
    assert samples[-1]["jobs_done"] == str(res["done"]) and samples[-1]["job_running"] == "TBD"
    if pi_probe.read_temp() is None:
        assert {s["temp_c"] for s in samples} == {"TBD"} and res["temp_max"] == "TBD"
    raw = paths["raw"].read_text()
    assert raw.count("get_throttled:") == len(samples)
    assert not any("private_name_xyz" in p.read_text() for p in paths.values())


def test_soak_job_reports_rejected_upload(fixture_api, tmp_path: Path):
    client = pi_probe.ApiClient(fixture_api)
    ctype, body = pi_probe.encode_multipart({"exercise": "nope", "user_id": "x4c_soak"}, "video",
                                            b"not a video")  # fmt: skip
    rec = pi_probe.soak_job(client, ctype, body, poll_every=0.01, job_timeout=5)
    assert rec == {"state": "rejected", "error_code": "http_400:bad_request"}


def test_run_soak_stops_on_rejected_upload_and_on_failures_in_row(tmp_path: Path, fixture_api):
    """被拒或一直失敗時不能空轉滿 minutes 分鐘（每支失敗的 job 都會留一份影片）。"""
    video = make_synthetic_video(tmp_path / "v.mp4", seconds=0.5)
    paths = {k: tmp_path / f"s.{k}" for k in ("samples", "jobs", "raw")}
    kw = dict(minutes=5, interval=10, samples_path=paths["samples"], jobs_path=paths["jobs"],
              raw_path=paths["raw"], poll_every=0.02)  # fmt: skip
    client = pi_probe.ApiClient(fixture_api)
    res = pi_probe.run_soak(client, video, exercise="nope", **kw)
    assert not res["ok"] and res["jobs"] == 1 and res["minutes"] < 1
    assert res["stop"] == "stopped: rejected http_400:bad_request"

    calls = []

    def failing_job(*a, **k):
        calls.append(1)
        return {"state": "failed", "error_code": "pose_failed"}

    import unittest.mock as um

    with um.patch.object(pi_probe, "soak_job", failing_job):
        res = pi_probe.run_soak(client, video, exercise="bicep_curl", **kw)
    assert not res["ok"] and len(calls) == 3 and res["failed"] == 3
    assert res["stop"] == "stopped: failed pose_failed"

    calls.clear()  # 逾時：那支還在後端跑，不能再送下一支（會變兩支同時跑）

    def timeout_job(*a, **k):
        calls.append(1)
        return {"state": "timeout", "error_code": "timeout"}

    with um.patch.object(pi_probe, "soak_job", timeout_job):
        res = pi_probe.run_soak(client, video, exercise="bicep_curl", **kw)
    assert len(calls) == 1 and res["stop"] == "stopped: timeout timeout"

    calls.clear()  # 查不到（後端重開）：立刻停，不等 15 分鐘逾時

    def lost_job(*a, **k):
        calls.append(1)
        return {"state": "lost", "error_code": "http_404"}

    with um.patch.object(pi_probe, "soak_job", lost_job):
        res = pi_probe.run_soak(client, video, exercise="bicep_curl", **kw)
    assert len(calls) == 1 and res["stop"] == "stopped: lost http_404"

    calls.clear()  # 一直被限流：不算一支，但次數要看得到

    def limited_job(*a, **k):
        calls.append(1)
        return {"state": "rate_limited"}

    t = [0.0]

    def clock():
        t[0] += 10.0
        return t[0]

    with um.patch.object(pi_probe, "soak_job", limited_job):  # interval 0.01 ⇒ 等 0.01 秒再送
        res = pi_probe.run_soak(client, video, exercise="bicep_curl", clock=clock,
                                **{**kw, "minutes": 1, "interval": 0.01})  # fmt: skip
    assert not res["ok"] and res["jobs"] == 0 and len(calls) >= 1
    assert res["stop"] == f"minutes reached; rate_limited x{len(calls)}"


def test_soak_job_tolerates_a_few_poll_errors():
    """吃滿 CPU 時偶爾一次查詢逾時不算後端掛了；連續 5 次才拋出。"""

    class Flaky:
        def __init__(self, fails):
            self.fails = fails

        def request(self, method, path, body=None, content_type=None):
            if method == "POST":
                return 202, {"job_id": "j1"}
            if path == "/api/jobs/j1":
                if self.fails:
                    self.fails -= 1
                    raise TimeoutError("timed out")
                return 200, {"state": "done", "stages": [], "session_id": None}
            return 404, None

    rec = pi_probe.soak_job(Flaky(4), "x", b"", poll_every=0, job_timeout=5, sleep=lambda _: None)
    assert rec["state"] == "done"
    with pytest.raises(TimeoutError):
        pi_probe.soak_job(Flaky(5), "x", b"", poll_every=0, job_timeout=5, sleep=lambda _: None)


def test_soak_job_stops_polling_when_the_job_is_gone():
    """查 job 回 404（後端重開、job 不見）：馬上回 lost，不輪詢到 job_timeout。"""

    class Gone:
        polls = 0

        def request(self, method, path, body=None, content_type=None):
            if method == "POST":
                return 202, {"job_id": "j1"}
            Gone.polls += 1
            return 404, {"error": {"code": "not_found"}}

    rec = pi_probe.soak_job(Gone(), "x", b"", poll_every=0, job_timeout=900,
                            sleep=lambda _: None)  # fmt: skip
    assert rec == {"state": "lost", "error_code": "http_404:not_found"} and Gone.polls == 1


def test_soak_cli_refuses_when_backend_is_down(tmp_path: Path, capsys):
    import socket

    with socket.socket() as s:  # 一個沒人聽的埠
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    video = make_synthetic_video(tmp_path / "v.mp4", seconds=0.5)
    args = ["soak", "--url", f"http://127.0.0.1:{port}", "--video", str(video), "--exercise",
            "bicep_curl", "--minutes", "1", "--samples", str(tmp_path / "a"), "--jobs",
            str(tmp_path / "b"), "--raw", str(tmp_path / "c")]  # fmt: skip
    assert pi_probe.main(args) == 2
    assert "not 200" in capsys.readouterr().err
    assert not (tmp_path / "a").exists()


def test_pi_bench_soak_end_to_end(tmp_path: Path, fixture_api):
    """`pi_bench.sh --soak-min`：網址照 GC_SOAK_URL，pid 讀部署根的 run/gc-backend.pid。"""
    import socket

    video = make_synthetic_video(tmp_path / "private_name_xyz.mp4", seconds=1.0)
    root = tmp_path / "deploy"
    (root / "run").mkdir(parents=True)
    (root / "run" / "gc-backend.pid").write_text(f"{os.getpid()}\n")
    env = _bench_env(tmp_path, GC_SOAK_URL=fixture_api, GC_SOAK_INTERVAL="0.3",
                     GC_DEPLOY_ROOT=str(root))  # fmt: skip
    args = ["--soak-min", "0.02", "--videos", f"fixed_clip={video}", "--exercise", "bicep_curl"]
    r = _run("pi_bench.sh", args, env, cwd=REPO_ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "soak: ok=True" in r.stdout and "找不到後端 pid" not in r.stderr
    assert "soak: backend commit=" in r.stdout and "runner=fixture" in r.stdout
    assert socket.gethostname() not in r.stdout  # health 的 hostname 不印
    out = tmp_path / "r" / "pi_bench"
    (samples,) = out.glob("*.soak.csv")
    (jobs,) = out.glob("*.soak_jobs.csv")
    assert float(list(csv.DictReader(samples.open()))[-1]["backend_cpu_pct"]) >= 0
    assert list(csv.DictReader(jobs.open()))[0]["state"] == "done"
    (vids,) = out.glob("*.videos.txt")
    assert "label=fixed_clip" in vids.read_text()
    assert not any("private_name_xyz" in p.read_text() for p in out.iterdir())


def test_pi_bench_soak_usage(tmp_path: Path):
    env = _bench_env(tmp_path)
    video = make_synthetic_video(tmp_path / "v.mp4", seconds=0.5)
    for bad in (["--soak-min", "0"], ["--soak-min", "x"], ["--soak-min"],
                ["--soak-min", "1", "--backends", "fake"], ["--soak-min", "1", "--cores", "2"]):  # fmt: skip
        r = _run("pi_bench.sh", ["--videos", str(video), *bad], env, cwd=REPO_ROOT)
        assert r.returncode == 2, (bad, r.stderr)
    r = _run("pi_bench.sh", ["--dry-run", "--soak-min", "10", "--videos", "fixed_clip=/x/a.mp4"],
             {**env, "GC_SOAK_URL": "http://127.0.0.1:9"}, cwd=REPO_ROOT)  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert "pi_probe soak --url http://127.0.0.1:9 --video <fixed_clip>" in r.stdout
    assert "--minutes 10 --interval 30" in r.stdout
    assert not (tmp_path / "r" / "pi_bench").exists()


def test_pi_bench_records_reps(tmp_path: Path):
    """每次 analyze 的計次寫進 proc.jsonl 與 `run:` 行（720p 比對計次用）。"""
    video = make_synthetic_video(tmp_path / "v.mp4", seconds=2.0)
    r = _run("pi_bench.sh", ["--videos", f"clip={video}", "--exercise", "bicep_curl"],
             _bench_env(tmp_path), cwd=REPO_ROOT)  # fmt: skip
    assert r.returncode == 0, r.stderr
    (proc,) = (tmp_path / "r" / "pi_bench").glob("*.proc.jsonl")
    reps = json.loads(proc.read_text().splitlines()[0])["reps"]
    assert reps.isdigit() and f"reps={reps}" in r.stdout
