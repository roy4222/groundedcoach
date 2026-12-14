"""校正紀錄 exercises/<name>/calibration.json，和「依姿勢後端換門檻」（ROY-714）。

PM 12/11：校正值只寫 calibration.json，rules.json 不動（value＝提案值，value_status 照舊）。

格式（ROY-612 定；`by_backend` 是 ROY-714 加的，可沒有）::

    {
      "exercise": "bicep_curl",
      "rules_version": "0.1.0",
      "rules": [                       # rules.json 的每條 form_check 一筆，順序一樣
        {
          "rule_id": "elbow_flare",
          "proposed_value": 0.35,      # ＝rules.json 的 value
          "calibrated": null,          # 不分後端的校正值：null 或 {"value": 數字, ...}
          "by_backend": {              # 每個姿勢後端自己的門檻
            "mediapipe": {"value": 0.35, "value_status": "proposed", "evidence": null},
            "movenet":   {"value": 0.35, "value_status": "proposed", "evidence": null}
          }
        }
      ]
    }

- `by_backend` 的鍵是後端名（GC_POSE_BACKEND 的值，例 mediapipe、movenet）或完整的 pose 名
  （例 mediapipe_heavy），要對得到 vision.backends.pose_names()，打錯字會報錯。分析時用
  session.model.pose（例 mediapipe_full）找：先找完全相同的鍵，再找「鍵_」開頭最長的那個。
  找不到（例：假後端）就用 rules.json 的門檻。
- 每個後端一筆：`value`（主條件門檻）、`value_status`（proposed／calibrated）、
  `evidence`（calibrated 時必填：結果頁、commit、日期）。calibrated 時還要有 `n`：
  對真值算命中的下數，至少 MIN_CALIBRATED_N（PM 12/11：分母不到 20 門檻可改，但維持
  proposed）。rules.json 的規則有 `or` 條件時，
  這筆也要有 `or`：`[{"feature": …, "value": …}]`，特徵和順序都要和 rules.json 一樣。
- rules.json 的門檻是出處給的（value_status: source）就不分後端。
- 只有 `by_backend` 會在分析時換門檻；`calibrated`（不分後端，X2 寫的）目前只是紀錄。
  兩者可以並存（X2 只換 `calibrated`、其他鍵照留），分析時以 `by_backend` 為準。
"""

from __future__ import annotations

import copy
import dataclasses
import json
import math
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any, TypeGuard

from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.errors import GCError

CALIBRATION_FILE = "calibration.json"
BACKEND_STATUS = ("proposed", "calibrated")
BACKEND_RE = re.compile(r"^[a-z][a-z0-9_]*$")
MIN_CALIBRATED_N = 20  # PM 12/11（ROY-714）：分母不到 20 不標 calibrated


def calibration_path(name: str, exercises_dir: Path) -> Path:
    return Path(exercises_dir) / name / CALIBRATION_FILE


def is_num(x: Any) -> TypeGuard[float]:
    """有限的數字（bool 不算）。vision/calibration.py 也用。"""
    return isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x)


def check_backend_key(tag: str, key: Any) -> list[str]:
    """後端鍵要合格式，而且對得到真的後端（vision.backends.pose_names），打錯才不會被默默忽略。"""
    from groundedcoach.vision.backends import unknown_backend_key  # 函式內 import：避免循環

    if not isinstance(key, str) or not BACKEND_RE.match(key):
        return [f"{tag}: key {key!r} must match {BACKEND_RE.pattern} (a backend name)"]
    if unknown_backend_key(key):
        return [
            f"{tag}: key {key!r} is not a known pose backend (use a session.model.pose name "
            "such as mediapipe_full, or its prefix such as mediapipe)"
        ]
    return []


