import { readdirSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { Phase } from '@contracts/series'
import strings from './coach.strings'
import { labelOf, stageLabel, TOPIC, topicLabel, ZH, type ZhKind } from './zh'

/**
 * 把合約範例檔（invalid/ 以外）與每個動作資料夾的規則檔裡出現的 key 全掃一遍，列出中文對照表對不到的。
 * 路徑從 src/web/src/lib/coach 往上 5 層是 repo 根目錄。
 */
/** 動作資料夾（src/groundedcoach/exercises/ 底下的資料夾，`__pycache__` 這類底線開頭的不算）：加動作不用改這裡的數字。 */
const exerciseDirs = readdirSync(new URL('../../../../../src/groundedcoach/exercises/', import.meta.url), { withFileTypes: true })
  .filter((d) => d.isDirectory() && !d.name.startsWith('_') && !d.name.startsWith('.'))
  .map((d) => d.name)
type Obj = Record<string, unknown>
const glob = (files: Record<string, unknown>) => Object.values(files) as Obj[]
const reports = glob(import.meta.glob('../../../../../contracts/fixtures/report/*.json', { eager: true, import: 'default' }))
const sessions = glob(import.meta.glob('../../../../../contracts/fixtures/session/*.json', { eager: true, import: 'default' }))
const series = glob(import.meta.glob('../../../../../contracts/fixtures/series/*.json', { eager: true, import: 'default' }))
const jobs = import.meta.glob('../../../../../contracts/fixtures/job/*.json', { eager: true, import: 'default' })
const rules = glob(import.meta.glob('../../../../../src/groundedcoach/exercises/*/rules.json', { eager: true, import: 'default' }))
const questions = glob(import.meta.glob('../../../../../src/groundedcoach/exercises/*/questions.json', { eager: true, import: 'default' }))
const featurePy = import.meta.glob<string>('../../../../../src/groundedcoach/exercises/*/features.py', {
  eager: true,
  query: '?raw',
  import: 'default',
})

/**
 * 後端真的會寫進 `verifier.reason_code` 的代號（PR #93 審查 P1）：合約範例檔掃不到這些，所以直接讀後端原始碼。
 * - verifier/outcome.py 的 REASON_CODES 鍵；verifier/arbitration_table.json 的 reason_codes（C8 交叉查核）。
 * - 查核項沒給細代號時用 `{查核項 ID}_{裁定}`（outcome.py reason_code()；c8_cross_model.py 的 cross_model_<裁定> 也是這條）：
 *   查核項 ID 讀 verifier/checks/c*_*.py 的 `ID = "…"`，裁定讀 schema/coach.py 的 Verdict（supported 不帶代號）。
 * - agents/*.py 寫死的 `"reason_code": "…"`（coach.py 的 not_in_candidates、claims.py 的 not_verified）。
 */
const raw = (files: Record<string, string>) => Object.values(files)
const outcomePy = raw(import.meta.glob<string>('../../../../../src/groundedcoach/verifier/outcome.py', { eager: true, query: '?raw', import: 'default' }))
const checkPy = raw(import.meta.glob<string>('../../../../../src/groundedcoach/verifier/checks/c*_*.py', { eager: true, query: '?raw', import: 'default' }))
const agentPy = raw(import.meta.glob<string>('../../../../../src/groundedcoach/agents/*.py', { eager: true, query: '?raw', import: 'default' }))
const verdictPy = raw(import.meta.glob<string>('../../../../../src/groundedcoach/schema/coach.py', { eager: true, query: '?raw', import: 'default' }))
const arbitration = glob(import.meta.glob('../../../../../src/groundedcoach/verifier/arbitration_table.json', { eager: true, import: 'default' }))

/** 後端會寫進 reason_code 的全部代號，連同出處（測試失敗時看得出是哪裡來的）。 */
function backendReasonCodes(): Map<string, string> {
  const codes = new Map<string, string>()
  const add = (code: string, from: string) => {
    if (!codes.has(code)) codes.set(code, from)
  }
  for (const src of outcomePy) {
    const block = /^REASON_CODES: dict\[str, str\] = \{([\s\S]*?)^\}/m.exec(src)?.[1] ?? ''
    for (const m of block.matchAll(/^\s+"([a-z0-9_]+)":/gm)) add(m[1]!, "verifier/outcome.py REASON_CODES")
  }
  for (const t of arbitration) for (const k of Object.keys(obj(t.reason_codes))) add(k, 'verifier/arbitration_table.json reason_codes')
  const verdicts = verdictPy.flatMap((src) => [...(/^Verdict = Literal\[([^\]]*)\]/m.exec(src)?.[1] ?? '').matchAll(/"([a-z_]+)"/g)].map((m) => m[1]!))
  const checkIds = checkPy.flatMap((src) => /^ID = "([a-z0-9_]+)"/m.exec(src)?.[1] ?? [])
  for (const id of checkIds) for (const v of verdicts) if (v !== 'supported') add(`${id}_${v}`, `{check}_{verdict}：verifier/checks ID ${id}`)
  for (const src of agentPy) for (const m of src.matchAll(/"reason_code": "([a-z0-9_]+)"/g)) add(m[1]!, 'agents/*.py "reason_code"')
  return codes
}

