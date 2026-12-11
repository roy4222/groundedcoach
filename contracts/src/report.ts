/**
 * 報告：期中 coach 輸出 5 鍵＋期末新鍵；固定四段（概況、要改的、做得好的、下一組）；每一下的檢查清單。
 * 休息秒數、數字、規則代號由程式填，語言模型只寫句子。不給總分。
 */
import { z } from "zod";
import {
  type Endpoint,
  type FixtureManifest,
  Count,
  Id,
  Lang,
  Ms,
  Op,
  Ratio01,
  RepNo,
  SchemaVersion,
  Seconds,
  Str,
  strMax,
  Unit,
  ValueStatus,
  View,
} from "./common.ts";
import { Stage } from "./job.ts";
import { TriggeredBy } from "./session.ts";
import { Choice, checkModelAnswer, JudgeVerdict, Probabilities } from "./judge.ts";

/** 檢查清單一列的代號：`r<第幾下>:<rule_id>`，例 `r3:trunk_swing`。 */
export const CheckId = Str.regex(/^r[1-9]\d*:[a-z0-9_]+$/, { error: "check_id 要是 r<第幾下>:<rule_id>，例 r3:trunk_swing" });

/** 規則成不成立（value op threshold）。 */
export const opHolds = (value: number, op: z.infer<typeof Op>, threshold: number) =>
  ({ ">": value > threshold, "<": value < threshold, ">=": value >= threshold, "<=": value <= threshold })[op];

/**
 * 句子的規則根據，寫法和檢查列的 rule 一樣：feature、value 寫主條件；triggered_by 寫誰觸發
 * （primary、or:<feature>，沒觸發時 null）。「或」條件的實際值放在 evidence。
 */
const RuleBasis = z
  .strictObject({
    rule_id: Id,
    feature: Id,
    op: Op,
    threshold: z.number(),
    value: z.number().nullable(),
    triggered_by: TriggeredBy.nullable(),
    value_status: ValueStatus,
    source_url: Str.nullable(),
  })
  .superRefine((b, ctx) => {
    if (b.triggered_by === "primary" && b.value !== null && !opHolds(b.value, b.op, b.threshold))
      ctx.addIssue({ code: "custom", path: ["value"], message: `${b.value} ${b.op} ${b.threshold} 不成立，不能寫主條件觸發` });
  });

const ModelBasis = z
  .strictObject({
    provider: Id,
    model: Id,
    question_id: Id,
    question_text: Str,
    choice: Choice,
    probabilities: Probabilities,
    confidence: Ratio01.nullable(),
    threshold: Ratio01,
  })
  .superRefine((m, ctx) => checkModelAnswer(m, (path, message) => ctx.addIssue({ code: "custom", path, message })));

/** 這句話的根據：rule、model、both 要附對應的物件；count（數次數）、none 兩個都填 null。 */
export const Basis = z
  .strictObject({
    kind: z.enum(["rule", "model", "both", "count", "none"]),
    rule: RuleBasis.nullable(),
    model: ModelBasis.nullable(),
  })
  .superRefine((b, ctx) => {
    const needRule = b.kind === "rule" || b.kind === "both";
    const needModel = b.kind === "model" || b.kind === "both";
    if (needRule !== (b.rule !== null))
      ctx.addIssue({ code: "custom", path: ["rule"], message: `kind 是 ${b.kind}：${needRule ? "要有" : "不能有"} rule` });
    if (needModel !== (b.model !== null))
      ctx.addIssue({ code: "custom", path: ["model"], message: `kind 是 ${b.kind}：${needModel ? "要有" : "不能有"} model` });
  });

/** 查核結果。不是 verified 的句子一定要有 reason_code；rewritten 一定要留原句。 */
export const VerifierResult = z
  .strictObject({
    status: z.enum(["verified", "rewritten", "undecidable"]),
    /** 期中四值（schema/coach.py 的 Verdict）。 */
    inner_verdict: z.enum(["supported", "contradicted", "unsupported", "unobservable"]),
    check: Id.nullable(),
    reason: Str.nullable(),
    /** 已知值：evidence_below_threshold、reject_reason_as_rule、rule_model_disagree、model_uncertain、model_cannot_see。 */
    reason_code: Id.nullable(),
    original_text: Str.nullable(),
  })
  .superRefine((v, ctx) => {
    if (v.status !== "verified" && v.reason_code === null)
      ctx.addIssue({ code: "custom", path: ["reason_code"], message: `status 是 ${v.status} 時要有 reason_code` });
    if ((v.status === "rewritten") !== (v.original_text !== null))
      ctx.addIssue({ code: "custom", path: ["original_text"], message: "status 是 rewritten 時要留原句，其他時候填 null" });
  });

