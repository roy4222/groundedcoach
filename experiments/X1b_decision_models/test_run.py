"""X1b run.py 的離線測試：不打真 API（httpx.MockTransport），用合成的 X0 輸出和小影片。

    uv run pytest -q experiments/X1b_decision_models/test_run.py

合成資料：壞影片的畫面是紅的、好影片是藍的。假模型看顏色作答：
  gemini 看得準（壞→large 0.9）；jev 永遠答 none；clef 看得準但信心只有 0.6（預設 0.7 門檻下全是
  cannot_tell，校正後才判得出來）。這樣才測得出校正、選主用、張數、花費上限。
"""

from __future__ import annotations

import base64
import csv
import importlib.util
import json
import sys
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.evalkit.cache import FORMAT_VERSION, PoseTrack, cache_path, video_sha256
from groundedcoach.evalkit.cache import _save as save_track
from groundedcoach.judge.models import FrameRef, ProviderAnswer, ProviderReply
from groundedcoach.judge.settings import JudgeSettings
from groundedcoach.schema import FramePose
from groundedcoach.standards.loader import load_standards

_spec = importlib.util.spec_from_file_location("x1b_run", Path(__file__).with_name("run.py"))
assert _spec is not None and _spec.loader is not None
run = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = run  # dataclass 要從 sys.modules 找得到模組
_spec.loader.exec_module(run)

COST = {"gemini": 0.0004, "jev": 0.0001, "clef": 0.00005}
KEY = "fake-openrouter-key-for-x1b-tests-0123456789"
BANK = {q.question_id: q for q in load_standards("bicep_curl", EXERCISES_DIR).questions}


# ---- 合成資料 ----
def _video(
    path: Path, bgr: tuple[int, int, int], seconds: float = 3.0, fps: int = 10, mark: int = 0
) -> None:
    """純色影片；左上角一塊灰色方塊的位置照 mark 變，每支影片的圖才不會一樣（不然請求會撞快取）。"""
    w = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*"MJPG"), fps, (256, 256))
    assert w.isOpened()
    frame = np.zeros((256, 256, 3), np.uint8)
    frame[:] = bgr
    x, y = 16 * (mark % 14), 16 * (mark // 14 % 14)
    frame[y : y + 16, x : x + 16] = 128
    for _ in range(int(seconds * fps)):
        w.write(frame)
    w.release()


def make_x0(
    tmp: Path, *, n_train=(6, 6), n_test=(5, 5), views=("side", "front", "diagonal"), dups=0
):
    """回 (x0 資料夾, 資料集根目錄)。每支影片 4 下，第 4 下沒計入。"""
    x0, root = tmp / "x0", tmp / "data"
    x0.mkdir(parents=True)
    (root / "bicep_curl").mkdir(parents=True)
    rows, reps = [], []
    i = 0
    for split, (ng, nb) in (("train", n_train), ("test", n_test)):
        for quality, n in (("good", ng), ("bad", nb)):
            for _ in range(n):
                i += 1
                view = views[i % len(views)]
                rel = f"bicep_curl/subject_{i}_bicep_curl_{quality}_{view}.avi"
                _video(root / rel, (0, 0, 255) if quality == "bad" else (255, 0, 0), mark=i)
                rows.append(dict(subject=str(i), exercise="bicep_curl", quality=quality, view=view, split=split, rel=rel))  # fmt: skip
                for r in range(1, 5):
                    t0 = 0.7 * (r - 1)
                    reps.append(dict(rows[-1], rep=r, side="left", t_start=t0, t_end=t0 + 0.6, counted=r < 4, reject_reason="", flags=""))  # fmt: skip
    for name, data in (("manifest.csv", rows), ("reps.csv", reps)):
        with (x0 / name).open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(data[0]))
            w.writeheader()
            w.writerows(data)
    dup = [[rows[0]["rel"], rows[1]["rel"]]] if dups else []
    summary = {"duplicate_content": dup, "pose_backend": "movenet_thunder", "max_fps": None}
    (x0 / "summary.json").write_text(json.dumps(summary), "utf-8")
    return x0, root


