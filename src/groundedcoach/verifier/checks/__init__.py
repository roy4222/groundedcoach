"""查核項：一條一個檔，依檔名編號順序執行（rules_verifier.run_checks 跑、第一個不是 supported 就定案）。

查核項檔 `c<n>_<名>.py` 要有三個名稱：
- `ID`：查核項名，寫進 ClaimVerdict.check。
- `APPLIES_TO`：適用的句子類型（claim.type）清單；None 是全部。
- `run(claim, ctx)`：回 (裁定, 說明)、(裁定, 說明, 原因代碼) 或 None（這項沒意見）。
  回 supported 不定案，繼續跑下一項。

加一項只要加一個檔。同一個編號有兩個檔、ID 重複、缺名稱 ⇒ 載入時 GCError。
"""

from __future__ import annotations

import functools
import hashlib
import importlib
import importlib.util
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.errors import GCError
from groundedcoach.schema import Verdict

CHECKS_DIR = Path(__file__).parent
CHECK_FILE_RE = re.compile(r"^c(\d+)_([A-Za-z0-9_]+)\.py$")

CheckResult = tuple[Verdict, str] | tuple[Verdict, str, str]


@dataclass
class CheckContext:
    """一句話查核時共用的狀態。每句一份，查核項可以寫 count_grounded。"""

    session: dict
    rules: ExerciseRules
    judge_results: Any = None  # 決策模型的結果；沒有就是 None
    tol_deg: float = 5.0
    tol_rel: float = 0.1
    count_grounded: bool = False  # C1 已把 count 句的整數對過 summary ⇒ C5 視為有根據


@dataclass(frozen=True)
class Check:
    num: int
    id: str
    applies_to: frozenset[str] | None
    run: Callable[[dict, CheckContext], CheckResult | None]
    path: Path

    def applies(self, claim_type: Any) -> bool:
        return self.applies_to is None or claim_type in self.applies_to


def form_check(rules: ExerciseRules, rule_id: Any) -> dict | None:
    """規則檔裡 id 等於 rule_id 的 form_check；沒有就 None。"""
    return next((fc for fc in rules.form_checks if fc.get("id") == rule_id), None)


def _import(path: Path) -> ModuleType:
    if path.parent == CHECKS_DIR:
        return importlib.import_module(f"{__name__}.{path.stem}")
    tag = hashlib.sha1(str(path.resolve()).encode()).hexdigest()[:10]
    spec = importlib.util.spec_from_file_location(f"_gc_extra_check_{tag}_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise GCError(f"verifier check {path}: cannot import")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _to_check(num: int, path: Path, mod: ModuleType) -> Check:
    missing = [k for k in ("ID", "APPLIES_TO", "run") if not hasattr(mod, k)]
    if missing:
        raise GCError(f"verifier check {path.name}: missing {', '.join(missing)}")
    cid, applies, run = mod.ID, mod.APPLIES_TO, mod.run
    if not isinstance(cid, str) or not cid:
        raise GCError(f"verifier check {path.name}: ID must be a non-empty str")
    if not callable(run):
        raise GCError(f"verifier check {path.name}: run must be callable")
    if applies is not None:
        if isinstance(applies, str) or not all(isinstance(t, str) for t in applies):
            raise GCError(f"verifier check {path.name}: APPLIES_TO must be None or a list of str")
        applies = frozenset(applies)
    return Check(num=num, id=cid, applies_to=applies, run=run, path=path)


def load_checks(dirs: Iterable[Path]) -> tuple[Check, ...]:
    """讀這些資料夾裡的 c<n>_<名>.py，依編號排序。編號或 ID 重複 ⇒ GCError。"""
    found: list[tuple[int, Path]] = []
    for d in dirs:
        for p in sorted(Path(d).glob("c*.py")):
            m = CHECK_FILE_RE.match(p.name)
            if m:
                found.append((int(m.group(1)), p))
    by_num: dict[int, list[Path]] = {}
    for num, p in found:
        by_num.setdefault(num, []).append(p)
    dup = {n: ps for n, ps in by_num.items() if len(ps) > 1}
    if dup:
        msg = "; ".join(f"c{n}: {', '.join(p.name for p in ps)}" for n, ps in sorted(dup.items()))
        raise GCError(f"verifier checks: duplicate check number ({msg})")
    checks = [_to_check(num, p, _import(p)) for num, p in sorted(found)]
    seen: dict[str, Path] = {}
    for c in checks:
        if c.id in seen:
            raise GCError(
                f"verifier checks: duplicate ID {c.id!r} ({seen[c.id].name}, {c.path.name})"
            )
        seen[c.id] = c.path
    return tuple(checks)


@functools.cache
def _builtin_checks() -> tuple[Check, ...]:
    return load_checks([CHECKS_DIR])


def list_checks(extra_dirs: Iterable[Path] = ()) -> tuple[Check, ...]:
    """內建查核項（這個資料夾）加 extra_dirs 裡的，依編號排序。"""
    extra = [Path(d) for d in extra_dirs]
    if not extra:
        return _builtin_checks()
    return load_checks([CHECKS_DIR, *extra])
