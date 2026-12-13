"""tests/guard 共用：真的開埠的 API（D1e 的 create_app＋LiveServer），帶守門的設定。

先紅後綠：同一批測試要能在還沒有守門模組的 D1e commit 上跑出「行為不對」的紅燈。
D1e 的規則是沒有守門模組就只能用 GC_API_OPEN=1 開機，所以 `HAS_GUARD` 為假時用開放模式
開機；有守門模組時一律照測試要的設定（預設關門）。這不影響綠燈那次：守門在，就是關門跑。
"""

from __future__ import annotations

import hashlib
import importlib.util
import secrets
import shutil
from pathlib import Path

import httpx
import pytest

from groundedcoach.api.app import DEFAULT_ROUTES_DIR, create_app
from groundedcoach.api.settings import ApiSettings
from groundedcoach.config import EXERCISES_DIR
from tests.api.conftest import LiveServer
from tests.fixtures.llm.synth_video import write_synth_mp4

HAS_GUARD = importlib.util.find_spec("groundedcoach.api.security") is not None

# 測試用的假示範碼：每次跑測試在載入時隨機產生，repo 裡沒有任何固定的碼可以照抄。
# test_guard、test_startup 都從這裡 import，用的是同一組。
CODE = "test-" + secrets.token_urlsafe(12)
OTHER_CODE = "test-" + secrets.token_urlsafe(12)
ALLOWED_ORIGIN = "https://coach.example.test"
OTHER_ORIGIN = "https://evil.example.test"
GUARD_ENV = ("GC_API_KEYS", "GC_CORS_ORIGINS", "GC_UPLOAD_MAX_BYTES")
GUARD_ENV += ("GC_RATE_UPLOADS_PER_MIN", "GC_RATE_CALLS_PER_MIN", "GC_API_OPEN")
GUARD_ENV += ("GC_API_NO_CODE",)

FAKE_MCP = """
from starlette.responses import JSONResponse
from starlette.routing import Route

async def mcp(request):
    return JSONResponse({"fake_mcp": True})

routes = [Route("/mcp", mcp, methods=["GET", "POST"])]
"""

MARKED = """
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute

async def public(request):
    return JSONResponse({"who": "public"})
public.gc_auth = "none"

async def live(request):
    return JSONResponse({"who": "live"})
live.gc_auth = "live_id"

async def private(request):
    return JSONResponse({"who": "private"})

async def ws_live(ws):
    await ws.accept()
    await ws.send_text("live")
    await ws.close()
ws_live.gc_auth = "live_id"

async def ws_private(ws):
    await ws.accept()
    await ws.send_text("private")
    await ws.close()

routes = [
    Route("/api/test/public", public),
    Route("/api/test/live", live),
    Route("/api/test/private", private),
    WebSocketRoute("/api/test/ws-live", ws_live),
    WebSocketRoute("/api/test/ws-private", ws_private),
]
"""


def key_id(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()[:8]


class StubRunner:
    """守門的測試不看分析結果：job 立刻結束（沒有報告＝failed），不讀合約範例檔。"""

    kind = "guard-test"

    async def run_job(self, job, store):
        return None


def bearer(code: str = CODE) -> dict[str, str]:
    return {"Authorization": f"Bearer {code}"}


def upload(base: str, video: Path, headers: dict | None = None, **fields) -> httpx.Response:
    data = {"exercise": "bicep_curl", "user_id": "demo_novice", **fields}
    with open(video, "rb") as f:
        return httpx.post(
            base + "/api/jobs",
            data=data,
            files={"video": (video.name, f, "video/mp4")},
            headers=headers or {},
            timeout=30,
        )


@pytest.fixture(autouse=True)
def _guard_env(monkeypatch):
    """預設：一組示範碼、一個允許的前端來源、沒有 GC_API_OPEN。各測試再覆寫。"""
    for name in GUARD_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GC_API_KEYS", CODE)
    monkeypatch.setenv("GC_CORS_ORIGINS", ALLOWED_ORIGIN)


@pytest.fixture
def tiny_mp4(tmp_path) -> Path:
    return write_synth_mp4(tmp_path / "tiny.mp4", seconds=0.5, fps=10, w=160, h=120)


@pytest.fixture
def runs_dir(tmp_path) -> Path:
    return tmp_path / "runs"


@pytest.fixture
def routes_dir(tmp_path) -> Path:
    """D1e 的端點＋假的 /mcp（不靠 D1g）＋標了 gc_auth 的測試端點。"""
    d = tmp_path / "routes"
    shutil.copytree(DEFAULT_ROUTES_DIR, d, ignore=shutil.ignore_patterns("__pycache__"))
    (d / "zz_fake_mcp.py").write_text(FAKE_MCP, encoding="utf-8")
    (d / "zz_marked.py").write_text(MARKED, encoding="utf-8")
    return d


@pytest.fixture
def serve(runs_dir, routes_dir):
    """serve(open=False) → LiveServer（with 區塊裡用 .url）。"""

    def _serve(*, open: bool = False) -> LiveServer:
        settings = ApiSettings(
            runs_dir=runs_dir,
            exercises_dir=EXERCISES_DIR,
            open=open or not HAS_GUARD,
        )
        return LiveServer(create_app(settings, routes_dir=routes_dir, runner=StubRunner()))

    return _serve


def write_stub_contracts(root: Path) -> Path:
    """子程序用 fixture runner 開機要的兩個範例檔（內容不重要，守門測試不跑 job）。"""
    for rel in ("report/all_verified.json", "session/bicep_curl.json"):
        p = root / "fixtures" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}", encoding="utf-8")
    return root
