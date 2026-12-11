"""連線伺服器清單（ICE servers）的插槽（ROY-640 D7b2）。

手機建 WebRTC 連線前先問 `GET /api/live/rtc/ice` 拿這份清單；後端自己的連線也用同一份。
預設只有 STUN（幫雙方找到對外位址），網址從 `GC_STUN_URLS` 讀，寫在這個檔。

加一種來源只加檔：`stream/ice_providers/<名>.py` 要有 `make_provider()`，回一個
IceServerProvider（這台沒設定就回 None，不提供）。`load_providers()` 依檔名順序掃描，
底線開頭的檔不掃。D7b4 之後加一個 TURN 檔，清單就多出 TURN。

清單一項是 `{"urls": [...], "username"?: str, "credential"?: str}`（瀏覽器 RTCIceServer 的格式，
C1f 的 IceServer）。有 username、credential 的（TURN 短效憑證）要另帶 `expires_at`（帶時區的
ISO 8601），`ice_response()` 拿最早的一個當回應的 `expires_at`，清單項本身不帶它。
某個來源出錯（例：TURN 憑證發不出來）或格式不對，只印一行警告、跳過它，STUN 照樣回。
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Protocol, runtime_checkable

from groundedcoach.errors import GCError

PROVIDERS_DIR = Path(__file__).parent
DEFAULT_STUN_URLS = ("stun:stun.cloudflare.com:3478",)  # Cloudflare 的免費 STUN
STUN_SCHEMES = ("stun:", "stuns:")
ICE_SCHEMES = ("stun:", "stuns:", "turn:", "turns:")
TURN_SCHEMES = ("turn:", "turns:")
ICE_SERVER_KEYS = ("urls", "username", "credential")  # C1f IceServer 的欄位；其他的不傳
MAX_FIELD_CHARS = 2000  # C1f 的字串上限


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


def _when(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        t = datetime.fromisoformat(value)
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def _text(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_FIELD_CHARS


def _normalize(entry: object) -> dict | None:
    """一項 → C1f 的 IceServer（urls 一律是清單、只留該有的欄位）；格式不對回 None。"""
    if not isinstance(entry, dict):
        return None
    urls = entry.get("urls")
    urls = [urls] if isinstance(urls, str) else urls
    if not isinstance(urls, list) or not urls:
        return None
    for u in urls:
        if not _text(u) or not u.startswith(ICE_SCHEMES) or any(c.isspace() for c in u):
            return None
    out: dict = {"urls": list(urls)}
    user, cred = entry.get("username"), entry.get("credential")
    if user is None and cred is None:
        # C1f：TURN 一定要有憑證；STUN 不帶
        return None if any(u.startswith(TURN_SCHEMES) for u in urls) else out
    if not (_text(user) and _text(cred) and _when(entry.get("expires_at"))):
        return None  # username、credential 要一起給，而且要說什麼時候到期
    out.update(username=user, credential=cred, expires_at=entry["expires_at"])
    return out


def ice_response(entries: Sequence[dict]) -> dict:
    """`GET /api/live/rtc/ice` 的回應（C1f IceServers）：只有 STUN 時 expires_at 是 null。"""
    ends = [e["expires_at"] for e in entries if "expires_at" in e]
    return {
        "iceServers": [{k: e[k] for k in ICE_SERVER_KEYS if k in e} for e in entries],
        "expires_at": min(ends, key=_when) if ends else None,
    }


async def gather_ice_servers(providers: Sequence[IceServerProvider]) -> list[dict]:
    """依序問每個來源、接成一份清單（每項照 `_normalize`）。出錯或格式不對的來源整個跳過
    （印一行，不印內容：可能有憑證）。"""
    out: list[dict] = []
    for p in providers:
        name = type(p).__name__
        try:
            entries = await p.ice_servers()
        except Exception as e:
            print(f"[live] ICE provider {name} failed: {type(e).__name__}", file=sys.stderr)
            continue
        clean = [_normalize(e) for e in entries] if isinstance(entries, list) else []
        if not isinstance(entries, list) or any(e is None for e in clean):
            print(f"[live] ICE provider {name} returned a malformed list; skipped", file=sys.stderr)
            continue
        out.extend(e for e in clean if e is not None)
    return out
