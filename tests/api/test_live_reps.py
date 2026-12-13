"""ROY-781：POST /api/live/reps：即時頁每一下經 MCP 問決策模型，和瀏覽器的規則對照。

全部經真的開埠的 server（uvicorn）用 httpx 打；模型用假模型（GC_JUDGE_PROVIDER=fake，不連網）。
逾時是假模型真的 sleep、judge 真的等不到，不 mock。主 MCP server 是程序共用的（agents.runner），
每個測試前後重建，稽核檔才寫在這個測試的 runs 資料夾。
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import struct
import uuid
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest

from groundedcoach.agents.runner import reset_main_server
from groundedcoach.api.app import create_app
from groundedcoach.api.routes import live_reps
from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.counting.rules import load_exercise
from tests.api.conftest import LiveServer, contract_errors, needs_zod, zod_errors
from tests.api.test_api_shell import _contract_error_codes

PATH = "/api/live/reps"
CODE = "live-reps-test-code-781"
OTHER_CODE = "live-reps-other-code-781"
RULES = [
    {"rule_id": "upper_arm_swing", "value": 10.6, "flagged": False},
    {"rule_id": "trunk_swing", "value": 2.9, "flagged": False},
    {"rule_id": "eccentric_fast", "value": 0.7, "flagged": True},
]
LIVE_ENV = (
    "GC_LIVE_JUDGE",
    "GC_LIVE_JUDGE_PROVIDER",
    "GC_LIVE_JUDGE_MODEL",
    "GC_LIVE_JUDGE_FALLBACK",
    "GC_LIVE_JUDGE_FRAMES",
    "GC_LIVE_JUDGE_TIMEOUT_S",
    "GC_LIVE_JUDGE_MAX_REPS",
    "GC_LIVE_JUDGE_CONCURRENCY",
    "GC_RATE_LIVE_REPS_PER_MIN",
    "GC_LIVE_REP_MAX_BYTES",
    "GC_JUDGE_FAKE_SCRIPT",
    "GC_JUDGE_TIMEOUT_S",
    "GC_EXERCISES_DIR",
    "GC_API_KEYS",
    "GC_API_NO_CODE",
)


def image(w: int = 768, h: int = 432, ext: str = ".jpg", noise: bool = False) -> bytes:
    rng = np.random.default_rng(0)
    img = rng.integers(0, 255, (h, w, 3), np.uint8) if noise else np.full((h, w, 3), 120, np.uint8)
    params = [cv2.IMWRITE_JPEG_QUALITY, 100] if ext == ".jpg" else []
    ok, buf = cv2.imencode(ext, img, params)
    assert ok
    return buf.tobytes()


JPEG = image()


def meta(**over) -> dict:
    return {"set_key": str(uuid.uuid4()), "exercise": "bicep_curl", "rep": 3, "view": None,
            "rules": RULES, **over}  # fmt: skip


def files(*roles: str, data: bytes = JPEG) -> list:
    return [(r, (f"{r}.jpg", data, "image/jpeg")) for r in roles]


def post(url: str, m: dict | str | None = None, parts=None, headers=None, **kw) -> httpx.Response:
    data = {} if m is None else {"meta": m if isinstance(m, str) else json.dumps(m)}
    parts = files("bottom", "mid", "top") if parts is None else parts
    return httpx.post(url + PATH, data=data, files=parts, headers=headers, timeout=15, **kw)


@dataclasses.dataclass
class Live:
    runs: Path
    monkeypatch: pytest.MonkeyPatch
    settings: object

    def script(self, script: dict) -> None:
        path = self.runs.parent / "fake_script.json"
        path.write_text(json.dumps(script), encoding="utf-8")
        self.monkeypatch.setenv("GC_JUDGE_FAKE_SCRIPT", str(path))

    def serve(self, **settings_over) -> LiveServer:
        reset_main_server()  # 主 server 照現在的環境變數重建（稽核檔的位置、假模型的腳本）
        return LiveServer(create_app(dataclasses.replace(self.settings, **settings_over)))

    def audit(self) -> list[dict]:
        path = self.runs / "mcp_audit.jsonl"
        if not path.exists():
            return []
        return [json.loads(x) for x in path.read_text("utf-8").splitlines()]

    def judge_calls(self) -> list[dict]:
        path = self.runs / "judge_calls.jsonl"
        if not path.exists():
            return []
        return [json.loads(x) for x in path.read_text("utf-8").splitlines()]


@pytest.fixture
def live(api_settings, monkeypatch) -> Live:
    for name in LIVE_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GC_RUNS_DIR", str(api_settings.runs_dir))
    monkeypatch.setenv("GC_JUDGE_PROVIDER", "fake")
    monkeypatch.setenv("GC_LIVE_JUDGE", "on")
    reset_main_server()
    yield Live(api_settings.runs_dir, monkeypatch, api_settings)
    reset_main_server()


def assert_error(r: httpx.Response, status: int, code: str, needle: str = "") -> None:
    assert r.status_code == status, r.text
    err = r.json()["error"]
    assert err["code"] == code and needle in err["message"], err
    assert "\n" not in err["message"]
    assert contract_errors("error", r.json()) == []
    assert _contract_error_codes(REPO_ROOT / "contracts").get(code) == status  # 代碼表有這個代碼


# ---- 正常 ---------------------------------------------------------------------------------


def test_one_rep_returns_rule_and_model_per_rule_and_two_audit_rows(live):
    m = meta()
    with live.serve() as srv:
        r = post(srv.url, m)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    print("POST /api/live/reps =", json.dumps(body, ensure_ascii=False)[:600])
    assert set(body) == {"set_key", "rep", "status", "n_issues", "checks", "model", "timing",
                         "rule_source"}  # fmt: skip
    assert (body["set_key"], body["rep"], body["rule_source"]) == (m["set_key"], 3, "browser")
    assert contract_errors("live_rep", body) == []
    # 每條瀏覽器送的規則一列，照規則檔的順序；規則怎麼說、模型怎麼說、一不一致、最後判定
    rows = {c["rule_id"]: c for c in body["checks"]}
    assert [c["rule_id"] for c in body["checks"]] == ["upper_arm_swing", "trunk_swing",
                                                      "eccentric_fast"]  # fmt: skip
    assert rows["upper_arm_swing"]["rule"]["value"] == 10.6
    assert rows["upper_arm_swing"]["rule"]["flagged"] is False
    assert rows["upper_arm_swing"]["model"]["verdict"] == "no"  # 假模型：動作沒毛病
    assert rows["upper_arm_swing"]["cross_check"]["status"] == "agree"
    assert rows["upper_arm_swing"]["outcome"] == "ok"
    assert rows["trunk_swing"]["cross_check"]["status"] == "agree"
    assert rows["eccentric_fast"]["model"] is None  # 這條沒有模型題
    assert rows["eccentric_fast"]["cross_check"]["status"] == "no_model_result"
    assert rows["eccentric_fast"]["outcome"] == "fix"
    assert (body["status"], body["n_issues"]) == ("fix", 1)
    sid = f"web-{m['set_key']}"
    for c in body["checks"]:
        assert c["keyframes"] == ["rep3_bottom", "rep3_mid", "rep3_top"]
    assert body["model"] == {"model": "fake/judge-v0", "judgeable": True, "reason": None,
                             "latency_ms": body["model"]["latency_ms"]}  # fmt: skip
    t = body["timing"]
    assert t["total_ms"] >= t["model_ms"] + t["verifier_ms"] > 0

    # 稽核檔：這一下剛好兩列，都帶 job_id＝web-<set_key>，參數裡沒有影像
    rows = live.audit()
    print("mcp_audit.jsonl =", rows)
    assert [(a["name"], a["namespace"], a["ok"], a["job_id"]) for a in rows] == [
        ("judge_ask_live_rep", "judge", True, sid),
        ("verifier_check_rep", "verifier", True, sid),
    ]
    assert rows[0]["args"]["keyframe_ids"] == ["rep3_bottom", "rep3_mid", "rep3_top"]
    assert "<redacted:image>" not in json.dumps(rows)
    # 圖存在 keyframes/web-<set_key>/，沒有留下暫存檔
    folder = live.runs / "keyframes" / sid
    assert sorted(p.name for p in folder.iterdir()) == ["rep3_bottom.jpg", "rep3_mid.jpg",
                                                       "rep3_top.jpg"]  # fmt: skip
    assert (folder / "rep3_bottom.jpg").read_bytes() == JPEG
    calls = live.judge_calls()
    assert len(calls) == 1 and calls[0]["session_id"] == sid and calls[0]["outcome"] == "ok"


@needs_zod
def test_response_passes_the_zod_contract(live, tmp_path):
    with live.serve() as srv:
        body = post(srv.url, meta()).json()
    assert zod_errors("LiveRepResult", body, tmp_path / "zod") == []


def test_bottom_only_and_png_are_accepted(live):
    m = meta(rep=1)
    png = image(ext=".png")
    with live.serve() as srv:
        r = post(srv.url, m, files("bottom", data=png))
    assert r.status_code == 200, r.text
    assert live.audit()[0]["args"]["keyframe_ids"] == ["rep1_bottom"]
    stored = (live.runs / "keyframes" / f"web-{m['set_key']}" / "rep1_bottom.jpg").read_bytes()
    assert stored[:3] == b"\xff\xd8\xff"  # PNG 轉成 JPEG 存，關鍵幀端點才能當 image/jpeg 回


def test_frames_1_sends_only_bottom(live):
    live.monkeypatch.setenv("GC_LIVE_JUDGE_FRAMES", "1")
    with live.serve() as srv:
        r = post(srv.url, meta())
    assert r.status_code == 200, r.text
    assert live.judge_calls()[0]["keyframe_ids"] == ["rep3_bottom"]


def test_meta_as_json_file_part_is_accepted(live):
    parts = [("meta", ("meta.json", json.dumps(meta()), "application/json")), *files("bottom")]
    with live.serve() as srv:
        r = post(srv.url, None, parts)
    assert r.status_code == 200, r.text


def test_view_front_skips_side_only_questions(live):
    with live.serve() as srv:
        body = post(srv.url, meta(view="front")).json()
    rows = {c["rule_id"]: c for c in body["checks"]}
    # 上臂晃動、軀幹晃動的題目只適用側面、3/4：正面拍的這一下不問，模型一方沒有結果
    assert rows["upper_arm_swing"]["cross_check"]["status"] == "no_model_result"
    asked = live.judge_calls()[0]["question_ids"]
    assert "upper_arm_swing" not in asked and "elbow_flare" in asked


# ---- 模型失敗也回 200，只靠規則 ------------------------------------------------------------


def test_model_error_still_200_rules_only(live):
    live.script({"error": "upstream exploded"})
    with live.serve() as srv:
        r = post(srv.url, meta())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model"]["judgeable"] is False and body["model"]["reason"] == "provider_error"
    assert {c["cross_check"]["status"] for c in body["checks"]} == {"no_model_result"}
    assert contract_errors("live_rep", body) == []
    assert [a["ok"] for a in live.audit()] == [True, True]  # 模型失敗工具不丟錯，稽核照樣 ok
    assert live.judge_calls()[0]["outcome"] == "provider_error"


def test_model_timeout_uses_live_timeout_not_judge_timeout(live):
    live.monkeypatch.setenv("GC_JUDGE_TIMEOUT_S", "30")  # 一組結束後的時限；即時不看它
    live.monkeypatch.setenv("GC_LIVE_JUDGE_TIMEOUT_S", "0.3")
    live.script({"delay_s": 2})
    with live.serve() as srv:
        r = post(srv.url, meta())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model"]["reason"] == "timeout"
    assert 300 <= body["timing"]["model_ms"] < 1500
    assert contract_errors("live_rep", body) == []


# ---- 守門 ---------------------------------------------------------------------------------


def test_switch_off_is_404(live):
    live.monkeypatch.delenv("GC_LIVE_JUDGE")
    with live.serve() as srv:
        r = post(srv.url, meta())
    assert_error(r, 404, "not_found", "GC_LIVE_JUDGE")
    assert live.audit() == [] and not (live.runs / "keyframes").exists()


def test_demo_code_is_required_when_the_guard_is_on(live):
    live.monkeypatch.setenv("GC_API_OPEN", "0")
    live.monkeypatch.setenv("GC_API_KEYS", CODE)
    assert live_reps.post_rep.gc_auth == "code"
    with live.serve(open=False) as srv:
        none = post(srv.url, meta())
        wrong = post(srv.url, meta(), headers={"Authorization": "Bearer nope"})
        ok = post(srv.url, meta(), headers={"Authorization": f"Bearer {CODE}"})
    for r in (none, wrong):
        assert_error(r, 401, "unauthorized")
    assert ok.status_code == 200, ok.text


def test_not_multipart_is_415(live):
    with live.serve() as srv:
        r = httpx.post(srv.url + PATH, json=meta(), timeout=5)
    assert_error(r, 415, "unsupported_media_type", "multipart/form-data")


def test_body_over_the_limit_is_413_by_length_and_while_reading(live):
    live.monkeypatch.setenv("GC_LIVE_REP_MAX_BYTES", "20000")
    big = image(noise=True, w=400, h=300)
    assert len(big) > 20000
    boundary = "liverepboundary"
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="bottom"; filename="b.jpg"\r\n'
            "Content-Type: image/jpeg\r\n\r\n"
        ).encode()
        + big
        + f"\r\n--{boundary}--\r\n".encode()
    )
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}

    def chunks():  # 分塊上傳沒有 Content-Length：邊讀邊數
        for i in range(0, len(body), 4096):
            yield body[i : i + 4096]

    with live.serve() as srv:
        declared = post(srv.url, meta(), files("bottom", data=big))
        streamed = httpx.post(srv.url + PATH, content=chunks(), headers=headers, timeout=5)
    assert_error(declared, 413, "too_large", "20000 bytes")
    assert "content-length" not in {k.lower() for k in streamed.request.headers}
    assert_error(streamed, 413, "too_large", "20000 bytes")


def _bad_parts():
    one = files("bottom")
    return {
        "unknown_part": (meta(), [*one, ("side", ("s.jpg", JPEG, "image/jpeg"))], "unknown part"),
        "duplicate_bottom": (meta(), [*one, *one], "duplicate part"),
        "missing_meta": (None, one, "missing part meta"),
        "missing_bottom": (meta(), files("mid"), "missing part bottom"),
        "bottom_as_text": (meta(), [("bottom", (None, "not a file"))], "must be a file"),
        "too_many_parts": (meta(), files("bottom", "mid", "top", "x", "y"), "Too many files"),
    }


@pytest.mark.parametrize("case", list(_bad_parts()))
def test_bad_parts_are_400(live, case):
    m, parts, needle = _bad_parts()[case]
    with live.serve() as srv:
        r = post(srv.url, m, parts)
    assert_error(r, 400, "bad_request", needle)
    assert live.audit() == []


BAD_META = {
    "not_json": ("{nope", "meta must be JSON"),
    "not_object": ("[1]", "JSON object"),
    "extra_key": ({**meta(), "user": "x"}, "unknown keys"),
    "missing_rules": ({k: v for k, v in meta().items() if k != "rules"}, "missing"),
    "bad_set_key": (meta(set_key="set-1"), "set_key must be a UUID"),
    "rep_0": (meta(rep=0), "rep must be an integer from 1 to 999"),
    "rep_1000": (meta(rep=1000), "rep must be an integer from 1 to 999"),
    "rep_bool": (meta(rep=True), "rep must be"),
    "exercise": (meta(exercise="../bicep_curl"), "exercise must be one of"),
    "view": (meta(view="back"), "view must be"),
    "rules_empty": (meta(rules=[]), "rules must be a list of 1 to 16"),
    "rule_unknown": (
        meta(rules=[{"rule_id": "knee_cave", "value": 1, "flagged": False}]),
        "rule_id must be one of",
    ),  # fmt: skip
    "rule_repeated": (meta(rules=[RULES[0], RULES[0]]), "is repeated"),
    "rule_extra_key": (meta(rules=[{**RULES[0], "threshold": 35}]), "exactly rule_id"),
    "value_text": (meta(rules=[{**RULES[0], "value": "10"}]), "finite number or null"),
    "flagged_int": (meta(rules=[{**RULES[0], "flagged": 1}]), "true or false"),
    "too_big": (meta(rules=RULES, pad="x" * 9000), "larger than 8192 bytes"),
}


@pytest.mark.parametrize("case", list(BAD_META))
def test_bad_meta_is_400(live, case):
    m, needle = BAD_META[case]
    with live.serve() as srv:
        r = post(srv.url, m)
    assert_error(r, 400, "bad_request", needle)
    assert live.audit() == [] and not (live.runs / "keyframes").exists()


BAD_IMAGES = {
    "gif": (b"GIF89a" + b"\x00" * 100, "must be a JPEG or PNG"),
    "broken_jpeg": (b"\xff\xd8\xff\xe0" + b"\x00" * 100, "cannot read the image size"),
    "too_small": (image(200, 200), "each side must be 256-1568 px"),
    "too_wide": (image(1600, 900), "each side must be 256-1568 px"),
    "too_heavy": (image(900, 600, noise=True), "must be ≤ 300000 bytes"),
}


@pytest.mark.parametrize("case", list(BAD_IMAGES))
def test_bad_images_are_422(live, case):
    data, needle = BAD_IMAGES[case]
    if case == "too_heavy":
        live.monkeypatch.setenv(
            "GC_LIVE_REP_MAX_BYTES", "5000000"
        )  # 整個請求不擋，才看得到單張的上限
        assert len(data) > 300_000
    with live.serve() as srv:
        r = post(srv.url, meta(), [*files("bottom"), ("mid", ("m.jpg", data, "image/jpeg"))])
    assert_error(r, 422, "bad_image", needle)
    assert live.audit() == []


def png_header_only(w: int, h: int, idat: bytes = b"\x78\x9c\x00") -> bytes:
    """只有檔頭像樣的 PNG：IHDR 寫 w×h（8 位元 RGB），IDAT 是壞的。檔案很小，不會真的配置 w×h 的記憶體。"""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def sof0(w: int, h: int) -> bytes:
    """JPEG 的 SOF0 段（8 位元、3 個分量）：寫 w×h。"""
    return (
        b"\xff\xc0"
        + struct.pack(">HBHHB", 17, 8, h, w, 3)
        + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    )


def jpeg_header_only(w: int, h: int) -> bytes:
    """SOI＋APP0＋SOF0（寫 w×h）＋EOI：檔頭讀得到大小，沒有影像資料。"""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    return b"\xff\xd8" + app0 + sof0(w, h) + b"\xff\xd9"


@pytest.fixture
def decode_calls(monkeypatch):
    """記下 cv2.imdecode 被叫了幾次（照常解碼）：檔頭就該擋的圖，不能走到解碼。"""
    calls: list[int] = []
    real = cv2.imdecode

    def spy(buf, flags):
        calls.append(len(buf))
        return real(buf, flags)

    monkeypatch.setattr(live_reps.cv2, "imdecode", spy)
    return calls


HUGE_HEADERS = {
    "png_16000": (png_header_only(16000, 16000), "is 16000x16000"),
    "jpeg_16000": (jpeg_header_only(16000, 16000), "is 16000x16000"),
    "png_tiny": (png_header_only(100, 4000), "is 100x4000"),
    "jpeg_no_sof": (
        b"\xff\xd8\xff\xe0\x00\x10" + b"JFIF" + b"\x00" * 10 + b"\xff\xd9",
        "cannot read the image size",
    ),  # fmt: skip
    "png_no_ihdr": (b"\x89PNG\r\n\x1a\n" + b"\x00" * 30, "cannot read the image size"),
}


@pytest.mark.parametrize("case", list(HUGE_HEADERS))
def test_image_size_is_checked_from_the_header_before_decoding(live, decode_calls, case):
    """P1（review 第 1 輪）：16000×16000 的全黑 PNG 只有約 249 KB，解碼要約 732 MB；要在檔頭就擋。"""
    data, needle = HUGE_HEADERS[case]
    assert len(data) < 1000
    with live.serve() as srv:
        r = post(srv.url, meta(), files("bottom", data=data))
    assert_error(r, 422, "bad_image", needle)
    assert decode_calls == []  # 沒有解碼
    assert live.audit() == []


@pytest.mark.parametrize(
    "w, h, ext, params",
    [
        (768, 432, ".jpg", []),
        (432, 768, ".jpg", [cv2.IMWRITE_JPEG_PROGRESSIVE, 1]),
        (1568, 256, ".png", []),
        (300, 1000, ".png", [cv2.IMWRITE_PNG_COMPRESSION, 9]),
    ],
)
def test_image_size_reads_the_same_size_the_decoder_gets(w, h, ext, params):
    img = np.full((h, w, 3), 90, np.uint8)
    data = cv2.imencode(ext, img, params)[1].tobytes()
    assert live_reps.image_size(data) == (w, h)
    decoded = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    assert decoded.shape[:2] == (h, w)


def test_header_ok_but_broken_data_is_422_after_decoding(live, decode_calls):
    data = png_header_only(768, 432, idat=b"not zlib at all")
    with live.serve() as srv:
        r = post(srv.url, meta(), files("bottom", data=data))
    assert_error(r, 422, "bad_image", "cannot be decoded")
    assert len(decode_calls) == 1


# ---- 圖片炸彈（review 第 2 輪 P1）：檔頭白名單＋OpenCV 的像素上限 --------------------------------

_imdecode = cv2.imdecode  # 測試檔載入時的真函式：decode_calls 換掉 cv2.imdecode 之後也能自己解


def decoded_size(data: bytes) -> tuple[int, int] | None:
    """OpenCV 實際解出來的（寬, 高）；解不開（含超過像素上限）回 None。"""
    try:
        img = _imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    except cv2.error:
        return None
    return None if img is None else (img.shape[1], img.shape[0])


def black(w: int, h: int, ext: str) -> bytes:
    ok, buf = cv2.imencode(ext, np.zeros((h, w, 3), np.uint8))
    assert ok  # imencode 不受像素上限影響
    return buf.tobytes()


def lying_jpeg(marker: int = 0x00) -> bytes:
    """SOI＋FF <marker>＋長度＋真的 1600×1200 JPEG（去掉 SOI）＋假的 512×512 SOF＋EOI。

    marker 是 0x00 時：照長度跳的解析器把整段真內容跳過、讀到假的 512×512；libjpeg 把 FF 00 當雜訊丟掉、
    往下找到真的 SOF，解出 1600×1200（review 第 2 輪：真內容換成 16000×16000 的 SOF，3.4 KB 解碼配置約 1 GB）。
    """
    real = image(1600, 1200)[2:]
    length = 2 + len(real)
    assert length < 0xFF00  # 長度的高位元組不是 FF，libjpeg 才會把它當雜訊跳過
    head = b"\xff\xd8" + bytes([0xFF, marker]) + struct.pack(">H", length)
    return head + real + sof0(512, 512) + b"\xff\xd9"


def test_opencv_refuses_to_decode_images_over_the_pixel_cap():
    """T1：groundedcoach/__init__.py 設 OPENCV_IO_MAX_IMAGE_PIXELS＝500 萬；2600×2000（520 萬）解不開。"""
    for ext in (".png", ".jpg"):
        assert decoded_size(black(2600, 2000, ext)) is None, ext


def test_lying_jpeg_header_is_rejected_before_decoding(live, decode_calls):
    """T2：檔頭讀起來 512×512、libjpeg 解出 1600×1200 的 JPEG：檔頭就擋（FF 00 不在白名單），不解碼。"""
    data = lying_jpeg()
    assert decoded_size(data) == (1600, 1200)  # 前提：解碼器真的看到另一個大小
    with live.serve() as srv:
        r = post(srv.url, meta(), files("bottom", data=data))
    assert_error(r, 422, "bad_image", "cannot read the image size")
    assert decode_calls == []
    assert live.audit() == []


def test_pixel_cap_backs_up_a_header_check_that_is_fooled(live, decode_calls):
    """T3：檔頭檢查萬一被騙（這裡直接換成固定回 768×432），解碼也不配置超過上限的記憶體，回解不開。"""
    live.monkeypatch.setattr(live_reps, "image_size", lambda raw: (768, 432))
    with live.serve() as srv:
        r = post(srv.url, meta(), files("bottom", data=black(2600, 2000, ".png")))
    assert_error(r, 422, "bad_image", "cannot be decoded")  # 不是「is 2600x2000」：沒解出來
    assert len(decode_calls) == 1
    assert live.audit() == []


def test_image_size_never_disagrees_with_the_decoder():
    """T4：分歧掃描。說謊 JPEG 的 marker 換成 0x00–0xFF：檔頭讀得出寬高、而且解得開時，兩邊一定一樣。"""
    disagree = {}
    for marker in range(0x100):
        data = lying_jpeg(marker)
        size, got = live_reps.image_size(data), decoded_size(data)
        if size is not None and got is not None and size != got:
            disagree[f"0x{marker:02X}"] = (size, got)
    assert disagree == {}


def test_pixel_cap_still_decodes_the_largest_allowed_image(live):
    """T5：上限 ≥ 合約內最大的圖（每邊 1568 px）：1568×1568 一定解得開，端點也收。"""
    cap = int(os.environ.get("OPENCV_IO_MAX_IMAGE_PIXELS", "0"))  # 先取出來：斷言失敗時不印整個環境
    assert cap >= live_reps.MAX_SIDE**2
    for ext in (".png", ".jpg"):
        assert decoded_size(black(1568, 1568, ext)) == (1568, 1568), ext
    with live.serve() as srv:
        r = post(srv.url, meta(), files("bottom", "mid", "top", data=image(1568, 1568)))
    assert r.status_code == 200, r.text


def test_caps_are_checked_before_images_are_decoded(live, decode_calls):
    """P1：每分鐘額度用完之後，壞圖也要回 429（不是 422），好圖也不解碼。"""
    live.monkeypatch.setenv("GC_RATE_LIVE_REPS_PER_MIN", "1")
    with live.serve() as srv:
        first = post(srv.url, meta())
        n = len(decode_calls)
        bad = post(srv.url, meta(), files("bottom", data=image(200, 200)))
        good = post(srv.url, meta())
    assert first.status_code == 200, first.text
    assert n == 3  # 第一下的三張
    assert_error(bad, 429, "rate_limited")
    assert_error(good, 429, "rate_limited")
    assert len(decode_calls) == n  # 被擋的兩個請求沒有解碼


def test_set_cap_and_busy_are_checked_before_decoding(live, decode_calls):
    live.monkeypatch.setenv("GC_LIVE_JUDGE_MAX_REPS", "1")
    m = meta()
    with live.serve() as srv:
        assert post(srv.url, m).status_code == 200
        n = len(decode_calls)
        r = post(srv.url, meta(set_key=m["set_key"], rep=4), files("bottom", data=image(200, 200)))
    assert_error(r, 429, "set_cap")
    assert len(decode_calls) == n


def test_keyframe_write_failure_is_500_and_does_not_use_up_the_quota(live, tmp_path, capfd):
    """P2-4：寫檔失敗（關鍵幀資料夾是 symlink）回 500、訊息叫人看紀錄；每分鐘、每組的額度不扣。"""
    live.monkeypatch.setenv("GC_RATE_LIVE_REPS_PER_MIN", "1")
    live.monkeypatch.setenv("GC_LIVE_JUDGE_MAX_REPS", "1")
    m = meta()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (live.runs / "keyframes").mkdir(parents=True)
    (live.runs / "keyframes" / f"web-{m['set_key']}").symlink_to(elsewhere)
    with live.serve() as srv:
        failed = post(srv.url, m)
        (live.runs / "keyframes" / f"web-{m['set_key']}").unlink()
        again = post(srv.url, m)  # 同一組、同一分鐘：額度沒被吃掉
    assert_error(failed, 500, "internal", "see server log")
    assert "symlink" in capfd.readouterr().err
    assert list(elsewhere.iterdir()) == []  # 沒有寫到 symlink 指的地方
    assert again.status_code == 200, again.text


# ---- 上限 ---------------------------------------------------------------------------------


def test_per_minute_limit_is_429_with_retry_after_even_when_open(live):
    live.monkeypatch.setenv("GC_RATE_LIVE_REPS_PER_MIN", "2")
    with live.serve() as srv:  # GC_API_OPEN=1：守門不限流，這個上限照樣有（擋費用）
        got = [post(srv.url, meta()) for _ in range(3)]
    assert [r.status_code for r in got] == [200, 200, 429]
    assert_error(got[2], 429, "rate_limited", "limit is 2 per minute")
    assert 1 <= int(got[2].headers["retry-after"]) <= 60
    assert len(live.audit()) == 4  # 被擋的那一下沒經 MCP


def test_per_minute_limit_counts_each_demo_code_separately(live):
    live.monkeypatch.setenv("GC_API_OPEN", "0")
    live.monkeypatch.setenv("GC_API_KEYS", f"{CODE},{OTHER_CODE}")
    live.monkeypatch.setenv("GC_RATE_LIVE_REPS_PER_MIN", "1")
    a = {"Authorization": f"Bearer {CODE}"}
    b = {"Authorization": f"Bearer {OTHER_CODE}"}
    with live.serve(open=False) as srv:
        codes = [post(srv.url, meta(), headers=h).status_code for h in (a, a, b)]
    assert codes == [200, 429, 200]


def test_no_code_mode_skips_the_code_but_keeps_all_three_caps(live):
    """ROY-784 的 GC_API_NO_CODE=1（tailnet demo）：不查示範碼，但每分鐘、每組、同時三個上限照常。"""
    live.monkeypatch.setenv("GC_API_OPEN", "0")
    live.monkeypatch.setenv("GC_API_NO_CODE", "1")
    live.monkeypatch.setenv("GC_RATE_LIVE_REPS_PER_MIN", "3")
    live.monkeypatch.setenv("GC_LIVE_JUDGE_MAX_REPS", "1")
    live.monkeypatch.setenv("GC_LIVE_JUDGE_CONCURRENCY", "1")
    live.script({"delay_s": 1.0})
    m = meta()

    async def both(url: str):
        async with httpx.AsyncClient(timeout=15) as c:

            async def one(delay: float):
                await asyncio.sleep(delay)
                return await c.post(url + PATH, data={"meta": json.dumps(meta())},
                                    files=files("bottom"))  # fmt: skip

            return await asyncio.gather(one(0), one(0.3))

    with live.serve(open=False) as srv:
        first = post(srv.url, m)  # 沒帶碼也收
        capped = post(srv.url, meta(set_key=m["set_key"], rep=4))  # 每組 1 下
        slow, busy = asyncio.run(both(srv.url))  # 同時 1 下
        third = post(srv.url, meta())  # 被擋的不算：到這裡才第 3 下
        limited = post(srv.url, meta())  # 每分鐘 3 下：第 4 下擋
    assert [r.status_code for r in (first, slow, third)] == [200, 200, 200], third.text
    assert_error(capped, 429, "set_cap")
    assert_error(busy, 503, "busy")
    assert_error(limited, 429, "rate_limited", "limit is 3 per minute")


def test_set_cap_counts_requests_per_set_key(live):
    live.monkeypatch.setenv("GC_LIVE_JUDGE_MAX_REPS", "2")
    m = meta()
    with live.serve() as srv:
        first = post(srv.url, m)
        again = post(srv.url, m)  # 同一下重送也算一次（算請求次數）
        third = post(srv.url, meta(set_key=m["set_key"], rep=4))
        other_set = post(srv.url, meta())
    assert (first.status_code, again.status_code, other_set.status_code) == (200, 200, 200)
    assert_error(third, 429, "set_cap", "2 reps")


def test_concurrency_full_is_503_without_queueing(live):
    live.monkeypatch.setenv("GC_LIVE_JUDGE_CONCURRENCY", "1")
    live.script({"delay_s": 1.0})

    async def both(url: str):
        async with httpx.AsyncClient(timeout=15) as c:

            async def one(delay: float):
                await asyncio.sleep(delay)
                return await c.post(url + PATH, data={"meta": json.dumps(meta())},
                                    files=files("bottom"))  # fmt: skip

            return await asyncio.gather(one(0), one(0.3))

    with live.serve() as srv:
        slow, skipped = asyncio.run(both(srv.url))
        after = post(srv.url, meta())  # 前一下做完就空出來
    assert slow.status_code == 200, slow.text
    assert_error(skipped, 503, "busy", "skip this one")
    assert skipped.headers["retry-after"] == "1"
    assert skipped.elapsed.total_seconds() < 0.5  # 不排隊：馬上回
    assert after.status_code == 200


def test_misconfigured_model_is_500_and_says_see_log(live, capfd):
    live.monkeypatch.setenv("GC_LIVE_JUDGE_PROVIDER", "openrouter")
    live.monkeypatch.setenv("GC_LIVE_JUDGE_MODEL", "gpt")
    with live.serve() as srv:
        r = post(srv.url, meta())
    assert_error(r, 500, "internal", "see server log")
    assert "GC_LIVE_JUDGE_MODEL" in capfd.readouterr().err


# ---- 這一下的數據列 -------------------------------------------------------------------------


def _row(*rules: dict) -> dict:
    m = {"set_key": "x", "exercise": "bicep_curl", "rep": 2, "view": None, "rules": list(rules)}
    return live_reps.rep_row(m, load_exercise("bicep_curl", EXERCISES_DIR))


def test_rep_row_uses_browser_flags_and_rules_file_thresholds():
    row = _row(*RULES)
    assert row["flags"] == ["eccentric_fast"] and row["counted"] is True
    by = {c["rule_id"]: c for c in row["rule_checks"]}
    assert by["upper_arm_swing"] == {
        "rule_id": "upper_arm_swing", "status": "ok", "reason": None,
        "feature": "upper_arm_range_deg", "op": ">", "threshold": 35, "value": 10.6,
        "triggered_by": None,
    }  # fmt: skip
    assert by["eccentric_fast"]["status"] == "flagged"
    assert by["eccentric_fast"]["triggered_by"] == "primary"


def test_rep_row_value_null_when_browser_flag_and_threshold_disagree():
    # 瀏覽器「< 35 才算穩」：35 剛好被標；規則檔是「> 35 才算晃」：不成立
    row = _row({"rule_id": "upper_arm_swing", "value": 35, "flagged": True})
    c = row["rule_checks"][0]
    assert (c["status"], c["value"], c["triggered_by"]) == ("flagged", None, "primary")


def test_rep_row_unmeasured_rule_is_unobservable():
    c = _row({"rule_id": "trunk_swing", "value": None, "flagged": False})["rule_checks"][0]
    assert (c["status"], c["reason"], c["value"]) == ("unobservable", "low_confidence", None)
