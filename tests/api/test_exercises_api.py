"""D5c（ROY-689）：GET /api/exercises、GET /api/exercises/{id}/standards。

驗收不收「測試 client 直接呼叫函式」：端點測試一律真的開埠（LiveServer 執行緒，或
`python -m groundedcoach.api` 子程序），用 httpx 打 HTTP。只有 catalog.load 的單元測試直接呼叫。

暫存的動作資料夾：複製真的彎舉資料夾，再依測試加別的動作。API 的 exercises_dir 和
主 MCP 讀規則用的 GC_EXERCISES_DIR 指到同一個暫存資料夾。
這兩個端點和分析工作無關，API 一律用 orchestrator runner（不載入合約範例檔）。
"""

from __future__ import annotations

import asyncio
import builtins
import io
import json
import shutil
from pathlib import Path
from typing import Any

import httpx
import pytest
from jsonschema import Draft202012Validator

from groundedcoach.api.app import create_app
from groundedcoach.api.settings import ApiSettings
from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.errors import GCError
from groundedcoach.mcp.settings import SERVERS_DIR
from tests.api.conftest import ApiProcess, LiveServer

REAL_CURL = EXERCISES_DIR / "bicep_curl"
RULES_URI = "gc://standards/rules/bicep_curl"
LEVELS = {"beginner", "intermediate", "advanced"}
SCHEMA_DIR = REPO_ROOT / "contracts" / "schema"  # C1c（ROY-650）的 catalog、standards


