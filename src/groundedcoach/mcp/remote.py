"""D1g（ROY-642）：HTTP 要 token；別台的子 server 經 proxy 掛進主 server。

D1a 的 build_main 掛完本機的子 server 後呼叫 install(main, state)（順序在 D1c 假站之前：
別台的先掛，撞名時贏過假站）。變數名與說明見 env.d/D1g.env，安全說明見 docs/mcp/security.md。

  GC_MCP_TOKEN                開 HTTP 必填；client 帶 Authorization: Bearer <token>
  GC_MCP_REMOTE_<NS>          別台子 server 的網址（Streamable HTTP，例 http://<host>:8765/mcp），
                              掛成 namespace <ns>（變數名的 <NS> 轉小寫）
  GC_MCP_REMOTE_<NS>_TOKEN    那台的 token，必填：fastmcp 4.0.3 的 proxy 會把進來的
                              Authorization 標頭轉給後端，明確給後端 token 才不會把主 server 的轉出去

主 server 的 token 看 state.settings.transport 決定（不只看是不是 "http"）：
  "http"   沒有 GC_MCP_TOKEN → GCError，拒絕啟動
  "stdio"  沒有網路埠，不看 token（有設也不檢查、不裝）
  None     不知道會不會被拿去開 HTTP（例 程序內建主 server 的健康檢查、測試）：有 token 就裝上；
           沒有就裝一個誰都不認的驗證，之後拿它開 HTTP 每個請求都 401。程序內的 Client(main)
           不經過 HTTP，不受影響。
build_main(auth=…) 已經給了 auth 就不換掉。

連別台：連線逾時 CONNECT_TIMEOUT_S（那台關機時清單不會卡 30 秒）；讀取維持 MCP 預設
（300 秒），別台的工具可能要跑很久（例 Pi 上分析一支影片）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx2  # mcp==2.2.0（鎖版）的 HTTP client；跟著 mcp 的鎖版走
from fastmcp import Client, FastMCP
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.server import create_proxy
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier

from groundedcoach.errors import GCError
from groundedcoach.mcp.main import NAMESPACE_RE, NAMESPACE_RULE, mount

TOKEN_ENV = "GC_MCP_TOKEN"
REMOTE_PREFIX = "GC_MCP_REMOTE_"
TOKEN_SUFFIX = "_TOKEN"
MIN_TOKEN_LEN = 32  # secrets.token_urlsafe(32) 是 43 字元
TOKEN_HINT = "產生：python -c 'import secrets; print(secrets.token_urlsafe(32))'"
_SUFFIX_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
CONNECT_TIMEOUT_S = 5.0


@dataclass(frozen=True)
class Remote:
    namespace: str
    url: str
    token: str = field(repr=False)
    env: str  # 網址的變數名（錯誤訊息用）

    @property
    def source(self) -> str:
        """list_components 的 namespaces[*].sources 裡看得到。"""
        return f"remote {self.url}"


# ---- 主 server 的 token ------------------------------------------------------------------


def token_verifier(token: str) -> StaticTokenVerifier:
    """只認這一個 token。StaticTokenVerifier 是明文比對（官方標示只供開發），見 docs/mcp/security.md。"""
    return StaticTokenVerifier(tokens={token: {"client_id": "groundedcoach", "scopes": []}})


def deny_all_verifier() -> StaticTokenVerifier:
    """沒有任何 token 認得過：拿去開 HTTP 時每個請求都 401。"""
    return StaticTokenVerifier(tokens={})


def read_token(environ: Mapping[str, str] | None = None) -> str | None:
    """GC_MCP_TOKEN；沒設（或空白）回 None，太短或含空白丟 GCError。不會把值放進訊息。"""
    env = os.environ if environ is None else environ
    token = (env.get(TOKEN_ENV) or "").strip()
    if not token:
        return None
    if any(ch.isspace() for ch in token):
        raise GCError(f"{TOKEN_ENV} 不能含空白（{TOKEN_HINT}）")
    if len(token) < MIN_TOKEN_LEN:
        raise GCError(
            f"{TOKEN_ENV} 太短（{len(token)} 字元，至少 {MIN_TOKEN_LEN}）：要長、隨機（{TOKEN_HINT}）"
        )
    return token


def _install_auth(main: FastMCP, transport: str | None) -> None:
    if main.auth is not None or transport == "stdio":
        return
    token = read_token()
    if token is not None:
        main.auth = token_verifier(token)
    elif transport == "http":
        raise GCError(f"{TOKEN_ENV} 沒設：HTTP 模式一定要 token，拒絕啟動（{TOKEN_HINT}）")
    else:
        main.auth = deny_all_verifier()


# ---- 別台的子 server ----------------------------------------------------------------------


def _check_url(url: str, env: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise GCError(f"{env} 要是 http:// 或 https:// 開頭的完整網址（例 http://<host>:8765/mcp）")
    if parts.username or parts.password or parts.query or parts.fragment:
        # 網址會印在 --list、健康檢查、錯誤訊息裡：不能帶帳密或 ?key=… 這類東西
        raise GCError(f"{env} 的網址不能帶帳密、? 或 #：token 放 {env}{TOKEN_SUFFIX}")
    return url


def load_remotes(environ: Mapping[str, str] | None = None) -> list[Remote]:
    """讀 GC_MCP_REMOTE_<NS> 與 GC_MCP_REMOTE_<NS>_TOKEN，依 namespace 排序。

    空值當沒設（env.d 範本只列變數名）。<NS> 以 _TOKEN 結尾的一律當 token，
    所以 namespace 不能以 _token 結尾。
    """
    env = os.environ if environ is None else environ
    urls: dict[str, str] = {}
    tokens: dict[str, str] = {}
    for key, raw in env.items():
        if not key.startswith(REMOTE_PREFIX):
            continue
        value = (raw or "").strip()
        if not value:
            continue
        suffix = key[len(REMOTE_PREFIX) :]
        if not _SUFFIX_RE.match(suffix):
            raise GCError(
                f"{key}：<NS> 只能是大寫英文字母開頭的大寫英數與底線（例 GC_MCP_REMOTE_DEMO）"
            )
        if suffix.endswith(TOKEN_SUFFIX):
            tokens[suffix[: -len(TOKEN_SUFFIX)]] = value
        else:
            urls[suffix] = value
    orphans = sorted(set(tokens) - set(urls))
    if orphans:
        name = f"{REMOTE_PREFIX}{orphans[0]}"
        raise GCError(f"{name}{TOKEN_SUFFIX} 有設，但沒有 {name}（網址）")
    remotes: list[Remote] = []
    for suffix in sorted(urls):
        env_name = f"{REMOTE_PREFIX}{suffix}"
        namespace = suffix.lower()
        if not NAMESPACE_RE.match(namespace):
            raise GCError(f"{env_name}：namespace {namespace!r} 不合規則（{NAMESPACE_RULE}）")
        url = _check_url(urls[suffix], env_name)
        token = tokens.get(suffix)
        if token is None:
            raise GCError(
                f"{env_name}{TOKEN_SUFFIX} 沒設：後端 token 要明確給"
                "（fastmcp 4.0.3 的 proxy 會把進來的 Authorization 轉給後端）"
            )
        remotes.append(Remote(namespace=namespace, url=url, token=token, env=env_name))
    return remotes


def _http_client(
    headers: dict[str, str] | None = None,
    timeout: httpx2.Timeout | None = None,
    auth: httpx2.Auth | None = None,
    follow_redirects: bool = True,
) -> httpx2.AsyncClient:
    """MCP 預設的 httpx client，只把連線逾時縮短（fastmcp 會多傳 follow_redirects）。"""
    t = timeout or httpx2.Timeout(30.0, read=300.0)
    return httpx2.AsyncClient(
        headers=headers,
        auth=auth,
        follow_redirects=follow_redirects,
        timeout=httpx2.Timeout(connect=CONNECT_TIMEOUT_S, read=t.read, write=t.write, pool=t.pool),
    )


def client_for(remote: Remote) -> Client:
    """連那台的 client：固定走 Streamable HTTP（不照網址猜傳輸方式），帶那台自己的 token。"""
    transport = StreamableHttpTransport(
        remote.url, auth=remote.token, httpx_client_factory=_http_client
    )
    return Client(transport)


def proxy_for(remote: Remote) -> FastMCP:
    """每個請求開一條新連線轉給那台；那台斷線時它的元件只會從清單消失，不報錯（見 mcp_health）。"""
    return create_proxy(client_for(remote), name=f"remote-{remote.namespace}")


# ---- 安裝點 -------------------------------------------------------------------------------


def check_not_local(remote: Remote, mounts: Iterable[Any]) -> None:
    """remote 的 namespace 已經由本機的子 server 掛上 → GCError（不默默互相蓋掉）。"""
    for m in mounts:
        if m.namespace == remote.namespace:
            raise GCError(
                f"{remote.env}：namespace {remote.namespace!r} 已經由本機的 {m.source} 掛上；"
                "要改用別台的，先把那個檔移出 GC_MCP_SERVERS_DIR"
            )


def install(main: FastMCP, state: Any) -> None:
    _install_auth(main, state.settings.transport)
    local = list(state.mounts)  # 到這裡只有本機的子 server 檔（安裝點裡 remote 排第一）
    for remote in load_remotes():
        check_not_local(remote, local)
        mount(main, proxy_for(remote), namespace=remote.namespace, source=remote.source)
