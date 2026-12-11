"""tests/ingest 共用：測試影片一律用 ffmpeg 當場產生（testsrc2 畫面＋sine 聲音），不放真人影片。

- 沒裝 ffmpeg／ffprobe → 需要它的測試 skip 並印原因（CI 有裝；skip 不算通過）。
- 某個編碼器（libx265、libvpx-vp9、AV1）這台沒有 → 只 skip 用到它的那支片。
- 這個檔不 import groundedcoach.ingest：test_api_rejects.py 連同這個檔要能在還沒有這一站的 commit 上跑（先紅）。
"""

from __future__ import annotations

import contextlib
import functools
import json
import re
import shutil
import stat
import subprocess
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from groundedcoach.api.app import create_app
from groundedcoach.api.jobs import OrchestratorRunner
from groundedcoach.api.settings import ApiSettings
from groundedcoach.config import EXERCISES_DIR, PACKAGE_DIR
from tests.agents.conftest import station_source
from tests.api.conftest import LiveServer, poll_job

HAVE_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(
    not HAVE_FFMPEG, reason="需要 ffmpeg 與 ffprobe（CI 有裝）；沒裝就 skip，不算通過"
)
LOCATION = "+25.0330+121.5654/"  # 假的定位資訊（台北），驗轉檔後被去掉
INGEST_STATION = PACKAGE_DIR / "agents" / "stations" / "05_ingest.py"
POSE_SAW = "pose_saw.jsonl"  # 假骨架站在 $GC_RUNS_DIR 底下記「收到哪個檔、讀到幾幀」

# 假的骨架站（段號 30）：像期中的骨架分析一樣用 OpenCV 開 ctx.video_ref、一幀一幀讀，
# 記下收到的檔與幀數；讀不到畫面就失敗，讀得到就交一份假報告。
FAKE_POSE_BODY = """
import json
import cv2
from groundedcoach.config import load_settings
runs = load_settings().runs_dir
cap = cv2.VideoCapture(str(runs / ctx.video_ref))
frames = 0
while cap.read()[0]:
    frames += 1
cap.release()
saw = {"job_id": ctx.job_id, "video_ref": ctx.video_ref, "frames": frames}
with open(runs / "pose_saw.jsonl", "a", encoding="utf-8") as f:
    f.write(json.dumps(saw) + "\\n")
if frames == 0:
    raise StationError("pose_failed", "opencv read 0 frames")
ctx.report = {"fake_pose": saw}
"""


def make_stations(dest: Path) -> Path:
    """測試用的站資料夾：repo 裡的 05_ingest（有的話）＋假的 30_pose。

    不拿整個預設資料夾：D1f 之後那裡的站要連主 MCP server，跟這張票無關。
    還沒有 05_ingest 的 commit 上（先紅），影片直接進假骨架站。
    """
    dest.mkdir(parents=True, exist_ok=True)
    if INGEST_STATION.is_file():
        shutil.copy(INGEST_STATION, dest / INGEST_STATION.name)
    (dest / "30_pose.py").write_text(
        station_source("pose", FAKE_POSE_BODY, display="Pose"), encoding="utf-8"
    )
    return dest


def pose_saw(runs_dir: Path) -> list[dict]:
    p = runs_dir / POSE_SAW
    if not p.is_file():
        return []
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def ff(*args: str, timeout: float = 120) -> None:
    """跑 ffmpeg；失敗就丟出帶 stderr 的 AssertionError。"""
    p = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    assert p.returncode == 0, f"ffmpeg {' '.join(args)}\n{p.stderr[-2000:]}"


def ffprobe_text(path: Path) -> str:
    """驗收要貼的那個格式：ffprobe -v error -show_streams -show_format。"""
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", str(path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return p.stdout + p.stderr


@functools.cache
def encoders() -> frozenset[str]:
    if not HAVE_FFMPEG:
        return frozenset()
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30
    ).stdout
    return frozenset(ln.split()[1] for ln in out.splitlines() if len(ln.split()) > 1)