class FakeAPI:
    """假的 Decisions API：看第一張圖的顏色作答，記下每個請求。"""

    def __init__(self, *, clef_provider: str = "Cloudflare"):
        self.requests: list[dict] = []
        self.clef_provider = clef_provider

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        alias = next(a for a, m in run.MODELS.items() if m == body["model"])
        url = next(p["image_url"]["url"] for p in body["state"] if isinstance(p, dict))
        img = cv2.imdecode(np.frombuffer(base64.b64decode(url.split(",", 1)[1]), np.uint8), 1)
        assert img is not None
        bad = img[..., 2].mean() > img[..., 0].mean()
        answers = {}
        for qid, q in body["questions"].items():
            if q["type"] == "noul":
                answers[qid] = {"type": "noul", "noul": 0.95}
                continue
            opts = list(q["criteria"])
            pick, p = opts[0], 0.9
            if "large" in opts:
                if alias == "jev" or not bad:
                    pick = "none"
                else:
                    pick, p = "large", 0.6 if alias == "clef" else 0.9
            other = next(o for o in opts if o != pick)
            answers[qid] = {"type": "choice", "choice": pick, "probabilities": {pick: p, other: round(1 - p, 2)}}  # fmt: skip
        provider = {"gemini": "Google AI Studio", "jev": "TypeSafe", "clef": self.clef_provider}[
            alias
        ]
        n = sum(isinstance(p, dict) for p in body["state"])
        return httpx.Response(200, json={"id": "t", "model": body["model"], "provider": provider, "answers": answers, "usage": {"cost": COST[alias] * n / 3}})  # fmt: skip


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in ("GC_JUDGE_OPENROUTER_PINS", "GC_JUDGE_CACHE", "GC_JUDGE_CACHE_DIR", "GC_JUDGE_YES_MIN", "GC_JUDGE_NO_MAX", "GC_JUDGE_VISIBLE_MIN", "GC_MENDELEY_DIR"):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GC_JUDGE_TIMEOUT_S", "10")
    monkeypatch.setattr(run, "MIN_TEST_VIDEOS", 10)
    x0, root = make_x0(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "RESULT.md").write_text(f"# head\n\n{run.BEGIN}\nold\n{run.END}\n\ntail\n", "utf-8")
    base = ["--x0", str(x0), "--root", str(root), "--work", str(tmp_path / "work"), "--exercises", "bicep_curl",
            "--results", str(out / "results.json"), "--result-md", str(out / "RESULT.md"),
            "--x2-results", str(tmp_path / "no_x2.json"), "--concurrency", "2"]  # fmt: skip
    return {"tmp": tmp_path, "x0": x0, "root": root, "out": out, "args": base}


def _results(env) -> dict:
    return json.loads((env["out"] / "results.json").read_text("utf-8"))


def _runs(env) -> list[dict]:
    lines = (env["out"] / "raw" / "runs.jsonl").read_text("utf-8").splitlines()
    return [json.loads(x) for x in lines]


