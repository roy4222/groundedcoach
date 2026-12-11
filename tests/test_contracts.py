"""ROY-677（D1c）：groundedcoach.contracts 與 scripts/contract_check.py。

合約（C1、C1c）還沒全部匯出，也要測 repo 合約還沒有的寫法（跨檔 $ref、根是陣列的 schema、
README 對照表的備註），所以這裡在暫存資料夾寫一份迷你合約（結構照 contracts/），
用 GC_CONTRACTS_DIR 指過去；要弄壞的測試只改暫存的那份。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from groundedcoach import contracts
from groundedcoach.config import REPO_ROOT
from groundedcoach.contracts import ExampleNotFound, SchemaNotFound
from groundedcoach.errors import GCError

SCRIPT = REPO_ROOT / "scripts" / "contract_check.py"

# 迷你合約：相對 contracts/ 的路徑 → 內容（.json 寫成 JSON，其他照字串寫）
_MINI: dict[str, object] = {
    "README.md": "# 測試用迷你合約（ROY-677）\n\n結構照 contracts/：`schema/` 匯出檔、`fixtures/<概念>/` 範例、`mcp/` 命名表。\n\n| `--schema` 名 | 匯出檔 | 檔裡的 schema |\n| -- | -- | -- |\n| session | `contracts/schema/session.schema.json` | Session |\n| job_status | `contracts/schema/job.schema.json` | JobStatus |\n| event | `contracts/schema/job.schema.json` | ProgressEvent |\n",
    "fixtures/history/recent.json": [
        {"session_id": "demo_session", "exercise": "bicep_curl"},
        {"session_id": "demo_session_2", "exercise": "squat"},
    ],
    "fixtures/job/done.json": {"job_id": "job_demo", "state": "done", "error": None},
    "fixtures/job/events.json": [
        {"seq": 1, "job_id": "job_demo", "phase": "start"},
        {"seq": 2, "job_id": "job_demo", "phase": "mcp_call"},
        {"seq": 3, "job_id": "job_demo", "phase": "end"},
    ],
    "fixtures/job/failed.json": {
        "job_id": "job_demo",
        "state": "failed",
        "error": {"code": "timeout", "message": "pose 站逾時"},
    },
    "fixtures/job/invalid/missing_state.json": {"job_id": "job_demo", "error": None},
    "fixtures/judge_result/rep1.json": {
        "rep": 1,
        "question_id": "trunk_swing",
        "probabilities": {"yes": 0.1, "no": 0.9},
        "judgeable": True,
    },
    "fixtures/session/bicep_curl.json": {
        "session_id": "demo_session",
        "exercise": "bicep_curl",
        "reps": [{"rep": 1, "min_elbow": 41.5}, {"rep": 2, "min_elbow": None}],
        "keyframes": [
            {"id": "rep1_bottom", "rep": 1, "role": "bottom"},
            {"id": "rep1_top", "rep": 1, "role": "top"},
        ],
    },
    "fixtures/user_profile/default.json": {
        "user_id": "demo_user",
        "level": "beginner",
        "is_default": True,
    },
    "mcp/coach.json": {
        "namespace": "coach",
        "description": "測試用：只有 prompt。",
        "tools": [],
        "resources": [],
        "prompts": [
            {
                "local_name": "report",
                "mounted_name": "coach_report",
                "description": "寫報告四段的提示詞。",
                "params": [
                    {
                        "name": "session_id",
                        "type": "string",
                        "required": True,
                        "description": "分析結果的代號",
                    },
                    {
                        "name": "lang",
                        "type": "string",
                        "required": False,
                        "description": "en 或 zh",
                    },
                ],
                "owner_ticket": "ROY-654",
                "verified": False,
                "deferred": False,
            }
        ],
    },
    "mcp/invalid/judge.json": {
        "$comment": "壞檔：load_naming_table 不收 invalid/ 底下的檔。",
        "namespace": "judge",
        "tools": [{"local_name": "ask_rep"}],
    },
    "mcp/judge.json": {
        "namespace": "judge",
        "description": "測試用：一個唯讀工具＋一個延後工具。",
        "tools": [
            {
                "local_name": "ask_rep",
                "mounted_name": "judge_ask_rep",
                "description": "問某一下的固定選項題。",
                "params": [
                    {
                        "name": "session_id",
                        "type": "string",
                        "required": True,
                        "description": "分析結果的代號",
                    },
                    {"name": "rep", "type": "integer", "required": True, "description": "第幾下"},
                    {
                        "name": "keyframe_ids",
                        "type": "array",
                        "items": "string",
                        "required": True,
                        "description": "關鍵幀",
                    },
                    {
                        "name": "question_ids",
                        "type": "array",
                        "items": "string",
                        "required": False,
                        "description": "題號",
                    },
                ],
                "returns": "judge_result[]",
                "read_only": True,
                "example": "contracts/fixtures/judge_result/",
                "owner_ticket": "ROY-606",
                "verified": False,
                "deferred": False,
            },
            {
                "local_name": "classify_rep",
                "mounted_name": "judge_classify_rep",
                "description": "延後項目：不比對、不起假站。",
                "params": [
                    {
                        "name": "session_id",
                        "type": "string",
                        "required": True,
                        "description": "分析結果的代號",
                    }
                ],
                "returns": "judge_result[]",
                "read_only": True,
                "example": "contracts/fixtures/judge_result/",
                "owner_ticket": "X14",
                "verified": False,
                "deferred": True,
            },
        ],
        "resources": [],
        "prompts": [],
    },
    "mcp/profile.json": {
        "namespace": "profile",
        "description": "測試用：唯讀＋寫入工具、一個 resource 模板。",
        "tools": [
            {
                "local_name": "get",
                "mounted_name": "profile_get",
                "description": "取使用者背景。",
                "params": [
                    {
                        "name": "user_id",
                        "type": "string",
                        "required": True,
                        "pattern": "^[a-z0-9_-]{3,64}$",
                        "description": "使用者代號",
                    }
                ],
                "returns": "user_profile",
                "read_only": True,
                "example": "contracts/fixtures/user_profile/",
                "owner_ticket": "ROY-675",
                "verified": False,
                "deferred": False,
            },
            {
                "local_name": "save",
                "mounted_name": "profile_save",
                "description": "存使用者背景。",
                "params": [
                    {
                        "name": "user_id",
                        "type": "string",
                        "required": True,
                        "pattern": "^[a-z0-9_-]{3,64}$",
                        "description": "使用者代號",
                    },
                    {
                        "name": "profile",
                        "type": "object",
                        "required": True,
                        "description": "UserProfile 內容",
                    },
                ],
                "returns": "user_profile",
                "read_only": False,
                "audit": "redact_args",
                "example": "contracts/fixtures/user_profile/",
                "owner_ticket": "ROY-675",
                "verified": False,
                "deferred": False,
            },
        ],
        "resources": [
            {
                "local_uri": "user://{user_id}",
                "mounted_uri": "user://profile/{user_id}",
                "template": True,
                "description": "使用者背景（唯讀）。",
                "returns": "user_profile",
                "example": "contracts/fixtures/user_profile/",
                "owner_ticket": "ROY-675",
                "verified": False,
                "deferred": False,
            }
        ],
        "prompts": [],
    },
    "mcp/session.json": {
        "namespace": "session",
        "description": "測試用：檔案範例、JSON 指標範例、範例檔還不存在的寫入工具。",
        "tools": [
            {
                "local_name": "get_session",
                "mounted_name": "session_get_session",
                "description": "取整份 session。",
                "params": [
                    {
                        "name": "session_id",
                        "type": "string",
                        "required": True,
                        "description": "分析結果的代號",
                    }
                ],
                "returns": "session",
                "read_only": True,
                "example": "contracts/fixtures/session/bicep_curl.json",
                "owner_ticket": "ROY-675",
                "verified": False,
                "deferred": False,
            },
            {
                "local_name": "get_rep_table",
                "mounted_name": "session_get_rep_table",
                "description": "每一下一列。",
                "params": [
                    {
                        "name": "session_id",
                        "type": "string",
                        "required": True,
                        "description": "分析結果的代號",
                    }
                ],
                "returns": "rep_row[]",
                "read_only": True,
                "example": "contracts/fixtures/session/bicep_curl.json#/reps",
                "owner_ticket": "ROY-675",
                "verified": False,
                "deferred": False,
            },
            {
                "local_name": "save_report",
                "mounted_name": "session_save_report",
                "description": "存報告（schema 與範例檔都還沒有）。",
                "params": [
                    {
                        "name": "user_id",
                        "type": "string",
                        "required": True,
                        "pattern": "^[a-z0-9_-]{3,64}$",
                        "description": "使用者代號",
                    },
                    {
                        "name": "session_id",
                        "type": "string",
                        "required": True,
                        "description": "分析結果的代號",
                    },
                    {
                        "name": "report",
                        "type": "object",
                        "required": True,
                        "description": "Report 內容",
                    },
                ],
                "returns": "report",
                "read_only": False,
                "example": "contracts/fixtures/report/",
                "owner_ticket": "ROY-675",
                "verified": False,
                "deferred": False,
            },
        ],
        "resources": [],
        "prompts": [],
    },
    "mcp/standards.json": {
        "namespace": "standards",
        "description": "測試用：一個 resource 模板、一個固定 URI 的 resource，都沒有 schema。",
        "tools": [],
        "resources": [
            {
                "local_uri": "gc://rules/{exercise}",
                "mounted_uri": "gc://standards/rules/{exercise}",
                "template": True,
                "description": "一個動作的規則。",
                "returns": None,
                "example": None,
                "owner_ticket": "ROY-605",
                "verified": False,
                "deferred": False,
            },
            {
                "local_uri": "gc://index",
                "mounted_uri": "gc://standards/index",
                "template": False,
                "description": "動作清單。",
                "returns": None,
                "example": None,
                "owner_ticket": "ROY-605",
                "verified": False,
                "deferred": False,
            },
        ],
        "prompts": [],
    },
    "mcp/verifier.json": {
        "namespace": "verifier",
        "description": "測試用：returns 與 example 都是 null 的工具。",
        "tools": [
            {
                "local_name": "check_claim",
                "mounted_name": "verifier_check_claim",
                "description": "查核一句教練說法。",
                "params": [
                    {
                        "name": "session_id",
                        "type": "string",
                        "required": True,
                        "description": "分析結果的代號",
                    },
                    {
                        "name": "claim_text",
                        "type": "string",
                        "required": True,
                        "description": "要查核的那一句",
                    },
                ],
                "returns": None,
                "read_only": True,
                "example": None,
                "owner_ticket": "D6b4",
                "verified": False,
                "deferred": False,
            }
        ],
        "resources": [],
        "prompts": [],
    },
    "schema/common.schema.json": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": {
            "Error": {
                "type": "object",
                "additionalProperties": False,
                "required": ["code", "message"],
                "properties": {"code": {"type": "string"}, "message": {"type": "string"}},
            },
            "LocalizedText": {
                "type": "object",
                "additionalProperties": False,
                "required": ["en"],
                "properties": {"en": {"type": "string"}, "zh": {"type": "string"}},
            },
        },
    },
    "schema/history.schema.json": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "History",
        "type": "array",
        "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["session_id", "exercise"],
            "properties": {"session_id": {"type": "string"}, "exercise": {"type": "string"}},
        },
    },
    "schema/job.schema.json": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": {
            "JobStatus": {
                "type": "object",
                "additionalProperties": False,
                "required": ["job_id", "state", "error"],
                "properties": {
                    "job_id": {"type": "string"},
                    "state": {"enum": ["queued", "running", "done", "failed"]},
                    "error": {
                        "anyOf": [{"$ref": "common.schema.json#/$defs/Error"}, {"type": "null"}]
                    },
                },
            },
            "ProgressEvent": {
                "type": "object",
                "additionalProperties": False,
                "required": ["seq", "job_id", "phase"],
                "properties": {
                    "seq": {"type": "integer", "minimum": 1},
                    "job_id": {"type": "string"},
                    "phase": {"enum": ["start", "progress", "end", "mcp_call"]},
                },
            },
        },
    },
    "schema/judge_result.schema.json": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "JudgeResult",
        "type": "object",
        "additionalProperties": False,
        "required": ["rep", "question_id", "probabilities", "judgeable"],
        "properties": {
            "rep": {"type": "integer"},
            "question_id": {"type": "string"},
            "probabilities": {"type": "object", "additionalProperties": {"type": "number"}},
            "judgeable": {"type": "boolean"},
        },
    },
    "schema/session.schema.json": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Session",
        "type": "object",
        "additionalProperties": False,
        "required": ["session_id", "exercise", "reps", "keyframes"],
        "properties": {
            "session_id": {"type": "string"},
            "exercise": {"type": "string"},
            "reps": {"type": "array", "items": {"$ref": "#/$defs/RepRow"}},
            "keyframes": {"type": "array", "items": {"$ref": "#/$defs/Keyframe"}},
        },
        "$defs": {
            "RepRow": {
                "type": "object",
                "additionalProperties": False,
                "required": ["rep", "min_elbow"],
                "properties": {
                    "rep": {"type": "integer"},
                    "min_elbow": {"type": ["number", "null"]},
                },
            },
            "Keyframe": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "rep", "role"],
                "properties": {
                    "id": {"type": "string"},
                    "rep": {"type": "integer"},
                    "role": {"enum": ["bottom", "mid", "top"]},
                },
            },
        },
    },
    "schema/user_profile.schema.json": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "UserProfile",
        "type": "object",
        "additionalProperties": False,
        "required": ["user_id", "level", "is_default"],
        "properties": {
            "user_id": {"type": "string", "pattern": "^[a-z0-9_-]{3,64}$"},
            "level": {"enum": ["beginner", "intermediate", "advanced"]},
            "is_default": {"type": "boolean"},
        },
    },
}


def write_mini_contracts(root: Path) -> Path:
    for rel, content in _MINI.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        text = (
            content
            if isinstance(content, str)
            else json.dumps(content, ensure_ascii=False, indent=2)
        )
        path.write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def cdir(tmp_path, monkeypatch) -> Path:
    d = write_mini_contracts(tmp_path / "contracts")
    monkeypatch.setenv("GC_CONTRACTS_DIR", str(d))
    return d


def _session(cdir: Path) -> dict:
    return json.loads((cdir / "fixtures/session/bicep_curl.json").read_text(encoding="utf-8"))


def _write(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _run(*args: str, cdir: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "GC_CONTRACTS_DIR": str(cdir)}
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=REPO_ROOT,
    )


# ---- validate ---------------------------------------------------------------------------


def test_valid_fixture_has_no_problems(cdir):
    assert contracts.validate("session", _session(cdir)) == []


def test_missing_required_field_names_the_field_and_path(cdir):
    data = _session(cdir)
    del data["reps"][0]["min_elbow"]
    assert contracts.validate("session", data) == ["$.reps[0]: 'min_elbow' is a required property"]


def test_problems_are_ordered_by_numeric_index(cdir):
    data = _session(cdir)
    data["reps"] = [{"rep": i, "min_elbow": 40.0} for i in range(1, 12)]
    data["reps"][10]["min_elbow"] = "deep"
    data["reps"][2]["min_elbow"] = "deep"
    problems = contracts.validate("session", data)
    assert [p.split(":")[0] for p in problems] == ["$.reps[2].min_elbow", "$.reps[10].min_elbow"]


def test_extra_key_and_wrong_enum_are_reported(cdir):
    data = _session(cdir)
    data["score"] = 87
    data["keyframes"][1]["role"] = "peak"
    problems = contracts.validate("session", data)
    assert len(problems) == 2
    assert problems[0].startswith("$: Additional properties are not allowed ('score'")
    assert problems[1].startswith("$.keyframes[1].role: 'peak' is not one of")


def test_defs_are_reachable_by_snake_case_and_own_name(cdir):
    assert contracts.validate("keyframe", {"id": "rep1_top", "rep": 1, "role": "top"}) == []
    assert contracts.validate("Keyframe", {"id": "rep1_top", "rep": 1, "role": "top"}) == []
    assert contracts.validate("rep_row", {"rep": 1}) == ["$: 'min_elbow' is a required property"]


def test_readme_table_maps_names_that_are_not_derivable(cdir):
    """C1 的對照表：event → job.schema.json 的 ProgressEvent（蛇形是 progress_event，推不出 event）。"""
    event = {"seq": 1, "job_id": "j", "phase": "start"}
    assert contracts.validate("event", event) == []
    assert contracts.validate("event", {**event, "seq": 0}) == [
        "$.seq: 0 is less than the minimum of 1"
    ]


def test_readme_row_with_unknown_schema_is_not_mapped_to_the_whole_file(cdir):
    readme = cdir / "README.md"
    readme.write_text(
        readme.read_text(encoding="utf-8")
        + "| rep_row | `contracts/schema/session.schema.json` | Rep |\n"
        + "| ghost | `contracts/schema/session.schema.json` | Ghost |\n"
        + "| history_list | `contracts/schema/history.schema.json` | History（步驟 2 加） |\n",
        encoding="utf-8",
    )
    # Rep 不在 $defs：這一列不採用，rep_row 照 $defs 的 RepRow 對，不會對到整份 Session
    assert contracts.validate("rep_row", {"rep": 1, "min_elbow": 40.0}) == []
    with pytest.raises(SchemaNotFound, match="'ghost'"):
        contracts.validate("ghost", {})
    # 右欄後面有備註照樣認
    assert contracts.validate("history_list", []) == []


def test_cross_file_ref_resolves(cdir):
    """job.schema.json 的 error 指到 common.schema.json#/$defs/Error。"""
    ok = {"job_id": "j", "state": "failed", "error": {"code": "timeout", "message": "x"}}
    assert contracts.validate("job_status", ok) == []
    # 物件｜null：給了物件就講物件缺什麼，不講「不是 null」
    bad = {**ok, "error": {"code": "timeout"}}
    assert contracts.validate("job_status", bad) == ["$.error: 'message' is a required property"]
    wrong_type = {**ok, "error": "boom"}
    assert contracts.validate("job_status", wrong_type) == [
        "$.error: 'boom' is not valid under any of the given schemas"
    ]


