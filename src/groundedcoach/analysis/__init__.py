"""分析核心：一次吃一幀，上傳與即時共用（ROY-684）。"""

from groundedcoach.analysis.frame_processor import (
    GATE_REGISTRY,
    OBSERVER_REGISTRY,
    AnalysisContext,
    AnalysisResult,
    FrameObserver,
    FrameOutput,
    FrameProcessor,
    FrameStats,
    RepContext,
    RepGate,
    assemble_session,
    live_session_id,
    load_registered,
)

__all__ = [
    "GATE_REGISTRY",
    "OBSERVER_REGISTRY",
    "AnalysisContext",
    "AnalysisResult",
    "FrameObserver",
    "FrameOutput",
    "FrameProcessor",
    "FrameStats",
    "RepContext",
    "RepGate",
    "assemble_session",
    "live_session_id",
    "load_registered",
]
