"""D2a3（關鍵幀）合併前的佔位：e2e 用真的 vision 時，Form Judge 要有關鍵幀圖才問得了。

真的 vision（D2a4）不出關鍵幀；這裡在分析核心的觀察者清單前面多掛一個佔位的觀察者：
每一下（計入的）bottom／mid／top 各一張小 JPEG（假模型不解碼），session 只放參照（合約 Keyframe）。
D2a3 的模組（groundedcoach.vision.keyframes）一存在，install() 就什麼都不做，改用真的。

tests/e2e/test_slice.py 用 install(monkeypatch.setattr)；scripts/e2e_slice.sh 起 API 前呼叫 install()。
D2a3 合併後刪掉這個檔。
"""

from __future__ import annotations

import hashlib
import importlib.util

from groundedcoach.analysis import frame_processor

D2A3_MODULE = "groundedcoach.vision.keyframes"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60 + b"\xff\xd9"  # 佔位的小 JPEG；假模型不解碼
ROLES = ("bottom", "mid", "top")


def needed() -> bool:
    return importlib.util.find_spec(D2A3_MODULE) is None


class PlaceholderKeyframes:
    """分析核心的觀察者（FrameObserver）：每一下計入的 bottom／mid／top 各一張佔位圖。"""

    def __init__(self, ctx):
        self.sid = ctx.session_id
        self.runs = ctx.settings.runs_dir
        self.fps = float(ctx.fps or 30.0)
        self.reps: list[tuple[int, float, float]] = []

    def on_frame(self, rgb, out) -> None:
        pass

    def on_rep(self, event, row) -> None:
        if row.counted:
            self.reps.append((int(row.rep), float(event.t_start), float(event.t_end)))

    def finish(self) -> dict:
        sha = hashlib.sha256(JPEG).hexdigest()
        out = []
        for rep, t0, t1 in self.reps:
            for role, t in zip(ROLES, (t0, (t0 + t1) / 2, t1), strict=True):
                ref = f"keyframes/{self.sid}/rep{rep}_{role}.jpg"
                (self.runs / ref).parent.mkdir(parents=True, exist_ok=True)
                (self.runs / ref).write_bytes(JPEG)
                out.append(
                    {
                        "id": f"rep{rep}_{role}",
                        "rep": rep,
                        "role": role,
                        "frame_idx": round(t * self.fps),
                        "t_sec": round(t, 4),
                        "ref": ref,
                        "w": 1,
                        "h": 1,
                        "sha256": sha,
                    }
                )
        return {"keyframes": out}


def install(setattr_=setattr) -> bool:
    """D2a3 還沒合併時，把佔位觀察者掛到登記的觀察者前面；回有沒有掛。"""
    if not needed():
        return False
    real_load = frame_processor.load_registered

    def load_with_placeholder(registry, ctx):
        found = real_load(registry, ctx)
        if registry is frame_processor.OBSERVER_REGISTRY:
            found = [PlaceholderKeyframes(ctx), *found]
        return found

    setattr_(frame_processor, "load_registered", load_with_placeholder)
    return True