/** 明列允許對不到中文的 key（目前沒有）。 */
const ALLOWED: Record<ZhKind, string[]> = {
  rule: [],
  metric: [],
  angle: [],
  phase: [],
  stage: [],
  reject: [],
  nullReason: [],
  verifier: [],
  reason: [],
  cross: [],
  choice: [],
  level: [],
}

const arr = (v: unknown) => (Array.isArray(v) ? (v as Obj[]) : [])
const obj = (v: unknown) => (v && typeof v === 'object' ? (v as Obj) : {})

function scan(): Record<ZhKind, Set<string>> {
  const found = Object.fromEntries(Object.keys(ZH).map((k) => [k, new Set<string>()])) as Record<ZhKind, Set<string>>
  const add = (kind: ZhKind, key: unknown) => {
    if (typeof key === 'string' && key) found[kind].add(key)
  }
  const sentence = (s: Obj) => {
    const basis = obj(s.basis)
    const rule = obj(basis.rule)
    add('rule', rule.rule_id)
    add('metric', rule.feature)
    if (typeof rule.triggered_by === 'string' && rule.triggered_by.startsWith('or:')) add('metric', rule.triggered_by.slice(3))
    add('choice', obj(basis.model).choice)
    add('verifier', obj(s.verifier).status)
    add('reason', obj(s.verifier).reason_code)
  }
  for (const r of reports) {
    for (const st of arr(obj(r.trace).stages)) add('stage', st.id)
    for (const rep of arr(r.reps))
      for (const c of arr(rep.checks)) {
        add('rule', c.rule_id)
        add('metric', obj(c.rule).feature)
        add('nullReason', obj(c.rule).null_reason)
        add('cross', obj(c.cross_check).status)
        add('reason', obj(c.cross_check).reason_code)
        add('choice', obj(c.model).choice)
      }
    for (const s of [...arr(r.claims), ...arr(r.removed)]) sentence(s)
    for (const o of arr(r.omitted)) add('rule', o.rule_id)
    add('level', obj(r.policy).level)
  }
  for (const s of sessions) {
    for (const m of arr(s.metrics_meta)) {
      add('metric', m.key)
      add('nullReason', m.null_reason)
    }
    for (const k of Object.keys(obj(s.set_metrics))) add('metric', k)
    for (const rep of arr(s.reps)) {
      add('reject', rep.reject_reason)
      for (const k of Object.keys(obj(rep.metrics))) add('metric', k)
      for (const c of arr(rep.rule_checks)) {
        add('rule', c.rule_id)
        add('metric', c.feature)
        add('nullReason', c.reason)
      }
    }
  }
  for (const s of series) {
    for (const m of arr(s.angle_meta)) add('angle', m.key)
    for (const f of arr(s.frames)) {
      for (const k of Object.keys(obj(f.angles))) add('angle', k)
      add('phase', f.phase)
    }
    for (const rep of arr(s.reps)) for (const ph of arr(rep.phases)) add('phase', ph.name)
  }
  for (const k of Phase.options) add('phase', k)
  for (const j of Object.values(jobs)) {
    for (const st of arr(obj(j).stages)) add('stage', st.id)
    for (const ev of arr(j)) add('stage', ev.step_id)
  }
  for (const r of rules) {
    for (const c of arr(r.form_checks)) {
      add('rule', c.id)
      add('metric', c.feature)
      for (const o of arr(c.or)) add('metric', o.feature)
    }
    // 沒寫 ANGLES_META 的動作：計次值的左右兩側＋軀幹傾角（analysis/series.py 的 angle_meta）
    const counter = obj(r.counter).feature
    if (typeof counter === 'string') for (const k of [`${counter}_left`, `${counter}_right`, 'trunk_tilt']) add('angle', k)
  }
  for (const src of Object.values(featurePy)) {
    const block = /^ANGLES_META = \{([\s\S]*?)^\}/m.exec(src)?.[1] ?? ''
    for (const m of block.matchAll(/^\s+"([a-z0-9_]+)":/gm)) add('angle', m[1])
  }
  for (const q of questions) for (const item of arr(q.questions)) for (const k of Object.keys(obj(item.criteria))) add('choice', k)
  for (const code of backendReasonCodes().keys()) add('reason', code)
  return found
}