export const Section = z.enum(["overview", "to_fix", "did_well", "next_set"]);

/** 每句：期中 7 鍵（schema/coach.py 的 CLAIM_FIELDS）＋期末新鍵。 */
export const Sentence = z
  .strictObject({
    // ---- 期中 7 鍵（順序不變）----
    id: Id,
    text: Str,
    type: z.enum(["form", "count", "tempo", "safety", "encouragement"]),
    evidence: z.array(z.strictObject({ rep: RepNo, field: Id, value: z.union([z.number(), Str, z.null()]) })),
    rule_id: Id.nullable(),
    joint: Id.nullable(),
    required_view: z.array(View).nullable(),
    // ---- 期末新增 ----
    section: Section,
    check_ids: z.array(CheckId),
    basis: Basis,
    /** 關鍵幀 id（session 的 keyframes[].id），只存參照。 */
    keyframes: z.array(Id),
    certainty: z.enum(["firm", "suggestion"]),
    rank_reason: z.strictObject({ severity: Id, n_reps: Count, priority_joint: z.boolean() }).nullable(),
    verifier: VerifierResult,
  })
  .superRefine((s, ctx) => {
    if (s.type === "form" && s.basis.rule === null && s.basis.model === null)
      ctx.addIssue({ code: "custom", path: ["basis"], message: "form 類句子要有規則代號（basis.rule）或模型機率（basis.model）" });
  })
  .meta({ id: "sentence" });

