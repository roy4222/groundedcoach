"""JsonStore：原子寫入、檔案鎖、索引；兩個程序同時寫不互蓋（ROY-675 驗收 3）。"""

from __future__ import annotations

import fcntl
import json
import math
import subprocess
import sys
import textwrap

import pytest

from groundedcoach.errors import GCError
from groundedcoach.store.json_store import JsonStore
from groundedcoach.store.sessions import INDEX_KEY
from tests.store._contract import all_files


def test_write_then_read_roundtrip_and_missing_key_gives_default(tmp_path):
    store = JsonStore(tmp_path / "s")
    assert store.read("nope") is None
    assert store.read("nope", []) == []
    store.write("a-1_B", {"x": [1, 2], "名": "中文"})
    assert store.read("a-1_B") == {"x": [1, 2], "名": "中文"}
    text = (tmp_path / "s" / "a-1_B.json").read_text(encoding="utf-8")
    assert "中文" in text  # 不轉義，人看得懂
    assert all_files(tmp_path / "s") == [".a-1_B.lock", "a-1_B.json"]  # 沒有留下暫存檔


@pytest.mark.parametrize("key", ["../x", "a/b", ".hidden", "a.b", "", "x" * 129, "a b", None])
def test_bad_keys_are_rejected_without_touching_disk(tmp_path, key):
    store = JsonStore(tmp_path / "s")
    with pytest.raises(GCError, match="invalid key"):
        store.write(key, {"x": 1})
    with pytest.raises(GCError, match="invalid key"):
        store.read(key)
    with pytest.raises(GCError, match="invalid key"):
        store.append_index(key, {"x": 1})
    assert not (tmp_path / "s").exists()
    assert all_files(tmp_path) == []


@pytest.mark.parametrize("bad", [{"x": math.nan}, {"x": {1, 2}}, {"x": object()}])
def test_unserializable_value_fails_and_keeps_old_content(tmp_path, bad):
    store = JsonStore(tmp_path)
    store.write("k", {"v": 1})
    with pytest.raises(GCError, match="無法存成 JSON"):
        store.write("k", bad)
    with pytest.raises(GCError, match="無法存成 JSON"):
        store.update("k", lambda old: bad)
    assert store.read("k") == {"v": 1}
    assert all_files(tmp_path) == [".k.lock", "k.json"]


def test_update_that_raises_writes_nothing(tmp_path):
    store = JsonStore(tmp_path)
    store.write("k", {"n": 1})

    def boom(old):
        old["n"] = 99
        raise GCError("no")

    with pytest.raises(GCError, match="no"):
        store.update("k", boom)
    assert store.read("k") == {"n": 1}
    assert store.update("k", lambda old: {"n": old["n"] + 1}) == {"n": 2}


def test_append_index_appends_and_unique_by_replaces(tmp_path):
    store = JsonStore(tmp_path)
    store.append_index("idx", {"id": "a", "v": 1})
    store.append_index("idx", {"id": "b", "v": 1})
    rows = store.append_index("idx", {"id": "a", "v": 2}, unique_by="id")
    assert rows == [{"id": "a", "v": 2}, {"id": "b", "v": 1}]  # 就地換掉，不換位置
    assert store.read("idx") == rows
    store.write("obj", {"not": "a list"})
    with pytest.raises(GCError, match="索引要是 JSON 陣列"):
        store.append_index("obj", {"id": "x"})


def test_broken_json_file_is_an_error_not_empty(tmp_path):
    (tmp_path / "k.json").write_text("{broken", encoding="utf-8")
    with pytest.raises(GCError, match="JSON 壞掉"):
        JsonStore(tmp_path).read("k")


def test_lock_timeout_when_someone_else_holds_the_lock(tmp_path):
    store = JsonStore(tmp_path, lock_timeout=0.2)
    store.write("k", {"v": 1})
    with open(
        tmp_path / ".k.lock", "a"
    ) as holder:  # 另一個開檔＝另一把鎖（flock 綁開檔，不綁程序）
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX)
        with pytest.raises(GCError, match="lock timeout"):
            store.write("k", {"v": 2})
        with pytest.raises(GCError, match="lock timeout"):
            store.append_index("k", {"v": 2})
        assert store.read("k") == {"v": 1}  # 讀不用鎖
    store.write("k", {"v": 3})
    assert store.read("k") == {"v": 3}


def _run_two(code: str, *args: str) -> None:
    procs = [
        subprocess.Popen([sys.executable, "-c", code, tag, *args], stderr=subprocess.PIPE)
        for tag in ("A", "B")
    ]
    errors = [p.communicate(timeout=120)[1].decode() for p in procs]
    assert [p.returncode for p in procs] == [0, 0], errors


def test_two_processes_append_index_50_each(tmp_path):
    code = textwrap.dedent(
        """
        import sys
        from groundedcoach.store.json_store import JsonStore
        tag, root = sys.argv[1], sys.argv[2]
        store = JsonStore(root)
        for i in range(50):
            store.append_index("idx", {"id": f"{tag}-{i}", "pad": "x" * 2000}, unique_by="id")
        """
    )
    _run_two(code, str(tmp_path))
    rows = json.loads((tmp_path / "idx.json").read_text(encoding="utf-8"))
    ids = [r["id"] for r in rows]
    assert len(ids) == 100 and len(set(ids)) == 100
    assert set(ids) == {f"{t}-{i}" for t in "AB" for i in range(50)}


def test_two_processes_save_reports_for_the_same_user(tmp_path):
    """驗收 3：兩個程序同時對同一個使用者各存 50 份報告 → 索引合法 JSON、100 筆、不少不重。"""
    code = textwrap.dedent(
        """
        import sys
        from pathlib import Path
        from groundedcoach.store.sessions import save_report
        from groundedcoach.store.settings import StoreSettings
        from tests.store._contract import sample_report
        tag, data = sys.argv[1], Path(sys.argv[2])
        settings = StoreSettings(data_dir=data, runs_dir=data / "runs", lang="en")
        for i in range(50):
            sid = f"s-{tag}-{i:02d}"
            save_report("demo_novice", sid, sample_report("demo_novice", sid), settings=settings)
        """
    )
    _run_two(code, str(tmp_path))
    user_dir = tmp_path / "users" / "demo_novice"
    rows = json.loads((user_dir / f"{INDEX_KEY}.json").read_text(encoding="utf-8"))
    sids = [r["session_id"] for r in rows]
    expected = {f"s-{t}-{i:02d}" for t in "AB" for i in range(50)}
    assert len(sids) == 100 and set(sids) == expected  # 不少不重
    reports = sorted(p.stem for p in (user_dir / "reports").glob("*.json"))
    assert reports == sorted(expected)
    for p in (user_dir / "reports").glob("*.json"):
        assert json.loads(p.read_text(encoding="utf-8"))["session_id"] == p.stem
    print(f"index rows={len(sids)} unique={len(set(sids))} reports={len(reports)}")