def test_array_suffix_validates_each_item(cdir):
    events = json.loads((cdir / "fixtures/job/events.json").read_text(encoding="utf-8"))
    assert contracts.validate("event[]", events) == []
    events[1]["phase"] = "halfway"
    assert contracts.validate("event[]", events) == [
        "$[1].phase: 'halfway' is not one of ['start', 'progress', 'end', 'mcp_call']"
    ]
    assert contracts.validate("event[]", events[0]) == [
        "$: {'seq': 1, 'job_id': 'job_demo', 'phase': 'start'} is not of type 'array'"
    ]


def test_unknown_schema_raises_with_known_names(cdir):
    with pytest.raises(SchemaNotFound, match=r"'report'.*已知：.*session"):
        contracts.validate("report", {})
    assert not contracts.has_schema("report[]")
    assert contracts.has_schema("judge_result[]")


def test_edited_schema_is_picked_up(cdir):
    path = cdir / "schema/user_profile.schema.json"
    profile = {"user_id": "demo_user", "level": "beginner", "is_default": True}
    assert contracts.validate("user_profile", profile) == []
    schema = json.loads(path.read_text(encoding="utf-8"))
    schema["required"].append("height_cm")
    _write(path, schema)
    assert contracts.validate("user_profile", profile) == ["$: 'height_cm' is a required property"]


