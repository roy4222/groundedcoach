"""連線伺服器清單（ICE servers）的插槽（ROY-640 D7b2）。

手機建 WebRTC 連線前先問 `GET /api/live/rtc/ice` 拿這份清單；後端自己的連線也用同一份。
預設只有 STUN（幫雙方找到對外位址），網址從 `GC_STUN_URLS` 讀，寫在這個檔。

加一種來源只加檔：`stream/ice_providers/<名>.py` 要有 `make_provider()`，回一個
IceServerProvider（這台沒設定就回 None，不提供）。`load_providers()` 依檔名順序掃描，
底線開頭的檔不掃。D7b4 之後加一個 TURN 檔，清單就多出 TURN。

清單一項是 `{"urls": [...], "username"?: str, "credential"?: str}`（瀏覽器 RTCIceServer 的格式）。
某個來源出錯（例：TURN 憑證發不出來）只印一行警告、跳過它，STUN 照樣回。
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Protocol, runtime_checkable

from groundedcoach.errors import GCError

PROVIDERS_DIR = Path(__file__).parent
DEFAULT_STUN_URLS = ("stun:stun.cloudflare.com:3478",)  # Cloudflare 的免費 STUN
STUN_SCHEMES = ("stun:", "stuns:")
ICE_SCHEMES = ("stun:", "stuns:", "turn:", "turns:")


@runtime_checkable
class IceServerProvider(Protocol):
    async def ice_servers(self) -> list[dict]: ...


class StunProvider:
    def __init__(self, urls: Sequence[str]) -> None:
        self.urls = tuple(urls)

    async def ice_servers(self) -> list[dict]:
        return [{"urls": list(self.urls)}] if self.urls else []


def stun_urls_from_env(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """GC_STUN_URLS：逗號分隔；沒設或空白＝預設；`none`＝不用 STUN（例：沒有對外網路的測試機）。"""
    raw = (os.environ if env is None else env).get("GC_STUN_URLS", "").strip()
    if not raw:
        return DEFAULT_STUN_URLS
    if raw.lower() == "none":
        return ()
    urls = tuple(u.strip() for u in raw.split(",") if u.strip())
    bad = [u for u in urls if not u.startswith(STUN_SCHEMES)]
    if bad:
        raise GCError(f"GC_STUN_URLS: every URL must start with stun: or stuns:, got {bad[0]!r}")
    return urls


def _load(path: Path, d: Path) -> ModuleType:
    if d.resolve() == PROVIDERS_DIR.resolve():
        return importlib.import_module(f"{__name__}.{path.stem}")
    spec = importlib.util.spec_from_file_location(
        f"_gc_ice_providers_{abs(hash(str(d.resolve())))}_{path.stem}", path
    )
    if spec is None or spec.loader is None:
        raise GCError(f"cannot load ICE provider file {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_providers(
    providers_dir: Path | None = None, env: Mapping[str, str] | None = None
) -> list[IceServerProvider]:
    """STUN 在最前面，接著是掃到的檔。檔案沒有 make_provider、回的不是 IceServerProvider → GCError。"""
    d = Path(providers_dir or PROVIDERS_DIR)
    found: list[IceServerProvider] = [StunProvider(stun_urls_from_env(env))]
    for path in sorted(d.glob("*.py")):
        if path.name.startswith("_"):
            continue
        make = getattr(_load(path, d), "make_provider", None)
        if not callable(make):
            raise GCError(f"{path.name}: ICE provider file must define make_provider()")
        p = make()
        if p is None:
            continue
        if not isinstance(p, IceServerProvider):
            raise GCError(f"{path.name}: make_provider() must return an IceServerProvider or None")
        found.append(p)
    return found


def _valid(entry: object) -> bool:
    if not isinstance(entry, dict):
        return False
    urls = entry.get("urls")
    urls = [urls] if isinstance(urls, str) else urls
    return (
        isinstance(urls, list)
        and bool(urls)
        and all(isinstance(u, str) and u.startswith(ICE_SCHEMES) for u in urls)
    )


async def gather_ice_servers(providers: Sequence[IceServerProvider]) -> list[dict]:
    """依序問每個來源、接成一份清單。出錯或格式不對的來源跳過（印一行，不印內容：可能有憑證）。"""
    out: list[dict] = []
    for p in providers:
        name = type(p).__name__
        try:
            entries = await p.ice_servers()
        except Exception as e:
            print(f"[live] ICE provider {name} failed: {type(e).__name__}", file=sys.stderr)
            continue
        if not isinstance(entries, list) or not all(_valid(e) for e in entries):
            print(f"[live] ICE provider {name} returned a malformed list; skipped", file=sys.stderr)
            continue
        out.extend(dict(e) for e in entries)
    return out
