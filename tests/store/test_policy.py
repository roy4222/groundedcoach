"""ROY-647 D5a3 步驟 1：個人化策略（profile_get_policy）。

驗收對照：1 三位使用者不同、2 每條調整有依據、3 缺依據被擋＋未知程度用新手、
4 不碰門檻（輸出沒有門檻鍵；表裡加門檻調整 → 載入報錯）。
背景從 $GC_DATA_DIR/users/<id>/profile.json 讀（ROY-675 的配置；它合併前由 policy 的暫時讀法讀）。
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import re
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from groundedcoach.config import REPO_ROOT
from groundedcoach.errors import GCError
from groundedcoach.mcp.main import build_main
from groundedcoach.mcp.settings import McpSettings
from groundedcoach.store import policy

PERSONA = Path(__file__).resolve().parents[1] / "fixtures" / "persona"
DEMO_USERS = ("demo_novice", "demo_injured", "demo_advanced")
URL_RE = re.compile(r"^https?://[^\s/]+\.\S+$")
THRESHOLD_KEYS = {"value", "values", "threshold", "thresholds", "op", "feature"}


def persona(kind: str, user_id: str) -> dict:
    return json.loads((PERSONA / kind / f"{user_id}.json").read_text(encoding="utf-8"))


def seed_profile(data_dir: Path, profile: dict) -> None:
    path = data_dir / "users" / profile["user_id"] / "profile.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path / "data"
    monkeypatch.setenv("GC_DATA_DIR", str(d))
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("GC_MCP_STUBS", "off")  # D1c 的假站不補（D1c 合併前沒有作用）
    for user_id in DEMO_USERS:
        seed_profile(d, persona("user_profile", user_id))
    return d


def table_copy(tmp_path: Path, edit) -> Path:
    """把正式的表複製到暫存檔，用 edit(raw) 改一處，回暫存檔路徑。"""
    raw = json.loads(policy.TABLE_PATH.read_text(encoding="utf-8"))
    edit(raw)
    path = tmp_path / "policy_table.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return path


def walk_keys(obj: Any) -> list[str]:
    """obj 裡每一層的鍵。"""
    keys: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            keys += [key, *walk_keys(value)]
    elif isinstance(obj, list):
        for value in obj:
            keys += walk_keys(value)
    return keys


# ── 驗收 1：三位使用者三份都不同 ──────────────────────────────────────────────────────


def test_three_demo_users_get_their_contract_policy(data_dir: Path) -> None:
    got = {u: policy.get_policy(u, "bicep_curl") for u in DEMO_USERS}
    for user_id in DEMO_USERS:
        assert got[user_id] == persona("policy", user_id)

    novice, injured, advanced = (got[u] for u in DEMO_USERS)
    assert (novice["max_to_fix"], novice["tone"]) == (2, "plain")
    assert "shoulder" in injured["escalate_joints"]
    assert injured["cautions"] and all(c["basis"] == "injury:shoulder" for c in injured["cautions"])
    assert any("肩" in c["text"] for c in injured["cautions"])
    assert advanced["max_to_fix"] == 3
    # 不是只差一個欄位：兩兩比較，差的欄位都不只一個
    for a, b in ((novice, injured), (novice, advanced), (injured, advanced)):
        diff = {k for k in policy.POLICY_FIELDS if k != "user_id" and a[k] != b[k]}
        assert len(diff) >= 2, diff


def test_output_follows_the_contract_fields(data_dir: Path) -> None:
    for user_id in DEMO_USERS:
        out = policy.get_policy(user_id, "bicep_curl")
        assert tuple(out) == policy.POLICY_FIELDS
        assert out["value_status"] == "proposed"
        for c in out["cautions"]:
            assert set(c) == {"text", "basis"}
            assert re.match(r"^(?:default|(?:injury|level|frequency):[a-z0-9_]+)$", c["basis"])


def test_cautions_follow_exercise_and_language(data_dir: Path) -> None:
    injured_en = {**persona("user_profile", "demo_injured"), "lang": "en"}
    out = policy.build_policy("demo_injured", "bicep_curl", injured_en)
    assert all(c["text"].isascii() for c in out["cautions"])
    # 彎舉專用的「上臂晃動」提醒，換成深蹲就不出現；通用的肩傷提醒還在
    squat = policy.get_policy("demo_injured", "goblet_squat")
    assert [c["text"] for c in squat["cautions"]] == ["肩膀不要聳起或往前推；肩痛就停下來。"]
    assert squat["escalate_joints"] == ["shoulder"]


def test_injury_cautions_come_before_level_cautions(data_dir: Path) -> None:
    profile = {
        **persona("user_profile", "demo_novice"),
        "injuries": [{"area": "knee", "note": None}],
    }
    out = policy.build_policy("demo_novice", "goblet_squat", profile)
    assert [c["basis"] for c in out["cautions"]] == ["injury:knee", "level:beginner"]
    assert out["escalate_joints"] == ["knee"]


def test_every_injury_area_in_the_contract_has_an_entry() -> None:
    # 合約 C1c 的 InjuryArea（contracts/src/user_profile.ts）
    areas = {"neck", "shoulder", "elbow", "wrist", "lower_back", "hip", "knee", "ankle"}
    assert set(policy.load_table()["injuries"]) == areas


# ── 驗收 2：每條調整都有依據 ────────────────────────────────────────────────────────


def table_adjustments(table: dict) -> list[tuple[str, dict]]:
    out = []
    for name, group in (("levels", table["levels"]), ("injuries", table["injuries"])):
        for key, entry in group.items():
            out.append((f"{name}.{key}", entry))
            out += [(f"{name}.{key}.cautions[{i}]", c) for i, c in enumerate(entry["cautions"])]
    return out


def test_every_adjustment_has_a_basis() -> None:
    raw = json.loads(policy.TABLE_PATH.read_text(encoding="utf-8"))
    assert raw["value_status"] == "proposed"  # 目前都是提案值，表裡寫明
    adjustments = table_adjustments(raw)
    assert len(adjustments) >= 3 + 8  # 三個程度、八種傷病，加上各自的注意事項
    for where, entry in adjustments:
        basis = entry.get("basis")
        assert basis == "proposed" or (isinstance(basis, str) and URL_RE.match(basis)), where


# ── 驗收 3：缺依據被擋；未知程度用新手並標 fallback ──────────────────────────────────


@pytest.mark.parametrize(
    "edit",
    [
        lambda t: t["levels"]["beginner"].pop("basis"),
        lambda t: t["injuries"]["shoulder"]["cautions"][1].pop("basis"),
        lambda t: t["levels"]["advanced"].update(basis=""),
        lambda t: t["injuries"]["knee"].update(basis="見教科書"),  # 不是網址也不是 proposed
    ],
    ids=["level-without-basis", "caution-without-basis", "empty-basis", "made-up-basis"],
)
def test_adjustment_without_basis_is_rejected_at_load(tmp_path: Path, edit) -> None:
    path = table_copy(tmp_path, edit)
    with pytest.raises(policy.PolicyTableError, match=r"basis: 每條調整都要有依據"):
        policy.load_table(path)


@pytest.mark.parametrize("level", ["god", None, 3, "Beginner"])
def test_unknown_level_falls_back_to_beginner(level: Any) -> None:
    profile = {**persona("user_profile", "demo_advanced"), "level": level}
    out = policy.build_policy("demo_advanced", "bicep_curl", profile)
    assert out["level"] == "beginner"
    assert out["fallback"] is True
    assert out["max_to_fix"] == 2


def test_user_without_a_profile_gets_the_default_with_fallback(data_dir: Path) -> None:
    out = policy.get_policy("never_filled", "bicep_curl")
    assert (out["level"], out["fallback"], out["escalate_joints"]) == ("beginner", True, [])
    assert all(policy.get_policy(u, "bicep_curl")["fallback"] is False for u in DEMO_USERS)


@pytest.mark.parametrize(
    ("user_id", "exercise"),
    [("Demo", "bicep_curl"), ("demo/x", "bicep_curl"), ("ab", "bicep_curl"), ("demo", "../x")],
)
def test_bad_ids_are_rejected(user_id: str, exercise: str) -> None:
    with pytest.raises(GCError, match="invalid"):
        policy.get_policy(user_id, exercise)


# ── 驗收 4：不碰門檻 ────────────────────────────────────────────────────────────────


def test_output_has_no_threshold_keys(data_dir: Path) -> None:
    profiles = [persona("user_profile", u) for u in DEMO_USERS]
    profiles += [
        {"level": lv, "injuries": [{"area": a, "note": None}], "lang": lang}
        for lv in policy.LEVELS
        for a in policy.load_table()["injuries"]
        for lang in policy.LANGS
    ]
    for exercise in ("bicep_curl", "goblet_squat", "unknown_move"):
        for p in profiles:
            keys = walk_keys(policy.build_policy("demo_novice", exercise, p))
            assert not [k for k in keys if k in THRESHOLD_KEYS or "threshold" in k]


@pytest.mark.parametrize(
    "edit",
    [
        lambda t: t["levels"]["beginner"].update(thresholds={"upper_arm_swing": 45}),
        lambda t: t["levels"]["advanced"].update(upper_arm_swing_deg=45),
        lambda t: t["injuries"]["shoulder"].update(upper_arm_swing=30),  # 規則 id 當鍵
        lambda t: t["injuries"]["shoulder"]["cautions"][0].update(rule_id="x", value=30),
        lambda t: t.update(rule_overrides=[{"rule_id": "upper_arm_swing", "value": 45}]),
    ],
    ids=["thresholds", "unit-suffix", "rule-id-key", "caution-value", "top-level-override"],
)
def test_threshold_adjustment_in_table_is_rejected_at_load(tmp_path: Path, edit) -> None:
    path = table_copy(tmp_path, edit)
    with pytest.raises(policy.PolicyTableError, match="背景不改規則門檻"):
        policy.load_table(path)


def test_unknown_non_threshold_key_is_also_rejected(tmp_path: Path) -> None:
    path = table_copy(tmp_path, lambda t: t["levels"]["beginner"].update(emoji="🙂"))
    with pytest.raises(policy.PolicyTableError, match="不認得的鍵"):
        policy.load_table(path)


# ── 審查第 1 輪 S3、S4：why 只能是字串；網址依據要列在 sources 並附原文 ───────────────


@pytest.mark.parametrize(
    "edit",
    [
        lambda t: t["levels"]["beginner"].update(why={"upper_arm_swing": {"value": 45}}),
        lambda t: t["injuries"]["shoulder"].update(why=["x"]),
        lambda t: t["injuries"]["shoulder"]["cautions"][0].update(why=45),
        lambda t: t.update({"$comment": {"threshold": 45}}),
    ],
    ids=["level-why-object", "injury-why-list", "caution-why-number", "comment-object"],
)
def test_free_text_fields_must_be_strings(tmp_path: Path, edit) -> None:
    path = table_copy(tmp_path, edit)
    with pytest.raises(policy.PolicyTableError, match="要是字串"):
        policy.load_table(path)


SOURCE = {
    "url": "https://doi.org/10.1249/MSS.0b013e3181915670",
    "title": "ACSM position stand 2009",
    "quote": ["...using 1- to 2-min rest periods between sets..."],
    "accessed": "2026-12-11",
}


def test_url_basis_must_be_listed_in_sources(tmp_path: Path) -> None:
    made_up = table_copy(
        tmp_path, lambda t: t["levels"]["advanced"].update(basis="https://made.up/anything")
    )
    with pytest.raises(policy.PolicyTableError, match="沒有列在 sources"):
        policy.load_table(made_up)

    def listed(t: dict) -> None:
        t["sources"] = [SOURCE]
        t["levels"]["advanced"]["basis"] = SOURCE["url"]

    sub = tmp_path / "listed"
    sub.mkdir()
    assert (
        policy.load_table(table_copy(sub, listed))["levels"]["advanced"]["basis"] == SOURCE["url"]
    )


@pytest.mark.parametrize(
    ("edit", "match"),
    [
        (lambda t: t.update(sources=[{**SOURCE, "quote": []}]), r"sources\[0\]\.quote: 要附原文"),
        (
            lambda t: t.update(sources=[{**SOURCE, "url": "made.up"}]),
            r"sources\[0\]\.url: 要是 http",
        ),
        (lambda t: t.pop("sources"), r"\$: 缺 sources"),
    ],
    ids=["source-without-quote", "source-url-not-http", "no-sources-key"],
)
def test_sources_need_a_url_and_a_quote(tmp_path: Path, edit, match: str) -> None:
    with pytest.raises(policy.PolicyTableError, match=match):
        policy.load_table(table_copy(tmp_path, edit))


# ── MCP：profile_get_policy（經主 server 掛載後的名字） ────────────────────────────────

STAND_IN = """\
# ROY-675 的 profile server 合併前的替身：和它一樣在建 server 時呼叫加掛點 register(server)
from fastmcp import FastMCP

