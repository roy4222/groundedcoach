"""run.py 的離線測試：假的 HTTP（httpx.MockTransport），不打真的 API、不花錢。

跑法：uv run pytest experiments/X1a_decision_probe -q
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest

from groundedcoach.errors import GCError, MissingAPIKey

_spec = importlib.util.spec_from_file_location("x1a_run", Path(__file__).with_name("run.py"))
run = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = run  # dataclass 要從 sys.modules 找得到模組
_spec.loader.exec_module(run)

FAKE_KEY = "test-key-0123456789abcdef"  # 假的；只用來確認它不會出現在輸出和檔案裡


def _answers() -> dict:
    return {q: {"type": spec["type"]} for q, spec in run.QUESTIONS.items()}


def _ok_response(model: str, cost: float = 0.00004) -> dict:
    return {
        "model": model,
        "answers": _answers(),
        "usage": {"input_tokens": 900, "output_tokens": 0, "cost": cost},
        "id": "gen-dec-test",
        "provider": "Prov A",
    }


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """一張 512×288 的 JPEG、空的 RESULT.md（只有標記）、金鑰放在環境變數。"""
    img = tmp_path / "frame.jpg"
    cv2.imwrite(str(img), np.full((288, 512, 3), 128, np.uint8))
    result = tmp_path / "RESULT.md"
    result.write_text(f"| h |\n|---|\n{run.RESULT_MARKER}\n", "utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    monkeypatch.chdir(tmp_path)
    base = ["--image", str(img), "--raw-dir", str(tmp_path / "raw"), "--result", str(result)]
    return {"tmp": tmp_path, "img": img, "result": result, "args": base}


def _transport(seen: list, respond) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"headers": dict(request.headers), "body": body, "url": str(request.url)})
        return respond(body)

    return httpx.MockTransport(handler)


def _ok_transport(seen: list, cost: float = 0.00004) -> httpx.MockTransport:
    return _transport(seen, lambda b: httpx.Response(200, json=_ok_response(b["model"], cost)))


def _all_written_text(tmp: Path) -> str:
    return "".join(p.read_text("utf-8") for p in tmp.rglob("*") if p.suffix in {".json", ".md"})


def test_happy_path_lines_raw_and_result(ws, capsys):
    seen: list = []
    rc = run.main([*ws["args"], "--runs", "2"], transport=_ok_transport(seen))
    out = capsys.readouterr().out

    assert rc == 0
    lines = [ln for ln in out.splitlines() if ln.startswith("run=")]
    assert len(lines) == 6 and all("status=200" in ln and "answers=4/4" in ln for ln in lines)
    assert "X1a: PASS" in out
    # 請求形狀：圖片在最上層 state 陣列，沒有 images 欄位，打的是 decisions 端點
    b = seen[0]["body"]
    assert seen[0]["url"] == run.API_URL and "images" not in b
    assert b["state"][0] == run.STATE_TEXT
    assert b["state"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert [s["body"]["model"] for s in seen[:3]] == list(run.MODELS)
    # 原始回應：每次一個檔＋meta.json
    (raw_dir,) = (ws["tmp"] / "raw").iterdir()
    assert len(list(raw_dir.glob("*_[12].json"))) == 6 and (raw_dir / "meta.json").is_file()
    # 結果表：每家一列，插在標記上面，舊內容不動
    text = ws["result"].read_text("utf-8")
    assert text.startswith("| h |\n|---|\n") and text.rstrip().endswith(run.RESULT_MARKER)
    rows = [ln for ln in text.splitlines() if "typesafe/" in ln or "cloudflare/" in ln]
    assert len(rows) == 2 and "| 2/2 |" in rows[0] and "Prov A×2" in rows[0]


def test_key_sent_in_header_but_never_printed_or_written(ws, capsys):
    seen: list = []
    assert run.main([*ws["args"], "--runs", "1"], transport=_ok_transport(seen)) == 0
    assert seen[0]["headers"]["authorization"] == f"Bearer {FAKE_KEY}"
    captured = capsys.readouterr()
    assert FAKE_KEY not in captured.out + captured.err
    assert FAKE_KEY not in _all_written_text(ws["tmp"])


def test_response_echoing_key_is_redacted_and_exits_3(ws, capsys):
    t = _transport([], lambda b: httpx.Response(200, json={"echo": FAKE_KEY}))
    assert run.main([*ws["args"], "--runs", "1", "--models", "a/b"], transport=t) == 3
    captured = capsys.readouterr()
    assert FAKE_KEY not in captured.out + captured.err
    assert FAKE_KEY not in _all_written_text(ws["tmp"])
    assert "a/b" not in ws["result"].read_text("utf-8")  # 不更新結果表


def test_non_200_and_missing_answers_fail(ws, capsys):
    def respond(b):
        if b["model"] == "cloudflare/clef-flash":
            return httpx.Response(400, json={"error": {"code": 400, "message": "bad"}})
        if b["model"] == "google/gemini-decision-1":
            return httpx.Response(200, json={"answers": {"arm_visible": {}}, "usage": {}})
        return httpx.Response(200, json=_ok_response(b["model"]))

    assert run.main([*ws["args"], "--runs", "1"], transport=_transport([], respond)) == 1
    out = capsys.readouterr().out
    assert "model=cloudflare/clef-flash status=400" in out
    assert "model=google/gemini-decision-1 status=200 wall_s=" in out and "answers=1/4" in out
    assert "X1a: FAIL（1/3" in out
    assert "| 0/1 |" in ws["result"].read_text("utf-8")  # 失敗也照實記進表


def test_network_error_is_status_minus_1(ws, capsys):
    def boom(request):
        raise httpx.ConnectTimeout("timeout")

    assert run.main([*ws["args"], "--runs", "1", "--models", "a/b"], httpx.MockTransport(boom)) == 1
    assert "status=-1" in capsys.readouterr().out


def test_budget_stops_calls(ws, capsys):
    seen: list = []
    t = _ok_transport(seen, cost=0.01)
    rc = run.main([*ws["args"], "--runs", "5", "--max-cost-usd", "0.025"], transport=t)
    assert rc == 1 and len(seen) == 3
    assert "上限" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("shape", "suffix"),
    [((100, 300, 3), ".jpg"), ((288, 1600, 3), ".jpg"), ((288, 512, 3), ".webp")],
)
def test_bad_image_exits_2_without_calling(ws, shape, suffix):
    img = ws["tmp"] / f"bad{suffix}"
    cv2.imwrite(str(img), np.zeros(shape, np.uint8))
    seen: list = []
    assert run.main([*ws["args"], "--image", str(img)], transport=_ok_transport(seen)) == 2
    assert seen == []


def test_missing_key_exits_2_without_calling(ws, monkeypatch, capsys):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    empty = ws["tmp"] / "empty.env"
    empty.write_text("OTHER=1\n", "utf-8")
    seen: list = []
    assert run.main([*ws["args"], "--env-file", str(empty)], transport=_ok_transport(seen)) == 2
    assert seen == [] and "OPENROUTER_API_KEY" in capsys.readouterr().err


def test_key_loaded_from_env_file(ws, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    env = ws["tmp"] / "k.env"
    env.write_text(f"OPENROUTER_API_KEY={FAKE_KEY}\n", "utf-8")
    seen: list = []
    args = [*ws["args"], "--env-file", str(env), "--runs", "1", "--models", "a/b"]
    assert run.main(args, transport=_ok_transport(seen)) == 0
    assert seen[0]["headers"]["authorization"] == f"Bearer {FAKE_KEY}"


def test_result_without_marker_exits_2(ws):
    ws["result"].write_text("| h |\n", "utf-8")
    seen: list = []
    assert run.main(ws["args"], transport=_ok_transport(seen)) == 2
    assert seen == []


def test_duplicate_models_called_once_per_round(ws):
    seen: list = []
    args = [*ws["args"], "--runs", "1", "--models", "a/b,a/b"]
    assert run.main(args, transport=_ok_transport(seen)) == 0
    assert len(seen) == 1


def test_unhashable_provider_does_not_crash_summary(ws, capsys):
    def respond(b):
        d = _ok_response(b["model"])
        d["provider"], d["usage"]["input_tokens"] = {"name": "X"}, [1]
        return httpx.Response(200, json=d)

    assert run.main([*ws["args"], "--runs", "1"], transport=_transport([], respond)) == 0
    assert "provider=None" in capsys.readouterr().out


def test_missing_cost_on_200_stops(ws, capsys):
    def respond(b):
        d = _ok_response(b["model"])
        del d["usage"]["cost"]
        return httpx.Response(200, json=d)

    seen: list = []
    assert run.main([*ws["args"], "--runs", "5"], transport=_transport(seen, respond)) == 1
    assert len(seen) == 1 and "usage.cost" in capsys.readouterr().err


def test_mime_comes_from_file_content(ws):
    png_named_jpg = ws["tmp"] / "really_png.jpg"
    ok, buf = cv2.imencode(".png", np.full((288, 512, 3), 128, np.uint8))
    png_named_jpg.write_bytes(buf.tobytes())
    seen: list = []
    args = [*ws["args"], "--image", str(png_named_jpg), "--runs", "1", "--models", "a/b"]
    assert run.main(args, transport=_ok_transport(seen)) == 0
    assert seen[0]["body"]["state"][1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_new_run_dir_never_reuses_existing(tmp_path):
    base = tmp_path / "20261211T000000"
    base.mkdir()
    d = run.new_run_dir(base)
    assert d != base and d.is_dir() and d.name.startswith(base.name)


# ---- 審查第 1 輪（PR #8）：M1、M2 與建議修（先紅後綠）----


def test_m1_no_machine_specific_key_location(ws, monkeypatch):
    """金鑰只照 groundedcoach.config 的規則找；不另外去某台機器的固定位置找。"""
    monkeypatch.delenv("OPENROUTER_API_KEY")
    monkeypatch.setenv("HOME", str(ws["tmp"]))
    (ws["tmp"] / ".config" / "groundedcoach").mkdir(parents=True)
    (ws["tmp"] / ".config" / "groundedcoach" / ".env").write_text(
        f"OPENROUTER_API_KEY={FAKE_KEY}\n"
    )
    seen: list = []
    assert run.main(ws["args"], transport=_ok_transport(seen)) == 2
    assert seen == []


def test_m1_env_file_does_not_override_existing_env(ws):
    env = ws["tmp"] / "k.env"
    env.write_text("OPENROUTER_API_KEY=other-key-from-file\n", "utf-8")
    seen: list = []
    args = [*ws["args"], "--env-file", str(env), "--runs", "1", "--models", "a/b"]
    assert run.main(args, transport=_ok_transport(seen)) == 0
    assert seen[0]["headers"]["authorization"] == f"Bearer {FAKE_KEY}"  # override=False


def test_m2_missing_key_raises_repo_exception(ws, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    with pytest.raises(MissingAPIKey):
        run.load_api_key(None)


def test_m2_bad_input_raises_repo_exception(ws):
    with pytest.raises(GCError):
        run.load_image(ws["tmp"] / "no_such_frame.jpg")
    assert not hasattr(run, "UsageError")


@pytest.mark.parametrize("bad", ["0", "-1", "nan", "inf"])
def test_s1_max_cost_must_be_positive_finite(ws, bad):
    before = ws["result"].read_text("utf-8")
    seen: list = []
    assert run.main([*ws["args"], "--max-cost-usd", bad], transport=_ok_transport(seen)) == 2
    assert seen == [] and ws["result"].read_text("utf-8") == before


def test_s6_machine_comes_only_from_flag(ws, monkeypatch):
    monkeypatch.setenv("GC_MACHINE_LABEL", "from-env")
    args = [*ws["args"], "--runs", "1", "--models", "a/b"]
    assert run.main(args, transport=_ok_transport([])) == 0
    assert "from-env" not in ws["result"].read_text("utf-8")
    assert run.main([*args, "--machine", "from-flag"], transport=_ok_transport([])) == 0
    assert "from-flag" in ws["result"].read_text("utf-8")