def _check_backend(tag: str, fc: dict, entry: Any) -> list[str]:
    if not isinstance(entry, dict):
        return [f"{tag} must be an object"]
    problems: list[str] = []
    if not is_num(entry.get("value")):
        problems.append(f"{tag}.value must be a finite number")
    status = entry.get("value_status")
    if status not in BACKEND_STATUS:
        problems.append(f"{tag}.value_status {status!r} not in {BACKEND_STATUS}")
    evidence = entry.get("evidence")
    if status == "calibrated" and not (isinstance(evidence, str) and evidence.strip()):
        problems.append(f"{tag}.evidence is required when value_status is calibrated")
    elif evidence is not None and not isinstance(evidence, str):
        problems.append(f"{tag}.evidence must be a string or null")
    n = entry.get("n")
    n_int = n if isinstance(n, int) and not isinstance(n, bool) else None
    if status == "calibrated" and not (n_int is not None and n_int >= MIN_CALIBRATED_N):
        problems.append(
            f"{tag}.n must be an integer >= {MIN_CALIBRATED_N} when value_status is calibrated "
            f"(got {n!r}; with fewer labelled reps keep value_status proposed)"
        )
    elif n is not None and not (n_int is not None and n_int >= 0):
        problems.append(f"{tag}.n must be a non-negative integer or absent")
    rule_alts = fc.get("or") or []
    if not all(isinstance(alt, dict) for alt in rule_alts):
        return problems + [f"{tag}: every or-condition in rules.json must be an object"]
    want = [alt.get("feature") for alt in rule_alts]
    alts = entry.get("or")
    if not want:
        if alts is not None:
            problems.append(f"{tag}.or not allowed: the rule has no or-conditions")
        return problems
    if not isinstance(alts, list) or len(alts) != len(want):
        return problems + [f"{tag}.or must list {len(want)} condition(s): {want}"]
    for i, (alt, feature) in enumerate(zip(alts, want, strict=True)):
        if not isinstance(alt, dict) or alt.get("feature") != feature:
            problems.append(f"{tag}.or[{i}].feature must be {feature!r} (same order as rules.json)")
        elif not is_num(alt.get("value")):
            problems.append(f"{tag}.or[{i}].value must be a finite number")
    return problems


def check_backend_entry(tag: str, entry: Any) -> list[str]:
    """一筆沒有 or 條件的後端門檻（vision/calibration.py 的 conf_min 也用）。"""
    return _check_backend(tag, {}, entry)


def validate_calibration(data: Any, rules: ExerciseRules, where: str) -> list[str]:
    """回傳問題清單（空＝合法）。也檢查和 rules.json 對得上（版本、規則順序、提案值）。"""
    if not isinstance(data, dict):
        return [f"{where}: top level must be an object"]
    problems: list[str] = []
    if data.get("exercise") != rules.exercise:
        problems.append(f"{where}: exercise {data.get('exercise')!r} != {rules.exercise!r}")
    if data.get("rules_version") != rules.rules_version:
        problems.append(
            f"{where}: rules_version {data.get('rules_version')!r} != rules.json "
            f"{rules.rules_version!r} (update the calibration record with the rules)"
        )
    records = data.get("rules")
    if not isinstance(records, list):
        return problems + [f"{where}: rules must be a list"]
    ids = [r.get("rule_id") if isinstance(r, dict) else None for r in records]
    want = [fc["id"] for fc in rules.form_checks]
    if ids != want:
        return problems + [f"{where}: rule_ids {ids} must equal rules.json form_checks {want}"]
    for rec, fc in zip(records, rules.form_checks, strict=True):
        tag = f"{where}: rules[{fc['id']}]"
        if rec.get("proposed_value") != fc["value"]:
            problems.append(
                f"{tag}.proposed_value {rec.get('proposed_value')!r} != rules.json value "
                f"{fc['value']!r} (calibrated values go in calibration.json, not rules.json)"
            )
        cal = rec.get("calibrated")
        if cal is not None and not (isinstance(cal, dict) and is_num(cal.get("value"))):
            problems.append(f"{tag}.calibrated must be null or an object with a numeric value")
        if "by_backend" not in rec:
            continue
        by_backend = rec["by_backend"]
        if not isinstance(by_backend, dict) or not by_backend:
            problems.append(f"{tag}.by_backend must be a non-empty object")
            continue
        if fc.get("value_status") == "source":
            problems.append(f"{tag}.by_backend not allowed: rules.json value comes from the source")
        for name, entry in by_backend.items():
            problems += check_backend_key(f"{tag}.by_backend", name)
            problems += _check_backend(f"{tag}.by_backend.{name}", fc, entry)
    return problems


