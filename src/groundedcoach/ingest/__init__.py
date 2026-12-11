"""上傳檢查與轉檔（D7a2）：手機拍的各種影片變成骨架分析吃得下的樣子；不是影片、太長、壞掉會講清楚原因。

- `probe(path) -> VideoFacts`（probe.py）：編碼、寬高、fps、秒數、旋轉角、位元深度、有沒有聲音軌。
- `normalize(src, dst, *, max_side=720, timeout_sec) -> NormalizeResult`（normalize.py）；
  在 event loop 裡用 `normalize_async`（流程的 05_ingest 站就是用它）。
- 設定（settings.py）：GC_INGEST_MAX_SIDE、GC_INGEST_TIMEOUT_SEC、GC_INGEST_KEEP_ORIGINAL；
  影片最長幾秒照 groundedcoach.api.limits 的 load_limits()（和 GET /api/limits 同一份）。
- 失敗一律丟 IngestError(code, message)，code 照 C1c 的錯誤代碼表。
"""

from groundedcoach.ingest.normalize import (
    NORMALIZED_NAME,
    NormalizeResult,
    normalize,
    normalize_async,
    resolve_video_ref,
)
from groundedcoach.ingest.probe import IngestError, VideoFacts, probe
from groundedcoach.ingest.settings import (
    IngestSettings,
    IngestSettingsError,
    load_ingest_settings,
)

__all__ = [
    "NORMALIZED_NAME",
    "IngestError",
    "IngestSettings",
    "IngestSettingsError",
    "NormalizeResult",
    "VideoFacts",
    "load_ingest_settings",
    "normalize",
    "normalize_async",
    "probe",
    "resolve_video_ref",
]
