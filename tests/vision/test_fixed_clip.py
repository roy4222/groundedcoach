"""ROY-687 D2d 驗收 10：固定測試片（近拍彎舉，Boss 12/11 確認 6 下）走產品流程。

影片不公開、不進 repo：路徑只放環境變數 GC_FIXED_CLIP，這裡和輸出都不寫檔名。
沒設或檔案不在 ⇒ 跳過，`-rs` 印 `SKIPPED: fixed clip not found`（跳過不算通過）。

跑法：`GC_FIXED_CLIP=<檔> uv run pytest tests/vision/test_fixed_clip.py -q -rs -s`
（MediaPipe heavy、產品流程 pipeline.analyze_video；-s 印每一下的表）。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from groundedcoach.config import Settings
from groundedcoach.pipeline import analyze_video
from groundedcoach.vision.backends import available_backends

EXPECTED_REPS = 6  # Boss 12/11 確認
# PM 12/11 決定：MediaPipe 的 conf_min 照 ROY-670 的 0.3，heavy 在 0.3 只有 4 下（0.2 才有 6 下），
# 這條會紅；分後端定門檻交 ROY-714，這裡不放寬。
PUT_DOWN_FROM = 37.0  # 影片最後彎腰放啞鈴（38–40 秒）：這之後結束的下都不能算


def _clip() -> Path:
    raw = os.environ.get("GC_FIXED_CLIP")
    if not raw or not Path(raw).expanduser().is_file():
        pytest.skip("SKIPPED: fixed clip not found")
    return Path(raw).expanduser()


@pytest.mark.slow
def test_fixed_clip_counts_six_and_trunk_swing_never_fires(monkeypatch, tmp_path):
    clip = _clip()
    if "mediapipe" not in available_backends():
        pytest.skip("SKIPPED: mediapipe backend not available (ROY-670)")
    monkeypatch.setenv("GC_POSE_BACKEND", "mediapipe")
    monkeypatch.setenv("GC_MEDIAPIPE_MODEL", "heavy")
    settings = Settings(runs_dir=tmp_path / "runs")
    s = analyze_video(clip, "bicep_curl", settings=settings).session

    print(f"\nmodel={s['model']['pose']} framing={s['framing']} set_bounds={s['set_bounds']}")
    for r in s["reps"]:
        trunk = next(c for c in r["rule_checks"] if c["rule_id"] == "trunk_swing")
        print(
            f"rep {r['rep']:>2} {r['t_start']:6.2f}-{r['t_end']:6.2f} counted={r['counted']!s:5} "
            f"reject_reason={r['reject_reason']} trunk_swing={trunk['status']}/{trunk['reason']}"
        )

    assert s["model"]["pose"] == "mediapipe_heavy"
    # 放啞鈴那段：不能算一下（有成形的話原因要是 outside_set 或狀態機的退件原因）
    late = [r for r in s["reps"] if r["t_end"] > PUT_DOWN_FROM]
    assert not any(r["counted"] for r in late)
    # 髖點常在畫面外：身體晃動規則每一下都是 unobservable 或沒觸發
    for r in s["reps"]:
        trunk = next(c for c in r["rule_checks"] if c["rule_id"] == "trunk_swing")
        assert trunk["status"] in ("unobservable", "ok"), r
        assert "trunk_swing" not in r["flags"]
    # 頭、腳沒入鏡：取景不合格，提醒手機放遠一點
    assert s["framing"]["ok"] is False and s["framing"]["hint_code"] == "move_camera_back"
    # 次數放最後：上面幾條和次數無關，次數不對也先驗完。不為了湊數放寬（後端門檻校正在 ROY-714）
    assert s["summary"]["reps_counted"] == EXPECTED_REPS
