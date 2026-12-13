"""C1f（contracts/src/live.ts）在引擎測試裡的檢查：每則事件照合約、整段照時間軸的跨則規則。

- 每則：用合約匯出的 JSON Schema（contracts/schema/live_event.schema.json）驗；另外照 live.ts 再查一次
  引擎送的事件的欄位（strict：不多不少）與列舉值，訊息比 JSON Schema 的 oneOf 好讀。
- 整段：LiveEventTimeline 的跨則規則（只有 zod 的 superRefine 有，JSON Schema 驗不到）照寫一份 Python 版。
"""

from __future__ import annotations

from groundedcoach import contracts

_BASE = {"type", "seq", "t"}
# live.ts 每種事件除了 type、seq、t 之外的欄位（strictObject：不多不少）
FIELDS: dict[str, set[str]] = {
    "hello": {"live_id", "exercise", "transport", "resumed", "set", "count", "schema_version"},
    "rep_counted": {"set", "count", "timing"},
    "cue": {
        "set",
        "reps",
        "severity",
        "rule_id",
        "feature",
        "op",
        "threshold",
        "value",
        "unit",
        "text",
        "rep",
        "n_in_set",
        "timing",
    },  # fmt: skip
    "keypoints": {"kp", "timing"},
    "set_end": {"set", "count", "session_id", "reason", "cues_suppressed"},
    "report_ready": {"set", "session_id"},
    "set_discarded": {"set", "count", "reason"},
    "stalled": {"idle_sec"},
    "closed": {"reason"},
    "stats": {"received", "dropped", "fps"},
    "pong": {"t_client"},
    "error": {"code", "message"},
}
ENUMS: dict[tuple[str, str], set[str]] = {
    ("set_end", "reason"): {"idle", "end_set", "closed"},
    ("set_discarded", "reason"): {"no_reps", "too_few_reps"},
    ("error", "code"): {"bad_frame", "bad_message", "engine_error"},
    ("closed", "reason"): {"stopped", "superseded", "idle", "expired", "shutdown", "error"},
}
MAX_CUES_PER_SET = 3


def event_problems(ev: dict) -> list[str]:
    kind = ev.get("type")
    if kind not in FIELDS:
        return [f"不是 C1f 的事件型別：{kind!r}"]
    out = []
    keys = set(ev)
    want = _BASE | FIELDS[kind]
    if keys - want:
        out.append(f"{kind} 多了 {sorted(keys - want)}")
    if want - keys:
        out.append(f"{kind} 少了 {sorted(want - keys)}")
    for (k, field), allowed in ENUMS.items():
        if k == kind and field in ev and ev[field] not in allowed:
            out.append(f"{kind}.{field} 是 {ev[field]!r}，C1f 只有 {sorted(allowed)}")
    timing = ev.get("timing")
    if isinstance(timing, dict) and not (
        0 <= timing["t_recv"] <= timing["t_pose_done"] <= timing["t_emit"]
    ):
        out.append(f"{kind}.timing 要照 0 ≤ t_recv ≤ t_pose_done ≤ t_emit：{timing}")
    if contracts.has_schema("live_event"):
        out += [f"{kind} JSON Schema：{p}" for p in contracts.validate("live_event", ev)]
    return out


def timeline_problems(events: list[dict]) -> list[str]:
    """LiveEventTimeline 的 superRefine（live.ts）照寫；續接的 hello 這裡用不到，沒寫。"""
    out: list[str] = []
    set_, count, cues = 1, 0, 0
    closed_at = -1
    saved: dict[int, str] = {}
    for i, e in enumerate(events):
        kind = e["type"]
        where = f"[{i}] {kind}"
        prev = events[i - 1] if i else None
        if i == 0 and kind != "hello":
            out.append(f"{where}: 第一則要是 hello")
        if prev and e["seq"] <= prev["seq"]:
            out.append(f"{where}: seq 要遞增（{prev['seq']} → {e['seq']}）")
        if prev and e["t"] < prev["t"]:
            out.append(f"{where}: t 不能倒退（{prev['t']} → {e['t']}）")
        if closed_at >= 0:
            out.append(f"{where}: 第 {closed_at} 則已經 closed，之後不能再有事件")
        if kind in ("rep_counted", "cue", "set_end", "set_discarded") and e.get("set") != set_:
            out.append(f"{where}: 現在是第 {set_} 組，這則寫第 {e.get('set')} 組")
        if kind == "hello" and i == 0:
            set_, count = e["set"], e["count"]
        elif kind == "rep_counted":
            if e.get("count") != count + 1:
                out.append(f"{where}: count 要接著加 1（{count} → {e.get('count')}）")
            count += 1
        elif kind == "cue":
            cues += 1
            if cues > MAX_CUES_PER_SET:
                out.append(f"{where}: 第 {set_} 組的提示超過 {MAX_CUES_PER_SET} 則")
            if e.get("n_in_set") != cues:
                out.append(f"{where}: n_in_set 應該是 {cues}，這則寫 {e.get('n_in_set')}")
            if e.get("rep", 0) > count:
                out.append(f"{where}: 提示指到第 {e.get('rep')} 下，這一組才算到 {count} 下")
        elif kind in ("set_end", "set_discarded"):
            if e.get("count") != count:
                out.append(f"{where}: count 要等於這一組算到的 {count} 下，這則寫 {e.get('count')}")
            if kind == "set_end":
                saved[set_] = e.get("session_id")
                for x in e.get("cues_suppressed") or []:
                    if (x.get("reps") or [0])[-1] > count:
                        out.append(f"{where}: cues_suppressed 指到第 {x['reps'][-1]} 下")
            set_, count, cues = set_ + 1, 0, 0
        elif kind == "report_ready":
            if saved.get(e.get("set")) != e.get("session_id"):
                out.append(
                    f"{where}: 第 {e.get('set')} 組沒有 session_id 是 {e.get('session_id')} 的 set_end"
                )
        elif kind == "closed":
            closed_at = i
    return out


def assert_c1f(events: list[dict]) -> None:
    problems = [f"[{i}] {p}" for i, e in enumerate(events) for p in event_problems(e)]
    problems += timeline_problems(events)
    assert not problems, "C1f 不合：\n" + "\n".join(problems[:20])


def full_cue(rule_id: str, reps: list[int], n_in_set: int) -> dict:
    """提示插槽（D14b）回的一則 C1f cue（引擎會補 set、timing，總機補 seq、t）。測試的假插槽用。"""
    return {
        "type": "cue",
        "reps": reps,
        "severity": "major",
        "rule_id": rule_id,
        "feature": "trunk_swing_deg",
        "op": ">",
        "threshold": 10,
        "value": 13.4,
        "unit": "deg",
        "text": {"en": "Keep your body still", "zh": "身體不要擺"},
        "rep": reps[-1],
        "n_in_set": n_in_set,
    }
