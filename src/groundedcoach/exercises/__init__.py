"""動作外掛：一個動作一個資料夾 `<exercises_dir>/<id>/`，放 `rules.json` 與 `features.py`。

加新動作只加資料夾，不改計次引擎（`groundedcoach.counting`）。`features.py` 要有：

- `JOINTS`：每側相關的關節，例 `("shoulder", "elbow", "wrist", "hip")`。
  rep row 的 `visible_joints` 與每幀的 `conf_<側>_<關節>`、`conf_mean` 用它。
- `COUNTER_JOINTS`：計次用的關節；每幀的 `side_conf_<側>` 是它們的平均信心。
- `CONCENTRIC`：出力那一段，計次角度是變小（`"decreasing"`）還是變大（`"increasing"`）。
  只描述動作，不影響計次；計次方向看 rules.json 的 `counter.direction`。兩者不一一對應：
  彎舉 decreasing、深蹲 increasing，計次都是 down_then_up（先往下）。
- `frame_features(kp, px, helpers) -> dict`：每幀特徵，看不到填 None。
  `kp` 是 (17, 3) 的 (y, x, score)，`px` 是 (17, 2) 的像素 (x, y)，
  `helpers` 是 `groundedcoach.counting.features.FrameHelpers`（角度、可見、軀幹長等共用量）。
- `rep_features(window, side, rules) -> dict`：一下的彙總。`window` 是這一下每幀的
  `(t_sec, 每幀特徵)`；規則檔 form_check 的 feature 名對到這裡的鍵。
  回了 rep row 期中欄位的同名鍵（例 `min_elbow`）就填進 rep row，沒回就是 None。
- 選填 `SET_BOUNDARY`：計次界線（D2d，`counting/set_bounds.py`）。沒寫 ⇒ 用預設做法
  （一下裡肩膀上下移動多、而且離整組的肩高遠就不算）；寫 `None` ⇒ 不把關（深蹲這類肩膀本來就會大幅上下的動作）。

引擎負責、外掛不用算的鍵（外掛回了同名鍵會被引擎的值蓋掉）：
每幀 `trunk_tilt`、`torso_len`、`conf_mean`、`conf_<側>_<關節>`、`side_conf_<側>`；
每下 `trunk_swing_deg`、`max_trunk_tilt`、`keypoint_conf`。

`exercises_dir` 沒給時用 `GC_EXERCISES_DIR`（預設是這個資料夾）；呼叫端手上有
`Settings.exercises_dir` 時要傳進來，外掛才會和規則檔來自同一個資料夾。
同一個資料夾只載入一次；改了 `features.py` 要重開程序。
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from groundedcoach.config import load_settings
from groundedcoach.counting.rules import ExerciseRules, exercise_rules_path, load_exercise
from groundedcoach.counting.rules import list_exercises as _list_rules
from groundedcoach.counting.set_bounds import METHOD as SET_BOUNDARY_METHOD
from groundedcoach.errors import GCError
from groundedcoach.schema import KP

PLUGIN_FILE = "features.py"
REQUIRED_ATTRS = ("JOINTS", "COUNTER_JOINTS", "CONCENTRIC", "frame_features", "rep_features")
CONCENTRIC_VALUES = ("decreasing", "increasing")
SET_BOUNDARY_DEFAULT = SET_BOUNDARY_METHOD  # 計次界線（D2d）的預設做法
_ID_RE = re.compile(r"[A-Za-z0-9_-]+")  # 單一資料夾名；features.py 會被執行，不能帶路徑


@dataclass(frozen=True)
class ExercisePlugin:
    id: str
    folder: Path
    rules: ExerciseRules
    joints: tuple[str, ...]
    counter_joints: tuple[str, ...]
    concentric: str
    frame_features: Callable[..., dict[str, Any]]
    rep_features: Callable[..., dict[str, Any]]
    set_boundary: str | None = SET_BOUNDARY_DEFAULT  # 選填 SET_BOUNDARY；None ⇒ 不把關


def _dir(exercises_dir: Path | None) -> Path:
    return Path(exercises_dir) if exercises_dir is not None else load_settings().exercises_dir


def list_exercises(exercises_dir: Path | None = None) -> list[str]:
    """有 rules.json 的動作資料夾（排序）。缺 features.py 的也列出來，載入時才報錯，不默默藏起來。"""
    return _list_rules(_dir(exercises_dir))


def load_plugin(exercise_id: str, exercises_dir: Path | None = None) -> ExercisePlugin:
    """載入 `<exercises_dir>/<exercise_id>/` 的規則與特徵；缺東西 ⇒ GCError（指出資料夾與缺什麼）。"""
    if not isinstance(exercise_id, str) or not _ID_RE.fullmatch(exercise_id):
        raise GCError(f"invalid exercise id {exercise_id!r}: use letters, digits, _ and -")
    # 用絕對路徑當 cache key：相對的 GC_EXERCISES_DIR 換了 cwd 也不會拿到舊的
    return _load(exercise_id, os.path.abspath(_dir(exercises_dir)))


def _joints(value: Any, name: str, folder: Path) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, tuple | list) or not value:
        raise GCError(f"exercise plugin {folder}: {name} must be a non-empty tuple of joint names")
    bad = [j for j in value if not (f"left_{j}" in KP and f"right_{j}" in KP)]
    if bad:
        known = sorted({k.split("_", 1)[1] for k in KP if k.startswith("left_")})
        raise GCError(f"exercise plugin {folder}: {name} has unknown joints {bad}; known: {known}")
    return tuple(value)


@cache
def _load(exercise_id: str, exercises_dir: str) -> ExercisePlugin:
    folder = Path(exercises_dir) / exercise_id
    if not folder.is_dir():
        raise GCError(f"unknown exercise: {exercise_id} (no folder {folder}; set GC_EXERCISES_DIR)")
    missing = [
        p.name for p in (exercise_rules_path(exercise_id, Path(exercises_dir)), folder / PLUGIN_FILE)
        if not p.is_file()
    ]  # fmt: skip
    if missing:
        raise GCError(f"exercise plugin {folder}: missing {', '.join(missing)}")
    rules = load_exercise(exercise_id, Path(exercises_dir))
    mod = _exec(folder / PLUGIN_FILE, exercise_id)
    absent = [a for a in REQUIRED_ATTRS if not hasattr(mod, a)]
    if absent:
        raise GCError(f"exercise plugin {folder}: {PLUGIN_FILE} missing {', '.join(absent)}")
    for fn in ("frame_features", "rep_features"):
        if not callable(getattr(mod, fn)):
            raise GCError(f"exercise plugin {folder}: {fn} must be a function")
    if mod.CONCENTRIC not in CONCENTRIC_VALUES:
        raise GCError(
            f"exercise plugin {folder}: CONCENTRIC {mod.CONCENTRIC!r} not in {CONCENTRIC_VALUES}"
        )
    set_boundary = getattr(mod, "SET_BOUNDARY", SET_BOUNDARY_DEFAULT)
    if set_boundary not in (SET_BOUNDARY_DEFAULT, None):
        raise GCError(
            f"exercise plugin {folder}: SET_BOUNDARY {set_boundary!r} must be "
            f"{SET_BOUNDARY_DEFAULT!r} or None"
        )
    return ExercisePlugin(
        id=exercise_id,
        folder=folder,
        rules=rules,
        joints=_joints(mod.JOINTS, "JOINTS", folder),
        counter_joints=_joints(mod.COUNTER_JOINTS, "COUNTER_JOINTS", folder),
        concentric=mod.CONCENTRIC,
        frame_features=mod.frame_features,
        rep_features=mod.rep_features,
        set_boundary=set_boundary,
    )


def _exec(path: Path, exercise_id: str):
    """用檔案路徑載入（資料夾可以在套件外，例：GC_EXERCISES_DIR 指到別處）。"""
    tag = hashlib.sha1(str(path.parent).encode()).hexdigest()[:10]
    name = f"groundedcoach_exercise_plugin_{exercise_id}_{tag}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise GCError(f"exercise plugin {path.parent}: cannot load {path.name}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclass 等要從 sys.modules 找得到自己的模組
    try:
        spec.loader.exec_module(mod)
    except Exception as e:
        sys.modules.pop(name, None)
        raise GCError(f"exercise plugin {path.parent}: {path.name} failed to load: {e!r}") from e
    return mod