def test_default_dir_is_repo_contracts(monkeypatch):
    monkeypatch.delenv("GC_CONTRACTS_DIR", raising=False)
    assert contracts.contracts_dir() == REPO_ROOT / "contracts"


# ---- 範例檔 -----------------------------------------------------------------------------


def test_load_example_folder_file_and_pointer(cdir):
    first = contracts.load_example("contracts/fixtures/job/")
    assert first == {"job_id": "job_demo", "state": "done", "error": None}  # done < events < failed
    assert contracts.load_example("contracts/fixtures/session/bicep_curl.json") == _session(cdir)
    assert contracts.load_example("contracts/fixtures/session/bicep_curl.json#/reps/1") == {
        "rep": 2,
        "min_elbow": None,
    }


@pytest.mark.parametrize(
    ("ref", "error", "message"),
    [
        ("contracts/fixtures/report/", ExampleNotFound, "沒有 .json 範例檔"),
        ("contracts/fixtures/session/nope.json", ExampleNotFound, "找不到"),
        ("contracts/fixtures/session/bicep_curl.json#/track", GCError, "JSON 指標 /track 找不到值"),
        ("fixtures/session/bicep_curl.json", GCError, "要從 contracts/ 寫起"),
        ("contracts/../../etc/passwd", GCError, "跑出合約資料夾"),
    ],
)
def test_load_example_errors(cdir, ref, error, message):
    with pytest.raises(error, match=message):
        contracts.load_example(ref)