from groundedcoach.store.policy import register

NAMESPACE = "profile"
server = FastMCP(NAMESPACE)
register(server)
"""


def build_profile_main(tmp_path: Path):
    servers = tmp_path / "servers"
    servers.mkdir(exist_ok=True)
    (servers / "profile.py").write_text(STAND_IN, encoding="utf-8")
    return build_main(servers_dir=servers, settings=McpSettings(servers_dir=servers))


def test_profile_get_policy_over_mcp(data_dir: Path, tmp_path: Path) -> None:
    main = build_profile_main(tmp_path)

    async def run() -> tuple[dict, dict, Any]:
        async with Client(main) as client:
            tools = {t.name: t for t in await client.list_tools()}
            got = {}
            for user_id in DEMO_USERS:
                res = await client.call_tool(
                    "profile_get_policy", {"user_id": user_id, "exercise": "bicep_curl"}
                )
                got[user_id] = res.structured_content
            bad = await client.call_tool(
                "profile_get_policy",
                {"user_id": "demo_novice", "exercise": "../x"},
                raise_on_error=False,
            )
            return tools, got, bad

    tools, got, bad = asyncio.run(run())
    assert tools["profile_get_policy"].annotations.read_only_hint is True
    assert got == {u: persona("policy", u) for u in DEMO_USERS}
    assert bad.is_error


def test_broken_table_stops_the_server_from_starting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = table_copy(tmp_path, lambda t: t["levels"]["beginner"].update(threshold=45))
    monkeypatch.setattr(policy, "TABLE_PATH", path)
    with pytest.raises(GCError, match="背景不改規則門檻"):
        build_profile_main(tmp_path)


# ── 合約（ROY-650）與 profile server（ROY-675）合併後才跑的比對 ────────────────────────


def contracts_dir() -> Path:
    raw = os.environ.get("GC_CONTRACTS_DIR")
    return Path(raw) if raw else REPO_ROOT / "contracts"


def test_fixture_copies_match_the_contract() -> None:
    src = contracts_dir() / "fixtures"
    if not (src / "policy").is_dir():
        pytest.skip("合約 C1c（ROY-650）還沒合併：沒有 contracts/fixtures/policy")
    for kind in ("user_profile", "policy"):
        for user_id in DEMO_USERS:
            contract = json.loads((src / kind / f"{user_id}.json").read_text(encoding="utf-8"))
            assert persona(kind, user_id) == contract, f"{kind}/{user_id}"


def test_outputs_validate_against_the_contract_schema(data_dir: Path) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    path = contracts_dir() / "schema" / "policy.schema.json"
    if not path.is_file():
        pytest.skip("合約 C1c（ROY-650）還沒合併：沒有 contracts/schema/policy.schema.json")
    schema = json.loads(path.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    outs = [
        policy.get_policy(u, ex)
        for u in (*DEMO_USERS, "never_filled")
        for ex in ("bicep_curl", "x")
    ]
    outs += [
        policy.build_policy("demo_novice", "bicep_curl", {"level": lv, "injuries": [{"area": a}]})
        for lv in (*policy.LEVELS, "god")
        for a in policy.load_table()["injuries"]
    ]
    for out in outs:
        errors = [e.message for e in validator.iter_errors(out)]
        assert errors == [], (out, errors)


def test_real_profile_server_mounts_the_policy_plugin(data_dir: Path) -> None:
    profile_server = pytest.importorskip(
        "groundedcoach.mcp.servers.profile", reason="ROY-675 的 profile server 還沒合併"
    )
    assert "groundedcoach.store.policy" in profile_server.PLUGINS

    async def run() -> dict:
        async with Client(build_main()) as client:
            res = await client.call_tool(
                "profile_get_policy", {"user_id": "demo_injured", "exercise": "bicep_curl"}
            )
            return copy.deepcopy(res.structured_content)

    assert asyncio.run(run()) == persona("policy", "demo_injured")


# ── ROY-759（審查第 1 輪 P1-2）：提醒句照呼叫端給的 lang 挑，沒給照背景 ─────────────────────

SHOULDER_EN = "Do not shrug or roll your shoulders forward; stop if your shoulder hurts."
SHOULDER_ZH = "肩膀不要聳起或往前推；肩痛就停下來。"


def test_without_lang_cautions_follow_the_profile_language(data_dir: Path) -> None:
    """不帶 lang：和以前一樣，照背景的 lang（en 背景 → 英文；zh 背景 → 中文）。"""
    seed_profile(data_dir, {**persona("user_profile", "demo_injured"), "lang": "en"})
    en = policy.get_policy("demo_injured", "goblet_squat")
    assert [c["text"] for c in en["cautions"]] == [SHOULDER_EN]
    seed_profile(data_dir, persona("user_profile", "demo_injured"))  # 背景 lang＝zh
    assert policy.get_policy("demo_injured", "bicep_curl") == persona("policy", "demo_injured")


def test_lang_picks_the_caution_language_over_the_profile(data_dir: Path) -> None:
    """英文背景＋肩傷，報告是中文：帶 lang=zh 就拿中文提醒句；其他欄位和不帶時一樣。"""
    seed_profile(data_dir, {**persona("user_profile", "demo_injured"), "lang": "en"})
    zh = policy.get_policy("demo_injured", "goblet_squat", lang="zh")
    assert [c["text"] for c in zh["cautions"]] == [SHOULDER_ZH]
    en = policy.get_policy("demo_injured", "goblet_squat", lang="en")
    assert [c["text"] for c in en["cautions"]] == [SHOULDER_EN]
    same = policy.get_policy("demo_injured", "goblet_squat")
    assert {k: v for k, v in zh.items() if k != "cautions"} == {
        k: v for k, v in same.items() if k != "cautions"
    }
    with pytest.raises(GCError):
        policy.get_policy("demo_injured", "goblet_squat", lang="fr")


def test_profile_get_policy_lang_over_mcp(data_dir: Path, tmp_path: Path) -> None:
    """MCP：lang 是選填參數；不帶照背景，帶 zh 拿中文，不認得的語言擋。"""
    seed_profile(data_dir, {**persona("user_profile", "demo_injured"), "lang": "en"})
    main = build_profile_main(tmp_path)
    args = {"user_id": "demo_injured", "exercise": "goblet_squat"}

    async def run() -> tuple[Any, Any, Any]:
        async with Client(main) as client:
            plain = await client.call_tool("profile_get_policy", args)
            zh = await client.call_tool("profile_get_policy", {**args, "lang": "zh"})
            bad = await client.call_tool(
                "profile_get_policy", {**args, "lang": "fr"}, raise_on_error=False
            )
            return plain, zh, bad

    plain, zh, bad = asyncio.run(run())
    assert [c["text"] for c in plain.structured_content["cautions"]] == [SHOULDER_EN]
    assert [c["text"] for c in zh.structured_content["cautions"]] == [SHOULDER_ZH]
    assert bad.is_error
