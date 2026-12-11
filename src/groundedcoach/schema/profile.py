"""使用者背景（UserProfile）的欄位：正本是合約 C1c（contracts/src/user_profile.ts）。

這裡只放後端要用的常數；跟合約對不上時改這裡（tests/store/test_profiles.py 會比對）。
不做登入：user_id 是瀏覽器第一次使用時產生的隨機碼，後端只檢查格式（拿它當資料夾名）。
"""

from __future__ import annotations

import re

USER_ID_PATTERN = r"^[a-z0-9_-]{3,64}$"
USER_ID_RE = re.compile(USER_ID_PATTERN)

LEVELS = ("beginner", "intermediate", "advanced")
DEMO_USER_IDS = ("demo_novice", "demo_injured", "demo_advanced")  # 展示用的 3 位假使用者

USER_PROFILE_FIELDS = (
    "user_id", "nickname", "level", "weekly_frequency", "sex", "height_cm", "weight_kg",
    "injuries", "lang", "updated_at", "is_demo", "is_default",
)  # fmt: skip

# 後端管的欄位：存檔時一律用後端的值蓋掉（使用者填的是其他欄）
SERVER_FIELDS = ("user_id", "updated_at", "is_demo", "is_default")
# 使用者自己填的欄位＝合約的 ProfileUpdate（PUT 的 body）
PROFILE_UPDATE_FIELDS = tuple(f for f in USER_PROFILE_FIELDS if f not in SERVER_FIELDS)

# 沒填過背景的使用者：新手、無傷病，is_default 是 true（user_id、lang、is_demo 由後端補）
DEFAULT_PROFILE_VALUES: dict[str, object] = {
    "nickname": None,
    "level": "beginner",
    "weekly_frequency": None,
    "sex": None,
    "height_cm": None,
    "weight_kg": None,
    "injuries": [],
    "updated_at": None,
    "is_default": True,
}
