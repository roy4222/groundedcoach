"""分析結果與報告的存取（D5a 步驟 1）。MCP 的 session namespace 和之後的 HTTP 端點都叫這裡。

公開介面（報告的正本在這裡，PM 12/11 定；D1e 收尾時改呼叫 save_report）：

    from groundedcoach.store.sessions import get_report, save_report

    save_report(user_id, session_id, report) -> dict   原子寫入＋更新索引，回存下的報告
    get_report(session_id) -> dict                     找不到丟 NotFound（GCError、LookupError 的子類）

  兩個都可加 settings=StoreSettings(...)（測試用）；沒給就讀 GC_DATA_DIR、GC_RUNS_DIR。
  save_report 擋下時丟 GCError、不寫任何檔：user_id 不合 ^[a-z0-9_-]{3,64}$、session_id
  不是英數底線連字號（1–64 字）、報告不是物件或含影像、報告裡的 user_id／session_id 和參數不同、
  這組已屬於別的使用者。同一組重存會整份換掉，索引不會多一列。報告格式不在這裡驗（產生端用合約自驗）。

檔案配置：
  $GC_RUNS_DIR/sessions/<session_id>.json            分析輸出（Vision 寫，這裡只讀）
  $GC_DATA_DIR/users/<user_id>/reports/<session_id>.json   報告（正本）
  $GC_DATA_DIR/users/<user_id>/index.json            索引：存過報告的組，一組一列
  $GC_DATA_DIR/session_owners/<session_id>.json      這組屬於誰（get_report 只帶 session_id）

名詞（12/10 決定 8）：一支影片＝一組＝一個 session 檔；同一天的多組＝一次訓練。
保存（決定 18）：報告與 session JSON 不刪，這裡沒有刪除的函式。
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from groundedcoach.counting.session import assert_no_image
from groundedcoach.errors import GCError
from groundedcoach.schema.profile import USER_ID_PATTERN, USER_ID_RE
from groundedcoach.store.json_store import JsonStore, dumps
from groundedcoach.store.settings import StoreSettings, load_store_settings

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")  # 同 D1e 的 job_id、session_id：拿來當檔名
DEFAULT_LIST_LIMIT = 20
MAX_LIST_LIMIT = 200
TOP_ERRORS = 3  # 每組列幾個最常犯的錯

INDEX_KEY = "index"
# 合約 C1c 的 History 每一列（session_list 回 {"user_id", "sessions": [...]}，新到舊）
HISTORY_ROW_FIELDS = (
    "session_id", "created_at", "workout_date", "exercise", "set_index", "reps_counted",
    "top_errors", "report_available",
)  # fmt: skip


class NotFound(GCError, LookupError):
    """session 或報告不存在。也是 LookupError：D1e 的 ReportStore 靠它把「找不到」轉成 404。"""


def short_repr(value: Any, limit: int = 80) -> str:
    """錯誤訊息裡帶的值：太長就截掉（合約的錯誤訊息最多 2000 字，網址可以塞很長的值）。"""
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


def check_user_id(user_id: Any) -> str:
    # fullmatch：Python 的 $ 也吃結尾的換行，match 會放過 "abc\n"（網址的 abc%0A）
    if not isinstance(user_id, str) or not USER_ID_RE.fullmatch(user_id):
        raise GCError(f"invalid user_id {short_repr(user_id)} (must match {USER_ID_PATTERN})")
    return user_id


def check_session_id(session_id: Any) -> str:
    if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
        raise GCError(f"invalid session_id {session_id!r} (1-64 letters, digits, _ or -)")
    return session_id


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def local_now_iso() -> str:
    """帶本機時區的現在時間：沒有 session 檔時拿來當 created_at，日期才不會差一天。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_ts(value: Any) -> datetime:
    """排序用；壞掉或沒有的時間排最舊。Python 3.10 的 fromisoformat 不認 Z。"""
    if isinstance(value, str):
        try:
            ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
        else:
            return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    return datetime.min.replace(tzinfo=timezone.utc)