describe('中文對照表：後端會寫進 verifier.reason_code 的代號', () => {
  const codes = backendReasonCodes()

  it('真的讀到後端原始碼（outcome.py、arbitration_table.json、8 個查核項 × 3 種裁定、agents 寫死的代號）', () => {
    expect(outcomePy).toHaveLength(1)
    expect(arbitration).toHaveLength(1)
    expect(checkPy.length).toBeGreaterThanOrEqual(8)
    for (const code of ['count_contradicted', 'rule_cannot_see', 'cross_model_unsupported', 'not_in_candidates', 'not_verified', 'evidence_crosses_threshold'])
      expect(codes.has(code), code).toBe(true)
    expect(codes.has('count_supported')).toBe(false)
  })

  it('每個代號都有中文（對不到的列出來，連同出處）', () => {
    const missing = [...codes].filter(([code]) => !Object.hasOwn(ZH.reason, code)).map(([code, from]) => `${code}（${from}）`)
    expect(missing).toEqual([])
  })

  it('中文說明是中性的一句話：不能有英文字母', () => {
    for (const [code, zh] of Object.entries(ZH.reason)) expect(zh, code).not.toMatch(/[A-Za-z]/)
  })
})

describe('中文對照表：合約範例檔與每個動作規則檔的 key 都對得到中文', () => {
  const found = scan()

  it('真的掃到東西（每個動作資料夾都有規則檔和 features.py、每一類都有 key）', () => {
    expect(exerciseDirs.length).toBeGreaterThanOrEqual(6)
    expect(rules).toHaveLength(exerciseDirs.length)
    expect(Object.keys(featurePy)).toHaveLength(exerciseDirs.length)
    expect(found.rule.size).toBeGreaterThanOrEqual(19)
    for (const kind of Object.keys(ZH) as ZhKind[]) expect(found[kind].size, kind).toBeGreaterThan(0)
  })

  it.each(Object.keys(ZH) as ZhKind[])('%s：對不到中文的只能是明列允許的', (kind) => {
    const missing = [...found[kind]].filter((k) => !Object.hasOwn(ZH[kind], k)).sort()
    expect(missing).toEqual(ALLOWED[kind])
  })

  it('檢查列的單位都有寫法（ratio 沒有單位）', () => {
    const units = new Set(reports.flatMap((r) => arr(r.reps).flatMap((rep) => arr(rep.checks).map((c) => String(obj(c.rule).unit)))))
    for (const u of units) if (u !== 'ratio') expect(Object.hasOwn(strings.zh, `unit_${u}`), u).toBe(true)
  })
})

describe('labelOf', () => {
  it('規則代號、指標 key、角度 key、階段、步驟 id、沒算的原因、查核狀態、規則和模型一致與否都對得到中文', () => {
    expect(labelOf('rule', 'eccentric_fast', 'zh')).toBe('下放太快')
    expect(labelOf('metric', 'rom_deg', 'zh')).toBe('幅度')
    expect(labelOf('angle', 'elbow_angle_left', 'zh')).toBe('左手肘角度')
    expect(Phase.options.map((k) => labelOf('phase', k, 'zh'))).toEqual(['舉起', '頂點', '下放', '底部'])
    expect(labelOf('stage', 'judge', 'zh')).toBe('決策模型看關鍵幀')
    expect(labelOf('reject', 'partial_range', 'zh')).toBe('幅度不完整')
    expect(labelOf('nullReason', 'view_not_supported', 'zh')).toBe('這個角度看不到')
    expect(labelOf('verifier', 'undecidable', 'zh')).toBe('查核攔下')
    expect(labelOf('cross', 'disagree', 'zh')).toBe('規則和模型不一致')
  })

  it('對不到時退回原文：有英文 label 用 label，沒有就是 key；英文介面一律用原文', () => {
    expect(labelOf('rule', 'brand_new_rule', 'zh', 'Brand new rule')).toBe('Brand new rule')
    expect(labelOf('rule', 'brand_new_rule', 'zh')).toBe('brand_new_rule')
    expect(labelOf('rule', 'eccentric_fast', 'en', 'Lowering speed')).toBe('Lowering speed')
    expect(labelOf('rule', 'constructor', 'zh')).toBe('constructor')
  })
})