# ---- 整條流程 ----
def test_end_to_end_scores_calibrates_and_chooses(env, capsys):
    api = FakeAPI()
    assert run.main(env["args"], transport=api.transport(), api_key=lambda: KEY) == 0
    res = _results(env)
    cfg = res["configs"]
    # 22 支影片 × 每支抽 3 下 × 3 家 × 3 種張數；第 4 下沒計入，不會被問
    assert len(api.requests) == 22 * 3 * 9
    assert not any("rep 4 " in str(b["state"][0]) for b in api.requests)
    test_all = cfg["gemini_3f"]["exercises"]["bicep_curl"]["test"]["all"]
    assert (test_all["f1"], test_all["n_good"], test_all["n_bad"]) == (1.0, 5, 5)
    assert cfg["jev_1f"]["exercises"]["bicep_curl"]["test"]["all"]["f1"] == 0.0  # 從不說有錯
    # clef 信心 0.6：預設 0.7 下全是 cannot_tell；只用 train 校正後判得出來
    clef = cfg["clef_1f"]
    assert clef["thresholds"]["calibrated"] and clef["thresholds"]["yes_min"] <= 0.6
    assert clef["exercises"]["bicep_curl"]["test_default"]["all"]["f1"] == 0.0
    assert clef["exercises"]["bicep_curl"]["test"]["all"]["f1"] == 1.0
    assert cfg["gemini_1f"]["thresholds"]["yes_min"] == 0.7  # 同分取離預設最近的
    # gemini 和 clef 的 train F1 都是 1：最少 1 張就夠；同分看費用 ⇒ clef 主用、gemini 備援
    sel = res["selection"]
    assert sel["status"] == "ok" and (sel["primary"], sel["fallback"]) == ("clef_1f", "gemini_1f")
    assert sel["per_model_min_frames"] == {"gemini": 1, "jev": 1, "clef": 1}
    assert res["proposed_settings"]["GC_JUDGE_OPENROUTER_MODEL"] == ["gemini", "clef"]
    assert res["proposed_settings"]["GC_JUDGE_YES_MIN"][1] <= 0.6
    # 延遲、費用、供應商、不可判
    calls = cfg["gemini_3f"]["calls"]
    assert calls["calls"] == 66 and calls["latency_ms_median"] is not None
    assert calls["cost_per_session_usd"] == pytest.approx(0.0004 * 30)
    assert (
        cfg["clef_2f"]["calls"]["served_by"] == {"Cloudflare": 66}
        and cfg["clef_2f"]["unpinned_calls"] == 0
    )
    assert cfg["gemini_3f"]["exercises"]["bicep_curl"]["not_judgeable_rate"] == 0.0
    # RESULT.md 只換標記中間
    md = (env["out"] / "RESULT.md").read_text("utf-8")
    assert md.startswith("# head\n") and md.endswith("\n\ntail\n") and "\nold\n" not in md
    assert "X15 general vision LLM | TBD" in md and "MOCK" not in md
    assert res["_digest"] in md
    with (env["out"] / "raw" / "calls.csv").open(encoding="utf-8") as fh:
        assert len(list(csv.DictReader(fh))) == 22 * 3 * 9
    assert "primary=clef_1f fallback=gemini_1f" in capsys.readouterr().out
    # 會進 repo 的輸出不能有 at 符號：公開前掃描（scan_public.sh）會把「名字 at 名字」當成帳號擋下
    for f in (
        env["out"] / "results.json",
        env["out"] / "RESULT.md",
        env["out"] / "raw" / "calls.csv",
    ):
        assert "@" not in f.read_text("utf-8"), f.name
    # 金鑰不進任何輸出（結果、原始回應快取、關鍵幀資料夾）
    files = [f for d in (env["out"], env["tmp"] / "work") for f in d.rglob("*") if f.is_file()]
    assert len(files) > 100 and not any(KEY.encode() in f.read_bytes() for f in files)


def test_rerun_reads_cache_spends_nothing_and_gives_same_numbers(env):
    api = FakeAPI()
    assert run.main(env["args"], transport=api.transport(), api_key=lambda: KEY) == 0
    first, n = _results(env)["_digest"], len(api.requests)
    assert run.main(env["args"], transport=api.transport(), api_key=lambda: KEY) == 0
    assert len(api.requests) == n  # 第二次一個請求都沒送
    assert _results(env)["_digest"] == first
    r1, r2 = _runs(env)
    assert r1["live_calls"] == n and r1["spent_usd"] > 0
    assert (r2["live_calls"], r2["spent_usd"], r2["cache_hits"]) == (0, 0.0, n)
    # 快取裡記的是第一次的延遲與費用，所以第二次的表一樣
    assert _results(env)["spend"]["cost_of_cached_responses_usd"] == pytest.approx(r1["spent_usd"])


def test_budget_cap_stops_live_calls_and_reports_where(env):
    api = FakeAPI()
    assert (
        run.main(
            [*env["args"], "--budget-usd", "0.01"], transport=api.transport(), api_key=lambda: KEY
        )
        == 0
    )
    (r,) = _runs(env)
    assert r["stopped_by_budget"] and r["spent_usd"] <= 0.01
    assert 0 < len(api.requests) < 22 * 3 * 9 and r["not_run"] == 22 * 3 * 9 - len(api.requests)
    res = _results(env)
    assert res["spend"]["not_run"] == r["not_run"]
    # 照「一下問完 9 組再換下一下」的順序：每組問到的下數差不到 1
    done = [c["calls"]["calls"] for c in res["configs"].values()]
    assert max(done) - min(done) <= 1
    # 放寬上限再跑：已問過的從快取來，只補沒問的
    before = len(api.requests)
    assert run.main(env["args"], transport=api.transport(), api_key=lambda: KEY) == 0
    assert len(api.requests) == 22 * 3 * 9 and _runs(env)[-1]["cache_hits"] == before


