import { describe, expect, it } from 'vitest'
import type { z } from 'zod'
import { Report as ReportSchema } from '@contracts/report'
import allVerified from '../../../../../contracts/fixtures/report/all_verified.json'
import disagree from '../../../../../contracts/fixtures/report/rule_model_disagree.json'
import type { Lang } from '@/lib/i18n'
import { CUES } from './cues'
import { buildSummary, itemOutcome, pickPoints, repResults, reportScore, restText, ruleStats, type Check, type SummaryReport } from './summary'

type Report = z.infer<typeof ReportSchema>
const parse = (json: unknown): Report => ReportSchema.parse(structuredClone(json))

/**
 * 一格＝一項（這一下 × 這條規則），照後端的裁定表（verifier/arbitration_table.json）配規則旗標、交叉查核和 outcome：
 * ok＝規則沒旗標、模型說沒有；fix＝規則有旗標、模型說有；nm＝規則有旗標、模型沒有結果；
 * dis＝規則有旗標、模型說沒有（意見不同）；unc／uncO＝規則有／沒旗標、模型沒把握；
 * nvF／nvO＝規則有／沒旗標、模型看不到；?＝規則量不到。
 */
type O = 'ok' | 'fix' | 'nm' | 'dis' | 'unc' | 'uncO' | 'nvF' | 'nvO' | '?'
const CELL = {
  ok: { flagged: false, status: 'agree', outcome: 'ok' },
  fix: { flagged: true, status: 'agree', outcome: 'fix' },
  nm: { flagged: true, status: 'no_model_result', outcome: 'fix' },
  dis: { flagged: true, status: 'disagree', outcome: 'undecidable' },
  unc: { flagged: true, status: 'rule_only', outcome: 'undecidable' },
  uncO: { flagged: false, status: 'rule_only', outcome: 'undecidable' },
  nvF: { flagged: true, status: 'not_visible', outcome: 'undecidable' },
  nvO: { flagged: false, status: 'not_visible', outcome: 'undecidable' },
  '?': { flagged: null, status: 'not_visible', outcome: 'undecidable' },
} as const

/**
 * 只放總結會讀的欄位。table 每一列是一下，欄照 rules 的順序（ok／fix／?＝看不清楚）。
 * 預設照 12/13 實測那份（新手、彎舉 8 下、要改的句子被查核擋掉、下放太快只在 omitted、休息 145 秒）。
 */
function mk(table: O[][], opts: Partial<{ rules: string[]; exercise: string; rest: number | null; omitted: SummaryReport['omitted']; focus: string | null }> = {}): SummaryReport {
  const rules = opts.rules ?? ['upper_arm_swing', 'trunk_swing', 'elbow_flare', 'eccentric_fast']
  const reps = table.map((cols, i) => {
    const rep = i + 1
    const checks = cols.map(
      (o, j) =>
        ({
          check_id: `r${rep}:${rules[j]}`,
          rep,
          rule_id: rules[j],
          rule: { flagged: CELL[o].flagged },
          cross_check: { status: CELL[o].status },
          outcome: CELL[o].outcome,
          keyframes: [`rep${rep}_bottom`, `rep${rep}_mid`, `rep${rep}_top`],
        }) as unknown as Check,
    )
    const n = checks.filter((c) => c.outcome === 'fix').length
    return { rep, status: n ? 'fix' : 'ok', n_issues: n, checks } as Report['reps'][number]
  })
  return {
    exercise: opts.exercise ?? 'bicep_curl',
    reps,
    omitted: opts.omitted ?? [],
    claims: [],
    sections: {
      overview: { sentence_id: 's1', reps_counted: reps.length, reps_rejected: 0, view: '34', duration_sec: 35, framing_ok: true },
      to_fix: [],
      did_well: null,
      next_set: { sentence_id: null, focus_rule_id: opts.focus ?? null, rest_sec: opts.rest === undefined ? 145 : opts.rest, rest_basis: '' },
    },
  }
}

/**
 * 12/13 21:40 實測（交叉查核照原報告）：第 1–4 下下放太快（規則有旗標、模型沒有結果；新手模式藏在 omitted），
 * 手肘外飄每下都量不到（斜側面），第 6 下身體借力規則說有、模型說沒有（rule_model_disagree）。
 */
