"""關鍵幀（D2a3，ROY-656）：每一下挑幾張代表畫面存成 JPEG，session 只放相對路徑參照。

掛在逐幀核心（D2a2 的 FrameProcessor）上當觀察者，上傳與即時同一套：
  on_frame：一下進行中（計次狀態離開 TOP）把縮圖留在記憶體；回到 TOP／PAUSED 就清掉
  on_rep：這一下有算進去 ⇒ 依計次值的極值位置挑圖、寫檔；沒算進去 ⇒ 不存
  finish：回 {"keyframes": [...]}，放 Session 頂層（合約 C1：contracts/src/session.ts 的 Keyframe）

三個角色（計次值＝規則檔 counter.feature，例：彎舉的肘角）：
  bottom  這一下計次值到極值的那一幀（down_then_up 取最小、up_then_down 取最大；同值取最早）
  mid     bottom 之後、top 之前，計次值最接近 bottom 與 top 中間值的那一幀（同樣近取最早）
  top     這一下結束、回到起始位置：計次器判定完成這一下的那一幀

檔案：`$GC_RUNS_DIR/keyframes/<session_id>/rep<k>_<role>.jpg`；清單的 ref 是相對 `$GC_RUNS_DIR`
的路徑。影格是解碼後的 RGB 陣列，不帶 EXIF；直拍轉正不在這裡做（C 區塊 D7a2）。
"""

from __future__ import annotations

import contextlib
import hashlib
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from groundedcoach.config import load_settings
from groundedcoach.counting.rules import DIRECTIONS
from groundedcoach.counting.session import assert_no_image
from groundedcoach.errors import GCError

ROLES = ("bottom", "mid", "top")
STRATEGIES = {"bottom": ("bottom",), "bottom_mid": ("bottom", "mid"), "bottom_mid_top": ROLES}
DEFAULT_STRATEGY = "bottom_mid_top"
JPEG_QUALITY = 80  # 期中 llm/baseline.py 的寫法
# 超過 MAX_BYTES 時依序降品質；最低一級還太大就再縮小尺寸（短邊不低於 MIN_SIDE）
QUALITY_LADDER = (JPEG_QUALITY, 70, 60, 50, 40, 30)
MAX_BYTES = 200 * 1024
MIN_SIDE = 256  # 決策模型（Jev）每邊至少 256 像素
MAX_SIDE_LIMIT = 1568  # 同上，每邊最多 1568
DEFAULT_MAX_SIDE = 768
KEYFRAME_DIR = "keyframes"  # 在 GC_RUNS_DIR 底下
_KEYFRAME_ID = re.compile(r"rep[1-9][0-9]{0,5}_(?:bottom|mid|top)")
_OUR_FILE = re.compile(r"rep[1-9][0-9]*_(?:bottom|mid|top)\.jpg(\.tmp)?")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
# 找 mid 用的縮圖緩衝：最多佔這麼多位元組（768×432 約 48 張、1568×882 約 10 張），張數 8–64
RING_BYTES = 48 * 2**20
RING_MIN, RING_MAX = 8, 64


def parse_strategy(raw: str | None) -> tuple[str, ...]:
    """GC_KEYFRAME_STRATEGY：bottom｜bottom_mid｜bottom_mid_top（預設）→ 每下存哪幾張。"""
    raw = (raw or "").strip() or DEFAULT_STRATEGY
    if raw not in STRATEGIES:
        raise GCError(f"GC_KEYFRAME_STRATEGY must be one of {', '.join(STRATEGIES)}, got {raw!r}")
    return STRATEGIES[raw]


def check_session_id(session_id: str) -> str:
    """當資料夾名用：不能空、不能含 / \\ 或 NUL、不能以 . 開頭（擋 ..、隱藏檔）。"""
    if (
        not isinstance(session_id, str)
        or not session_id
        or any(c in session_id for c in "/\\\0")
        or session_id.startswith(".")
    ):
        raise GCError(f"invalid session_id for a keyframe folder: {session_id!r}")
    return session_id


