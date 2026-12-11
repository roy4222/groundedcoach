"""Vision 子 server（ROY-662 D2a4 步驟 1）：流程的骨架站經 MCP 叫真的分析。

工具（掛載後的名字照命名表 contracts/mcp/vision.json）：
  vision_analyze_set(user_id, exercise, video_ref, session_id=None, counter_mode="hysteresis")
                                                                    -> session   寫入
  vision_get_keyframes(session_id, rep=None) -> keyframe[]                                  唯讀

analyze_set 是「存檔那一站」：呼叫分析核心（pipeline.analyze_video，D2a2），把 C1 合約要、
核心不出的鍵補齊（schema_version、created_at、media…，見 complete_session），再用同一個
write_session 存到 `$GC_RUNS_DIR/sessions/<session_id>.json`。逐幀序列由核心的觀察者
（analysis.series.SeriesObserver）寫在同一個資料夾，session 的 series_ref 指到它。

- 沒有程度參數：門檻不因人而異（12/10 決定 13）；多傳的參數一律被拒。
- session_id 選填（ROY-650 合約）：上傳工作帶 API 給的 s_<job_id>，session 檔、序列檔都照它存，
  網頁查 GET /api/sessions/{session_id} 才找得到同一份；沒給由分析核心自己產生。
- video_ref 是相對 `$GC_RUNS_DIR` 的路徑（D1e 存上傳檔的位置）；絕對路徑、含 `..`、
  帶 scheme 的一律回錯，不碰檔案系統。
- 工具本體是同步函式：fastmcp 丟到 thread pool 跑，分析期間其他呼叫不會被卡住。
- 姿勢後端照設定（GC_POSE_BACKEND；假後端的下數 GC_FAKE_REPS），每次呼叫重讀環境變數。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from groundedcoach.analysis.series import valid_session_id
from groundedcoach.config import Settings, load_settings
from groundedcoach.counting.session import write_session
from groundedcoach.errors import GCError
from groundedcoach.exercises import list_exercises
from groundedcoach.pipeline import analyze_video
from groundedcoach.schema import SESSION_EXTRA_FIELDS, SESSION_FIELDS, SESSION_MEDIA_FIELDS

NAMESPACE = "vision"
server = FastMCP("vision")

# C1 合約（contracts/src/common.ts 的 SCHEMA_VERSION）；合約改版時測試會紅
SCHEMA_VERSION = "1.0"
USER_ID_PATTERN = r"^[a-z0-9_-]{3,64}$"  # 命名表 analyze_set.user_id 的 pattern（C1c UserProfile）
SESSION_ID_PATTERN = r"^[A-Za-z0-9_-]+$"  # 命名表 analyze_set.session_id 的 pattern（拿來當檔名）
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")

# 核心不出、存檔這一站補的鍵（值是「還沒有」的樣子；之後的觀察者給了就用觀察者的）
_SESSION_DEFAULTS = {
    "keyframes": list,  # D2a3
    "set_metrics": dict,  # D13
    "metrics_meta": list,  # D13
    "framing": lambda: None,  # D2d
    "set_bounds": lambda: None,  # D2d
    "series_ref": lambda: None,  # 本張的 SeriesObserver 會給
    "media": lambda: dict.fromkeys(SESSION_MEDIA_FIELDS),  # 影片網址：之後的票
}
_REP_DEFAULTS = {"metrics": dict, "rule_checks": list}  # D13、D2d 步驟 2


def now_iso() -> str:
    """帶本機時區（和 D5a 的 local_now_iso 一樣）：訓練紀錄拿 created_at 的日期當當地的訓練日。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def complete_session(session: dict, *, user_id: str, created_at: str | None = None) -> dict:
    """分析核心的 session（期中 10 鍵＋觀察者的鍵）→ C1 合約的完整 Session。

    已經有的鍵不動；鍵的順序：期中 10 鍵、再照 SESSION_EXTRA_FIELDS。
    """
    base = {k: session[k] for k in SESSION_FIELDS}
    fills = {
        "schema_version": SCHEMA_VERSION,
        "user_id": user_id,
        "created_at": created_at or now_iso(),
        **{k: make() for k, make in _SESSION_DEFAULTS.items()},
    }
    extra = {k: session[k] if k in session else fills[k] for k in SESSION_EXTRA_FIELDS}
    reps = []
    for rep in base["reps"]:
        rep = dict(rep)
        for k, make in _REP_DEFAULTS.items():
            rep.setdefault(k, make())
        reps.append(rep)
    return {**base, "reps": reps, **extra}