def need_encoder(*names: str) -> str:
    for name in names:
        if name in encoders():
            return name
    pytest.skip(f"這台 ffmpeg 沒有 {' / '.join(names)} 編碼器，產生不了這支測試片")


def set_rotation(src: Path, dst: Path, cw: int) -> Path:
    """不重新編碼，加上「播放時順時針轉 cw 度」的旋轉資訊。

    ffmpeg 6 以上用 -display_rotation（逆時針為正，所以給 -cw）；舊版退回 rotate 標籤。
    """
    try:
        ff("-display_rotation:v:0", str(-cw), "-i", str(src), "-c", "copy", str(dst))
    except AssertionError:
        ff("-i", str(src), "-c", "copy", "-metadata:s:v:0", f"rotate={cw}", str(dst))
    return dst


def slow_ffmpeg(bin_dir: Path) -> tuple[Path, Path]:
    """假的 ffmpeg（放在 bin_dir/ffmpeg）：轉檔時記下 PID 然後睡 60 秒；-codecs 交給真的 ffmpeg。

    回 (假 ffmpeg 的路徑, PID 檔)。用來驗逾時與取消時一定砍掉 ffmpeg。
    """
    real = shutil.which("ffmpeg")
    bin_dir.mkdir(parents=True, exist_ok=True)
    pid_file = bin_dir / "ffmpeg.pid"
    script = bin_dir / "ffmpeg"
    script.write_text(
        textwrap.dedent(f"""\
            #!{sys.executable}
            import os, sys, time
            if "-codecs" in sys.argv:
                os.execv({real!r}, [{real!r}, *sys.argv[1:]])
            open({str(pid_file)!r}, "w").write(str(os.getpid()))
            time.sleep(60)
        """),
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, pid_file


def ssim(a: Path, b: Path) -> float:
    """兩張圖轉灰階比 SSIM（同尺寸）。"""
    p = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-i", str(a), "-i", str(b), "-lavfi",
         "[0]format=gray[x];[1]format=gray[y];[x][y]ssim", "-f", "null", "-"],
        capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    m = re.search(r"All:([0-9.]+)", p.stderr)
    assert m, p.stderr[-1000:]
    return float(m.group(1))


def first_frame(video: Path, png: Path, size: tuple[int, int] | None = None) -> Path:
    """第一幀（照旋轉資訊轉正）存成 png；給 size 就縮到那個寬高。"""
    vf = ["-vf", f"scale={size[0]}:{size[1]}"] if size else []
    ff("-i", str(video), "-frames:v", "1", *vf, str(png))
    return png


