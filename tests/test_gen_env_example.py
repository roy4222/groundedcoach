"""scripts/gen_env_example.py：env.d/*.env 合成 .env.example；--check 只比對。

片段只放變數名與一行說明；放了值要擋，而且錯誤訊息不能印出那個值（可能是金鑰）。
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

from groundedcoach.config import REPO_ROOT

SCRIPT = REPO_ROOT / "scripts" / "gen_env_example.py"

CORE = "# 資料根目錄\nGC_DATA_DIR=\n\n# 介面語言\nGC_LANG=\n"


def _run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), *args],
        capture_output=True,
        text=True,
        timeout=60,
    )


def _fragment(root: Path, name: str, text: str) -> Path:
    d = root / "env.d"
    d.mkdir(exist_ok=True)
    p = d / name
    p.write_text(text, encoding="utf-8")
    return p


def test_generate_then_check_passes(tmp_path: Path):
    _fragment(tmp_path, "core.env", CORE)
    r = _run(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    out = (tmp_path / ".env.example").read_text(encoding="utf-8")
    assert "GC_DATA_DIR=\n" in out and "# 資料根目錄\n" in out
    assert "env.d/core.env" in out
    r = _run(tmp_path, "--check")
    assert r.returncode == 0, r.stdout + r.stderr


def test_check_fails_when_fragment_changes_without_regen(tmp_path: Path):
    core = _fragment(tmp_path, "core.env", CORE)
    assert _run(tmp_path).returncode == 0
    before = (tmp_path / ".env.example").read_text(encoding="utf-8")
    core.write_text(CORE + "\n# 新變數\nGC_NEW=\n", encoding="utf-8")
    r = _run(tmp_path, "--check")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "gen_env_example.py" in r.stdout + r.stderr  # 告訴人怎麼重產
    assert (tmp_path / ".env.example").read_text(encoding="utf-8") == before  # --check 不寫檔


def test_check_fails_when_example_missing(tmp_path: Path):
    _fragment(tmp_path, "core.env", CORE)
    assert _run(tmp_path, "--check").returncode == 1


def test_value_is_rejected_and_not_printed(tmp_path: Path):
    value = "not-a-real-" + "value-1234"
    _fragment(tmp_path, "core.env", f"# 金鑰\nOPENROUTER_API_KEY={value}\n")
    r = _run(tmp_path)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "core.env:2" in r.stdout + r.stderr
    assert value not in r.stdout + r.stderr
    assert not (tmp_path / ".env.example").exists()


def test_variable_needs_description_right_above(tmp_path: Path):
    _fragment(tmp_path, "core.env", "# 說明\n\nGC_DATA_DIR=\n")
    r = _run(tmp_path)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "core.env:3" in r.stdout + r.stderr


def test_unknown_line_is_rejected(tmp_path: Path):
    _fragment(tmp_path, "core.env", "# 說明\nexport GC_DATA_DIR=\n")
    r = _run(tmp_path)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "core.env:2" in r.stderr


def test_duplicate_name_across_fragments(tmp_path: Path):
    _fragment(tmp_path, "core.env", CORE)
    _fragment(tmp_path, "ROY-700.env", "# 又一次\nGC_LANG=\n")
    r = _run(tmp_path)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "GC_LANG" in r.stderr and "core.env" in r.stderr and "ROY-700.env" in r.stderr


def test_core_first_then_by_file_name(tmp_path: Path):
    _fragment(tmp_path, "core.env", CORE)
    _fragment(tmp_path, "zz.env", "# z\nGC_Z=\n")
    _fragment(tmp_path, "ROY-700.env", "# r\nGC_R=\n")
    _fragment(tmp_path, "notes.txt", "不是片段，不收\n")
    assert _run(tmp_path).returncode == 0
    out = (tmp_path / ".env.example").read_text(encoding="utf-8")
    assert out.index("GC_DATA_DIR=") < out.index("GC_R=") < out.index("GC_Z=")
    assert "不是片段" not in out


def test_repo_fragments_are_valid():
    """repo 裡的 env.d/*.env 格式都對（.env.example 是否重產不在這裡管，交付前統一重產）。"""
    spec = importlib.util.spec_from_file_location("gen_env_example", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    names = mod.collect(REPO_ROOT / "env.d")  # 格式錯會丟 FragmentError
    assert "OPENROUTER_API_KEY" in names and "GC_DATA_DIR" in names