def max_side_from_env() -> int:
    """GC_KEYFRAME_MAX_SIDE：長邊上限（預設 768，範圍 256–1568）。"""
    raw = os.environ.get("GC_KEYFRAME_MAX_SIDE", "").strip()
    if not raw:
        return DEFAULT_MAX_SIDE
    try:
        val = int(raw)
    except ValueError:
        raise GCError(f"GC_KEYFRAME_MAX_SIDE must be an integer, got {raw!r}") from None
    if not MIN_SIDE <= val <= MAX_SIDE_LIMIT:
        raise GCError(f"GC_KEYFRAME_MAX_SIDE must be {MIN_SIDE}-{MAX_SIDE_LIMIT}, got {val}")
    return val


@dataclass(frozen=True)
class _Thumb:
    frame_idx: int
    t_sec: float
    value: float | None
    img: np.ndarray  # RGB，已縮到輸出尺寸


class _SpanBuffer:
    """bottom 之後的縮圖（環形緩衝）：張數有上限，但一直涵蓋整段上升。

    滿了就隔張丟一張、之後每隔加倍的幀才收一張，所以慢的一下也不會只剩最後幾秒。
    wants() 回 False 的幀不用做縮圖。
    """

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.items: list[_Thumb] = []
        self._stride = 1
        self._n = 0  # clear 之後看過幾幀

    def wants(self) -> bool:
        take = self._n % self._stride == 0
        self._n += 1
        return take

    def push(self, thumb: _Thumb) -> None:
        self.items.append(thumb)
        cap = max(RING_MIN, min(RING_MAX, RING_BYTES // max(1, thumb.img.nbytes))) // 2 * 2
        if len(self.items) > cap:  # cap 是偶數：留下的幀和之後收的幀間隔一致
            self.items = self.items[::2]
            self._stride *= 2


def _resize(img: np.ndarray, scale: float) -> np.ndarray:
    h, w = img.shape[:2]
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
    return cv2.resize(img, size, interpolation=interp)


def _thumbnail(rgb: np.ndarray, max_side: int) -> np.ndarray:
    """長邊縮到 max_side 以內；短邊不到 256 就放大到 256（長寬比超過 max_side:256 時以長邊為準）。"""
    h, w = rgb.shape[:2]
    scale = min(1.0, max_side / max(h, w))
    if min(h, w) * scale < MIN_SIDE:
        scale = min(MIN_SIDE / min(h, w), max_side / max(h, w))
    return rgb.copy() if scale == 1.0 else _resize(rgb, scale)


def _jpeg(bgr: np.ndarray, quality: int) -> bytes:
    ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise GCError("cannot encode keyframe as JPEG")
    return buf.tobytes()


def _encode_jpeg(rgb: np.ndarray) -> tuple[bytes, int, int]:
    """RGB → JPEG（品質 80）；超過 200 KB 依序降品質，還不夠再縮圖。回 (資料, w, h)。"""
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)  # 影格是 RGB；cv2 編碼吃 BGR
    while True:
        for q in QUALITY_LADDER:
            data = _jpeg(bgr, q)
            if len(data) <= MAX_BYTES:
                h, w = bgr.shape[:2]
                return data, w, h
        if min(bgr.shape[:2]) * 0.85 < MIN_SIDE:
            raise GCError(f"keyframe JPEG still over {MAX_BYTES} bytes at the smallest size")
        bgr = _resize(bgr, 0.85)


class KeyframeObserver:
    """一組訓練一個。兩種建法：

    `KeyframeObserver(session_id, runs_dir, strategy)`：即時模式等呼叫端自己建。
    `KeyframeObserver(ctx)`：逐幀核心的預先登記（D2a2 的 AnalysisContext）；session_id、
    settings.runs_dir、規則檔的 counter.direction 從 ctx 拿。

    strategy 沒給 ⇒ 讀 GC_KEYFRAME_STRATEGY；runs_dir 沒給 ⇒ GC_RUNS_DIR。
    """

    def __init__(
        self,
        session_id,
        runs_dir: Path | None = None,
        strategy: str | None = None,
        *,
        direction: str = "down_then_up",
    ):
        if not isinstance(session_id, str) and hasattr(session_id, "session_id"):
            ctx = session_id
            session_id = ctx.session_id
            settings = getattr(ctx, "settings", None)
            if runs_dir is None and settings is not None:
                runs_dir = settings.runs_dir
            rules = getattr(ctx, "rules", None)
            if rules is not None:
                direction = rules.counter.get("direction", direction)
        self.session_id = check_session_id(session_id)
        self.runs_dir = Path(runs_dir) if runs_dir is not None else load_settings().runs_dir
        self.roles = parse_strategy(
            strategy if strategy is not None else os.environ.get("GC_KEYFRAME_STRATEGY")
        )
        self.max_side = max_side_from_env()
        if direction not in DIRECTIONS:
            raise GCError(f"unknown counter direction: {direction!r} (use one of {DIRECTIONS})")
        self._lower_is_extreme = direction == "down_then_up"
        self._bottom: _Thumb | None = None
        self._ring = _SpanBuffer()
        self._last: _Thumb | None = None
        self._keyframes: list[dict] = []
        self._folder_ready = False  # 第一次寫檔前清掉這場的舊圖（同一個 session_id 重跑）

    def _reset(self) -> None:
        self._bottom = None
        self._ring.clear()

    def _more_extreme(self, v: float, than: float) -> bool:
        return v < than if self._lower_is_extreme else v > than

    def on_frame(self, rgb: np.ndarray, out) -> None:
        if out.rep is not None:  # 這一幀完成一下：當 top，on_rep 接著用
            self._last = None
            if out.rep.counted:
                self._last = self._thumb(rgb, out)
            return
        if out.state in ("TOP", "PAUSED"):  # 不在一下裡：不留圖
            self._reset()
            return
        if out.value is None:
            return
        best = None if self._bottom is None else self._bottom.value  # bottom 只收有計次值的幀
        if best is None or self._more_extreme(out.value, best):
            self._bottom = self._thumb(rgb, out)
            self._ring.clear()
        elif "mid" in self.roles and self._ring.wants():
            self._ring.push(self._thumb(rgb, out))

    def _thumb(self, rgb: np.ndarray, out) -> _Thumb:
        return _Thumb(out.frame_idx, out.t_sec, out.value, _thumbnail(rgb, self.max_side))

    def on_rep(self, event, row) -> None:
        """核心的約定：完成這一下的那一幀先 on_frame、再 on_rep（D2a2 FrameProcessor.push）。"""
        top, bottom, ring = self._last, self._bottom, list(self._ring.items)
        self._last = None
        self._reset()
        if not row.counted:
            return
        if top is None:
            raise GCError(
                f"KeyframeObserver: rep {row.rep} arrived without its completing frame; "
                "call on_frame(rgb, out) for that frame before on_rep"
            )
        bottom = bottom or top
        picked = {"bottom": bottom, "top": top, "mid": self._pick_mid(bottom, top, ring)}
        for role in ROLES:
            if role in self.roles:
                self._keyframes.append(self._save(row.rep, role, picked[role]))

    @staticmethod
    def _pick_mid(bottom: _Thumb, top: _Thumb, ring: list[_Thumb]) -> _Thumb:
        """bottom 與 top 之間計次值最接近兩者中間值的那一幀；中間沒有幀 ⇒ 用 bottom。

        環形緩衝滿了會丟掉最早的幀（bottom 剛過那段）；兩端缺計次值時改取時間中點。
        """
        cands = [t for t in ring if bottom.frame_idx < t.frame_idx < top.frame_idx]
        if not cands:
            return bottom
        if bottom.value is None or top.value is None:
            t_mid = (bottom.t_sec + top.t_sec) / 2.0
            return min(cands, key=lambda t: (abs(t.t_sec - t_mid), t.frame_idx))
        target = (bottom.value + top.value) / 2.0
        # 緩衝裡的幀都有計次值（on_frame 先擋掉 None）；保險起見沒有值的排最後
        return min(
            cands,
            key=lambda t: (math.inf if t.value is None else abs(t.value - target), t.frame_idx),
        )

    def _save(self, rep: int, role: str, thumb: _Thumb) -> dict:
        kf_id = f"rep{rep}_{role}"
        rel = f"{KEYFRAME_DIR}/{self.session_id}/{kf_id}.jpg"
        path = self.runs_dir / rel
        if not self._folder_ready:
            purge(self.session_id, self.runs_dir)
            self._folder_ready = True
        path.parent.mkdir(parents=True, exist_ok=True)
        data, w, h = _encode_jpeg(thumb.img)
        tmp = path.with_suffix(".jpg.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        return {
            "id": kf_id,
            "rep": int(rep),
            "role": role,
            "frame_idx": int(thumb.frame_idx),
            "t_sec": round(float(thumb.t_sec), 3),
            "ref": rel,
            "w": int(w),
            "h": int(h),
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    def finish(self) -> dict:
        """回要加進 session 頂層的鍵：{"keyframes": [...]}（沒有算進去的下 ⇒ 空清單）。"""
        kfs = [dict(k) for k in self._keyframes]
        check_keyframes(kfs)
        return {"keyframes": kfs}


def check_ref(ref: object) -> bool:
    """合約的 RelPath：不以 / \\ ~ 開頭、不帶 scheme（file:、C:、data: 都算）、不含 .. 段。"""
    if not isinstance(ref, str) or not ref or ref[0] in "/\\~" or _SCHEME.match(ref):
        return False
    return ".." not in re.split(r"[/\\]", ref)


def check_keyframes(keyframes: list[dict]) -> None:
    """關鍵幀清單的守門：不得含影像或 base64、ref 一定是相對路徑。不合格 ⇒ GCError。"""
    for i, kf in enumerate(keyframes):
        assert_no_image(kf, f"$.keyframes[{i}]")
        ref = kf.get("ref") if isinstance(kf, dict) else None
        if not check_ref(ref):
            shown = ref if not isinstance(ref, str) or len(ref) <= 80 else ref[:80] + "..."
            raise GCError(
                f"$.keyframes[{i}].ref must be a relative path under GC_RUNS_DIR "
                f"(no leading / or ~, no scheme, no ..): {shown!r}"
            )


def resolve_keyframe(runs_dir: Path, session_id: str, keyframe_id: str) -> Path | None:
    """取圖端點用：id 合格、檔案存在、解析後還在關鍵幀資料夾裡 ⇒ 檔案路徑；否則 None。"""
    if not isinstance(keyframe_id, str) or not _KEYFRAME_ID.fullmatch(keyframe_id):
        return None
    try:
        check_session_id(session_id)
    except GCError:
        return None
    root = (Path(runs_dir) / KEYFRAME_DIR).resolve()
    path = root / session_id / f"{keyframe_id}.jpg"
    try:
        real = path.resolve(strict=True)
    except (OSError, RuntimeError):  # 不存在、symlink 迴圈
        return None
    if real != path or not real.is_file():  # 中間有 symlink、或不是一般檔
        return None
    return real


def purge(session_id: str, runs_dir: Path | None = None) -> int:
    """刪掉一場的關鍵幀（`$GC_RUNS_DIR/keyframes/<session_id>/rep<k>_<role>.jpg`），回刪了幾張。

    什麼時候清由 C 區塊 D7a3 決定。只刪這裡寫的檔名；資料夾空了才一起刪。
    session_id 不是單純的資料夾名、或解析後落在關鍵幀資料夾外（例：symlink）⇒ GCError。
    """
    check_session_id(session_id)
    runs_dir = Path(runs_dir) if runs_dir is not None else load_settings().runs_dir
    root = (runs_dir / KEYFRAME_DIR).resolve()
    folder = root / session_id
    if folder.is_symlink() or folder.resolve().parent != root:
        raise GCError(f"refusing to purge {session_id!r}: resolves outside the keyframe folder")
    if not folder.is_dir():
        return 0
    n = 0
    for p in sorted(folder.iterdir()):
        m = _OUR_FILE.fullmatch(p.name)
        if m is None or p.is_symlink() or not p.is_file():
            continue
        p.unlink()
        n += 0 if m.group(1) else 1  # 寫到一半的 .tmp 也清，但不算張數
    with contextlib.suppress(OSError):  # 還有別的檔 ⇒ 資料夾留著
        folder.rmdir()
    return n
