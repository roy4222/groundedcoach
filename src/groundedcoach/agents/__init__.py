"""多代理流程（D1d）：總管照段號跑 stations/ 底下的站，每一步開始與結束都發事件。

總管是固定流程的程式，不用 LLM、不用任何 agent 框架；站裡的 MCP 呼叫一律經 fastmcp.Client。
"""

from groundedcoach.agents.base import (
    JobContext,
    JobOptions,
    McpCaller,
    ReadOnlyMcpCaller,
    ReadOnlyToolError,
    StageRecord,
    Station,
    StationError,
    ToolCall,
    starts_from_session,
)
from groundedcoach.agents.events import EVENT_KEYS, EventLog
from groundedcoach.agents.orchestrator import (
    StationLoadError,
    job_state,
    load_stations,
    run_stations,
)
from groundedcoach.agents.settings import OrchSettings, OrchSettingsError, load_orch_settings

__all__ = [
    "EVENT_KEYS",
    "EventLog",
    "JobContext",
    "JobOptions",
    "McpCaller",
    "OrchSettings",
    "OrchSettingsError",
    "ReadOnlyMcpCaller",
    "ReadOnlyToolError",
    "StageRecord",
    "Station",
    "StationError",
    "StationLoadError",
    "ToolCall",
    "job_state",
    "load_orch_settings",
    "load_stations",
    "run_stations",
    "starts_from_session",
]