/** 檢查清單的一列：這一下 × 這條規則，規則和模型各怎麼說（D6b5 產生）。 */
export const CheckRow = z
  .strictObject({
    check_id: CheckId,
    rep: RepNo,
    rule_id: Id,
    label: Str,
    rule: z.strictObject({
      feature: Id,
      op: Op,
      threshold: z.number(),
      value: z.number().nullable(),
      unit: Unit,
      value_status: ValueStatus,
      flagged: z.boolean().nullable(),
      /** 和 session 的 rule_checks 一樣：feature、value 是主條件的；被「或」條件觸發時寫 or:<feature>。 */
      triggered_by: TriggeredBy.nullable(),
      null_reason: Id.nullable(),
    }),
    /** 沒有問模型時是 null（例：tempo 規則、這個視角看不到）。 */
    model: z
      .strictObject({
        provider: Id,
        model: Id,
        question_id: Id,
        question_text: Str,
        choice: Choice.nullable(),
        probabilities: Probabilities.nullable(),
        /**
         * 裁定用的機率：「有這個錯」的機率；不用 confidence。是非題（noul）就是 probabilities["true"]；
         * 單選題（choice、score 題）是題庫標成「有」的選項機率加總（哪些選項算有、算沒有由題庫定；
         * cannot_tell 兩邊都不算）。選項有 large 時只有 large 算「有」（C8），就是 probabilities["large"]。
         */
        probability: Ratio01.nullable(),
        threshold_yes: Ratio01,
        threshold_no: Ratio01,
        verdict: JudgeVerdict.nullable(),
        judgeable: z.boolean(),
        used_frames: z.array(Id),
      })
      .nullable(),
    cross_check: z.strictObject({
      status: z.enum(["agree", "disagree", "rule_only", "model_only", "not_visible", "no_model_result"]),
      reason_code: Id.nullable(),
      can_say: z.boolean(),
    }),
    outcome: z.enum(["ok", "fix", "undecidable"]),
    source: z.strictObject({ title: Str, url: Str, accessed: z.iso.date() }).nullable(),
    keyframes: z.array(Id),
  })
  .superRefine((c, ctx) => {
    const ru = c.rule;
    const ruleIssue = (path: string, message: string) => ctx.addIssue({ code: "custom", path: ["rule", path], message });
    if ((ru.flagged === true) !== (ru.triggered_by !== null))
      ruleIssue("triggered_by", "flagged 是 true 時才有 triggered_by，其他時候填 null");
    if (ru.value !== null && ru.flagged !== null) {
      const hit = opHolds(ru.value, ru.op, ru.threshold);
      if (ru.triggered_by === "primary" && !hit) ruleIssue("value", `${ru.value} ${ru.op} ${ru.threshold} 不成立，不能寫主條件觸發`);
      if (ru.flagged === false && hit) ruleIssue("flagged", `${ru.value} ${ru.op} ${ru.threshold} 成立，flagged 卻是 false`);
    }
    const m = c.model;
    if (m) {
      const issue = (path: (string | number)[], message: string) => ctx.addIssue({ code: "custom", path: ["model", ...path], message });
      checkModelAnswer(m, issue);
      const pTrue = m.probabilities?.true;
      if (pTrue !== undefined && m.probability !== pTrue) issue(["probability"], `probability 要等於 probabilities.true（${pTrue}）`);
      // C8（PM 12/11）：單選題的選項有 large（none／slight／large／cannot_tell 這一型）時，只有 large 算「有」，slight 算「沒有」
      const pLarge = pTrue === undefined ? m.probabilities?.large : undefined;
      if (pLarge !== undefined && m.probability !== pLarge)
        issue(["probability"], `只有 large 算「有」（slight 算沒有）：probability 要等於 probabilities.large（${pLarge}）`);
      const p = m.probability;
      if (m.judgeable && p !== null && m.verdict !== null) {
        if (pTrue !== undefined) {
          // 是非題：≥ threshold_yes 是 yes、≤ threshold_no 是 no、中間 uncertain
          const want = p >= m.threshold_yes ? "yes" : p <= m.threshold_no ? "no" : "uncertain";
          if (m.verdict !== want) issue(["verdict"], `probability ${p} 照門檻 ${m.threshold_no}／${m.threshold_yes} 應該是 ${want}`);
        } else {
          // 單選題（choice、score 題；Form Judge 在 #20 提的）：probability＝題庫標成「有」的選項加總。
          // yes ⇔ probability ≥ threshold_yes；寫 no 時 probability 要 ≤ threshold_no。cannot_tell 很高時兩邊都不到
          // 門檻，是 uncertain。機率加總容許差 0.02，四捨五入後可能「沒有」≥ 0.7、「有」卻 > 0.3，這時也填 uncertain
          if ((m.verdict === "yes") !== p >= m.threshold_yes)
            issue(["verdict"], `單選題「有」的機率加總 ${p}：≥ ${m.threshold_yes} 才是 yes，反過來也一樣`);
          if (m.verdict === "no" && p > m.threshold_no)
            issue(["verdict"], `單選題「有」的機率加總 ${p} 超過 ${m.threshold_no}，不能是 no`);
        }
      }
    }
    if (c.check_id !== `r${c.rep}:${c.rule_id}`)
      ctx.addIssue({ code: "custom", path: ["check_id"], message: `check_id 要是 r${c.rep}:${c.rule_id}` });
    const needsModel = ["agree", "disagree", "model_only"].includes(c.cross_check.status);
    if (needsModel && c.model === null)
      ctx.addIssue({ code: "custom", path: ["model"], message: `cross_check.status 是 ${c.cross_check.status} 時要有 model` });
    if (c.cross_check.status === "no_model_result" && c.model !== null)
      ctx.addIssue({ code: "custom", path: ["model"], message: "cross_check.status 是 no_model_result 時 model 填 null" });
  })
  .meta({ id: "check_row" });

/** 每一下一個色塊：n_issues＝outcome 是 fix 的列數；有要改的列才是 fix（ok 與 undecidable 怎麼分由 D6b5 定）。 */
export const RepChecks = z
  .strictObject({
    rep: RepNo,
    status: z.enum(["ok", "fix", "undecidable"]),
    n_issues: Count,
    checks: z.array(CheckRow).min(1, { error: "每一下至少要有一列檢查" }),
  })
  .superRefine((r, ctx) => {
    const issue = (path: (string | number)[], message: string) => ctx.addIssue({ code: "custom", path, message });
    const fixes = r.checks.filter((c) => c.outcome === "fix").length;
    if (r.n_issues !== fixes) issue(["n_issues"], `n_issues 是 ${r.n_issues}，outcome＝fix 的有 ${fixes} 列`);
    if ((r.status === "fix") !== fixes > 0) issue(["status"], "有 outcome＝fix 的列時 status 是 fix，沒有就不能是 fix");
    r.checks.forEach((c, i) => {
      if (c.rep !== r.rep) issue(["checks", i, "rep"], `這一列是第 ${c.rep} 下，放在第 ${r.rep} 下底下`);
    });
  });

/** System 1 原文上限（ROY-666）；超過時後端存 null＋error。 */
export const SYSTEM1_TEXT_MAX = 8000;

