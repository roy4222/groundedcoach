"""統一例外。所有票 import 這裡，不各自定義。"""


class GCError(Exception):
    """使用者看得懂的一行錯誤；CLI 只印訊息不印 traceback（docs/spec.md §9）。"""


class MissingAPIKey(GCError):
    """OPENROUTER_API_KEY 沒設。"""