def test_broken_example_json_is_an_error_not_missing(cdir):
    (cdir / "fixtures/user_profile/default.json").write_text("{", encoding="utf-8")
    with pytest.raises(GCError, match="default.json: JSON 壞掉") as e:
        contracts.load_example("contracts/fixtures/user_profile/")
    assert not isinstance(e.value, ExampleNotFound)


def test_fixture_files_skip_invalid_and_concepts_map_to_schemas(cdir):
    names = [f"{p.parent.name}/{p.name}" for p in contracts.fixture_files()]
    assert names == [
        "history/recent.json",
        "job/done.json",
        "job/events.json",
        "job/failed.json",
        "judge_result/rep1.json",
        "session/bicep_curl.json",
        "user_profile/default.json",
    ]
    assert contracts.fixture_schema_names("job") == ["job_status", "event"]
    assert contracts.fixture_schema_names("session") == ["session", "rep_row", "keyframe"]
    assert contracts.fixture_schema_names("report") == []


# ---- 命名表 -----------------------------------------------------------------------------


def test_naming_table_flattens_every_component(cdir):
    table = contracts.load_naming_table()
    by_name = {e.mounted: e for e in table}
    assert sorted((e.kind, e.mounted) for e in table) == [
        ("prompt", "coach_report"),
        ("resource", "gc://standards/index"),
        ("template", "gc://standards/rules/{exercise}"),
        ("template", "user://profile/{user_id}"),
        ("tool", "judge_ask_rep"),
        ("tool", "judge_classify_rep"),
        ("tool", "profile_get"),
        ("tool", "profile_save"),
        ("tool", "session_get_rep_table"),
        ("tool", "session_get_session"),
        ("tool", "session_save_report"),
        ("tool", "verifier_check_claim"),
    ]
    save = by_name["profile_save"]
    assert (save.local, save.read_only, save.audit, save.returns) == (
        "save",
        False,
        "redact_args",
        "user_profile",
    )
    assert by_name["judge_classify_rep"].deferred is True
    assert by_name["user://profile/{user_id}"].local == "user://{user_id}"