export const System1 = z
  .strictObject({
    /** 模型回的原文，逐字不改；失敗或超過 8000 字時 null（error 寫原因）。 */
    text: strMax(SYSTEM1_TEXT_MAX).nullable(),
    model: Id,
    prompt_ref: Id,
    call_id: Id.nullable(),
    lang: Lang,
    error: Str.nullable(),
  })
  .refine((s) => s.text !== null || s.error !== null, { path: ["error"], message: "text 是 null 時要寫 error" });

export const Sections = z.strictObject({
  overview: z.strictObject({
    sentence_id: Id,
    reps_counted: Count,
    reps_rejected: Count,
    view: View,
    duration_sec: Seconds,
    framing_ok: z.boolean().nullable(),
  }),
  /** 要改的句子 id，最多 3 個（新手 2 個，見 policy.max_to_fix）。看不到的放 cannot_judge，不佔名額。 */
  to_fix: z.array(Id).max(3, { error: "要改的最多 3 個" }),
  did_well: Id.nullable(),
  next_set: z.strictObject({
    sentence_id: Id.nullable(),
    focus_rule_id: Id.nullable(),
    rest_sec: Seconds.nullable(),
    /** 休息秒數的依據；rest_sec 是 null 時寫為什麼沒有建議。 */
    rest_basis: Str,
  }),
});