def _contract_errors(schema_file: str, obj: Any) -> list[str]:
    """不合約的地方（空＝合法）。catalog、standards 不在 D1e conftest 的名單裡，這裡自己驗。"""
    schema = json.loads((SCHEMA_DIR / schema_file).read_text(encoding="utf-8"))
    return [
        f"{'/'.join(map(str, e.absolute_path)) or '$'}: {e.message}"
        for e in Draft202012Validator(schema).iter_errors(obj)
    ]


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _add_exercise(ex_dir: Path, exercise_id: str, catalog: dict[str, Any] | None = None) -> Path:
    """加一個動作資料夾：rules.json 用彎舉的（清單只看有沒有 rules.json）；catalog 有給才寫。"""
    folder = ex_dir / exercise_id
    folder.mkdir()
    rules = _read_json(REAL_CURL / "rules.json")
    rules["exercise"] = exercise_id
    (folder / "rules.json").write_text(json.dumps(rules), encoding="utf-8")
    if catalog is not None:
        (folder / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    return folder


def _settings(runs: Path, ex_dir: Path) -> ApiSettings:
    return ApiSettings(runs_dir=runs, exercises_dir=ex_dir, open=True, runner="orchestrator")


@pytest.fixture
def ex_dir(tmp_path) -> Path:
    d = tmp_path / "exercises"
    d.mkdir()
    shutil.copytree(REAL_CURL, d / "bicep_curl", ignore=shutil.ignore_patterns("__pycache__"))
    return d


@pytest.fixture
def live(ex_dir, tmp_path, monkeypatch):
    """真的開埠的 API；主 MCP 讀同一個暫存動作資料夾，稽核寫到暫存 runs。"""
    runs = tmp_path / "runs"
    monkeypatch.setenv("GC_EXERCISES_DIR", str(ex_dir))
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    monkeypatch.delenv("GC_MCP_SERVERS_DIR", raising=False)
    with LiveServer(create_app(_settings(runs, ex_dir))) as srv:
        yield srv


def _list(base_url: str) -> list[dict[str, Any]]:
    r = httpx.get(base_url + "/api/exercises", timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert _contract_errors("catalog.schema.json", body) == []
    return body["exercises"]


def _catalog_like_curl(exercise_id: str, en: str, zh: str) -> dict[str, Any]:
    """合約完整的一筆目錄：拿彎舉的來改 id 和名稱。"""
    cat = _read_json(REAL_CURL / "catalog.json")
    return {**cat, "id": exercise_id, "name": {"en": en, "zh": zh}, "motion_id": None}


def _by_id(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    ids = [it["id"] for it in items]
    assert len(ids) == len(set(ids)), ids
    return {it["id"]: it for it in items}


# ---- 清單 ----------------------------------------------------------------------------


def test_list_has_bicep_curl_available_from_its_catalog(live, ex_dir):
    items = _by_id(_list(live.url))
    assert items["bicep_curl"]["status"] == "available"
    assert items["bicep_curl"] == _read_json(ex_dir / "bicep_curl" / "catalog.json")


def test_exercise_without_catalog_is_coming_soon_named_by_id(live, ex_dir):
    """驗收 3：資料夾有 rules.json、沒有 catalog.json → 出現在清單，狀態 coming_soon。"""
    _add_exercise(ex_dir, "no_catalog")
    items = _by_id(_list(live.url))
    assert items["no_catalog"] == {
        "id": "no_catalog",
        "name": {"en": "no_catalog", "zh": "no_catalog"},
        "status": "coming_soon",
        "camera": None,
        "cues": [],
        "common_errors": [],
        "rest_sec_by_level": None,
        "motion_id": None,
    }
    assert items["bicep_curl"]["status"] == "available"


def test_list_follows_the_exercise_folders(live, ex_dir):
    """驗收 5：清單不寫死。多放一個帶 catalog.json 的動作，不重開 server，清單就多一筆。"""
    before = _list(live.url)
    extra = _catalog_like_curl("extra_move", "Extra move", "額外動作")
    _add_exercise(ex_dir, "extra_move", extra)
    after = _list(live.url)
    assert len(after) == len(before) + 1
    assert _by_id(after)["extra_move"] == extra


def test_folder_without_rules_is_not_listed(live, ex_dir):
    """清單走 D2c 的 list_exercises()：只有 catalog.json、沒有 rules.json 的資料夾不算動作。"""
    (ex_dir / "half_done").mkdir()
    (ex_dir / "half_done" / "catalog.json").write_text('{"status": "available"}', "utf-8")
    assert "half_done" not in _by_id(_list(live.url))


def test_broken_catalog_fails_loudly_without_host_path(live, ex_dir):
    folder = _add_exercise(ex_dir, "broken")
    (folder / "catalog.json").write_text("{not json", encoding="utf-8")
    r = httpx.get(live.url + "/api/exercises", timeout=10)
    assert r.status_code == 500
    err = r.json()["error"]
    assert "broken/catalog.json" in err["message"]
    assert str(ex_dir) not in err["message"]


def test_catalog_not_matching_the_contract_is_500_naming_the_field(live, ex_dir):
    """catalog.json 缺鍵：回 500 指出哪個檔、哪個欄位，不回一筆前端 Zod 會整包拒收的資料。"""
    _add_exercise(ex_dir, "half_catalog", {"status": "available"})
    r = httpx.get(live.url + "/api/exercises", timeout=10)
    assert r.status_code == 500, r.text
    message = r.json()["error"]["message"]
    assert message.startswith("half_catalog/catalog.json: does not match the catalog contract: $")
    assert "is a required property" in message
    assert str(ex_dir) not in message


def test_folder_name_that_is_not_a_contract_id_is_500(live, ex_dir):
    """資料夾名不合合約的 id（小寫、數字、底線）：沒有 catalog.json 也一樣擋下。"""
    _add_exercise(ex_dir, "Squat-v2")
    r = httpx.get(live.url + "/api/exercises", timeout=10)
    assert r.status_code == 500, r.text
    message = r.json()["error"]["message"]
    assert message.startswith(
        "exercise folder 'Squat-v2': does not match the catalog contract: $.id"
    )


# ---- standards：經主 MCP ----------------------------------------------------------------


async def _read_via_main_mcp(uri: str) -> Any:
    from fastmcp import Client
    from mcp.types import TextResourceContents

    from groundedcoach.mcp.main import build_main

    async with Client(build_main()) as client:
        contents = await client.read_resource(uri)
    assert isinstance(contents[0], TextResourceContents)
    return json.loads(contents[0].text)


def test_standards_is_the_mcp_resource(live, ex_dir):
    r = httpx.get(live.url + "/api/exercises/bicep_curl/standards", timeout=30)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == asyncio.run(_read_via_main_mcp(RULES_URI))
    assert _contract_errors("standards.schema.json", body) == []
    rule_ids = [c["id"] for c in _read_json(ex_dir / "bicep_curl" / "rules.json")["form_checks"]]
    assert body["exercise"] == "bicep_curl"
    assert [r["rule_id"] for r in body["rules"]] == rule_ids


FAKE_STANDARDS_SERVER = """
from fastmcp import FastMCP

NAMESPACE = "standards"
server = FastMCP(NAMESPACE)


@server.resource("gc://rules/{exercise}", name="rules", mime_type="application/json")
def rules(exercise: str) -> str:
    return '{"exercise": "%s", "from": "fake standards server"}' % exercise
"""


def test_standards_goes_through_the_main_mcp(ex_dir, tmp_path, monkeypatch):
    """不是直接讀 rules.json：把主 MCP 的子 server 換成假的，回應就跟著變。"""
    servers = tmp_path / "servers"
    servers.mkdir()
    (servers / "standards.py").write_text(FAKE_STANDARDS_SERVER, encoding="utf-8")
    monkeypatch.setenv("GC_EXERCISES_DIR", str(ex_dir))
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("GC_MCP_SERVERS_DIR", str(servers))
    with LiveServer(create_app(_settings(tmp_path / "runs", ex_dir))) as srv:
        r = httpx.get(srv.url + "/api/exercises/bicep_curl/standards", timeout=30)
    assert r.status_code == 200, r.text
    assert r.json() == {"exercise": "bicep_curl", "from": "fake standards server"}


def test_invalid_rules_give_500_with_the_reason(live, ex_dir):
    """規則檔不合格（ROY-605 擋下）：回 500，message 是哪一條、缺什麼，不帶主機路徑。"""
    path = ex_dir / "bicep_curl" / "rules.json"
    rules = _read_json(path)
    del rules["form_checks"][1]["source"]
    path.write_text(json.dumps(rules), encoding="utf-8")
    r = httpx.get(live.url + "/api/exercises/bicep_curl/standards", timeout=30)
    assert r.status_code == 500
    message = r.json()["error"]["message"]
    assert "trunk_swing" in message and "missing source" in message
    assert str(ex_dir) not in message


def test_api_and_main_mcp_must_read_the_same_folder(ex_dir, tmp_path, monkeypatch):
    """API 的 exercises_dir 和主 MCP 讀的 GC_EXERCISES_DIR 不同：回 500，不拿別處的規則。"""
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("GC_MCP_SERVERS_DIR", raising=False)
    with LiveServer(create_app(_settings(tmp_path / "runs", ex_dir))) as srv:
        r = httpx.get(srv.url + "/api/exercises/bicep_curl/standards", timeout=30)
    assert r.status_code == 500
    assert "differs from GC_EXERCISES_DIR" in r.json()["error"]["message"]


def _standards_with_servers_dir(ex_dir: Path, tmp_path: Path, monkeypatch, servers: Path):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(ex_dir))
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("GC_MCP_SERVERS_DIR", str(servers))
    monkeypatch.delenv("GC_MCP_STUBS", raising=False)  # 預設 on：缺的元件由 D1c 假站頂著
    with LiveServer(create_app(_settings(tmp_path / "runs", ex_dir))) as srv:
        return httpx.get(srv.url + "/api/exercises/bicep_curl/standards", timeout=30)


def test_main_mcp_that_cannot_start_is_500_without_host_path(ex_dir, tmp_path, monkeypatch):
    missing = tmp_path / "no_such_servers"
    r = _standards_with_servers_dir(ex_dir, tmp_path, monkeypatch, missing)
    assert r.status_code == 500, r.text
    message = r.json()["error"]["message"]
    assert message == "standards unavailable: main MCP failed to start (see server log)"
    assert str(tmp_path) not in r.text


def test_standards_served_only_by_the_stub_is_500(ex_dir, tmp_path, monkeypatch):
    """沒掛真的 standards 子 server 時，D1c 假站會回合約範例的規則；端點不能把它當真的回 200。"""
    servers = tmp_path / "servers"
    servers.mkdir()
    r = _standards_with_servers_dir(ex_dir, tmp_path, monkeypatch, servers)
    assert r.status_code == 500, r.text
    assert "standards sub-server is not mounted" in r.json()["error"]["message"]


# ---- 已知會被擋 ------------------------------------------------------------------------


@pytest.fixture
def file_reads(monkeypatch) -> list[str]:
    """記下程序裡所有 open() 的路徑（server 跑在同一個程序的執行緒）。"""
    seen: list[str] = []
    real_open = builtins.open

    def spy(file, *args, **kwargs):
        seen.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", spy)
    return seen


@pytest.fixture
def mcp_reads(monkeypatch) -> list[str]:
    seen: list[str] = []
    import groundedcoach.api.routes.exercises as route

    real = route.read_rules

    async def spy(app, exercise_id):
        seen.append(exercise_id)
        return await real(app, exercise_id)

    monkeypatch.setattr(route, "read_rules", spy)
    return seen


def _assert_not_found(r: httpx.Response) -> None:
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "not_found"


def test_unknown_exercise_is_404(live, mcp_reads):
    _assert_not_found(httpx.get(live.url + "/api/exercises/no_such_move/standards", timeout=10))
    assert mcp_reads == []


@pytest.mark.parametrize(
    "raw_id",
    [
        "%2e%2e",
        "..%2Fbicep_curl",
        "..%2F..%2F..%2Fetc%2Fpasswd",
        "bicep_curl%2F..%2F..",
        "%2e%2e%5C",
    ],
)
def test_path_traversal_is_404_and_reads_nothing(live, ex_dir, mcp_reads, file_reads, raw_id):
    """驗收 4：id 含 ../ → 404，而且沒有經 MCP 讀規則、沒有開任何 json 檔。

    含 %2F 的在路由就對不到（Starlette 用解碼後的路徑比對）；單一段的由下一條測端點自己的擋法。
    """
    _assert_not_found(_get_raw(live.url, raw_id))
    assert mcp_reads == []
    assert [p for p in file_reads if p.endswith(".json") or "passwd" in p] == []


@pytest.mark.parametrize(
    "raw_id", ["%2e%2e", "%2e", "bicep_curl%2e%2e", "%2e%2e%5C", ".bicep_curl"]
)
def test_single_segment_ids_not_in_the_list_are_404_from_the_endpoint(live, mcp_reads, raw_id):
    """路由對得到、但不在動作清單裡的 id：由端點回 404（不是路由的 404），沒有經 MCP。"""
    r = _get_raw(live.url, raw_id)
    _assert_not_found(r)
    assert r.json()["error"]["message"] == "exercise not found"
    assert mcp_reads == []


def _get_raw(base_url: str, raw_id: str) -> httpx.Response:
    url = httpx.URL(base_url).copy_with(raw_path=f"/api/exercises/{raw_id}/standards".encode())
    with httpx.Client() as client:
        return client.send(httpx.Request("GET", url))


# ---- 真的程序：python -m groundedcoach.api ------------------------------------------------


@pytest.fixture
def api_process(tmp_path):
    proc = ApiProcess(
        tmp_path / "runs",
        tmp_path / "api.log",
        GC_API_OPEN="1",
        GC_API_RUNNER="orchestrator",
        GC_EXERCISES_DIR=str(EXERCISES_DIR),
        GC_MCP_SERVERS_DIR=str(SERVERS_DIR),
    ).start()
    try:
        yield proc
    finally:
        proc.stop()


def test_api_process_serves_catalog_and_standards(api_process):
    """驗收 1、2：真的程序、真的埠。"""
    items = _by_id(_list(api_process.url))
    assert items["bicep_curl"]["status"] == "available"
    r = httpx.get(api_process.url + "/api/exercises/bicep_curl/standards", timeout=30)
    assert r.status_code == 200, r.text
    assert r.json()["exercise"] == "bicep_curl"
    assert _contract_errors("standards.schema.json", r.json()) == []


def test_standards_read_is_in_mcp_audit(api_process, tmp_path):
    """驗收 2：runs/mcp_audit.jsonl 有一列讀 gc://standards/rules/bicep_curl（經過 MCP 的證明）。

    稽核列由主 MCP 的 middleware 寫（ROY-663 步驟 2）：resource 的 name 是掛載後的完整 URI。
    """
    r = httpx.get(api_process.url + "/api/exercises/bicep_curl/standards", timeout=30)
    assert r.status_code == 200, r.text
    audit = tmp_path / "runs" / "mcp_audit.jsonl"
    rows = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    hits = [row for row in rows if row["kind"] == "resource" and row["name"] == RULES_URI]
    assert len(hits) == 1, rows
    assert hits[0]["namespace"] == "standards"
    assert hits[0]["ok"] is True
    assert hits[0]["job_id"] is None  # API 的讀取不屬於任何分析工作


# ---- catalog.json 的內容（彎舉）與 catalog.load -------------------------------------------


def test_bicep_curl_catalog_matches_its_rules():
    cat = _read_json(REAL_CURL / "catalog.json")
    rules = _read_json(REAL_CURL / "rules.json")["form_checks"]
    assert _contract_errors("catalog.schema.json", {"exercises": [cat]}) == []
    assert cat["id"] == "bicep_curl"
    assert cat["status"] == "available"
    assert cat["name"]["en"] and cat["name"]["zh"]
    # 常見錯誤一條對一條規則；鏡頭只建議規則看得到的視角
    assert {e["rule_id"] for e in cat["common_errors"]} <= {c["id"] for c in rules}
    views = {v for c in rules for v in c["applicable_views"]}
    assert cat["camera"]["views"] and set(cat["camera"]["views"]) <= views
    assert set(cat["rest_sec_by_level"]) == LEVELS
    assert all(isinstance(v, int) and v > 0 for v in cat["rest_sec_by_level"].values())


def test_catalog_load(tmp_path):
    from groundedcoach.exercises import catalog

    _add_exercise(tmp_path, "no_catalog")
    assert catalog.load("no_catalog", tmp_path) is None
    assert catalog.load("missing_folder", tmp_path) is None

    _add_exercise(tmp_path, "no_id", {"status": "available"})
    assert catalog.load("no_id", tmp_path) == {"id": "no_id", "status": "available"}

    _add_exercise(tmp_path, "wrong_id", {"id": "other", "status": "available"})
    with pytest.raises(GCError, match=r"wrong_id/catalog.json: id 'other'"):
        catalog.load("wrong_id", tmp_path)

    folder = _add_exercise(tmp_path, "big5")
    (folder / "catalog.json").write_bytes('{"name": "彎舉"}'.encode("big5"))
    with pytest.raises(GCError, match=r"big5/catalog.json: cannot read \(UnicodeDecodeError\)"):
        catalog.load("big5", tmp_path)

    for bad in ("../bicep_curl", "a/b", "", "..", "x\\y"):
        with pytest.raises(GCError, match="invalid exercise id"):
            catalog.load(bad, tmp_path)


def test_catalog_load_defaults_to_the_package_folder(monkeypatch):
    from groundedcoach.exercises import catalog

    monkeypatch.delenv("GC_EXERCISES_DIR", raising=False)
    assert catalog.load("bicep_curl") == _read_json(REAL_CURL / "catalog.json")