@dataclass
class Clips:
    """一個 session 只產生一次；每支片第一次用到才產生。"""

    root: Path

    def _path(self, name: str) -> Path:
        return self.root / name

    def _src(self, size: str, seconds: float, rate: int = 15) -> list[str]:
        return ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}:duration={seconds}"]

    @functools.cached_property
    def iphone_upright_png(self) -> Path:
        """iPhone 直拍片「原片」的第一幀（人是頭上腳下的那個方向），1080×1920。"""
        out = self._path("iphone_upright.png")
        ff(*self._src("1080x1920", 1), "-frames:v", "1", str(out))
        return out

    @functools.cached_property
    def iphone_like(self) -> Path:
        """像 iPhone 直拍：橫向儲存 1920×1080、旋轉資訊 90、HEVC 10-bit、有聲音軌與定位資訊的 .mov。"""
        need_encoder("libx265")
        base = self._path("iphone_base.mov")
        ff(*self._src("1080x1920", 2), "-vf", "transpose=2", "-c:v", "libx265",
           "-x265-params", "log-level=error", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1", str(base))  # fmt: skip
        rotated = set_rotation(base, self._path("iphone_rot.mov"), 90)
        out = self._path("iphone_like.mov")
        ff("-i", str(rotated), "-f", "lavfi", "-i", "sine=duration=2", "-map", "0:v", "-map",
           "1:a", "-c:v", "copy", "-c:a", "aac", "-metadata", f"location={LOCATION}",
           "-metadata", f"com.apple.quicktime.location.ISO6709={LOCATION}", str(out))  # fmt: skip
        return out

    @functools.cached_property
    def h264_1080p_rotated(self) -> Path:
        """1080p H.264、帶旋轉資訊（Android 直拍常見）。"""
        base = self._path("h264_1080p_base.mp4")
        ff(*self._src("1080x1920", 2), "-vf", "transpose=2", "-c:v", "libx264",
           "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(base))  # fmt: skip
        return set_rotation(base, self._path("h264_1080p_rotated.mp4"), 90)

    @functools.cached_property
    def webm_vp9(self) -> Path:
        """瀏覽器 MediaRecorder 那種 WebM（VP9）：寫到 pipe，所以檔頭沒有秒數。"""
        need_encoder("libvpx-vp9")
        out = self._path("vp9.webm")
        self._pipe_webm(out, "1280x720", 2)
        return out

    def _pipe_webm(self, out: Path, size: str, seconds: float, rate: int = 15) -> None:
        p = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", *self._src(size, seconds, rate),
             "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "500k",
             "-f", "webm", "pipe:1"],
            capture_output=True, timeout=180,
        )  # fmt: skip
        assert p.returncode == 0, p.stderr[-2000:]
        out.write_bytes(p.stdout)

    @functools.cached_property
    def av1(self) -> Path:
        """AV1（YouTube 原始下載檔常見）。"""
        enc = need_encoder("libsvtav1", "libaom-av1", "librav1e")
        speed = {"libsvtav1": ["-preset", "12"], "libaom-av1": ["-cpu-used", "8"]}.get(enc, [])
        out = self._path("av1.mp4")
        ff(*self._src("640x360", 2), "-c:v", enc, *speed, "-pix_fmt", "yuv420p", str(out))
        return out

    @functools.cached_property
    def mkv_longer_audio(self) -> Path:
        """mkv：影片 4 秒、聲音 4.8 秒（容器秒數 4.8）。"""
        out = self._path("longer_audio.mkv")
        ff(*self._src("640x360", 4), "-f", "lavfi", "-i", "sine=duration=4.8", "-c:v", "libx264",
           "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out))  # fmt: skip
        return out

    @functools.cached_property
    def h264_720p(self) -> Path:
        """已是 H.264、1280×720、沒旋轉（像期中的 CC BY 彎舉片），另帶聲音軌與定位資訊。"""
        out = self._path("h264_720p.mp4")
        ff(*self._src("1280x720", 2), "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "libx264",
           "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
           "-metadata", f"location={LOCATION}", "-shortest", str(out))  # fmt: skip
        return out

    @functools.cached_property
    def text_as_mp4(self) -> Path:
        out = self._path("notes.mp4")
        out.write_text("this is a text file renamed to .mp4\n" * 20, encoding="utf-8")
        return out

    @functools.cached_property
    def too_long_61s(self) -> Path:
        out = self._path("long61.mp4")
        ff(*self._src("160x120", 61, rate=5), "-c:v", "libx264", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p", str(out))  # fmt: skip
        return out

    @functools.cached_property
    def too_long_61s_webm(self) -> Path:
        """61 秒、檔頭沒有秒數的 WebM：要轉到上限才知道太長。"""
        need_encoder("libvpx-vp9")
        out = self._path("long61.webm")
        self._pipe_webm(out, "160x120", 61, rate=5)
        return out

    @functools.cached_property
    def truncated(self) -> Path:
        """中間截斷：索引在檔頭（faststart），ffprobe 照樣回完整秒數，但只解得出前半段。"""
        full = self._path("full_faststart.mp4")
        ff(*self._src("1280x720", 4), "-c:v", "libx264", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(full))  # fmt: skip
        out = self._path("truncated.mp4")
        data = full.read_bytes()
        out.write_bytes(data[: len(data) // 2])
        return out

    @functools.cached_property
    def truncated_tail_index(self) -> Path:
        """中間截斷：索引在檔尾，ffprobe 直接失敗（票面已知：判成 not_a_video）。"""
        full = self._path("full_tail_index.mp4")
        ff(*self._src("640x360", 4), "-c:v", "libx264", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p", str(full))  # fmt: skip
        out = self._path("truncated_tail_index.mp4")
        data = full.read_bytes()
        out.write_bytes(data[: len(data) // 2])
        return out

    @functools.cached_property
    def audio_only(self) -> Path:
        out = self._path("voice.m4a")
        ff("-f", "lavfi", "-i", "sine=duration=2", "-c:a", "aac", str(out))
        return out

    @functools.cached_property
    def image_as_mp4(self) -> Path:
        jpg = self._path("still.jpg")
        ff(*self._src("320x240", 1), "-frames:v", "1", str(jpg))
        out = self._path("still.mp4")
        shutil.copy(jpg, out)
        return out

    @functools.cached_property
    def playlist_as_mp4(self) -> Path:
        """偽裝成 .mp4 的 HLS 播放清單（會叫 ffmpeg 去讀主機上的別的檔）。"""
        out = self._path("playlist.mp4")
        out.write_text(
            "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nfile:///etc/hostname\n#EXT-X-ENDLIST\n",
            encoding="utf-8",
        )
        return out


@pytest.fixture(scope="session")
def clips(tmp_path_factory) -> Clips:
    if not HAVE_FFMPEG:
        pytest.skip("需要 ffmpeg 與 ffprobe（CI 有裝）；沒裝就 skip，不算通過")
    return Clips(tmp_path_factory.mktemp("ingest_clips"))


# ---- 經真的 HTTP 上傳（tests/api 的 LiveServer：uvicorn 綁 127.0.0.1 的真埠）----

MIME = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}


class MemoryReports:
    """報告存檔層（ROY-675）的替身：這張票只看工作狀態，報告放記憶體就好。"""

    def __init__(self) -> None:
        self.saved: dict[str, dict] = {}

    def available(self) -> bool:
        return True

    def save(self, user_id: str, session_id: str, report: dict) -> None:
        self.saved[session_id] = report

    def get(self, session_id: str) -> dict | None:
        return self.saved.get(session_id)


@pytest.fixture
def api(tmp_path, monkeypatch):
    """真的開埠的 API（orchestrator runner，站資料夾見模組說明），GC_RUNS_DIR 指到同一個 runs。"""
    runs = tmp_path / "runs"
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    monkeypatch.setenv("GC_API_OPEN", "1")
    for k in ("GC_UPLOAD_MAX_SEC", "GC_INGEST_MAX_SIDE", "GC_INGEST_TIMEOUT_SEC",
              "GC_INGEST_KEEP_ORIGINAL"):  # fmt: skip
        monkeypatch.delenv(k, raising=False)
    runner = OrchestratorRunner(
        stations_dir=make_stations(tmp_path / "stations"),
        mode="sequential",
        open_mcp=lambda job: contextlib.nullcontext(),  # 這兩站都不呼叫 MCP
    )
    app = create_app(
        ApiSettings(runs_dir=runs, exercises_dir=EXERCISES_DIR, open=True), runner=runner
    )
    app.state.jobs.reports = MemoryReports()
    with LiveServer(app) as srv:
        srv.runs = runs
        yield srv


def upload(base_url: str, video: Path) -> str:
    with open(video, "rb") as f:
        r = httpx.post(
            base_url + "/api/jobs",
            data={"exercise": "bicep_curl", "user_id": "demo"},
            files={"video": (f"clip{video.suffix}", f, MIME.get(video.suffix, "video/mp4"))},
            timeout=30,
        )
    assert r.status_code == 202, r.text
    return r.json()["job_id"]


def finish(api, video: Path, timeout: float = 120) -> tuple[dict, list[dict]]:
    job_id = upload(api.url, video)
    final = poll_job(api.url, job_id, timeout=timeout)[-1]
    events = httpx.get(f"{api.url}/api/jobs/{job_id}/events", timeout=5).json()
    print(f"\n== {video.name} → GET /api/jobs/{job_id}\n{json.dumps(final, indent=2)}")
    return final, events