export const Report = z
  .strictObject({
    // ---- 期中 5 鍵（順序不變）----
    summary: Str,
    claims: z.array(Sentence),
    cannot_judge: z.array(z.strictObject({ topic: Id, reason: Str })),
    next_set_tip: Str,
    lang: Lang,
    // ---- 期末新增 ----
    schema_version: SchemaVersion,
    session_id: Id,
    user_id: Id,
    exercise: Id,
    trace: z.strictObject({ job_id: Id, total_ms: Ms, stages: z.array(Stage) }),
    /** System 1 對照；沒帶 compare 時是 null（鍵一定要在）。 */
    system1: System1.nullable(),
    removed: z.array(Sentence),
    omitted: z.array(z.strictObject({ rule_id: Id, check_ids: z.array(CheckId), reason: Id })),
    errors: z.array(z.strictObject({ code: Id, message: Str, rule_id: Id.nullable() })),
    meta: z
      .strictObject({
        source: Id,
        verified_by: Id.nullable(),
        prompt_ref: Id.nullable(),
        llm_fallback: z.boolean(),
        /** 寫這份報告的語言模型 id（實際回答的那一個，主用或備援模型都算），例 `qwen/qwen4-35b-a3b`；沒用語言模型（llm_fallback）時是 null。 */
        model: Id.nullable(),
      })
      .refine((m) => !m.llm_fallback || m.model === null, {
        path: ["model"],
        message: "llm_fallback 是 true（沒用語言模型）時 model 要填 null",
      }),
    policy: z.strictObject({ level: Id, max_to_fix: z.int().min(1).max(3) }),
    sections: Sections,
    reps: z.array(RepChecks),
  })
  .superRefine((r, ctx) => {
    const issue = (path: (string | number)[], message: string) => ctx.addIssue({ code: "custom", path, message });
    const ids = new Map<string, number>();
    r.claims.forEach((c, i) => {
      if (ids.has(c.id)) issue(["claims", i, "id"], `句子 id ${c.id} 重複`);
      ids.set(c.id, i);
    });
    const removedIds = new Set<string>();
    r.removed.forEach((c, i) => {
      if (ids.has(c.id) || removedIds.has(c.id)) issue(["removed", i, "id"], `句子 id ${c.id} 和其他句子重複`);
      removedIds.add(c.id);
    });
    const ref = (path: (string | number)[], id: string | null, section: string) => {
      if (id === null) return;
      const i = ids.get(id);
      if (i === undefined) issue(path, `句子 ${id} 不在 claims 裡`);
      else if (r.claims[i]?.section !== section) issue(path, `句子 ${id} 的 section 不是 ${section}`);
    };
    const s = r.sections;
    ref(["sections", "overview", "sentence_id"], s.overview.sentence_id, "overview");
    s.to_fix.forEach((id, i) => ref(["sections", "to_fix", i], id, "to_fix"));
    ref(["sections", "did_well"], s.did_well, "did_well");
    ref(["sections", "next_set", "sentence_id"], s.next_set.sentence_id, "next_set");
    if (new Set(s.to_fix).size !== s.to_fix.length) issue(["sections", "to_fix"], "同一句不能在 to_fix 出現兩次");
    if (s.to_fix.length > r.policy.max_to_fix)
      issue(["sections", "to_fix"], `要改的有 ${s.to_fix.length} 個，超過 policy.max_to_fix ${r.policy.max_to_fix}`);
    if (r.reps.length !== s.overview.reps_counted)
      issue(["reps"], `reps 有 ${r.reps.length} 筆，計入的有 ${s.overview.reps_counted} 下，要一樣多`);
    const checkIds = new Set<string>();
    const repNos = new Set<number>();
    r.reps.forEach((rep, i) => {
      if (repNos.has(rep.rep)) issue(["reps", i, "rep"], `第 ${rep.rep} 下重複`);
      repNos.add(rep.rep);
    });
    r.reps.forEach((rep, i) =>
      rep.checks.forEach((c, j) => {
        if (checkIds.has(c.check_id)) issue(["reps", i, "checks", j, "check_id"], `${c.check_id} 重複`);
        checkIds.add(c.check_id);
      }),
    );
    for (const key of ["claims", "removed", "omitted"] as const)
      r[key].forEach((c, i) =>
        c.check_ids.forEach((id, j) => {
          if (!checkIds.has(id)) issue([key, i, "check_ids", j], `${id} 不在 reps[].checks 裡`);
        }),
      );
    // 說出口的話要和檢查清單一致（D6b4：規則和模型對不上就不講）
    const rows = new Map(r.reps.flatMap((rep) => rep.checks.map((c) => [c.check_id, c] as const)));
    const fixRules = new Set(r.reps.flatMap((rep) => rep.checks.filter((c) => c.outcome === "fix").map((c) => c.rule_id)));
    const focus = s.next_set.focus_rule_id;
    if (focus !== null && !fixRules.has(focus))
      issue(["sections", "next_set", "focus_rule_id"], `${focus} 沒有任何一列 outcome＝fix，不能當下一組的重點`);
    r.claims.forEach((c, i) => {
      // 只拿同一條規則、同一個特徵的列比；「或」條件觸發時檢查列記的是主條件，特徵不同就不比
      const b = c.basis.rule;
      const same = b ? r.reps.flatMap((rep) => rep.checks).filter((x) => x.rule_id === b.rule_id && x.rule.feature === b.feature) : [];
      if (b && b.value !== null && same.length > 0 && !same.some((x) => x.rule.value === b.value))
        issue(["claims", i, "basis", "rule", "value"], `basis.rule.value ${b.value} 對不到任何一列 ${b.rule_id}（${b.feature}）的值`);
      const nReps = new Set(c.check_ids.map((id) => rows.get(id)?.rep)).size;
      if (c.rank_reason && c.check_ids.length > 0 && c.rank_reason.n_reps !== nReps)
        issue(["claims", i, "rank_reason", "n_reps"], `n_reps 是 ${c.rank_reason.n_reps}，check_ids 涵蓋 ${nReps} 下`);
      const st = c.verifier.status;
      if (st === "undecidable") return;
      c.check_ids.forEach((id, j) => {
        if (rows.get(id)?.cross_check.can_say === false)
          issue(["claims", i, "check_ids", j], `${id} 的 can_say 是 false，${st} 的句子不能拿它當根據`);
      });
      const rid = c.basis.rule?.rule_id;
      if ((c.section === "to_fix" || c.section === "next_set") && rid && !fixRules.has(rid))
        issue(["claims", i, "basis", "rule", "rule_id"], `${rid} 沒有任何一列 outcome＝fix，${st} 的句子不能叫人改它`);
    });
    // 期中的 summary、next_set_tip 照抄查核過的概況句、下一組句，不另寫沒查核的話
    const textOf = (id: string | null) => (id === null ? undefined : r.claims[ids.get(id) ?? -1]?.text);
    const ov = textOf(s.overview.sentence_id);
    if (ov !== undefined && r.summary !== ov) issue(["summary"], "summary 要等於概況句（sections.overview 指到的句子）的 text");
    const ns = textOf(s.next_set.sentence_id);
    if (ns !== undefined && r.next_set_tip !== ns)
      issue(["next_set_tip"], "next_set_tip 要等於下一組句（sections.next_set 指到的句子）的 text");
  });

export const schemas = { Report, sentence: Sentence, check_row: CheckRow };
export const contractNames = { report: "Report" };

export const endpoints: Endpoint[] = [
  {
    method: "GET",
    path: "/api/sessions/{session_id}/report",
    status: 200,
    response: "Report",
    fixtures: ["all_verified.json", "with_rewritten.json", "with_undecidable.json", "with_system1.json", "rule_model_disagree.json"],
  },
];

