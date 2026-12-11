"""使用者背景的存取（D5a 步驟 2）。MCP（profile_get、profile_save）和 HTTP（GET｜PUT
/api/users/{user_id}/profile）都叫這裡，輸入驗證只有 prepare_profile 一個函式。

  $GC_DATA_DIR/users/<user_id>/profile.json

格式以合約 C1c 為準：送進來的內容照 ProfileUpdate（PUT 的 body，使用者自己填的 8 欄）驗，
存下和回出去的是 UserProfile（groundedcoach.contracts.validate）。送整份 UserProfile 也收：
後端管的欄位一律用後端的值（PM 12/11 同意）：user_id 以網址／參數為準、updated_at 由後端填、
is_default 改 false、is_demo 看是不是 3 位示範使用者。所以 GET 和送進來的內容只差這幾欄。
沒填過背景的使用者回預設（新手、無傷病、is_default true），不是錯誤：流程不能因為沒填背景就停。
"""

from __future__ import annotations

import math
from typing import Any

from groundedcoach import contracts
from groundedcoach.counting.session import assert_no_image
from groundedcoach.errors import GCError
from groundedcoach.schema.profile import (
    DEFAULT_PROFILE_VALUES,
    DEMO_USER_IDS,
    SERVER_FIELDS,
    USER_PROFILE_FIELDS,
)
from groundedcoach.store.json_store import JsonStore
from groundedcoach.store.sessions import check_user_id, now_iso
from groundedcoach.store.settings import StoreSettings, load_store_settings

SCHEMA_NAME = "user_profile"  # 合約的 --schema 名：存下、回出去的整份
UPDATE_SCHEMA_NAME = "profile_update"  # 使用者填的部分（PUT 的 body）
PROFILE_KEY = "profile"


class InvalidProfile(GCError):
    """背景內容不合合約；problems 每條是「JSON 路徑: 原因」，指得出是哪個欄位。"""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("invalid profile: " + "; ".join(problems))  # HTTP 錯誤訊息是一行英文


def _ordered(profile: dict) -> dict:
    """合約的欄位順序在前，其他鍵（會被合約擋下）接在後面。"""
    known = {k: profile[k] for k in USER_PROFILE_FIELDS if k in profile}
    return {**known, **{k: v for k, v in profile.items() if k not in known}}


def default_profile(user_id: str, lang: str) -> dict:
    """沒填過背景的使用者看到的內容（合約 C1c 定義的預設）。"""
    values = {
        **DEFAULT_PROFILE_VALUES,
        "user_id": user_id,
        "lang": lang,
        "is_demo": user_id in DEMO_USER_IDS,
    }
    return {k: values[k] for k in USER_PROFILE_FIELDS}


def prepare_profile(user_id: str, profile: Any, *, now: str | None = None) -> dict:
    """要存的背景：使用者填的部分照 ProfileUpdate 驗（少欄、多欄、超出範圍都指出欄位名），
    補上後端管的欄位後再照 UserProfile 驗一次。不合格丟 InvalidProfile，什麼都不寫。"""
    check_user_id(user_id)
    if not isinstance(profile, dict):
        raise InvalidProfile([f"$: profile must be a JSON object, got {type(profile).__name__}"])
    update = {k: v for k, v in profile.items() if k not in SERVER_FIELDS}
    problems = contracts.validate(UPDATE_SCHEMA_NAME, update)
    if problems:
        raise InvalidProfile(problems)
    bad_numbers = [
        f"$.{k}: must be a finite number"
        for k, v in update.items()
        if isinstance(v, float) and not math.isfinite(v)
    ]
    if bad_numbers:  # NaN 和範圍比較都是 False，合約驗不出來
        raise InvalidProfile(bad_numbers)
    out = _ordered(
        {
            **update,
            "user_id": user_id,
            "updated_at": now or now_iso(),
            "is_demo": user_id in DEMO_USER_IDS,
            "is_default": False,
        }
    )
    problems = contracts.validate(SCHEMA_NAME, out)
    if problems:
        raise InvalidProfile(problems)
    try:
        assert_no_image(out)
    except GCError as e:
        raise InvalidProfile([str(e)]) from None
    return out


class ProfileStore:
    def __init__(self, settings: StoreSettings | None = None):
        self.settings = settings or load_store_settings()

    def _store(self, user_id: str) -> JsonStore:
        return JsonStore(
            self.settings.users_dir / check_user_id(user_id),
            lock_timeout=self.settings.lock_timeout,
        )

    def get(self, user_id: str) -> dict:
        saved = self._store(user_id).read(PROFILE_KEY)
        return saved if saved is not None else default_profile(user_id, self.settings.lang)

    def save(self, user_id: str, profile: Any) -> dict:
        prepared = prepare_profile(user_id, profile)
        self._store(user_id).write(PROFILE_KEY, prepared)
        return prepared
