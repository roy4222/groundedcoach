"""建議根據率（ROY-598 KPI「建議根據率」，D6b3 步驟 2 的出站守門）。

定義（PM 代 Boss 12/11 定，ROY-673 留言）：
- 分母：report.claims 裡 section 是 to_fix 或 did_well、type 是 form 或 tempo 的句子。
  次數句（count）、稱讚句（encouragement）、概況、下一組建議都不算；removed 與 cannot_judge
  （看不到的那一欄）本來就不是主張，也不算。
- 分子：分母裡「帶 rule_id 或模型機率（basis.model），而且 evidence 不是空的」句子。
- 分母是 0 ⇒ 100%（沒有要講的錯，也就沒有沒根據的話）。

    uv run python -m groundedcoach.verifier.grounding <報告檔>

印「grounding <分子>/<分母> = <百分比>」；不是 100% 時列出沒根據的句子 id，結束碼 1。
讀檔或 JSON 壞掉結束碼 2。
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

COUNTED_SECTIONS = ("to_fix", "did_well")
COUNTED_TYPES = ("form", "tempo")


@dataclass
class Grounding:
    n_grounded: int
    n_total: int
    ungrounded: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.n_grounded == self.n_total

    @property
    def rate(self) -> float:
        return 1.0 if self.n_total == 0 else self.n_grounded / self.n_total

    def line(self) -> str:
        return f"grounding {self.n_grounded}/{self.n_total} = {self.rate * 100:.1f}%"


def counted(sentence: dict[str, Any]) -> bool:
    return sentence.get("section") in COUNTED_SECTIONS and sentence.get("type") in COUNTED_TYPES


def is_grounded(sentence: dict[str, Any]) -> bool:
    raw_basis = sentence.get("basis")
    basis: dict[str, Any] = raw_basis if isinstance(raw_basis, dict) else {}
    has_source = bool(sentence.get("rule_id")) or bool(basis.get("model"))
    return has_source and bool(sentence.get("evidence"))


def grounding(report: dict[str, Any]) -> Grounding:
    sentences = [s for s in report.get("claims") or [] if isinstance(s, dict) and counted(s)]
    bad = [str(s.get("id")) for s in sentences if not is_grounded(s)]
    return Grounding(len(sentences) - len(bad), len(sentences), bad)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m groundedcoach.verifier.grounding <report.json>", file=sys.stderr)
        return 2
    try:
        report = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"cannot read report: {e}", file=sys.stderr)
        return 2
    if not isinstance(report, dict):
        print("cannot read report: top level is not an object", file=sys.stderr)
        return 2
    g = grounding(report)
    print(g.line())
    if not g.ok:
        print(f"ungrounded: {', '.join(g.ungrounded)}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
