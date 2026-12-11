"""共用資料結構（brief §5）。欄位名稱不分語言；不適用填 None，不省略 key。

這個套件只放型別與欄位清單，沒有演算法。所有票都 import 這裡，不得各自另定義。
一個概念一個檔；這裡重新匯出全部名稱，`from groundedcoach.schema import X` 照常可用。
期中定下的欄位只增不改。
"""

from groundedcoach.schema.coach import (
    CLAIM_FIELDS,
    COACH_OUTPUT_FIELDS,
    EVIDENCE_FIELDS,
    ClaimType,
    Verdict,
)
from groundedcoach.schema.exercise import (
    COUNTER_FIELDS,
    EXERCISE_FILE_FIELDS,
    FORM_CHECK_FIELDS,
    VALUE_STATUS,
    CounterMode,
)
from groundedcoach.schema.llm import LLM_CALL_FIELDS
from groundedcoach.schema.pose import KEYPOINT_NAMES, KP, FramePose, Side, View
from groundedcoach.schema.rep import REP_ROW_FIELDS, RepRow
from groundedcoach.schema.session import (
    SESSION_EXTRA_FIELDS,
    SESSION_FIELDS,
    SESSION_MEDIA_FIELDS,
    SESSION_MODEL_FIELDS,
    SESSION_PERF_EXTRA_FIELDS,
    SESSION_PERF_FIELDS,
    SESSION_SOURCE_FIELDS,
    SESSION_SUMMARY_FIELDS,
)
from groundedcoach.schema.vlog import ERROR_TYPES, VLOG_FIELDS

__all__ = [
    # pose
    "KEYPOINT_NAMES",
    "KP",
    "View",
    "Side",
    "FramePose",
    # rep
    "REP_ROW_FIELDS",
    "RepRow",
    # session
    "SESSION_FIELDS",
    "SESSION_SOURCE_FIELDS",
    "SESSION_MODEL_FIELDS",
    "SESSION_SUMMARY_FIELDS",
    "SESSION_PERF_FIELDS",
    "SESSION_EXTRA_FIELDS",
    "SESSION_PERF_EXTRA_FIELDS",
    "SESSION_MEDIA_FIELDS",
    # llm
    "LLM_CALL_FIELDS",
    # coach
    "ClaimType",
    "Verdict",
    "COACH_OUTPUT_FIELDS",
    "CLAIM_FIELDS",
    "EVIDENCE_FIELDS",
    # vlog
    "VLOG_FIELDS",
    "ERROR_TYPES",
    # exercise
    "CounterMode",
    "EXERCISE_FILE_FIELDS",
    "COUNTER_FIELDS",
    "FORM_CHECK_FIELDS",
    "VALUE_STATUS",
]
