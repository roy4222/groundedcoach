"""即時傳輸：一種傳輸一個檔 `stream/transports/<名>.py`（D7b2 WebRTC、D7b3 WebSocket）。

加傳輸只加檔：每個檔要有 `make_transport() -> LiveTransport`，`load_transports()` 依檔名
順序掃描，底線開頭的檔不掃。傳輸自己的端點放 `api/routes/` 的端點檔，用
`groundedcoach.api.routes.live.get_hub(app)` 拿總機，`hub.attach(live_id, name)` 接上。
總機要結束一場時（被新場次取代、閒置、續接逾時、DELETE）會呼叫 `close(live_id)`，
傳輸要把那條連線關掉。呼叫時 closed 事件已經在 handle 的事件流裡：先把它送給手機再關。
"""

from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Protocol, runtime_checkable

from groundedcoach.errors import GCError

TRANSPORTS_DIR = Path(__file__).parent


@runtime_checkable
class LiveTransport(Protocol):
    name: str

    async def close(self, live_id: str) -> None: ...


def _load(path: Path, d: Path) -> ModuleType:
    if d.resolve() == TRANSPORTS_DIR.resolve():
        return importlib.import_module(f"{__name__}.{path.stem}")
    spec = importlib.util.spec_from_file_location(
        f"_gc_live_transports_{abs(hash(str(d.resolve())))}_{path.stem}", path
    )
    if spec is None or spec.loader is None:
        raise GCError(f"cannot load transport file {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_transports(transports_dir: Path | None = None) -> dict[str, LiveTransport]:
    """{name: 傳輸}。檔案沒有 make_transport、回的不是 LiveTransport、名字撞了 → GCError。"""
    d = Path(transports_dir or TRANSPORTS_DIR)
    found: dict[str, LiveTransport] = {}
    for path in sorted(d.glob("*.py")):
        if path.name.startswith("_"):
            continue
        make = getattr(_load(path, d), "make_transport", None)
        if not callable(make):
            raise GCError(f"{path.name}: transport file must define make_transport()")
        t = make()
        if not isinstance(t, LiveTransport) or not isinstance(t.name, str) or not t.name:
            raise GCError(f"{path.name}: make_transport() must return a LiveTransport")
        if t.name in found:
            raise GCError(f"{path.name}: transport name {t.name!r} is already used")
        found[t.name] = t
    return found