def _top_errors(report: dict) -> list[str]:
    """報告逐下檢查清單裡 outcome 是 fix 的規則，次數多的在前。"""
    counts: Counter[str] = Counter()
    for rep in report.get("reps") or []:
        if not isinstance(rep, dict):
            continue
        for check in rep.get("checks") or []:
            if isinstance(check, dict) and check.get("outcome") == "fix" and check.get("rule_id"):
                counts[str(check["rule_id"])] += 1
    return [rule_id for rule_id, _ in counts.most_common(TOP_ERRORS)]


class SessionStore:
    def __init__(self, settings: StoreSettings | None = None):
        self.settings = settings or load_store_settings()
        self._owners = JsonStore(self.settings.owners_dir, lock_timeout=self.settings.lock_timeout)

    def _user(self, user_id: str, sub: str | None = None) -> JsonStore:
        root = self.settings.users_dir / user_id
        return JsonStore(root / sub if sub else root, lock_timeout=self.settings.lock_timeout)

    # ---- 分析輸出（只讀） -------------------------------------------------------------

    def _read_session(self, session_id: str) -> dict | None:
        # runs/sessions 是 Vision 的資料夾，這裡只讀：不建資料夾、不加鎖
        session = JsonStore(self.settings.sessions_dir).read(check_session_id(session_id))
        if session is not None and not isinstance(session, dict):
            raise GCError(f"session {session_id} 的檔案壞掉（不是 JSON 物件）")
        return session

    def _found_id(self, session_id: Any) -> str:
        """讀取用：格式不對的 session_id 不可能存在，照期中的做法回 session not found。"""
        if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
            raise NotFound(f"session not found: {session_id}（session_id 只收英數、底線、連字號）")
        return session_id

    def get_session(self, session_id: str) -> dict:
        """整份 session JSON；含影像就擋（counting.session.assert_no_image）。"""
        session = self._read_session(self._found_id(session_id))
        if session is None:
            raise NotFound(f"session not found: {session_id}")
        assert_no_image(session)
        return session

    def get_rep_table(self, session_id: str) -> list[dict]:
        reps = self.get_session(session_id).get("reps")
        if not isinstance(reps, list):
            raise GCError(f"session {session_id} 沒有 reps 陣列")
        return reps

    # ---- 報告 -------------------------------------------------------------------------

    def owner(self, session_id: str) -> str | None:
        row = self._owners.read(check_session_id(session_id))
        user_id = row.get("user_id") if isinstance(row, dict) else None
        # 拿來當資料夾名：格式不對（手改、壞掉）就當作沒有主人，不往外讀
        return user_id if isinstance(user_id, str) and USER_ID_RE.fullmatch(user_id) else None

    def save_report(self, user_id: str, session_id: str, report: Any) -> dict:
        """存一組的報告（原子寫入）並更新索引，回存下的報告。

        擋：user_id、session_id 格式不對；報告不是物件、含影像；報告裡的 user_id、session_id
        和參數不同；這組已經屬於別的使用者。被擋時不寫任何檔。
        """
        check_user_id(user_id)
        check_session_id(session_id)
        if not isinstance(report, dict):
            raise GCError(f"report 要是 JSON 物件，拿到 {type(report).__name__}")
        assert_no_image(report)
        dumps(report)  # 存不成 JSON（NaN、不是 JSON 的值）先擋，免得先佔了這組才失敗
        for key, expected in (("user_id", user_id), ("session_id", session_id)):
            if key in report and report[key] != expected:
                raise GCError(f"report.{key} 是 {report[key]!r}，和參數 {expected!r} 不同")
        session = self._read_session(session_id)
        if session is not None and session.get("user_id") not in (None, user_id):
            raise GCError(f"session {session_id} 屬於別的使用者，不能存在 {user_id} 底下")

        def claim(row: Any) -> dict:
            if isinstance(row, dict) and row.get("user_id") not in (None, user_id):
                raise GCError(f"session {session_id} 屬於別的使用者，不能存在 {user_id} 底下")
            old = row if isinstance(row, dict) else {}
            claimed_at = old.get("claimed_at")
            if not isinstance(claimed_at, str):
                claimed_at = local_now_iso()
            return {**old, "user_id": user_id, "claimed_at": claimed_at}

        owner = self._owners.update(session_id, claim)
        self._user(user_id, "reports").write(session_id, report)
        row = self._index_row(session_id, report, session, first_saved=owner["claimed_at"])
        self._user(user_id).append_index(INDEX_KEY, row, unique_by="session_id")
        return report

    def _index_row(
        self, session_id: str, report: dict, session: dict | None, *, first_saved: str
    ) -> dict:
        """created_at 取 session 的；沒有 session 檔就用第一次存報告的時間（重存不會跳到最新）。"""
        session = session or {}
        raw_summary = session.get("summary")
        summary: dict = raw_summary if isinstance(raw_summary, dict) else {}
        reps = report.get("reps")
        reps_counted = summary.get("reps_counted")
        if reps_counted is None and isinstance(reps, list):
            reps_counted = len(reps)  # 合約：報告的 reps 筆數＝計入的下數
        created_at = session.get("created_at")
        return {
            "session_id": session_id,
            "created_at": created_at if isinstance(created_at, str) else first_saved,
            "exercise": report.get("exercise") or session.get("exercise"),
            "reps_counted": reps_counted,
            "top_errors": _top_errors(report),
            "report_available": True,
        }

    def get_report(self, session_id: str) -> dict:
        self._found_id(session_id)
        user_id = self.owner(session_id)
        report = self._user(user_id, "reports").read(session_id) if user_id else None
        if report is not None:
            return report
        if self._read_session(session_id) is not None:
            raise NotFound(f"report not found: {session_id}")
        raise NotFound(f"session not found: {session_id}")

    # ---- 列表 -------------------------------------------------------------------------

    def list_sessions(self, user_id: str, limit: int | None = None) -> dict:
        """這位使用者存過報告的組，新到舊；沒有資料回空陣列（不是錯誤）。

        workout_date 是 created_at 的日期（照它自己的時區）；set_index 是同一天、同一個動作的
        第幾組（從 1 起，照時間先後）。
        """
        check_user_id(user_id)
        if limit is None:
            limit = DEFAULT_LIST_LIMIT
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_LIST_LIMIT
        ):
            raise GCError(f"limit 要是 1–{MAX_LIST_LIMIT} 的整數，拿到 {limit!r}")
        rows = self._user(user_id).read(INDEX_KEY, [])
        if not isinstance(rows, list):
            raise GCError(f"{user_id} 的索引壞掉（不是陣列）")
        rows = [r for r in rows if isinstance(r, dict)]  # 壞掉的列略過，不讓整份列表失敗
        order = sorted(range(len(rows)), key=lambda i: (_parse_ts(rows[i].get("created_at")), i))
        seen: Counter[tuple[str | None, Any]] = Counter()
        out: list[dict] = []
        for i in order:
            row = rows[i]
            created_at = row.get("created_at")
            created_at = created_at if isinstance(created_at, str) else ""
            group = (created_at[:10] or None, row.get("exercise"))  # 同一天、同一個動作
            seen[group] += 1
            item = {**row, "workout_date": group[0], "set_index": seen[group]}
            out.append({k: item.get(k) for k in HISTORY_ROW_FIELDS})
        out.reverse()
        return {"user_id": user_id, "sessions": out[:limit]}


# ---- 公開介面（模組層；D1e 收尾、之後的 HTTP 端點用） ------------------------------------


def save_report(
    user_id: str, session_id: str, report: Any, *, settings: StoreSettings | None = None
) -> dict:
    """存一組的報告（正本），回存下的報告；擋下的情況見模組說明。"""
    return SessionStore(settings).save_report(user_id, session_id, report)


def get_report(session_id: str, *, settings: StoreSettings | None = None) -> dict:
    """取一組的報告；沒有就丟 NotFound（訊息 report not found 或 session not found）。"""
    return SessionStore(settings).get_report(session_id)