def test_cache_only_never_calls_api(env):
    api = FakeAPI()
    assert (
        run.main([*env["args"], "--cache-only"], transport=api.transport(), api_key=lambda: KEY)
        == 0
    )
    assert api.requests == [] and _runs(env)[0]["not_run"] == 22 * 3 * 9
    assert _results(env)["selection"]["status"] == "TBD"


def test_unpinned_clef_is_refused(env, monkeypatch):
    monkeypatch.setenv("GC_JUDGE_OPENROUTER_PINS", "clef=none")
    api = FakeAPI()
    assert run.main(env["args"], transport=api.transport(), api_key=lambda: KEY) == 2
    assert api.requests == []


def test_clef_served_by_another_provider_is_not_eligible(env):
    api = FakeAPI(clef_provider="DeepInfra")
    assert run.main(env["args"], transport=api.transport(), api_key=lambda: KEY) == 0
    res = _results(env)
    assert (
        res["configs"]["clef_1f"]["unpinned_calls"] == 66
        and not res["configs"]["clef_1f"]["eligible"]
    )
    assert res["selection"]["primary"] == "gemini_1f" and res["selection"]["fallback"] == "jev_1f"
    assert "⚠ unpinned" in (env["out"] / "RESULT.md").read_text("utf-8")


def test_thresholds_come_from_train_only(env):
    api = FakeAPI()
    assert run.main(env["args"], transport=api.transport(), api_key=lambda: KEY) == 0
    th = {k: c["thresholds"] for k, c in _results(env)["configs"].items()}
    # 把 test 的好壞標籤整個反過來（圖不變 ⇒ 請求不變、全走快取）：門檻要一模一樣，test F1 變差
    path = env["x0"] / "manifest.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    for r in rows:
        if r["split"] == "test":
            r["quality"] = "good" if r["quality"] == "bad" else "bad"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    assert run.main(env["args"], transport=api.transport(), api_key=lambda: KEY) == 0
    res = _results(env)
    assert {k: c["thresholds"] for k, c in res["configs"].items()} == th
    assert res["configs"]["gemini_1f"]["exercises"]["bicep_curl"]["test"]["all"]["f1"] == 0.0


def test_view_decides_which_questions_are_sent(env):
    api = FakeAPI()
    assert (
        run.main(
            [*env["args"], "--models", "gemini", "--frames", "1"],
            transport=api.transport(),
            api_key=lambda: KEY,
        )
        == 0
    )
    by_view: dict[str, set[str]] = {}
    for b in api.requests:
        qs = set(b["questions"])
        view = "front" if "elbow_flare" in qs else "side_or_34"
        by_view.setdefault(view, set()).update(qs)
    assert by_view["front"] == {"whole_body_in_frame", "arm_visible", "top_range", "elbow_flare"}
    assert by_view["side_or_34"] == {"whole_body_in_frame", "arm_visible", "upper_arm_swing", "torso_swing", "top_range"}  # fmt: skip
    # 送出的 context 和 judge_ask_rep 一樣（外掛名、張數、角色）
    assert api.requests[0]["state"][0].startswith("1 keyframes (bottom) of rep ")
    assert "of a bicep curl set" in api.requests[0]["state"][0]


def test_duplicates_are_excluded(tmp_path, env):
    x0, root = make_x0(tmp_path / "d", dups=1)
    args = [
        *env["args"],
        "--x0",
        str(x0),
        "--root",
        str(root),
        "--models",
        "gemini",
        "--frames",
        "1",
    ]
    api = FakeAPI()
    assert run.main(args, transport=api.transport(), api_key=lambda: KEY) == 0
    ex = _results(env)["exercises"]["bicep_curl"]
    assert ex["excluded"] == {"duplicate": 2} and ex["coverage"]["train"]["videos"] == 10
    assert ex["picks"] == {"time": 20 * 3}  # 沒有姿勢快取：照時間估


