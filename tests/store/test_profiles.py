"""使用者背景的存取與驗證（ROY-675 D5a 步驟 2）：store 層，API 與 MCP 共用的那一個函式。"""

from __future__ import annotations

import json

import pytest

from groundedcoach import contracts
from groundedcoach.schema.profile import (
    DEFAULT_PROFILE_VALUES,
    DEMO_USER_IDS,
    LEVELS,
    USER_ID_PATTERN,
    USER_PROFILE_FIELDS,
)
from groundedcoach.store.profiles import InvalidProfile, ProfileStore, prepare_profile
from groundedcoach.store.settings import StoreSettings
from tests.store._contract import (
    contracts_copy,
    default_profile_example,
    profile_example,
)

# 驗收 10：使用者填的欄位（暱稱、程度、每週運動次數、性別、身高、體重、傷病部位）
FORM_FIELDS = (
    "nickname",
    "level",
    "weekly_frequency",
    "sex",
    "height_cm",
    "weight_kg",
    "injuries",
)


@pytest.fixture
def cdir(tmp_path, monkeypatch):
    d = contracts_copy(tmp_path / "contracts")
    monkeypatch.setenv("GC_CONTRACTS_DIR", str(d))
    return d


@pytest.fixture
def store(tmp_path, cdir) -> ProfileStore:
    return ProfileStore(StoreSettings(data_dir=tmp_path / "data", runs_dir=tmp_path / "runs"))


def _schema(cdir) -> dict:
    return json.loads((cdir / "schema" / "user_profile.schema.json").read_text(encoding="utf-8"))


# ---- 和合約對得上 ------------------------------------------------------------------------


def test_fields_match_the_contract(cdir):
    schema = _schema(cdir)
    props = schema.get("properties") or schema["$defs"]["UserProfile"]["properties"]
    assert set(props) == set(USER_PROFILE_FIELDS)
    assert set(FORM_FIELDS) <= set(USER_PROFILE_FIELDS)
    assert props["user_id"]["pattern"] == USER_ID_PATTERN
    assert set(LEVELS) == set(props["level"]["enum"])


def test_default_matches_the_contract_example(store, cdir):
    """驗收 11：沒填背景回合約定義的預設（新手、無傷病）並標 is_default。"""
    example = default_profile_example(cdir)
    got = store.get("new_user_01")
    assert tuple(got) == USER_PROFILE_FIELDS
    assert got["is_default"] is True and got["level"] == "beginner" and got["injuries"] == []
    for key in DEFAULT_PROFILE_VALUES:
        assert got[key] == example[key], key
    assert contracts.validate("user_profile", got) == []
    assert not (store.settings.users_dir / "new_user_01").exists()  # 讀預設不建檔


@pytest.mark.parametrize("name", DEMO_USER_IDS)
def test_demo_examples_save_and_come_back(store, cdir, name):
    example = profile_example(name, cdir)
    saved = store.save(name, example)
    assert store.get(name) == saved
    assert {k: v for k, v in saved.items() if k != "updated_at"} == {
        k: v for k, v in example.items() if k != "updated_at"
    }
    assert saved["is_demo"] is True and saved["is_default"] is False


# ---- 後端管的欄位 ------------------------------------------------------------------------


def test_server_owned_fields_come_from_the_server(store, cdir):
    """PM 12/11：user_id 以網址為準、updated_at 由後端填、is_default 改 false。"""
    example = {**profile_example("demo_injured", cdir), "is_default": True, "updated_at": None}
    saved = prepare_profile("demo", example, now="2026-12-11T10:00:00+00:00")
    assert saved["user_id"] == "demo"
    assert saved["updated_at"] == "2026-12-11T10:00:00+00:00"
    assert saved["is_default"] is False
    assert saved["is_demo"] is False  # demo 不是 3 位示範使用者之一
    assert tuple(saved) == USER_PROFILE_FIELDS
    changed = {k for k in USER_PROFILE_FIELDS if saved[k] != example[k]}
    assert changed <= {"user_id", "updated_at", "is_default", "is_demo"}


def test_two_users_do_not_overwrite_each_other(store, cdir):
    a = store.save("user_aaa", {**profile_example("demo_novice", cdir), "nickname": "A"})
    b = store.save("user_bbb", {**profile_example("demo_advanced", cdir), "nickname": "B"})
    assert store.get("user_aaa") == a and store.get("user_bbb") == b
    assert a["nickname"] == "A" and b["nickname"] == "B"


# ---- 驗收 9：會被擋的輸入（指出欄位名、檔案沒被改） ----------------------------------------


@pytest.mark.parametrize(
    ("patch", "field"),
    [
        ({"height_cm": -5}, "height_cm"),
        ({"weight_kg": 0}, "weight_kg"),
        ({"level": "god"}, "level"),
        ({"favorite_food": "rice"}, "favorite_food"),
        ({"injuries": "shoulder"}, "injuries"),
        ({"nickname": "data:image/png;base64,iVBORw0KGgo="}, "nickname"),
    ],
)
def test_bad_profile_is_rejected_with_field_name_and_file_kept(store, cdir, patch, field):
    first = store.save("user_aaa", profile_example("demo_novice", cdir))
    path = store.settings.users_dir / "user_aaa" / "profile.json"
    before = path.read_bytes()
    with pytest.raises(InvalidProfile) as e:
        store.save("user_aaa", {**profile_example("demo_novice", cdir), **patch})
    assert field in str(e.value)
    assert path.read_bytes() == before
    assert store.get("user_aaa") == first


@pytest.mark.parametrize("user_id", ["a/b", "../x", "AB", "ab", "x" * 65, "a.b"])
def test_bad_user_id_is_rejected_without_touching_disk(store, cdir, user_id):
    with pytest.raises(Exception, match="invalid user_id"):
        store.save(user_id, profile_example("demo_novice", cdir))
    with pytest.raises(Exception, match="invalid user_id"):
        store.get(user_id)
    assert not store.settings.data_dir.exists()


def test_non_object_profile_is_rejected(store):
    with pytest.raises(InvalidProfile, match="profile 要是 JSON 物件"):
        store.save("user_aaa", ["not", "an", "object"])