const REAL_1213 = () =>
  mk(
    [
      ['ok', 'ok', '?', 'nm'],
      ['ok', 'ok', '?', 'nm'],
      ['ok', 'ok', '?', 'nm'],
      ['ok', 'ok', '?', 'nm'],
      ['ok', 'ok', '?', 'ok'],
      ['ok', 'dis', '?', 'ok'],
      ['ok', 'ok', '?', 'ok'],
      ['ok', 'ok', '?', 'ok'],
    ],
    { omitted: [{ rule_id: 'eccentric_fast', check_ids: ['r1:eccentric_fast', 'r2:eccentric_fast', 'r3:eccentric_fast', 'r4:eccentric_fast'], reason: 'below_min_severity' }] },
  )

/** 總結裡不能有的東西：數字加秒或度、snake_case 代號、查核字樣。 */
function expectClean(text: string) {
  expect(text).not.toMatch(/\d\s*(秒|°|s\b|sec|second)/i)
  expect(text).not.toMatch(/°/)
  expect(text).not.toMatch(/\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b/)
  expect(text).not.toMatch(/查核|verified|blocked|check/i)
}

const CJK_LIMIT = 120

describe('哪一項算錯（Q1：規則說錯，而且模型也說錯或沒有結果）', () => {
  const row = (flagged: boolean | null, status: Check['cross_check']['status']) => ({ rule: { flagged }, cross_check: { status } }) as unknown as Check

  it('照交叉查核：兩邊都說錯、或模型沒有結果才算錯；意見不同算對；模型沒把握、看不到、規則量不到是看不清楚', () => {
    expect(itemOutcome(row(true, 'agree'))).toBe('fix')
    expect(itemOutcome(row(true, 'no_model_result'))).toBe('fix')
    expect(itemOutcome(row(false, 'agree'))).toBe('ok')
    expect(itemOutcome(row(false, 'no_model_result'))).toBe('ok')
    // 規則說錯、模型說對（rule_model_disagree）：算對、不扣分；反過來（規則說對、模型說錯）也不是兩邊都說錯
    expect(itemOutcome(row(true, 'disagree'))).toBe('ok')
    expect(itemOutcome(row(false, 'disagree'))).toBe('ok')
    // 模型沒把握、看不到（後端 can_say=false）：規則說錯或說對都一樣，不扣分、算看不清楚
    expect(itemOutcome(row(true, 'rule_only'))).toBe('unknown')
    expect(itemOutcome(row(false, 'rule_only'))).toBe('unknown')
    expect(itemOutcome(row(true, 'not_visible'))).toBe('unknown')
    expect(itemOutcome(row(false, 'not_visible'))).toBe('unknown')
    expect(itemOutcome(row(null, 'model_only'))).toBe('unknown')
    expect(itemOutcome(row(null, 'not_visible'))).toBe('unknown')
  })

  it('合約範例 rule_model_disagree：身體借力每下都是意見不同 → 那幾下是綠的、不扣分', () => {
    const r = parse(disagree)
    const trunk = r.reps.flatMap((x) => x.checks).filter((c) => c.rule_id === 'trunk_swing')
    expect(trunk.every((c) => c.cross_check.status === 'disagree' && c.cross_check.reason_code === 'rule_model_disagree' && c.rule.flagged)).toBe(true)
    expect(trunk.every((c) => c.outcome === 'undecidable')).toBe(true) // 後端：查核不讓 AI 講
    // 第 1–4、6 下：後端標 undecidable（灰），這裡是做對（綠）、100 分；第 5 下上臂晃動、下放太快兩邊都說錯 → 90
    expect(repResults(r).map((x) => [x.rep, x.status, x.score])).toEqual([
      [1, 'ok', 100],
      [2, 'ok', 100],
      [3, 'ok', 100],
      [4, 'ok', 100],
      [5, 'fix', 90],
      [6, 'ok', 100],
    ])
    expect(reportScore(r)).toBe(98) // 590 / 6
    expect(pickPoints(r).fix.map((p) => p.rule)).not.toContain('trunk_swing')
  })

  it('意見不同的列不拿來誇（P2-2）：rule_model_disagree 的 trunk_swing 不會被選成做得好，第 1 句也不誇它', () => {
    const r = parse(disagree)
    const { good, fix } = pickPoints(r)
    expect(good.map((p) => p.rule)).not.toContain('trunk_swing')
    // 上臂晃動、下放太快第 5 下兩邊都說錯 → 要改（平手時下一組的重點下放太快先）；
    // 剩下能誇的只有身體借力，但它每下都是意見不同 → 沒有可誇的
    expect(fix.map((p) => p.rule)).toEqual(['eccentric_fast', 'upper_arm_swing'])
    expect(good).toEqual([])
    const zh = buildSummary(r, 'zh')
    expect(zh.good).toBeNull()
    expect(zh.sentences[0]).toBe('動作蠻標準的，每一下都有做完。')
    expect(zh.text).not.toContain('身體很穩')
    expect(buildSummary(r, 'en').text).not.toContain('Body stayed still')
    // 分數和顏色照舊：意見不同算對、不扣分
    expect(ruleStats(r).find((x) => x.rule === 'trunk_swing')).toMatchObject({ ok: [1, 2, 3, 4, 5, 6], firm: [], fix: [] })
  })

  it('做得好的下數只算規則和模型都說對（或模型沒有結果）的那幾下', () => {
    const r = mk([
      ['ok', 'dis'],
      ['ok', 'ok'],
      ['ok', 'nm'],
    ])
    const s = ruleStats(r)
    expect(s.map((x) => [x.rule, x.ok, x.firm, x.fix])).toEqual([
      ['upper_arm_swing', [1, 2, 3], [1, 2, 3], []],
      ['trunk_swing', [1, 2], [2], [3]],
    ])
    const { good } = pickPoints(r)
    expect(good.map((p) => [p.rule, p.reps])).toEqual([['upper_arm_swing', [1, 2, 3]]])
  })

  it('意見不同是那一下唯一判得出的一項：那一下算進平均（100），不是看不清楚', () => {
    const r = mk([
      ['dis', '?', '?', '?'],
      ['fix', 'ok', 'ok', 'ok'],
    ])
    expect(repResults(r).map((x) => [x.status, x.score])).toEqual([
      ['ok', 100],
      ['fix', 95],
    ])
    expect(reportScore(r)).toBe(98) // 97.5 四捨五入
  })

  it('模型沒把握：不扣分、也不算做對', () => {
    const r = mk([['unc', '?', '?', '?']])
    expect(repResults(r)[0]).toMatchObject({ status: 'unknown', score: null })
    expect(reportScore(r)).toBeNull()
  })

  it('一下裡全是模型沒把握、看不到的列（P2-3）：這一下不算進平均', () => {
    const r = mk([
      ['unc', 'uncO', 'nvF', 'nvO'],
      ['fix', 'ok', 'ok', 'ok'],
    ])
    expect(repResults(r).map((x) => [x.status, x.score])).toEqual([
      ['unknown', null],
      ['fix', 95],
    ])
    expect(reportScore(r)).toBe(95)
  })
})