def test_x2_baseline_is_listed_side_by_side(env):
    cell = {"precision": 0.5, "recall": 0.75, "f1": 0.6, "n_good": 9, "n_bad": 8, "tbd": False}
    x2 = {"exercises": {"bicep_curl": {"test": {"after": {"cells": {"all": cell}}, "before": {"cells": {"all": dict(cell, f1=0.4)}}}}}}  # fmt: skip
    path = env["tmp"] / "x2.json"
    path.write_text(json.dumps(x2), "utf-8")
    assert run.main([*env["args"], "--x2-results", str(path), "--models", "jev", "--frames", "1"], transport=FakeAPI().transport(), api_key=lambda: KEY) == 0  # fmt: skip
    md = (env["out"] / "RESULT.md").read_text("utf-8")
    assert "| bicep_curl | X2 rules only (all counted reps) | — | X2 calibrated | — | 0.50 / 0.75 / 0.60 (9 good + 8 bad) | 0.40 (rules before calibration) |" in md  # fmt: skip


def test_too_few_test_videos_means_no_conclusion(env, monkeypatch):
    monkeypatch.setattr(run, "MIN_TEST_VIDEOS", 20)
    assert run.main([*env["args"], "--models", "gemini", "--frames", "1"], transport=FakeAPI().transport(), api_key=lambda: KEY) == 0  # fmt: skip
    res = _results(env)
    assert not res["exercises"]["bicep_curl"]["enough_test_videos"]
    assert res["selection"]["status"] == "TBD"
    assert res["proposed_settings"]["GC_JUDGE_YES_MIN"] == [0.7, "TBD"]
    assert "fewer than 20 test videos" in (env["out"] / "RESULT.md").read_text("utf-8")