def test_naming_table_missing_or_broken(cdir):
    path = cdir / "mcp/verifier.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    del doc["tools"][0]["mounted_name"]
    _write(path, doc)
    with pytest.raises(GCError, match=r"verifier.json tools\[0\]: 缺 mounted_name"):
        contracts.load_naming_table()
    shutil.rmtree(cdir / "mcp")
    with pytest.raises(GCError, match="找不到 MCP 命名表"):
        contracts.load_naming_table()


def test_naming_table_param_without_type_is_rejected(cdir):
    path = cdir / "mcp/verifier.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    del doc["tools"][0]["params"][1]["type"]
    _write(path, doc)
    with pytest.raises(GCError, match=r"verifier.json tools\[0\] params\[1\] claim_text: 缺 type"):
        contracts.load_naming_table()


def test_repo_naming_table_loads():
    """repo 的正本（C1g）讀得進來，每個 namespace 都有東西。"""
    table = contracts.load_naming_table(contracts_dir=REPO_ROOT / "contracts")
    assert {e.namespace for e in table} >= {"judge", "profile", "session", "vision"}
    assert all(e.mounted for e in table)


# ---- scripts/contract_check.py ----------------------------------------------------------


def test_cli_schema_green_and_red(cdir):
    good = _run("--schema", "session", str(cdir / "fixtures/session/bicep_curl.json"), cdir=cdir)
    assert good.returncode == 0, good.stdout + good.stderr
    assert "PASS" in good.stdout

    data = _session(cdir)
    del data["reps"][0]["min_elbow"]
    bad_file = cdir / "bad_session.json"
    _write(bad_file, data)
    bad = _run("--schema", "session", str(bad_file), cdir=cdir)
    assert bad.returncode == 1
    assert "$.reps[0]: 'min_elbow' is a required property" in bad.stdout


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("--schema", "session"),
        ("--all-fixtures", "x.json"),
        ("--schema", "nope", "contracts/fixtures/session/bicep_curl.json"),  # 檔在、schema 名不在
        ("--schema", "session", "no-such-file.json"),
    ],
)
def test_cli_usage_errors_exit_2(cdir, args):
    assert _run(*args, cdir=cdir).returncode == 2


