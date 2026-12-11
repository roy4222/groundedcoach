"""T10 pi_probe（AC-47）：沒 vcgencmd 回 None／TBD；解析與 CSV 列。"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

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