describe('分數', () => {
  it('驗收算例：第 1 下錯 1 項（95）、第 2 下全對（100）→ 98；看不清楚的那一下不算進去', () => {
    const r = mk([
      ['fix', 'ok', 'ok', 'ok'],
      ['ok', 'ok', 'ok', 'ok'],
      ['?', '?', '?', '?'],
    ])
    expect(repResults(r).map((x) => x.score)).toEqual([95, 100, null])
    expect(reportScore(r)).toBe(98)
  })

  it('每一下滿分 100、錯一項扣 5 分；看不清楚的項目不扣；整組取平均', () => {
    const r = REAL_1213()
    expect(repResults(r).map((x) => x.score)).toEqual([95, 95, 95, 95, 100, 100, 100, 100])
    expect(repResults(r).map((x) => x.status)).toEqual(['fix', 'fix', 'fix', 'fix', 'ok', 'ok', 'ok', 'ok'])
    expect(repResults(r)[0]!.fixRules).toEqual(['eccentric_fast'])
    expect(reportScore(r)).toBe(98) // 97.5 四捨五入
  })

  it('合約範例檔（all_verified）照查核後的每一下算', () => {
    const r = parse(allVerified)
    // 第 1–3 下 100、第 4 下錯 1 項、第 5 下錯 3 項、第 6 下錯 1 項 → (300+95+85+95)/6
    expect(repResults(r).map((x) => x.score)).toEqual([100, 100, 100, 95, 85, 95])
    expect(reportScore(r)).toBe(96)
  })

  it('這一下每項都看不清楚：不算進平均', () => {
    const r = mk([
      ['ok', 'ok', 'fix', 'ok'],
      ['?', '?', '?', '?'],
    ])
    expect(repResults(r).map((x) => [x.score, x.status])).toEqual([
      [95, 'fix'],
      [null, 'unknown'],
    ])
    expect(reportScore(r)).toBe(95)
  })
})