def _read_json(path: Path, where: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise GCError(f"invalid calibration file {where}: {e.msg} at line {e.lineno}") from e
    except UnicodeDecodeError as e:
        raise GCError(f"invalid calibration file {where}: not UTF-8") from e
    except OSError as e:
        raise GCError(f"cannot read calibration file {where}: {e.strerror}") from e


def load_calibration(rules: ExerciseRules, exercises_dir: Path) -> dict | None:
    """讀 <exercises_dir>/<動作>/calibration.json；沒有這個檔 ⇒ None，不合格 ⇒ GCError。"""
    path = calibration_path(rules.exercise, exercises_dir)
    if not path.is_file():
        return None
    where = f"{rules.exercise}/{CALIBRATION_FILE}"
    data = _read_json(path, where)
    problems = validate_calibration(data, rules, where)
    if problems:
        raise GCError("invalid calibration file: " + "; ".join(problems))
    return data


def backend_key(pose: str | None, keys: Iterable[str]) -> str | None:
    """session.model.pose（例 mediapipe_full）→ by_backend 的鍵（例 mediapipe）；沒有 ⇒ None。"""
    if not pose:
        return None
    keys = list(keys)
    if pose in keys:
        return pose
    prefixes = [k for k in keys if pose.startswith(f"{k}_")]
    return max(prefixes, key=len) if prefixes else None


def apply_backend(
    rules: ExerciseRules, calibration: dict | None, pose: str | None
) -> ExerciseRules:
    """回一份換成這個後端門檻的規則（不改傳進來的那份）；沒有可換的就原樣回傳。

    換掉的規則：value、or 的 value 換成後端的值，value_status 換成後端那筆的狀態。
    """
    if not calibration or not pose:
        return rules
    by_rule = {r["rule_id"]: r.get("by_backend") for r in calibration["rules"]}
    checks: list[dict] = []
    changed = False
    for fc in rules.form_checks:
        by_backend = by_rule.get(fc["id"]) or {}
        key = backend_key(pose, by_backend)
        if key is None:
            checks.append(fc)
            continue
        entry = by_backend[key]
        new = copy.deepcopy(fc)
        new["value"] = entry["value"]
        new["value_status"] = entry["value_status"]
        for alt, cal_alt in zip(new.get("or", []), entry.get("or", []), strict=True):
            alt["value"] = cal_alt["value"]
        checks.append(new)
        changed = True
    return dataclasses.replace(rules, form_checks=checks) if changed else rules


def rules_for_backend(rules: ExerciseRules, pose: str | None, exercises_dir: Path) -> ExerciseRules:
    """load_calibration ＋ apply_backend。pose 用 session.model.pose（後端的 name）。"""
    return apply_backend(rules, load_calibration(rules, exercises_dir), pose)


def rules_for_session(rules: ExerciseRules, session: Any, exercises_dir: Path) -> ExerciseRules:
    """rules_for_backend，pose 取自 session.model.pose；舊 session 沒有 model 就用 rules.json。

    查核一句話的地方（60 Verify、MCP 的 verifier_check_claim）都用這個，和計次時標旗標
    （FrameProcessor）用同一組門檻，同一下才不會判得不一樣。
    """
    return rules_for_backend(rules, _session_pose(session), exercises_dir)


def _session_pose(session: Any) -> str | None:
    model = session.get("model") if isinstance(session, dict) else None
    pose = model.get("pose") if isinstance(model, dict) else None
    return pose if isinstance(pose, str) else None


def applied_for_session(rules: ExerciseRules, session: Any, exercises_dir: Path) -> bool:
    """rules 已經是 rules_for_session 換過門檻的結果（同一份 session、同一份校正紀錄）⇒ True（ROY-806）。

    換過的規則，門檻是後端那筆的值，和校正紀錄的提案值對不上，再換一次 load_calibration 會報錯。
    這裡把換過的門檻還原成提案值：還原後要通過 validate_calibration，而且再換一次要和 rules
    一模一樣（主門檻、「或」條件的門檻、value_status 都是這個後端那筆），才算換過。
    讀不到、不合格、沒有可換的 ⇒ False。
    """
    pose = _session_pose(session)
    path = calibration_path(rules.exercise, exercises_dir)
    if pose is None or not path.is_file():
        return False
    where = f"{rules.exercise}/{CALIBRATION_FILE}"
    try:
        data = _read_json(path, where)
    except GCError:
        return False
    records = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(records, list):
        return False
    by_rule = {r.get("rule_id"): r for r in records if isinstance(r, dict)}
    before: list[dict] = []
    for fc in rules.form_checks:
        rec = by_rule.get(fc.get("id")) or {}
        by_backend = rec.get("by_backend")
        if not isinstance(by_backend, dict) or backend_key(pose, by_backend) is None:
            before.append(fc)
            continue
        if not is_num(rec.get("proposed_value")):
            return False
        before.append({**fc, "value": rec["proposed_value"]})
    raw = dataclasses.replace(rules, form_checks=before)
    if validate_calibration(data, raw, where):
        return False
    return apply_backend(raw, data, pose) == rules