export const fixtures: FixtureManifest = {
  "all_verified.json": "Report",
  "with_rewritten.json": "Report",
  "with_undecidable.json": "Report",
  "with_system1.json": "Report",
  "rule_model_disagree.json": "Report",
  "invalid/form_without_basis.json": { schema: "Report", expect: "$.claims[1].basis: form 類句子要有規則代號" },
  "invalid/rewritten_without_original.json": { schema: "Report", expect: "status 是 rewritten 時要留原句" },
  "invalid/probabilities_sum_not_one.json": { schema: "Report", expect: "機率加總要是 1" },
  "invalid/to_fix_over_three.json": { schema: "Report", expect: "$.sections.to_fix: 要改的最多 3 個" },
  "invalid/total_score_field.json": { schema: "Report", expect: 'Unrecognized key: "total_score"' },
  "invalid/unit_cm.json": { schema: "Report", expect: "$.reps[0].checks[1].rule.unit: Invalid option" },
  "invalid/check_id_bad_format.json": { schema: "Report", expect: "check_id 要是 r<第幾下>:<rule_id>" },
  "invalid/reps_empty.json": { schema: "Report", expect: "$.reps: reps 有 0 筆，計入的有 6 下" },
  "invalid/beginner_over_quota.json": { schema: "Report", expect: "超過 policy.max_to_fix 2" },
  "invalid/check_probability_mismatch.json": { schema: "Report", expect: "probability 要等於 probabilities.true（0.12）" },
  "invalid/check_verdict_against_threshold.json": { schema: "Report", expect: "probability 0.12 照門檻 0.3／0.7 應該是 no" },
  "invalid/check_not_judgeable_with_verdict.json": { schema: "Report", expect: "$.reps[0].checks[0].model.verdict: judgeable 是 false" },
  "invalid/basis_choice_not_option.json": { schema: "Report", expect: "$.claims[1].basis.model.choice: choice zzz 不在" },
  "invalid/rep_duplicate.json": { schema: "Report", expect: "$.reps[1].rep: 第 1 下重複" },
  "invalid/to_fix_duplicate.json": { schema: "Report", expect: "同一句不能在 to_fix 出現兩次" },
  "invalid/removed_id_clash.json": { schema: "Report", expect: "$.removed[0].id: 句子 id s1 和其他句子重複" },
  "invalid/omitted_bad_check_id.json": { schema: "Report", expect: "$.omitted[0].check_ids[0]: r99:upper_arm_swing 不在" },
  "invalid/focus_rule_not_fix.json": { schema: "Report", expect: "$.sections.next_set.focus_rule_id: elbow_flare 沒有任何一列 outcome＝fix" },
  "invalid/verified_sentence_on_cannot_say_rows.json": { schema: "Report", expect: "r1:trunk_swing 的 can_say 是 false，verified 的句子不能拿它當根據" },
  "invalid/next_set_rule_not_fix.json": { schema: "Report", expect: "$.claims[4].basis.rule.rule_id: trunk_swing 沒有任何一列 outcome＝fix" },
  "invalid/summary_not_overview_text.json": { schema: "Report", expect: "$.summary: summary 要等於概況句" },
  "invalid/next_set_tip_not_sentence.json": { schema: "Report", expect: "$.next_set_tip: next_set_tip 要等於下一組句" },
  "invalid/basis_value_not_in_rows.json": { schema: "Report", expect: "basis.rule.value 99 對不到任何一列 trunk_swing（trunk_swing_deg）的值" },
  "invalid/check_flagged_without_triggered_by.json": { schema: "Report", expect: "$.reps[3].checks[1].rule.triggered_by: flagged 是 true 時才有 triggered_by" },
  "invalid/check_primary_not_over_threshold.json": { schema: "Report", expect: "$.reps[5].checks[1].rule.value: 9.4 > 10 不成立，不能寫主條件觸發" },
  "invalid/basis_primary_not_over_threshold.json": { schema: "Report", expect: "$.claims[1].basis.rule.value: 9.4 > 10 不成立，不能寫主條件觸發" },
  "invalid/n_reps_mismatch.json": { schema: "Report", expect: "$.claims[1].rank_reason.n_reps: n_reps 是 5，check_ids 涵蓋 3 下" },
  "invalid/fallback_with_model.json": { schema: "Report", expect: "$.meta.model: llm_fallback 是 true（沒用語言模型）時 model 要填 null" },
};