describe('做得好、要改的點', () => {
  it('要改：要改下數多的先，下一組重點、to_fix、omitted 依序當平手的順序；做得好不重複要改的規則', () => {
    const r = parse(allVerified)
    const { good, fix } = pickPoints(r)
    // 身體借力 3 下；上臂晃動、下放太快都 1 下 → to_fix 有下放太快，排前面
    expect(fix.map((p) => [p.rule, p.reps])).toEqual([
      ['trunk_swing', [4, 5, 6]],
      ['eccentric_fast', [5]],
    ])
    expect(good.map((p) => p.rule)).toEqual(['upper_arm_swing'])
    // 配圖：要改用第一個要改的那一下；做得好挑整下都做對的那一下
    expect(fix[0]!.check.check_id).toBe('r4:trunk_swing')
    expect(good[0]!.check.check_id).toBe('r1:upper_arm_swing')
    expect(fix.every((p) => p.total === 6)).toBe(true)
  })

  it('omitted 的規則也算要改（就算 to_fix 是空的）', () => {
    const { good, fix } = pickPoints(REAL_1213())
    expect(fix.map((p) => p.rule)).toEqual(['eccentric_fast'])
    expect(fix[0]!.reps).toEqual([1, 2, 3, 4])
    // 一下都沒錯、做到最多下的先
    expect(good.map((p) => p.rule)).toEqual(['upper_arm_swing', 'trunk_swing'])
    expect(good[0]!.check.rep).toBe(5)
  })

  it('每條規則的統計：做到、要改、看不清楚的下數', () => {
    const s = ruleStats(REAL_1213())
    expect(s.map((x) => [x.rule, x.ok.length, x.fix.length, x.unknown.length])).toEqual([
      ['upper_arm_swing', 8, 0, 0],
      ['trunk_swing', 8, 0, 0], // 第 6 下規則和模型意見不同：算做到
      ['elbow_flare', 0, 0, 8],
      ['eccentric_fast', 4, 4, 0],
    ])
  })
})

