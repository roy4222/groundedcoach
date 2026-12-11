"""骨架自檢：套件可 import、設定可讀、fixture 檔格式正確。"""

import json

from groundedcoach import schema
from groundedcoach.config import PACKAGE_DIR, Settings


def test_packages_import():
    import groundedcoach.counting  # noqa: F401
    import groundedcoach.eval  # noqa: F401
    import groundedcoach.llm  # noqa: F401
    import groundedcoach.mcp_server  # noqa: F401
    import groundedcoach.verifier  # noqa: F401
    import groundedcoach.vision  # noqa: F401


def test_settings_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("GC_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GC_MODEL_DIR", raising=False)
    monkeypatch.delenv("GC_POSE_ONNX", raising=False)
    s = Settings()
    assert s.resolved_pose_onnx == tmp_path / "models" / "models" / "115L" / "model_float32.onnx"
    assert s.resolved_video_dir == tmp_path / "test_videos"


def test_sample_session_matches_schema(fixtures_dir):
    data = json.loads((fixtures_dir / "session_sample.json").read_text())
    assert tuple(data) == schema.SESSION_FIELDS
    assert tuple(data["summary"]) == schema.SESSION_SUMMARY_FIELDS
    assert tuple(data["perf"]) == schema.SESSION_PERF_FIELDS
    for row in data["reps"]:  # 期中的範例檔：前 18 欄相同，D13、D2d 起新增的欄可以沒有
        assert tuple(row)[:18] == schema.REP_ROW_FIELDS[:18]
        assert set(row) <= set(schema.REP_ROW_FIELDS)
    assert "base64" not in json.dumps(data)


def test_append_locked_two_processes(tmp_path):
    """兩個程序各 append 200 行，沒有一行被撕裂或遺失。"""
    import subprocess
    import sys

    target = tmp_path / "log.jsonl"
    code = (
        "import sys; from groundedcoach.lockedfile import append_locked\n"
        "from pathlib import Path\n"
        "p = Path(sys.argv[1]); tag = sys.argv[2]\n"
        "for i in range(200): append_locked(p, f'{tag}-{i}-' + 'x' * 500 + '\\n')\n"
    )
    procs = [subprocess.Popen([sys.executable, "-c", code, str(target), tag]) for tag in ("A", "B")]
    assert all(p.wait(timeout=60) == 0 for p in procs)
    lines = target.read_text().splitlines()
    assert len(lines) == 400
    assert all(
        len(line) == len("A-0-") + len(str(i % 200)) - 1 + 500 for i, line in enumerate(lines)
    ) or all(line.endswith("x" * 500) and line.split("-")[0] in ("A", "B") for line in lines)


def test_no_hardcoded_host_paths():
    """程式碼不得寫死主機路徑（docs/spec.md §3）。"""
    import re
    from pathlib import Path

    bad = re.compile(r"/(?:Users|home|Volumes)/[A-Za-z0-9._-]+|~/[A-Za-z0-9._-]+")
    files = list(Path(PACKAGE_DIR).rglob("*.py"))
    assert files  # 掃描路徑要真的有檔，不然 hits == [] 沒意義
    hits = [p for p in files if bad.search(p.read_text(encoding="utf-8"))]
    assert hits == []
