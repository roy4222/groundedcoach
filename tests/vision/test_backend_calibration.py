"""ROY-714：姿勢後端自己的 conf_min 校正值（PM 12/11，經 ROY-687 交過來）。

conf_min 是模型的性質，記在 vision/backends/calibration.json，依模型分（heavy 另一筆）。
還沒校正前都是 ROY-670 的 0.3：行為不變。真值用人工次數，分母不到 20 維持 proposed。
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from groundedcoach.config import Settings
from groundedcoach.errors import GCError
from groundedcoach.vision import calibration as vcal
from groundedcoach.vision.backends import mediapipe as mpb
from groundedcoach.vision.backends import movenet
from groundedcoach.vision.calibration import (
    BACKEND_CALIBRATION,
    backend_conf_min,
    load_backend_calibration,
    validate_backend_calibration,
)
from groundedcoach.vision.settings import PoseSettings

WHERE = "vision/backends/calibration.json"


def _repo() -> dict:
    return json.loads(BACKEND_CALIBRATION.read_text(encoding="utf-8"))


def _write(tmp_path: Path, data) -> Path:
    p = tmp_path / "calibration.json"
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return p


def test_repo_file_keeps_roy670_value_until_calibrated():
    data = load_backend_calibration()
    assert not validate_backend_calibration(_repo(), WHERE)
    entries = data["conf_min"]["by_backend"]
    assert sorted(entries) == ["mediapipe_full", "mediapipe_heavy"]  # PM：heavy、full 各一筆
    assert {k: (e["value"], e["value_status"]) for k, e in entries.items()} == {
        "mediapipe_full": (0.3, "proposed"),
        "mediapipe_heavy": (0.3, "proposed"),
    }


@pytest.mark.parametrize(
    ("name", "want"),
    [
        ("mediapipe_full", 0.3),  # 預設模型
        ("mediapipe_heavy", 0.3),
        ("mediapipe_lite", 0.45),  # 檔裡沒有 ⇒ 後端自己的預設
        ("movenet_thunder", 0.45),
        ("fake_sine", 0.45),
    ],
)
def test_lookup_by_model_name(name, want):
    assert backend_conf_min(name, 0.45) == want


def test_heavy_can_differ_from_full(tmp_path):
    """heavy 另記一筆：只改 heavy，不動預設模型 full（PM：不要為了湊 6 下改預設）。"""
    data = _repo()
    data["conf_min"]["by_backend"]["mediapipe_heavy"].update(value=0.2, n=6)  # 只有 6 下 ⇒ proposed
    path = _write(tmp_path, data)
    assert backend_conf_min("mediapipe_heavy", 0.5, path) == 0.2
    assert backend_conf_min("mediapipe_full", 0.5, path) == 0.3


def _entry(**over) -> dict:
    return {"value": 0.3, "value_status": "proposed", "evidence": None, **over}


def _heavy(**over) -> dict:
    data = copy.deepcopy(_repo())
    data["conf_min"]["by_backend"]["mediapipe_heavy"].update(over)
    return data


@pytest.mark.parametrize(
    ("data", "needle"),
    [
        ([], "top level must be an object"),
        ({"conf_mim": {}}, "unknown setting"),
        ({"conf_min": 0.3}, "conf_min must be an object"),
        ({"conf_min": {}}, "by_backend must be a non-empty object"),
        ({"conf_min": {"by_backend": []}}, "by_backend must be a non-empty object"),
        ({"conf_min": {"by_backend": {"MediaPipe_heavy": _entry()}}}, "must match"),
        ({"conf_min": {"by_backend": {"mediapipe-heavy": _entry()}}}, "must match"),
        # 審查建議 a：打錯字（對不到任何後端）要報錯，不能默默用回預設值
        ({"conf_min": {"by_backend": {"mediapipe_ful": _entry()}}}, "not a known pose backend"),
        ({"conf_min": {"by_backend": {"mediapip": _entry()}}}, "not a known pose backend"),
        ({"conf_min": {"by_backend": {"mediapipe_heavy": 0.2}}}, "must be an object"),
        # PM 12/11：分母不到 20 不標 calibrated（固定測試片只有 6 下）
        (_heavy(value=0.2, value_status="calibrated", evidence="fixed clip", n=6), ">= 20"),
        (_heavy(value_status="calibrated", evidence="e"), ">= 20"),
        (_heavy(value_status="calibrated", n=24, evidence=None), "evidence is required"),
        (_heavy(value=0), "must be in (0, 1]"),
        # 其他欄也錯時，範圍的錯一起報（不用改一次才看到下一個）
        (_heavy(value=0, value_status="calibrated", evidence="e"), "must be in (0, 1]"),
        (_heavy(value=1.5), "must be in (0, 1]"),
        (_heavy(value="0.2"), "finite number"),
        (_heavy(value=math.inf), "finite number"),
        (_heavy(value_status="source"), "value_status"),
        (_heavy(**{"or": [{"feature": "x", "value": 1}]}), "no or-conditions"),
    ],
)
def test_bad_records_are_rejected(data, needle):
    problems = validate_backend_calibration(data, WHERE)
    assert problems and any(needle in p for p in problems), problems


def test_calibrated_with_enough_labelled_reps_passes():
    data = _heavy(
        value=0.2, value_status="calibrated", evidence="RESULT.md, abc1234, 2026-12-12", n=24
    )
    assert not validate_backend_calibration(data, WHERE)


def test_load_missing_and_broken_files(tmp_path):
    assert load_backend_calibration(tmp_path / "none.json") == {}
    assert backend_conf_min("mediapipe_full", 0.45, tmp_path / "none.json") == 0.45
    with pytest.raises(GCError, match="invalid backend calibration file vision/backends") as e:
        load_backend_calibration(_write(tmp_path, "{nope"))
    assert str(tmp_path) not in str(e.value)  # 訊息不帶主機路徑
    (tmp_path / "calibration.json").write_bytes('{"conf_min": "閾值"}'.encode("cp950"))
    with pytest.raises(GCError, match="not UTF-8"):
        load_backend_calibration(tmp_path / "calibration.json")
    with pytest.raises(GCError, match=">= 20"):
        backend_conf_min(
            "mediapipe_heavy",
            0.3,
            _write(tmp_path, _heavy(value_status="calibrated", evidence="e")),
        )


class _Dummy:
    def __init__(self, *a, **k):
        self.args = a


@pytest.fixture
def movenet_without_model(monkeypatch):
    """不載 onnx：只看建構時 conf_min 從哪來。"""
    monkeypatch.setattr(movenet, "MoveNetORT", _Dummy)
    monkeypatch.setattr(movenet, "PrimaryPersonTracker", _Dummy)
    return PoseSettings(base=Settings(), backend="movenet", movenet_variant="thunder")


def test_movenet_backend_reads_its_conf_min(tmp_path, monkeypatch, movenet_without_model):
    mn = movenet.MoveNetBackend(movenet_without_model)
    assert mn.conf_min == movenet.CONF_MIN  # 檔裡沒有
    assert mn.tracker.args[1].conf_min == movenet.CONF_MIN  # 人物追蹤用同一個值
    data = _repo()
    data["conf_min"]["by_backend"]["movenet_thunder"] = {
        "value": 0.25,
        "value_status": "proposed",
        "evidence": None,
    }
    monkeypatch.setattr(vcal, "BACKEND_CALIBRATION", _write(tmp_path, data))
    assert load_backend_calibration() == data  # 沒給路徑 ⇒ 跟著模組的 BACKEND_CALIBRATION
    mn = movenet.MoveNetBackend(movenet_without_model)
    assert (mn.conf_min, mn.tracker.args[1].conf_min) == (0.25, 0.25)
    monkeypatch.setattr(vcal, "BACKEND_CALIBRATION", _write(tmp_path, "{nope"))
    monkeypatch.setattr(movenet, "MoveNetORT", _NoModel)
    with pytest.raises(GCError, match="invalid backend calibration file"):  # 壞檔：載模型前就擋
        movenet.MoveNetBackend(movenet_without_model)


class _NoModel:
    def __init__(self, *a, **k):
        raise AssertionError("model loaded before the calibration file was checked")


def test_unreadable_file_is_a_one_line_gcerror(tmp_path, monkeypatch):
    path = _write(tmp_path, _repo())

    def denied(self, *a, **k):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "read_text", denied)
    with pytest.raises(
        GCError, match="cannot read backend calibration file .*Permission denied"
    ) as e:
        load_backend_calibration(path)
    assert str(tmp_path) not in str(e.value)  # 訊息不帶主機路徑


# ---- MediaPipe 後端（ROY-670 已合併）：heavy、full 各讀自己那筆 ----


def _fake_mediapipe():
    """建 landmarker 會成功的假 mediapipe（不載原生庫、不需要真模型）。"""
    vision = SimpleNamespace(
        PoseLandmarker=SimpleNamespace(create_from_options=lambda options: object()),
        PoseLandmarkerOptions=lambda **kw: kw,
        RunningMode=SimpleNamespace(VIDEO="video"),
    )
    tasks = SimpleNamespace(
        vision=vision,
        BaseOptions=type("BaseOptions", (), {
            "__init__": lambda self, **kw: None,
            "Delegate": SimpleNamespace(CPU="cpu"),
        }),
    )  # fmt: skip
    return SimpleNamespace(tasks=tasks)


def _mp_settings(tmp_path: Path, size: str | None) -> PoseSettings:
    if size is not None:
        p = tmp_path / "models" / "mediapipe" / f"pose_landmarker_{size}.task"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"not a real model")
    return PoseSettings(
        base=Settings(data_dir=tmp_path, model_dir=tmp_path / "models"), backend="mediapipe"
    )


@pytest.mark.parametrize(("size", "want"), [("full", 0.3), ("heavy", 0.2), ("lite", mpb.CONF_MIN)])
def test_mediapipe_backend_reads_its_model_entry(tmp_path, monkeypatch, size, want):
    monkeypatch.setattr(mpb, "_import_mediapipe", _fake_mediapipe)
    monkeypatch.setenv("GC_MEDIAPIPE_MODEL", size)
    data = _heavy(value=0.2, n=6)  # 固定測試片 6 下 ⇒ 只能 proposed（PM 12/11）
    monkeypatch.setattr(vcal, "BACKEND_CALIBRATION", _write(tmp_path, data))
    b = mpb.MediaPipeBackend(_mp_settings(tmp_path, size))
    assert (b.name, b.conf_min) == (f"mediapipe_{size}", want)
    assert b.meta()["pose"] == f"mediapipe_{size}"


def test_mediapipe_repo_values_are_roy670s(tmp_path, monkeypatch):
    """repo 的檔：full、heavy 都還是 0.3，和 ROY-670 合併時一樣（行為不變）。"""
    monkeypatch.setattr(mpb, "_import_mediapipe", _fake_mediapipe)
    for size in ("full", "heavy"):
        monkeypatch.setenv("GC_MEDIAPIPE_MODEL", size)
        assert mpb.MediaPipeBackend(_mp_settings(tmp_path, size)).conf_min == 0.3


def test_mediapipe_bad_file_is_caught_before_the_model(tmp_path, monkeypatch):
    monkeypatch.setattr(vcal, "BACKEND_CALIBRATION", _write(tmp_path, "{nope"))
    monkeypatch.delenv("GC_MEDIAPIPE_MODEL", raising=False)
    with pytest.raises(GCError, match="invalid backend calibration file"):  # 不是 model not found
        mpb.MediaPipeBackend(_mp_settings(tmp_path, None))


def test_every_backend_has_pose_names():
    """加後端時要一起加到 pose_names()，不然它的校正鍵會被當成打錯字。"""
    from groundedcoach.vision.backends import available_backends, pose_names, unknown_backend_key

    for backend in available_backends():
        assert not unknown_backend_key(backend), backend
    for name in pose_names():
        assert not unknown_backend_key(name)
    assert {"mediapipe_full", "mediapipe_heavy", "movenet_thunder", "fake_sine"} <= pose_names()