describe('總結那一段', () => {
  it('有做得好和要改的點（合約範例檔）：3 句連成一段', () => {
    const s = buildSummary(parse(allVerified), 'zh')
    expect(s.mode).toBe('fix')
    expect(s.sentences).toEqual(['動作蠻標準的，上臂很穩。', '不過身體站穩，只動手肘。', '下一組先休息 1 分半，加油！'])
    expect(s.text).toBe('動作蠻標準的，上臂很穩。不過身體站穩，只動手肘。下一組先休息 1 分半，加油！')
    expectClean(s.text)
  })

  it('要改的點只在 omitted 裡（新手模式藏起來的）：一樣講得到', () => {
    const s = buildSummary(REAL_1213(), 'zh')
    expect(s.score).toBe(98)
    expect(s.fix?.rule).toBe('eccentric_fast')
    expect(s.text).toBe('動作蠻標準的，上臂很穩。不過放下時慢一點，控制住。下一組先休息 2 分半，加油！')
    expect(s.text.length).toBeLessThanOrEqual(CJK_LIMIT)
    expectClean(s.text)
  })

  it('全部做對：第 2 句改成下一步可以挑戰的', () => {
    const all = Array.from({ length: 6 }, (): O[] => ['ok', 'ok', '?', 'ok'])
    const s = buildSummary(mk(all, { rest: 90 }), 'zh')
    expect(s.score).toBe(100)
    expect(s.mode).toBe('all_good')
    expect(s.fix).toBeNull()
    expect(s.sentences).toEqual(['動作蠻標準的，上臂很穩。', '下一步可以挑戰加一點重量，動作一樣保持穩定。', '下一組先休息 1 分半，加油！'])
    expectClean(s.text)
  })

  it('每一下都看不清楚：沒有分數，請他把手機放遠', () => {
    const none = Array.from({ length: 5 }, (): O[] => ['?', '?', '?', '?'])
    const s = buildSummary(mk(none, { rest: null }), 'zh')
    expect(s.score).toBeNull()
    expect(s.mode).toBe('unseen')
    expect(s.good).toBeNull()
    expect(s.fix).toBeNull()
    expect(s.sentences).toEqual(['這組鏡頭看不清楚動作，這次沒辦法打分數。', '下次把手機放遠一點，讓全身都入鏡。', '下一組前先好好休息，加油！'])
    expectClean(s.text)
  })

  it('分數低時開頭換成「辛苦了」；沒有任何一條做到時不硬誇', () => {
    const bad = Array.from({ length: 4 }, (): O[] => ['fix', 'fix', 'fix', 'fix'])
    const s = buildSummary(mk(bad), 'zh')
    expect(s.score).toBe(80)
    expect(s.good).toBeNull()
    expect(s.sentences[0]).toBe('整體做得不錯，每一下都有做完。')
    // 每下錯 8 項 → 60 分
    const w = buildSummary(mk(Array.from({ length: 4 }, (): O[] => Array(8).fill('fix')), { rules: 'abcdefgh'.split('') }), 'zh')
    expect(w.score).toBe(60)
    expect(w.sentences[0]).toBe('這組辛苦了，每一下都有做完。')
  })

  it('英文：同樣的結構，用 .en、字要簡單', () => {
    expect(buildSummary(REAL_1213(), 'en').text).toBe('Great form. Arms stayed steady. Next time, lower it slowly. Rest 2.5 minutes, then go again!')
    expect(buildSummary(parse(allVerified), 'en').text).toBe('Great form. Arms stayed steady. Next time, keep your body still. Rest 1.5 minutes, then go again!')
    const all = Array.from({ length: 3 }, (): O[] => ['ok', 'ok', 'ok', 'ok'])
    expect(buildSummary(mk(all, { rest: 120 }), 'en').sentences[1]).toBe('Next step: try a little more weight.')
    const none = Array.from({ length: 3 }, (): O[] => ['?', '?', '?', '?'])
    expect(buildSummary(mk(none), 'en').sentences).toEqual([
      "We couldn't see your form clearly.",
      'Next time, step back so your whole body is in view.',
      'Rest 2.5 minutes, then go again!',
    ])
  })

  it('對照表沒有的規則：不露代號，中文用規則的中文名，英文用通用的一句', () => {
    // 動作用一個 cues.ts 沒有的（以前用深蹲；ROY-785 PR4 起深蹲有教練話了），規則代號照樣是規則表有中文名的 knee_valgus
    const r = mk([['fix', 'ok']], { rules: ['knee_valgus', 'mystery_rule'], exercise: 'not_in_cues' })
    const zh = buildSummary(r, 'zh')
    expect(zh.sentences[1]).toBe('不過「膝蓋內夾」這項再注意一下。')
    expect(zh.sentences[0]).toBe('動作蠻標準的，動作很穩。')
    const en = buildSummary(r, 'en')
    expect(en.sentences[1]).toBe('Next time, keep every rep smooth and slow.')
    for (const s of [zh, en]) expectClean(s.text)
  })

  it('每個動作、每一對（做得好、要改）、各種休息時間：都在 120 字內，沒有秒數、角度和代號', () => {
    let n = 0
    for (const [exercise, table] of Object.entries(CUES)) {
      const rules = Object.keys(table)
      for (const good of rules)
        for (const fix of rules) {
          if (good === fix) continue
          for (const rest of [null, 20, 45, 60, 90, 145, 180, 600])
            for (const lang of ['zh', 'en'] as Lang[]) {
              const r = mk(
                [
                  ['ok', 'fix'],
                  ['ok', 'ok'],
                ],
                { rules: [good, fix], exercise, rest },
              )
              const s = buildSummary(r, lang)
              expect(s.good?.rule).toBe(good)
              expect(s.fix?.rule).toBe(fix)
              expect(s.sentences).toHaveLength(3)
              expect(s.text.length, s.text).toBeLessThanOrEqual(CJK_LIMIT)
              expectClean(s.text)
              n++
            }
        }
    }
    expect(n).toBeGreaterThan(1000)
  })
})

describe('休息時間講成幾分鐘', () => {
  it.each([
    [20, '半分鐘', 'half a minute'],
    [60, '1 分鐘', '1 minute'],
    [90, '1 分半', '1.5 minutes'],
    [120, '2 分鐘', '2 minutes'],
    [145, '2 分半', '2.5 minutes'],
    [180, '3 分鐘', '3 minutes'],
  ])('%i 秒 → %s／%s', (sec, zh, en) => {
    expect(restText(sec, 'zh')).toBe(zh)
    expect(restText(sec, 'en')).toBe(en)
  })
})
