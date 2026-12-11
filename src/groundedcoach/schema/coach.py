"""System 2 coach 輸出：說法（claim）、證據、查核結果。"""

from __future__ import annotations

from typing import Literal

Verdict = Literal["supported", "contradicted", "unsupported", "unobservable"]


# ---- System 2 coach 輸出（brief §5）----
ClaimType = Literal["form", "count", "tempo", "safety", "encouragement"]
COACH_OUTPUT_FIELDS = ("summary", "claims", "cannot_judge", "next_set_tip", "lang")
CLAIM_FIELDS = ("id", "text", "type", "evidence", "rule_id", "joint", "required_view")
EVIDENCE_FIELDS = ("rep", "field", "value")