def test_mock_mode_runs_without_key_and_keeps_repo_files(tmp_path, env, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("GC_ENV_FILE", str(tmp_path / "none.env"))
    work = tmp_path / "work"
    args = ["--x0", str(env["x0"]), "--root", str(env["root"]), "--work", str(work), "--exercises", "bicep_curl", "--mock", "--frames", "1"]  # fmt: skip
    assert run.main(args) == 0
    res = json.loads((work / "mock" / "results.json").read_text("utf-8"))
    assert res["mock"] and res["configs"]["clef_1f"]["calls"]["served_by"] == {"Cloudflare": 66}
    assert "MOCK RUN" in (work / "mock" / "RESULT.md").read_text("utf-8")
    assert (work / "mock" / "raw" / "calls.csv").is_file()


def test_dry_run_and_bad_inputs(env, capsys):
    api = FakeAPI()
    assert (
        run.main([*env["args"], "--dry-run"], transport=api.transport(), api_key=lambda: KEY) == 0
    )
    assert api.requests == [] and "22" not in capsys.readouterr().err
    assert run.main([*env["args"], "--x0", str(env["tmp"] / "nope")]) == 2
    assert run.main([*env["args"], "--models", "gpt"]) == 2
    assert run.main([*env["args"], "--frames", "4"]) == 2
    assert run.main([*env["args"], "--budget-usd", "-1"]) == 2


def test_squat_has_no_questions_and_is_tbd(env):
    assert run.main([*env["args"], "--exercises", "squat,back", "--dry-run"]) == 0
    assert (
        run.main(
            [*env["args"], "--exercises", "squat,back"],
            transport=FakeAPI().transport(),
            api_key=lambda: KEY,
        )
        == 0
    )
    ex = _results(env)["exercises"]
    assert ex["squat"]["status"] == "TBD" and "questions" in ex["squat"]["reason"]
    assert ex["back"]["status"] == "TBD"


# ---- 單元 ----
def test_video_bad_is_the_x2_rule():
    assert run.video_bad([(True, True), (True, False)])  # 1/2 ≥ 一半
    assert not run.video_bad([(True, True), (True, False), (True, False)])
    assert run.video_bad([(False, False), (True, True)])  # 判不了的下不算
    assert not run.video_bad([]) and not run.video_bad([(False, False)])


def _job(answers: dict[str, tuple[str, float]], *, visible: float = 0.95) -> object:
    vis = [BANK["arm_visible"]]
    form = [BANK[q] for q in ("whole_body_in_frame", "upper_arm_swing", "torso_swing", "top_range")]
    probs = {"arm_visible": ProviderAnswer({"true": visible, "false": round(1 - visible, 2)})}
    for qid, (pick, p) in answers.items():
        rest = [o for o in BANK[qid].criteria if o != pick]
        probs[qid] = ProviderAnswer({pick: p, rest[0]: round(1 - p, 2)})
    video = run.Video("1", "bicep_curl", "bad", "side", "test", "x.mp4")
    job = run.Job(
        video, "bicep_curl", 1, "gemini", 1, [FrameRef("a", "bottom", Path("a.jpg"))], vis, form
    )
    job.status, job.reply = "ok", ProviderReply(probs, model="m")
    return job


def _th(yes: float = 0.7) -> JudgeSettings:
    return JudgeSettings(provider="fake", yes_min=yes, no_max=0.3, visible_min=0.5, timeout_s=10, fake_script=None, runs_dir=Path("."), exercises_dir=EXERCISES_DIR)  # fmt: skip


def test_rep_outcome_large_is_fault_slight_is_not():
    base = {"whole_body_in_frame": ("in_frame", 0.9), "top_range": ("partial", 0.95), "torso_swing": ("none", 0.9)}  # fmt: skip
    assert run.rep_outcome(_job({**base, "upper_arm_swing": ("large", 0.8)}), _th()) == (
        True,
        True,
        2,
        0,
    )
    # slight 算沒有；top_range 沒對到規則，partial 也不算錯
    assert run.rep_outcome(_job({**base, "upper_arm_swing": ("slight", 0.9)}), _th()) == (
        True,
        False,
        2,
        0,
    )
    # 信心不夠 ⇒ cannot_tell，不算錯
    assert run.rep_outcome(_job({**base, "upper_arm_swing": ("large", 0.6)}), _th()) == (
        True,
        False,
        2,
        1,
    )
    assert run.rep_outcome(_job({**base, "upper_arm_swing": ("large", 0.6)}), _th(0.55))[1]
    # 可見性「是」< 0.5 ⇒ 整下判不了
    assert run.rep_outcome(_job({**base, "upper_arm_swing": ("large", 0.9)}, visible=0.3), _th())[:2] == (False, False)  # fmt: skip


def test_pick_roles_follows_d2a3():
    ts = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7]
    vals = [150, 120, 80, 60, 60, 100, 140, 150]
    assert run.pick_roles(ts, vals, 0.7, "down_then_up") == {"bottom": 0.3, "mid": 0.5, "top": 0.7}
    up = [10, 40, 90, 70, 50, 20, 10, 10]
    assert run.pick_roles(ts, up, 0.7, "up_then_down") == {"bottom": 0.2, "mid": 0.4, "top": 0.7}
    assert run.pick_roles(ts, [None] * 8, 0.7, "down_then_up") is None
    gaps = [
        None,
        120,
        None,
        60,
        None,
        None,
        None,
        None,
    ]  # bottom 之後沒有值：mid 取 bottom 與結束的中間
    assert run.pick_roles(ts, gaps, 0.7, "down_then_up") == {"bottom": 0.3, "mid": pytest.approx(0.5), "top": 0.7}  # fmt: skip


def test_keyframes_use_pose_cache_when_present(env, monkeypatch):
    poses = [FramePose(i, i / 10, np.zeros((17, 3)), 256, 256) for i in range(30)]
    monkeypatch.setattr(run, "load_track", lambda *a: poses)
    monkeypatch.setattr(run, "frame_features", lambda pose, *a, **k: {"t": pose.t_sec})
    # 每一下的計次值在 0.3 秒處最低
    monkeypatch.setattr(
        run, "counter_feature", lambda f, rules: (abs((f["t"] % 0.7) - 0.3) * 100, "left")
    )
    args = [*env["args"], "--models", "gemini", "--frames", "3"]
    assert run.main(args, transport=FakeAPI().transport(), api_key=lambda: KEY) == 0
    assert _results(env)["exercises"]["bicep_curl"]["picks"] == {"pose": 22 * 3}
    picks = next((env["tmp"] / "work" / "frames").glob("*/picks.json"))
    one = next(iter(json.loads(picks.read_text("utf-8")).values()))
    assert one["pick"] == "pose" and one["t"]["bottom"] == pytest.approx(
        round(one["t"]["top"] - 0.3, 1), abs=0.11
    )