def test_cli_all_fixtures(cdir):
    green = _run("--all-fixtures", cdir=cdir)
    assert green.returncode == 0, green.stdout + green.stderr
    assert "PASS  fixtures/job/events.json（event[]）" in green.stdout
    assert "PASS  fixtures/job/failed.json（job_status）" in green.stdout
    # history 的 schema 本身就是陣列：不能再包一層 history[]
    assert "PASS  fixtures/history/recent.json（history）" in green.stdout
    assert "fixtures: 7 PASS, 0 FAIL, 0 SKIP" in green.stdout

    profile = cdir / "fixtures/user_profile/default.json"
    data = json.loads(profile.read_text(encoding="utf-8"))
    del data["level"]
    _write(profile, data)
    red = _run("--all-fixtures", cdir=cdir)
    assert red.returncode == 1
    assert "FAIL  fixtures/user_profile/default.json" in red.stdout
    assert "$: 'level' is a required property" in red.stdout


def test_cli_all_stubs_calls_every_stub_and_validates(cdir):
    green = _run("--all-stubs", cdir=cdir)
    assert green.returncode == 0, green.stdout + green.stderr
    out = green.stdout
    # 單一物件的範例包成陣列，才合 judge_result[]
    assert (
        "PASS  tool     judge_ask_rep（judge_result[] ← contracts/fixtures/judge_result/）" in out
    )
    assert "PASS  tool     session_get_rep_table（rep_row[] ←" in out
    assert "PASS  template user://profile/{user_id}（user_profile ←" in out
    assert "PASS  prompt   coach_report" in out
    assert "SKIP  tool     session_save_report（schema report 還沒匯出）" in out
    assert "SKIP  tool     verifier_check_claim（命名表 returns: null）" in out
    assert "judge_classify_rep" not in out  # 延後項目不起假站
    assert "stubs: 7 PASS, 0 FAIL, 4 SKIP" in out

    strict = _run("--all-stubs", "--strict", cdir=cdir)
    assert strict.returncode == 1