/**
 * P0-4、P2-11（12/13 PM 驗收）：中文介面不夾英文、英文介面不露代號。
 * 看不到的項目（cannot_judge）除了規則代號，還有規則檔的 unobservable（手腕彎曲、握法、負重…）；步驟名後端只給英文。
 */
describe('看不到的項目、步驟名、英文介面的代號', () => {
  const unobservable = [...new Set(rules.flatMap((r) => (Array.isArray(r.unobservable) ? (r.unobservable as string[]) : [])))].sort()

  it('每個規則檔的 unobservable 都有中文、英文名稱；中文沒有英文字母', () => {
    expect(unobservable).toEqual(expect.arrayContaining(['wrist_flexion', 'grip_type', 'scapular_elevation_detail', 'load_kg']))
    expect(unobservable.filter((k) => !Object.hasOwn(TOPIC.zh, k))).toEqual([])
    expect(unobservable.filter((k) => !Object.hasOwn(TOPIC.en, k))).toEqual([])
    for (const k of unobservable) expect(topicLabel(k, 'zh'), k).not.toMatch(/[A-Za-z]/)
  })

  it('topicLabel：規則代號照規則表；不認得的中文寫「這一項」不放英文；英文優先用呼叫端給的 label', () => {
    expect(topicLabel('elbow_flare', 'zh', 'Elbow flare')).toBe('手肘外飄')
    expect(topicLabel('wrist_flexion', 'zh')).toBe('手腕彎曲')
    expect(topicLabel('brand_new_topic', 'zh', 'Brand new')).toBe('這一項')
    expect(topicLabel('elbow_flare', 'en', 'Elbow flare')).toBe('Elbow flare')
    expect(topicLabel('load_kg', 'en')).toBe('Load (kg)')
    expect(topicLabel('brand_new_topic', 'en')).toBe('brand new topic')
  })

  it('stageLabel：中文照步驟 id 對表（後端只給英文也一樣）；表上沒有才用後端的 zh；英文用後端的 en', () => {
    const judge = { id: 'judge', name: { en: 'Ask decision model' } }
    expect(stageLabel(judge, 'zh')).toBe('決策模型看關鍵幀')
    expect(stageLabel(judge, 'en')).toBe('Ask decision model')
    expect(stageLabel({ id: 'brand_new', name: { en: 'New step', zh: '新步驟' } }, 'zh')).toBe('新步驟')
    for (const id of Object.keys(ZH.stage)) expect(stageLabel({ id, name: { en: 'X' } }, 'zh')).toBe(ZH.stage[id as keyof typeof ZH.stage])
  })

  it('英文介面：查核原因、特徵、比對狀態、沒量到的原因都不露 snake_case（表上沒有的底線換空格）', () => {
    for (const kind of ['reason', 'metric', 'cross', 'nullReason', 'choice', 'angle'] as const)
      for (const key of [...Object.keys(ZH[kind]), 'brand_new_code'])
        expect(labelOf(kind, key, 'en'), `${kind}.${key}`).not.toMatch(/_/)
    expect(labelOf('reason', 'rule_model_disagree', 'en')).toBe('Rule and decision model disagree')
    expect(labelOf('metric', 'trunk_swing_deg', 'en')).toBe('body swing angle')
    // 逐幀序列的 angle_meta 沒列到的角度（範例檔的 elbow_angle_left）：英文也照表，不露 key
    expect(labelOf('angle', 'elbow_angle_left', 'en', undefined)).toBe('Left elbow angle')
  })
})