def test_load_track_reads_x0_cache_and_rejects_wrong_key(tmp_path):
    video = tmp_path / "v.avi"
    _video(video, (0, 0, 255), seconds=0.5)
    sha = video_sha256(video)
    key = {
        "format": FORMAT_VERSION,
        "backend": "movenet_thunder",
        "video_sha256": sha,
        "max_fps": None,
    }
    track = PoseTrack(np.zeros((2, 17, 3)), np.arange(2), np.array([0.0, 0.1]), np.zeros(2), 256, 256, 10.0, {"key": key, "compute_sec": 0.1, "video_name": "v.avi"})  # fmt: skip
    path = cache_path(tmp_path, "movenet_thunder", sha, None)
    path.parent.mkdir()
    save_track(path, track)  # X0 自己的寫法
    poses = run.load_track(video, tmp_path, "movenet_thunder", None)
    assert poses is not None and [p.t_sec for p in poses] == [0.0, 0.1]
    assert run.load_track(video, tmp_path, "movenet_thunder", 15) is None  # fps 不同：找不到檔
    assert run.load_track(video, tmp_path, "other", None) is None
    assert run.load_track(video, tmp_path, "../bad", None) is None  # 姿勢模型名不能當資料夾名


def test_sample_reps_is_stable_per_video():
    reps = [(r, 0.0, 1.0) for r in range(1, 11)]
    a = run.sample_reps("a.mp4", reps, 3, 611)
    assert (
        a == run.sample_reps("a.mp4", list(reversed(reps)), 3, 611)
        and len(a) == 3
        and a == sorted(a)
    )
    assert run.sample_reps("a.mp4", reps, 0, 611) == list(range(1, 11))
    assert run.sample_reps("a.mp4", reps[:2], 3, 611) == [1, 2]


# ---- 自查修掉的問題（回歸測試） ----
def test_no_choice_when_train_is_too_small_to_calibrate(tmp_path, env):
    x0, root = make_x0(tmp_path / "small", n_train=(2, 2))
    args = [*env["args"], "--x0", str(x0), "--root", str(root), "--models", "gemini,clef", "--frames", "1"]  # fmt: skip
    assert run.main(args, transport=FakeAPI().transport(), api_key=lambda: KEY) == 0
    res = _results(env)
    assert not res["configs"]["clef_1f"]["thresholds"]["calibrated"]
    assert res["selection"]["status"] == "TBD"  # 沒校正的門檻不能拿來選主用、改預設
    assert res["proposed_settings"]["GC_JUDGE_OPENROUTER_MODEL"] == ["gemini", "TBD"]


def test_keyframes_are_re_extracted_when_x0_reps_change(env):
    api = FakeAPI()
    args = [*env["args"], "--models", "gemini", "--frames", "1"]
    assert run.main(args, transport=api.transport(), api_key=lambda: KEY) == 0
    n = len(api.requests)
    path = env["x0"] / "reps.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    for r in rows:  # X0 重切：每一下往後挪 0.05 秒
        r["t_start"], r["t_end"] = float(r["t_start"]) + 0.05, float(r["t_end"]) + 0.05
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    folder = next((env["tmp"] / "work" / "frames").iterdir())
    before = {f.name: f.stat().st_mtime_ns for f in folder.glob("*.jpg")}
    assert run.main(args, transport=api.transport(), api_key=lambda: KEY) == 0
    one = next(iter(json.loads((folder / "picks.json").read_text("utf-8")).values()))
    assert one["window"][0] == pytest.approx(round(one["window"][0] / 0.7) * 0.7 + 0.05)
    assert any(f.stat().st_mtime_ns != before[f.name] for f in folder.glob("*.jpg"))
    assert len(api.requests) == n  # 純色影片挪一點點圖不變 ⇒ 請求一樣、走快取；但圖是重抽的


def test_rep_ending_on_the_last_frame_is_not_dropped(env):
    path = env["x0"] / "reps.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    for r in rows:
        if r["rep"] == "3":
            r["t_end"] = 3.0  # 影片 3 秒、10 fps：round(3.0 × 10) = 30，超過最後一幀（29）
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    args = [*env["args"], "--models", "gemini", "--frames", "3", "--reps-per-video", "0"]
    assert run.main(args, transport=FakeAPI().transport(), api_key=lambda: KEY) == 0
    ex = _results(env)["exercises"]["bicep_curl"]
    assert ex["excluded"] == {} and ex["coverage"]["test"]["videos"] == 10