def test_cli_all_stubs_broken_example_pointer_fails_that_row_only(cdir):
    path = cdir / "mcp/profile.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["tools"][0]["example"] = "contracts/fixtures/user_profile/default.json#/nope"
    _write(path, doc)
    red = _run("--all-stubs", cdir=cdir)
    print(red.stdout)
    assert red.returncode == 1
    assert "FAIL  tool     profile_get（user_profile ← 沒有範例檔，回空物件）" in red.stdout
    assert (
        "範例檔讀不出來：contracts/fixtures/user_profile/default.json#/nope: JSON 指標 /nope 找不到值"
        in red.stdout
    )
    assert (
        "PASS  tool     profile_save（user_profile ← contracts/fixtures/user_profile/）"
        in red.stdout
    )
    assert "stubs: 6 PASS, 1 FAIL, 4 SKIP" in red.stdout


def test_cli_all_stubs_broken_example_is_not_hidden_by_fallback_or_skip(cdir):
    """命名表的範例壞了：改用同名備援、或沒有 schema 可驗時，也要 FAIL，不能 PASS／SKIP。"""
    profile = cdir / "mcp/profile.json"
    doc = json.loads(profile.read_text(encoding="utf-8"))
    doc["tools"][0]["example"] = "contracts/fixtures/user_profile/default.json#/nope"
    _write(profile, doc)
    fallback = cdir / "fixtures/profile_get/default.json"  # 和元件同名的備援，內容合格
    fallback.parent.mkdir()
    _write(fallback, {"user_id": "demo_user", "level": "beginner", "is_default": True})

    session = cdir / "mcp/session.json"
    doc = json.loads(session.read_text(encoding="utf-8"))
    doc["tools"][2]["example"] = (
        "contracts/fixtures/session/bicep_curl.json#/nope"  # report 沒 schema
    )
    _write(session, doc)

    red = _run("--all-stubs", cdir=cdir)
    print(red.stdout)
    assert red.returncode == 1
    assert (
        "FAIL  tool     profile_get（user_profile ← contracts/fixtures/profile_get/）" in red.stdout
    )
    assert "FAIL  tool     session_save_report（範例檔壞了）" in red.stdout
    assert red.stdout.count("範例檔讀不出來：") == 2
    assert "stubs: 6 PASS, 2 FAIL, 3 SKIP" in red.stdout


def test_cli_all_stubs_red_when_example_loses_a_required_field(cdir):
    profile = cdir / "fixtures/user_profile/default.json"
    data = json.loads(profile.read_text(encoding="utf-8"))
    del data["is_default"]
    _write(profile, data)
    red = _run("--all-stubs", cdir=cdir)
    assert red.returncode == 1
    assert "FAIL  tool     profile_get（user_profile ←" in red.stdout
    assert "$: 'is_default' is a required property" in red.stdout