def resolve_video_ref(video_ref: str, runs_dir: Path) -> Path:
    """video_ref（相對 runs_dir）→ 檔案路徑。不合規則 ⇒ GCError，訊息一行。

    先只看字串：絕對路徑、~、帶 scheme（file:、C:）、含 `..` 段，都在碰檔案系統之前擋掉。
    再確認解析後（含 symlink）仍在 runs_dir 裡、而且是檔案。
    """
    ref = str(video_ref or "").strip()
    if not ref:
        raise GCError("video_ref is empty")
    if (
        ref.startswith(("/", "\\", "~"))
        or _SCHEME_RE.match(ref)
        or PurePosixPath(ref).is_absolute()
        or PureWindowsPath(ref).is_absolute()
        or PureWindowsPath(ref).drive
    ):
        raise GCError(f"video_ref must be a path relative to GC_RUNS_DIR, got {ref!r}")
    if ".." in re.split(r"[/\\]", ref):
        raise GCError(f"video_ref must not contain '..', got {ref!r}")
    try:
        root = Path(runs_dir).resolve()
        path = (root / ref).resolve()
        if not path.is_relative_to(root):
            raise GCError(f"video_ref points outside GC_RUNS_DIR: {ref!r}")
        if not path.is_file():
            raise GCError(f"video not found: {ref!r} (relative to GC_RUNS_DIR)")
    except (OSError, ValueError) as e:  # 例：路徑含 NUL、名字太長
        raise GCError(f"invalid video_ref {ref!r}: {type(e).__name__}") from e
    return path


def _check_exercise(exercise: str, settings: Settings) -> None:
    known = list_exercises(settings.exercises_dir)
    if exercise not in known:
        raise GCError(f"unknown exercise: {exercise!r} (available: {', '.join(known)})")


def _tool_error(e: Exception) -> ToolError:
    return ToolError(" ".join(str(e).split()))  # 一行


@server.tool(
    annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
    meta={"owner_ticket": "ROY-662"},
)
def analyze_set(
    user_id: Annotated[
        str, Field(pattern=USER_ID_PATTERN, description="使用者代號（C1c UserProfile 的格式）")
    ],
    exercise: Annotated[str, Field(description="動作 id，例 bicep_curl")],
    video_ref: Annotated[
        str, Field(description="上傳後影片檔的參照：相對 GC_RUNS_DIR 的路徑，不傳影片本體")
    ],
    session_id: Annotated[
        str | None,
        Field(
            pattern=SESSION_ID_PATTERN,
            description="上傳工作給的 session 代號（API 的 s_<job_id>）；給了就照它存檔，不給自己產生",
        ),
    ] = None,
    counter_mode: Annotated[
        Literal["hysteresis", "single_threshold"], Field(description="計次方式；預設 hysteresis")
    ] = "hysteresis",
) -> dict:
    """分析一支影片（一組）：骨架、每下切點、角度、逐幀序列；存 session 檔，回傳整份 session。"""
    try:
        settings = load_settings()
        video = resolve_video_ref(video_ref, settings.runs_dir)
        _check_exercise(exercise, settings)
        res = analyze_video(
            video,
            exercise,
            settings=settings,
            counter_mode=counter_mode,
            user_id=user_id,
            session_id=session_id,
        )
        session = complete_session(res.session, user_id=user_id)
        write_session(session, settings.runs_dir)
    except GCError as e:
        raise _tool_error(e) from e
    return session


# owner_ticket 照命名表（關鍵幀的挑選是 D2a3）；這張先接上讀檔
@server.tool(annotations={"readOnlyHint": True}, meta={"owner_ticket": "D2a3"})
def get_keyframes(
    session_id: Annotated[str, Field(description="分析結果的代號")],
    rep: Annotated[int | None, Field(ge=1, description="第幾下（從 1 起）；不給就回全部")] = None,
) -> list[dict]:
    """取某一組（或其中一下）的關鍵幀參照：id、rep、role、frame_idx、t_sec、ref；不回影像本體。"""
    if not valid_session_id(session_id):  # 和寫 session 檔同一套規則：寫得出來就讀得回來
        raise ToolError(f"invalid session_id: {session_id!r}")
    try:
        path = load_settings().runs_dir / "sessions" / f"{session_id}.json"
        session = json.loads(path.read_text(encoding="utf-8"))
    except GCError as e:
        raise _tool_error(e) from e
    except (OSError, ValueError) as e:  # 不存在、不是檔案、JSON 壞掉
        raise ToolError(f"session not found: {session_id}") from e
    # 同一個資料夾還有 <id>.series.json：「<id>.series」會讀到序列檔，不能當成 session
    if not isinstance(session, dict) or session.get("session_id") != session_id:
        raise ToolError(f"session not found: {session_id}")
    keyframes = session.get("keyframes") or []
    return [k for k in keyframes if rep is None or k.get("rep") == rep]