def test_summary_that_is_not_an_object_is_a_data_error(env):
    (env["x0"] / "summary.json").write_text("[]", "utf-8")
    assert run.main(env["args"]) == 2


def test_only_bicep_curl_decides(env, monkeypatch):
    """PM 12/11：只用彎舉校正門檻、選主用；其他動作只列參考。"""
    args = [*env["args"], "--models", "gemini", "--frames", "1"]
    assert run.main(args, transport=FakeAPI().transport(), api_key=lambda: KEY) == 0
    res = _results(env)
    assert res["decided_on"] == ["bicep_curl"] and res["exercises"]["bicep_curl"]["decides"]
    assert res["selection"]["status"] == "ok"
    assert "Scope: only bicep_curl calibrates" in (env["out"] / "RESULT.md").read_text("utf-8")
    monkeypatch.setattr(run, "DECIDES", ("shoulder",))  # 彎舉不在名單：照樣算表，但不選主用
    assert run.main(args, transport=FakeAPI().transport(), api_key=lambda: KEY) == 0
    res = _results(env)
    assert not res["exercises"]["bicep_curl"]["decides"] and res["selection"]["status"] == "TBD"
    assert res["configs"]["gemini_1f"]["exercises"]["bicep_curl"]["test"]["all"]["f1"] == 1.0
    assert "reference only" in (env["out"] / "RESULT.md").read_text("utf-8")


def _review(env, verdicts: list[str]) -> None:
    """X0 的抽查表（spotcheck/review.csv）：前幾支影片的第 1 下照順序填 verdict。"""
    rows = list(csv.DictReader((env["x0"] / "manifest.csv").open(encoding="utf-8")))
    (env["x0"] / "spotcheck").mkdir(exist_ok=True)
    with (env["x0"] / "spotcheck" / "review.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(
            fh, fieldnames=["id", "rel", "rep", "t_start", "t_end", "counted", "verdict", "note"]
        )
        w.writeheader()
        for i, (row, v) in enumerate(zip(rows, verdicts, strict=False), 1):
            w.writerow({"id": i, "rel": row["rel"], "rep": 1, "t_start": 0, "t_end": 0.6, "counted": True, "verdict": v, "note": ""})  # fmt: skip


def test_bad_x0_segmentation_marks_everything_provisional(env, capsys):
    """主腦 12/11：X0 切每一下抽查 18%，用到每一下的數字只能驗流程、不下結論。"""
    _review(env, ["ok"] * 5 + ["wrong"] * 13)  # 5/18 ≈ 27.8%
    args = [*env["args"], "--models", "gemini", "--frames", "1"]
    assert run.main(args, transport=FakeAPI().transport(), api_key=lambda: KEY) == 0
    res = _results(env)
    assert res["x0_spotcheck"]["accuracy"] == 0.278 and res["x0_spotcheck"]["by_exercise"]["bicep_curl"]["ok"] == 5  # fmt: skip
    assert "27.8% correct (bicep_curl 27.8%), below the 90% target" in res["provisional"]
    md = (env["out"] / "RESULT.md").read_text("utf-8")
    assert "**Provisional: pipeline check only." in md and "Do not apply these while" in md
    assert "PROVISIONAL" in capsys.readouterr().out


def test_no_spotcheck_is_provisional_and_a_good_one_is_not(env):
    args = [*env["args"], "--models", "gemini", "--frames", "1"]
    assert run.main(args, transport=FakeAPI().transport(), api_key=lambda: KEY) == 0
    assert "not found" in _results(env)["provisional"]
    _review(env, [""] * 10)  # 抽查頁產生了、還沒人填
    assert run.main(args, transport=FakeAPI().transport(), api_key=lambda: KEY) == 0
    assert "no ok/wrong verdicts yet" in _results(env)["provisional"]
    _review(env, ["ok"] * 19 + ["wrong"])  # 95%
    assert run.main(args, transport=FakeAPI().transport(), api_key=lambda: KEY) == 0
    assert _results(env)["provisional"] is None
    assert "Provisional" not in (env["out"] / "RESULT.md").read_text("utf-8")
