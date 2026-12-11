"""run.py 的離線測試：合成的 X0 輸出（manifest.csv＋關鍵點快取），不需要資料集、影片、姿勢模型。

跑法：uv run pytest experiments/X2_rule_baseline -q
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import math
import re
import shutil
import socket
import sys
from pathlib import Path

import numpy as np
import pytest

from groundedcoach.config import load_settings
from groundedcoach.counting.features import frame_features
from groundedcoach.counting.rep_table import check_triggered, rep_features
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.state_machine import RepEvent
from groundedcoach.schema import KP, FramePose
from groundedcoach.vision.fake_pose import curl_keypoints

_spec = importlib.util.spec_from_file_location("x2_run", Path(__file__).with_name("run.py"))
run = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = run  # dataclass 要從 sys.modules 找得到模組
_spec.loader.exec_module(run)

BACKEND = "movenet_thunder"
FPS = 15.0
HALF_SHOULDER = {"front": 0.08, "diagonal": 0.05, "side": 0.025}  # 肩寬／軀幹長 0.8／0.5／0.25
UPPER = ("nose", "left_eye", "right_eye", "left_ear", "right_ear",
         "left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
         "left_wrist", "right_wrist")  # fmt: skip


def _pose(deg: float, view: str, sway: float) -> np.ndarray:
    """彎舉姿勢；肩寬依視角調；sway＝上半身整個水平平移（壞動作：身體晃）。"""
    kp = curl_keypoints(deg).copy()
    for side, sign in (("left", 1), ("right", -1)):
        dx = 0.5 + sign * HALF_SHOULDER[view] - float(kp[KP[f"{side}_shoulder"], 1])
        for j in ("shoulder", "elbow", "wrist"):
            kp[KP[f"{side}_{j}"], 1] += dx
    for n in UPPER:
        kp[KP[n], 1] += sway
    return kp


def _track(subject: int, quality: str, view: str, reps: int = 5) -> np.ndarray:
    """1 秒停在上方 → reps 下（每下 2 秒，肘角 170→40→170）→ 1 秒停在上方。"""
    amp = (0.004 + 0.001 * subject) if quality == "good" else (0.03 + 0.002 * subject)
    n_rep, lead = round(2 * FPS), round(FPS)
    out = []
    for i in range(lead + reps * n_rep + lead):
        k = i - lead
        inside = 0 <= k < reps * n_rep
        deg = 105 + 65 * math.cos(2 * math.pi * k / n_rep) if inside else 170.0
        sway = amp * math.sin(2 * math.pi * k / n_rep) if inside else 0.0
        out.append(_pose(deg, view, sway))
    return np.stack(out).astype(np.float32)


def _write_npz(cache: Path, name: str, sha: str, kps: np.ndarray) -> Path:
    n = len(kps)
    meta = {
        "key": {"format": 1, "backend": BACKEND, "video_sha256": sha, "max_fps": None},
        "compute_sec": 0.0,
        "video_name": name,
        "frame_w": 100,
        "frame_h": 100,
        "fps": FPS,
    }
    path = cache / BACKEND / f"{sha[:24]}_fps-all.npz"
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path,
        keypoints=kps,
        frame_idx=np.arange(n, dtype=np.int32),
        t_sec=np.arange(n, dtype=np.float64) / FPS,
        pose_ms=np.zeros(n, dtype=np.float32),
        meta=np.array(json.dumps(meta)),
    )
    return path


def make_x0(tmp: Path, n_subjects: int = 12, n_train: int = 7, tracks=None, dups=()) -> Path:
    """合成的 X0 輸出：manifest.csv、summary.json、pose_cache/、假影片（內容＝rel，給 --root 用）。

    dups＝[(a, b)]：b 的內容和 a 逐位元相同。和 X0 一樣只有一個快取檔（記 a 的檔名），
    兩支都列在 summary.json 的 duplicate_content（ROY-609 571f6f2）。
    """
    x0 = tmp / "x0"
    same_as = {b: a for a, b in dups}
    rows = []
    for s in range(1, n_subjects + 1):
        for q in ("good", "bad"):
            for view in run.VIEWS:
                name = f"subject_{s:03d}_bicep_curl_{q}_{view}.mp4"
                rel = f"bicep_curl/{q}/{view}/{name}"
                split = "train" if s <= n_train else "test"
                rows.append(dict(subject=str(s), exercise="bicep_curl", quality=q, view=view,
                                 split=split, rel=rel))  # fmt: skip
                content = same_as.get(rel, rel).encode()
                video = tmp / "dataset" / rel
                video.parent.mkdir(parents=True, exist_ok=True)
                video.write_bytes(content)
                if rel in same_as:
                    continue  # 內容相同 ⇒ X0 只存一個快取檔
                kps = (tracks or _track)(s, q, view)
                _write_npz(x0 / "pose_cache", name, hashlib.sha256(content).hexdigest(), kps)
    x0.mkdir(parents=True, exist_ok=True)
    with (x0 / "manifest.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=run.MANIFEST_FIELDS)
        w.writeheader()
        w.writerows(rows)
    summary = {
        "pose_backend": BACKEND,
        "max_fps": None,
        "duplicate_content": sorted(sorted(pair) for pair in dups),
    }
    (x0 / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    return x0


def _exercises_dir(tmp: Path) -> Path:
    """動作外掛複製一份到暫存，calibration.json 不寫進 src。"""
    src = load_settings().exercises_dir
    dst = tmp / "exercises"
    for name in ("bicep_curl", "squat"):
        shutil.copytree(src / name, dst / name)
    return dst


def run_x2(tmp: Path, x0: Path, *extra: str, out: str = "out") -> tuple[int, Path]:
    o = tmp / out
    o.mkdir(parents=True, exist_ok=True)
    ex_dir = tmp / "exercises"
    if not ex_dir.exists():
        _exercises_dir(tmp)
    result_md = o / "RESULT.md"
    if not result_md.exists():
        shutil.copy(Path(__file__).with_name("RESULT.md"), result_md)
    rc = run.main([
        "--x0", str(x0), "--exercises-dir", str(ex_dir),
        "--results", str(o / "results.json"), "--result-md", str(result_md), *extra,
    ])  # fmt: skip
    return rc, o


def _results(o: Path) -> dict:
    return json.loads((o / "results.json").read_text(encoding="utf-8"))


def check_calibration(cal: dict, rules: dict, plugin: str) -> None:
    """PR #31（ROY-612）`_check_calibration` 的同樣條件：PM 12/11 定的 calibration.json 格式。

    那邊多檢查 rules.json 的 value_status 都是 proposed；彎舉有一條 source，所以這裡改成
    「rules.json 一個位元都沒變」（呼叫端另外比）。
    """
    assert (cal["exercise"], cal["rules_version"]) == (plugin, rules["rules_version"])
    assert [r["rule_id"] for r in cal["rules"]] == [fc["id"] for fc in rules["form_checks"]]
    for rec, fc in zip(cal["rules"], rules["form_checks"], strict=True):
        assert rec["proposed_value"] == fc["value"]
        got = rec["calibrated"]
        if got is not None:
            value = got.get("value") if isinstance(got, dict) else None
            assert isinstance(value, int | float) and not isinstance(value, bool), rec
            assert math.isfinite(value), rec


@pytest.fixture(scope="module")
def x0(tmp_path_factory) -> Path:
    return make_x0(tmp_path_factory.mktemp("x2"))


def test_end_to_end(tmp_path, x0, capsys):
    rc, o = run_x2(tmp_path, x0, "--exercises", "bicep_curl,shoulder")
    assert rc == 0
    res = _results(o)
    assert res["split"] == {"train": [str(s) for s in range(1, 8)],
                            "test": [str(s) for s in range(8, 13)]}  # fmt: skip
    bc = res["exercises"]["bicep_curl"]
    assert bc["status"] == "ok"
    assert bc["coverage"]["test"] == {
        "manifest": 30, "excluded_duplicate": 0, "no_cache": 0, "cached": 30, "no_reps": 0,
        "reps": 150,
    }  # fmt: skip
    cells = bc["test"]["after"]["cells"]
    assert set(cells) == {"front", "side", "diagonal", "all"}
    assert all(
        not c["tbd"] and c["n_good"] == c["n_bad"] == 5 for v, c in cells.items() if v != "all"
    )
    assert cells["all"]["n_good"] == cells["all"]["n_bad"] == 15
    assert cells["all"]["f1_all_bad"] == 0.6667  # 好壞各半時「全部判壞」的基準線
    # 校正在 train 上不會變差（座標上升只接受更好的）
    cal = bc["calibration"]
    assert cal["train_f1_after"] >= cal["train_f1_before"]
    # 身體晃的壞影片：側面、斜角靠 trunk_swing 抓得到
    for view in ("side", "diagonal"):
        assert cells[view]["recall"] == 1.0
    assert res["exercises"]["shoulder"] == {"status": "pending", "reason": run.PENDING["shoulder"]}

    md = (o / "RESULT.md").read_text(encoding="utf-8")
    block = md[md.index(run.BEGIN) : md.index(run.END)]
    assert "### bicep_curl" in block and "TBD: waits for D12b" in block
    digest = hashlib.sha256((o / "results.json").read_bytes()).hexdigest()
    assert f"`{digest}`" in block
    assert '### Why "trunk swing" fired on every rep on 12/10' in md  # 標記外的手寫內容不動

    ex_dir = tmp_path / "exercises"
    rules_json = json.loads((ex_dir / "bicep_curl/rules.json").read_text("utf-8"))
    doc = json.loads((ex_dir / "bicep_curl/calibration.json").read_text("utf-8"))
    check_calibration(doc, rules_json, "bicep_curl")
    src = load_settings().exercises_dir / "bicep_curl/rules.json"
    assert (ex_dir / "bicep_curl/rules.json").read_bytes() == src.read_bytes()  # rules.json 不動
    by_id = {r["rule_id"]: r for r in doc["rules"]}
    for knob in cal["knobs"]:
        rule_id, _, alt = knob["key"].partition(".")
        got = by_id[rule_id]["calibrated"]
        part = got["or"][0] if alt else got
        assert part["value"] == knob["after"]
        assert (part["value_status"] == "calibrated") == knob["calibrated"]
    assert by_id["trunk_swing"]["calibrated"]["or"][0]["feature"] == "shoulder_shift_norm"
    assert not (tmp_path / "exercises/squat/calibration.json").exists()  # 沒跑深蹲就不寫
    out = capsys.readouterr().out
    assert "x2: shoulder TBD" in out and "x2: digest=" in out


def test_rerun_is_identical(tmp_path, x0):
    files = ("results.json", "RESULT.md")
    rc1, o1 = run_x2(tmp_path, x0, "--exercises", "bicep_curl", out="a")
    cal = tmp_path / "exercises/bicep_curl/calibration.json"
    first = [(o1 / f).read_bytes() for f in files] + [cal.read_bytes()]
    rc2, o2 = run_x2(tmp_path, x0, "--exercises", "bicep_curl", out="a")
    assert rc1 == rc2 == 0
    assert [(o2 / f).read_bytes() for f in files] + [cal.read_bytes()] == first


def test_test_split_does_not_change_calibration(tmp_path, x0):
    """只改 test 受試者的資料（壞影片全改成不晃）：校正結果一個位元都不變，test 的數字會變。"""
    rc, o = run_x2(tmp_path / "a", x0, "--exercises", "bicep_curl")
    assert rc == 0
    cal_a = (tmp_path / "a/exercises/bicep_curl/calibration.json").read_bytes()

    def flat_test(s, q, view):
        return _track(s, "good" if s > 7 else q, view)

    x0b = make_x0(tmp_path / "b_data", tracks=flat_test)
    rc, ob = run_x2(tmp_path / "b", x0b, "--exercises", "bicep_curl")
    assert rc == 0
    assert (tmp_path / "b/exercises/bicep_curl/calibration.json").read_bytes() == cal_a
    a = _results(o)["exercises"]["bicep_curl"]["test"]["after"]["cells"]["all"]
    b = _results(ob)["exercises"]["bicep_curl"]["test"]["after"]["cells"]["all"]
    assert a != b


def test_small_cells_are_tbd(tmp_path):
    x0 = make_x0(tmp_path / "data", n_subjects=9, n_train=6)  # test 只有 3 人
    rc, o = run_x2(tmp_path, x0, "--exercises", "bicep_curl")
    assert rc == 0
    cells = _results(o)["exercises"]["bicep_curl"]["test"]["before"]["cells"]
    assert all(c["tbd"] for v, c in cells.items() if v != "all")  # 每個視角好、壞各 3 支
    assert not cells["all"]["tbd"]  # 合起來 9／9
    assert "TBD | TBD | TBD" in (o / "RESULT.md").read_text(encoding="utf-8")


def test_missing_cache_is_not_recomputed(tmp_path, x0):
    """快取少一支、壞一支：都記成沒有快取、不計入；不會去找姿勢模型。"""
    x0b = tmp_path / "x0"
    shutil.copytree(x0, x0b)
    victim = next(iter(sorted((x0b / "pose_cache" / BACKEND).glob("*.npz"))))
    meta = run._meta(victim)
    victim.unlink()
    with np.load(broken := sorted(victim.parent.glob("*.npz"))[-1]) as z:  # 骨架資料壞掉
        data = {k: z[k] for k in z.files if k != "keypoints"}
    np.savez_compressed(broken, **data)
    meta_b = run._meta(broken)
    rc, o = run_x2(tmp_path, x0b, "--exercises", "bicep_curl")
    assert rc == 0
    cov = _results(o)["exercises"]["bicep_curl"]["coverage"]
    for m in (meta, meta_b):
        split = "train" if int(m["video_name"].split("_")[1]) <= 7 else "test"
        cov[split]["no_cache"] -= 1
    assert cov["train"]["no_cache"] == cov["test"]["no_cache"] == 0


def test_sha_fallback_with_root(tmp_path, x0):
    """快取的 video_name 對不上檔名（例：內容重複的影片）：給 --root 就改用 sha256 找到。"""
    x0b = tmp_path / "x0"
    shutil.copytree(x0, x0b)
    for p in sorted((x0b / "pose_cache" / BACKEND).glob("*.npz"))[:3]:
        with np.load(p) as z:
            data = {k: z[k] for k in z.files}
        meta = json.loads(str(data["meta"]))
        meta["video_name"] = "renamed.mp4"
        data["meta"] = np.array(json.dumps(meta))
        np.savez_compressed(p, **data)
    rc, o = run_x2(tmp_path, x0b, "--exercises", "bicep_curl", out="no_root")
    cov = _results(o)["exercises"]["bicep_curl"]["coverage"]
    assert rc == 0 and cov["train"]["no_cache"] + cov["test"]["no_cache"] == 3
    rc, o = run_x2(tmp_path, x0b, "--exercises", "bicep_curl", "--root",
                   str(x0.parent / "dataset"), out="root")  # fmt: skip
    cov = _results(o)["exercises"]["bicep_curl"]["coverage"]
    assert rc == 0 and cov["train"]["no_cache"] + cov["test"]["no_cache"] == 0


def test_subject_in_both_splits_is_rejected(tmp_path, x0, capsys):
    x0b = tmp_path / "x0"
    shutil.copytree(x0, x0b)
    text = (x0b / "manifest.csv").read_text(encoding="utf-8").splitlines()
    head, first = text[0], text[1].replace(",train,", ",test,")
    (x0b / "manifest.csv").write_text("\n".join([head, first, *text[2:]]) + "\n", "utf-8")
    rc, _ = run_x2(tmp_path, x0b)
    assert rc == 2
    assert "同時在 train 和 test" in capsys.readouterr().err


def test_usage_errors(tmp_path, x0, capsys):
    assert run_x2(tmp_path, tmp_path / "nowhere")[0] == 2
    assert "summary.json" in capsys.readouterr().err
    assert run_x2(tmp_path, x0, "--exercises", "abs")[0] == 2
    rc = run.main(["--x0", str(x0), "--exercises-dir", str(tmp_path / "empty"),
                   "--result-md", str(tmp_path / "out" / "RESULT.md")])  # fmt: skip
    assert rc == 2 and "bicep_curl" in capsys.readouterr().err  # 外掛不在：先停，不是算到一半當掉
    (tmp_path / "out" / "RESULT.md").write_text("沒有標記\n", encoding="utf-8")
    assert run_x2(tmp_path, x0, "--exercises", "bicep_curl")[0] == 2
    assert "標記" in capsys.readouterr().err


def test_calibration_values_flatten_series():
    """序列特徵（深蹲 hip_shoulder_rise_ratio）攤平取候選值；inf 不進候選。"""
    rules = load_exercise("squat", load_settings().exercises_dir)
    knob = next(k for k in run.knobs(rules) if k.check == "hip_rise_first")
    check = next(c for c in rules.form_checks if c["id"] == "hip_rise_first")
    reps = [
        run.Rep("side", {knob.feature: [(0.1, 1.0), (0.2, math.inf)]}, {}),
        run.Rep("front", {knob.feature: [(0.1, 9.0)]}, {}),  # 視角不適用
        run.Rep("34", {knob.feature: []}, {}),
    ]
    assert run._values(knob, check, reps) == (1, [1.0])


# ---- 「身體晃動」疑點：身體完全不動，或條件照樣觸發（RESULT.md 的表）----
def _still_rep(mutate) -> dict:
    rules = load_exercise("bicep_curl", load_settings().exercises_dir)
    window = []
    for i in range(30):
        kp = curl_keypoints(105 + 65 * math.cos(2 * math.pi * i / 30)).copy()
        mutate(kp, i)
        pose = FramePose(i, i / FPS, kp, 100, 100)
        window.append((i / FPS, frame_features(pose, "bicep_curl", 0.3)))
    ev = RepEvent(1, 0.0, 2.0, True, None, "right", window)
    feats = rep_features(ev, rules, "bicep_curl")
    check = next(c for c in rules.form_checks if c["id"] == "trunk_swing")
    main_only = {k: v for k, v in check.items() if k != "or"}
    return {
        "feats": feats,
        "fires": check_triggered(check, feats),
        "main": check_triggered(main_only, feats),
        "diag": run._diag(window, 0.3),
    }


def test_trunk_swing_quiet_when_body_still():
    r = _still_rep(lambda kp, i: None)
    assert r["feats"]["trunk_swing_deg"] < 0.01 and r["feats"]["shoulder_shift_norm"] < 0.01
    assert not r["fires"]


def test_trunk_swing_or_fires_on_still_body_shoulder_toggle():
    """遠側肩膀信心在 0.3 上下跳：肩中點換成單側肩膀，跳四分之一個軀幹長。"""

    def toggle(kp, i):
        if i % 6 < 3:
            kp[KP["right_shoulder"], 2] = 0.2

    r = _still_rep(toggle)
    assert r["feats"]["trunk_swing_deg"] < 10  # 角度沒過門檻
    assert r["feats"]["shoulder_shift_norm"] == pytest.approx(0.247, abs=0.01)
    assert r["fires"] and not r["main"]
    assert r["diag"]["shoulder_toggle"]


def test_trunk_swing_or_fires_on_still_body_torso_jitter():
    """髖上下抖 ±4%：肩膀位置沒變，但「肩中點 x ÷ 軀幹長」變了；改用像素位移就不會過。"""

    def jitter(kp, i):
        for n in ("left_hip", "right_hip"):
            kp[KP[n], 0] += 0.2 * 0.04 * math.sin(2 * math.pi * i / 7)

    r = _still_rep(jitter)
    assert r["feats"]["trunk_swing_deg"] < 0.01
    assert r["feats"]["shoulder_shift_norm"] == pytest.approx(0.195, abs=0.01)
    assert r["fires"] and not r["main"]
    assert not r["diag"]["shoulder_toggle"] and r["diag"]["shift_raw"] < 0.01


def test_calibrate_skips_thresholds_the_data_says_nothing_about():
    """train 每支影片 1 下；身體晃的特徵分得開好壞，上臂特徵全部一樣、正面規則沒有適用的下。"""
    rules = load_exercise("bicep_curl", load_settings().exercises_dir)
    reps = [
        run.Rep("side", {"trunk_swing_deg": 20.0 if bad else 0.0, "upper_arm_range_deg": 5.0}, {})
        for bad in [False] * 10 + [True] * 10
    ]
    videos = [run.Replayed(run.Video(str(i), "bicep_curl", "", "side", "train", ""), "ok", [r])
              for i, r in enumerate(reps)]  # fmt: skip
    batch = run.Batch(videos, reps, np.arange(20), np.array([False] * 10 + [True] * 10))
    th, report = run.calibrate(rules, batch)
    by_key = {k["key"]: k for k in report}
    assert by_key["trunk_swing"]["calibrated"] and th["trunk_swing"] == 10  # 同分取原值
    flat = by_key["upper_arm_swing"]
    assert not flat["calibrated"] and flat["after"] == 35
    assert flat["skipped"] == "train F1 is the same for every candidate"
    assert by_key["elbow_flare"]["skipped"].startswith("only 0 train reps")  # 只判正面
    assert not by_key["trunk_swing.or[0]"]["calibrated"]


# ---- 必修 #1：內容重複的影片整組排除（PM 12/11，ROY-609）----
DUP_A = "bicep_curl/good/side/subject_001_bicep_curl_good_side.mp4"  # train
DUP_B = "bicep_curl/bad/side/subject_008_bicep_curl_bad_side.mp4"  # test：跨 train／test、好壞不同


def test_duplicate_content_is_excluded(tmp_path):
    x0 = make_x0(tmp_path / "data", dups=[(DUP_A, DUP_B)])
    rc, o = run_x2(tmp_path, x0, "--exercises", "bicep_curl")
    assert rc == 0
    cov = _results(o)["exercises"]["bicep_curl"]["coverage"]
    for split in ("train", "test"):
        assert cov[split]["excluded_duplicate"] == 1  # 兩支都排除，不是一支重播、一支「沒有快取」
        assert cov[split]["no_cache"] == 0
    assert cov["train"]["cached"] == cov["train"]["manifest"] - 1 == 41
    assert cov["test"]["cached"] == cov["test"]["manifest"] - 1 == 29
    md = (o / "RESULT.md").read_text(encoding="utf-8")
    assert "duplicate content excluded 1" in md


def test_x0_without_duplicate_list_is_rejected(tmp_path, x0, capsys):
    """舊的 X0 輸出（沒有 duplicate_content）或沒有 summary.json：停下，不要靜靜混進來。"""
    x0b = tmp_path / "x0"
    shutil.copytree(x0, x0b)
    summary = json.loads((x0b / "summary.json").read_text("utf-8"))
    del summary["duplicate_content"]
    (x0b / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    assert run_x2(tmp_path, x0b, "--exercises", "bicep_curl")[0] == 2
    assert "duplicate_content" in capsys.readouterr().err
    (x0b / "summary.json").unlink()
    assert run_x2(tmp_path, x0b, "--exercises", "bicep_curl")[0] == 2
    assert "summary.json" in capsys.readouterr().err


# ---- 必修 #2：calibration.json 照 PM 12/11 的格式；已有的檔只換 calibrated ----
def _d12_style(rules: dict) -> dict:
    """D12 票建的 calibration.json：多的鍵要原樣留著。"""
    return {
        "exercise": "bicep_curl",
        "rules_version": rules["rules_version"],
        "note": "made by a D12 ticket",
        "rules": [
            {"rule_id": fc["id"], "proposed_value": fc["value"], "calibrated": {"value": -1},
             "comment": f"keep {fc['id']}"}
            for fc in rules["form_checks"]
        ],
    }  # fmt: skip


def test_existing_calibration_only_calibrated_is_replaced(tmp_path, x0):
    ex_dir = _exercises_dir(tmp_path)
    rules = json.loads((ex_dir / "bicep_curl/rules.json").read_text("utf-8"))
    path = ex_dir / "bicep_curl/calibration.json"
    path.write_text(json.dumps(_d12_style(rules)), encoding="utf-8")
    rc, o = run_x2(tmp_path, x0, "--exercises", "bicep_curl")
    assert rc == 0
    doc = json.loads(path.read_text("utf-8"))
    check_calibration(doc, rules, "bicep_curl")
    assert doc["note"] == "made by a D12 ticket"
    assert [r["comment"] for r in doc["rules"]] == [f"keep {r['rule_id']}" for r in doc["rules"]]
    assert all(r["calibrated"] is None or r["calibrated"]["value"] != -1 for r in doc["rules"])


@pytest.mark.parametrize("break_it", ["proposed_value", "order", "exercise"])
def test_calibration_that_does_not_match_rules_is_rejected(tmp_path, x0, capsys, break_it):
    ex_dir = _exercises_dir(tmp_path)
    rules = json.loads((ex_dir / "bicep_curl/rules.json").read_text("utf-8"))
    doc = _d12_style(rules)
    if break_it == "proposed_value":
        doc["rules"][1]["proposed_value"] = 12
    elif break_it == "order":
        doc["rules"].reverse()
    else:
        doc["exercise"] = "bicep"
    path = ex_dir / "bicep_curl/calibration.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    before = path.read_bytes()
    rc, o = run_x2(tmp_path, x0, "--exercises", "bicep_curl")
    assert rc == 2 and "calibration.json" in capsys.readouterr().err
    assert path.read_bytes() == before and not (o / "results.json").exists()


def test_write_calibration_clears_stale_values(tmp_path):
    """這次沒校正的規則寫 null＋理由，舊的值不會殘留。"""
    ex_dir = _exercises_dir(tmp_path)
    rules_json = json.loads((ex_dir / "bicep_curl/rules.json").read_text("utf-8"))
    path = ex_dir / "bicep_curl/calibration.json"
    path.write_text(json.dumps(_d12_style(rules_json)), encoding="utf-8")
    rules = load_exercise("bicep_curl", ex_dir)
    records = run.calibration_records(rules, None, reason="no usable videos")
    run.write_calibration(path, "bicep_curl", rules, records)
    doc = json.loads(path.read_text("utf-8"))
    check_calibration(doc, rules_json, "bicep_curl")
    assert all(r["calibrated"] is None for r in doc["rules"])
    assert {r["not_calibrated_reason"] for r in doc["rules"]} == {"no usable videos"}


# ---- 必修 #3：RESULT.md 不放主機名（experiments/README.md）----
def test_result_md_has_no_hostname():
    """用跑測試這台的主機名檢查，repo 裡不用寫任何主機名。"""
    host = socket.gethostname().lower()
    text = Path(__file__).with_name("RESULT.md").read_text(encoding="utf-8").lower()
    for name in {host, host.split(".")[0]}:
        assert len(name) < 4 or name not in text, "RESULT.md 寫了這台的主機名"


# ---- 必修 #4：RESULT.md 照 experiments/_template（英文、四段、Setup 五項）----
CJK = re.compile(r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")


def test_result_md_follows_experiments_template():
    text = Path(__file__).with_name("RESULT.md").read_text(encoding="utf-8")
    heads = [line for line in text.splitlines() if line.startswith("## ")]
    assert heads == ["## Question", "## Setup", "## Numbers", "## Conclusion"]
    for item in ("machine", "network", "versions", "date", "commit"):
        assert f"| {item} |" in text
    order = ["## Numbers", run.BEGIN, run.END, "## Conclusion"]
    assert [text.index(x) for x in order] == sorted(text.index(x) for x in order)
    assert not CJK.findall(text), CJK.findall(text)[:10]


def test_generated_block_is_english(tmp_path, x0):
    rc, o = run_x2(tmp_path, x0, "--exercises", "bicep_curl,shoulder")
    assert rc == 0
    md = (o / "RESULT.md").read_text(encoding="utf-8")
    block = md[md.index(run.BEGIN) : md.index(run.END)]
    assert "### bicep_curl" in block and "TBD: waits for D12b" in block
    assert not CJK.findall(block), CJK.findall(block)[:10]


# ---- 建議 a：視角門檻用快取那個姿勢後端的（和 pipeline 一樣，ROY-674）----
def test_view_thresholds_come_from_the_cache_backend(tmp_path, x0, monkeypatch, capsys):
    from groundedcoach.vision.backends.fake import FakeBackend
    from groundedcoach.vision.backends.movenet import MoveNetBackend
    from groundedcoach.vision.view import ViewThresholds

    assert run.view_thresholds_for("movenet_thunder") == MoveNetBackend.view_thresholds
    assert run.view_thresholds_for("fake_sine") == FakeBackend.view_thresholds
    with pytest.raises(run.GCError):
        run.view_thresholds_for("nosuchmodel_x")
    rc, o = run_x2(tmp_path, x0, "--exercises", "bicep_curl", out="default")
    assert rc == 0
    rates = _results(o)["exercises"]["bicep_curl"]["test"]["before"]["fire_rates"]
    assert rates["elbow_flare"]["good"]["reps"] == 25  # 正面影片（比值 0.8）判成 front
    # 後端的正面門檻改成 0.9：同一批快取，正面影片改判 34，只判正面的 elbow_flare 就沒有適用的下
    monkeypatch.setattr(MoveNetBackend, "view_thresholds", ViewThresholds(front_min=0.9))
    rc, o = run_x2(tmp_path, x0, "--exercises", "bicep_curl", out="strict")
    assert rc == 0
    res = _results(o)
    assert res["view_thresholds"]["front_min"] == 0.9
    rates = res["exercises"]["bicep_curl"]["test"]["before"]["fire_rates"]
    assert rates["elbow_flare"]["good"]["reps"] == 0
    rc, _ = run_x2(tmp_path, x0, "--exercises", "bicep_curl", "--pose-backend", "nosuchmodel_x")
    assert rc == 2 and "nosuchmodel_x" in capsys.readouterr().err
