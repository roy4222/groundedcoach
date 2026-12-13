import { describe, expect, it } from 'vitest'
import type { z } from 'zod'
import { Report as ReportSchema } from '@contracts/report'
import allVerified from '../../../../../contracts/fixtures/report/all_verified.json'
import withRewritten from '../../../../../contracts/fixtures/report/with_rewritten.json'
import withUndecidable from '../../../../../contracts/fixtures/report/with_undecidable.json'
import { coachLines, passCounts, passRate, repVerdicts, type CoachLine } from './lines'
import { ZH } from './zh'

type Report = z.infer<typeof ReportSchema>
const parse = (json: unknown): Report => ReportSchema.parse(structuredClone(json))

/**
 * 12/13 實測報告（新手、彎舉 10 下）的片段：只留 coachLines 會讀的欄位，值照原報告。
 * 原報告沒通過合約（做得好那句引用 can_say=false 的列），所以不 parse，直接當 Report 用；reps 不放（單位照特徵名結尾）。
 */
const TRUNK_SWING_BY_OR = {
  rule_id: 'trunk_swing',
  feature: 'trunk_swing_deg',
  op: '>',
  threshold: 10,
  value: 3.365,
  triggered_by: 'or:shoulder_shift_norm',
  value_status: 'proposed',
}
const REAL_1213 = {
  policy: { level: 'beginner', max_to_fix: 2 },
  sections: {
    overview: { sentence_id: 's1', reps_counted: 10, reps_rejected: 0 },
    to_fix: [],
    did_well: 's3',
    next_set: {
      sentence_id: null,
      rest_sec: 125,
      rest_basis: '建議休息 125 秒。這個動作的基本休息 75 秒（指引範圍 60–120 秒）。這組速度掉了 39.3%，多休息 30 秒。依你的程度（新手）乘 1.2。',
    },
  },
  claims: [
    {
      id: 's1',
      section: 'overview',
      text: '這組從斜側面拍攝，計入 10 下，沒有被拒絕的次數。',
      basis: { kind: 'count', rule: null, model: null },
      verifier: { status: 'verified', reason_code: null },
    },
    {
      id: 's3',
      section: 'did_well',
      text: '10 下都做到：上臂晃動過大，手肘貼緊身體。',
      basis: {
        kind: 'rule',
        rule: { rule_id: 'upper_arm_swing', feature: 'upper_arm_range_deg', op: '>', threshold: 35, value: 14.519, triggered_by: null, value_status: 'source' },
        model: null,
      },
      verifier: { status: 'verified', reason_code: null },
    },
  ],
  removed: [
    {
      id: 's2',
      section: 'to_fix',
      text: '第 4、9 下Try to keep the body still and move only the elbows.',
      basis: {
        kind: 'both',
        rule: TRUNK_SWING_BY_OR,
        model: {
          choice: 'none',
          probabilities: { none: 0.7716040907389747, slight: 0.1629778591953374, large: 0.05192984184880676, cannot_tell: 0.013488208216881048 },
          threshold: 0.7,
        },
      },
      verifier: { status: 'undecidable', reason_code: 'rule_model_disagree' },
    },
    {
      id: 's4',
      section: 'next_set',
      text: '下一組：Try to keep the body still and move only the elbows. Rest for 125 seconds first.',
      basis: { kind: 'rule', rule: TRUNK_SWING_BY_OR, model: null },
      verifier: { status: 'undecidable', reason_code: 'rule_model_disagree' },
    },
  ],
  omitted: [
    {
      rule_id: 'eccentric_fast',
      check_ids: Array.from({ length: 10 }, (_, i) => `r${i + 1}:eccentric_fast`),
      reason: 'below_min_severity',
    },
  ],
  reps: [],
}
const real1213 = (): Report => structuredClone(REAL_1213) as unknown as Report
const line = (lines: CoachLine[], key: string) => lines.find((l) => l.key === key)!

describe('coachLines：順序', () => {
  it('要改 → 小提醒 → 這組 → 做得好 → 下一組（附休息秒數）', () => {
    const lines = coachLines(parse(allVerified), 'zh')
    expect(lines.map((l) => [l.tag, l.key])).toEqual([
      ['要改', 's2'],
      ['要改', 's3'],
      ['小提醒', 'omitted:upper_arm_swing:0'],
      ['這組', 's1'],
      ['做得好', 's4'],
      ['下一組', 's5'],
      ['下一組', 'next_set:rest'],
    ])
    expect(line(lines, 'next_set:rest')).toMatchObject({ text: '休息 90 秒', tone: 'info', basis: allVerified.sections.next_set.rest_basis })
    expect(lines.map((l) => l.tone)).toEqual(['fix', 'fix', 'fix', 'info', 'ok', 'info', 'info'])
  })

  it('12/13 實測：要改是空的，被刪的句子劃掉放在該段；沒有下一組句子時休息秒數自己一行', () => {
    const lines = coachLines(real1213(), 'zh')
    expect(lines.map((l) => [l.tag, l.key, l.verdict ?? null])).toEqual([
      ['要改', 's2', 'blocked'],
      ['小提醒', 'omitted:eccentric_fast:0', null],
      ['這組', 's1', 'verified'],
      ['做得好', 's3', 'verified'],
      ['下一組', 'next_set:rest', null],
      ['下一組', 's4', 'blocked'],
    ])
    expect(line(lines, 'next_set:rest')).toMatchObject({ text: '休息 125 秒', basis: REAL_1213.sections.next_set.rest_basis })
  })

  it('英文介面：段名、小提醒、休息照英文字串', () => {
    const lines = coachLines(parse(allVerified), 'en')
    expect(lines.map((l) => l.tag)).toEqual(['To fix', 'To fix', 'Heads-up', 'This set', 'Done well', 'Next set', 'Next set'])
    expect(line(lines, 'omitted:upper_arm_swing:0')).toMatchObject({
      text: 'Upper arm swing: seen on 1 of 6 reps',
      basis: 'The fix list is full (max 2), so not listed as a fix',
    })
    // 英文介面也不露代號（P2-11）：特徵名照英文對照表
    expect(line(lines, 's3').basis).toBe('lowering time 0.74 s, threshold < 0.8 s (provisional)')
  })
})

describe('coachLines：休息', () => {
  it('rest_sec 是 null：照樣出一行「沒有休息建議」，依據是 rest_basis（和 #80 的 advice.tsx 一樣）', () => {
    const r = parse(allVerified)
    r.sections.next_set = { ...r.sections.next_set, rest_sec: null, rest_basis: '這組沒有量到速度，先不給休息秒數。' }
    const lines = coachLines(r, 'zh')
    expect(lines.map((l) => l.key).slice(-2)).toEqual(['s5', 'next_set:rest'])
    expect(line(lines, 'next_set:rest')).toMatchObject({ tag: '下一組', tone: 'info', text: '沒有休息建議', basis: '這組沒有量到速度，先不給休息秒數。' })
    expect(line(lines, 'next_set:rest').verdict).toBeUndefined()
    expect(line(coachLines(r, 'en'), 'next_set:rest').text).toBe('No rest suggestion')
  })
})

describe('coachLines：小提醒（omitted）', () => {
  it('新手模式藏起來的項目 →「小提醒：下放太快，10 下都有」，加一句原因', () => {
    const l = line(coachLines(real1213(), 'zh'), 'omitted:eccentric_fast:0')
    expect(`${l.tag}：${l.text}`).toBe('小提醒：下放太快，10 下都有')
    expect(l).toMatchObject({ tone: 'fix', basis: '新手模式不列為要改' })
    expect(l.verdict).toBeUndefined()
  })

  it('名額滿了的寫原因；兩種都有時名額滿了的排前面（同 #80 的分法）', () => {
    const r = parse(allVerified)
    r.omitted = [{ rule_id: 'elbow_flare', check_ids: ['r2:elbow_flare'], reason: 'below_min_severity' }, ...r.omitted]
    const omitted = coachLines(r, 'zh').filter((l) => l.tag === '小提醒')
    expect(omitted.map((l) => [l.text, l.basis])).toEqual([
      ['上臂晃動，6 下裡有 1 下', '要改的名額滿了（最多 2 項），沒列進要改'],
      ['手肘外飄，6 下裡有 1 下', '新手模式不列為要改'],
    ])
  })

  it('PM 第 3 輪：計入 12 下、10 下有 →「下放太快，12 下裡有 10 下」，不寫成「10 下都有」', () => {
    // live-20261213T114147-132a：下放太快在第 6 下沒有、第 11 下判斷不了，其他 10 下都有
    const r = real1213()
    r.sections.overview = { ...r.sections.overview, reps_counted: 12 }
    r.omitted = [
      {
        rule_id: 'eccentric_fast',
        check_ids: [1, 2, 3, 4, 5, 7, 8, 9, 10, 12].map((n) => `r${n}:eccentric_fast`),
        reason: 'below_min_severity',
      },
    ]
    expect(line(coachLines(r, 'zh'), 'omitted:eccentric_fast:0').text).toBe('下放太快，12 下裡有 10 下')
    expect(line(coachLines(r, 'en'), 'omitted:eccentric_fast:0').text).toMatch(/: seen on 10 of 12 reps$/)
  })

  it('每一下都有才寫「都有」：中文「N 下都有」、英文「all N reps」', () => {
    const l = line(coachLines(real1213(), 'en'), 'omitted:eccentric_fast:0')
    expect(l.text).toMatch(/: seen on all 10 reps$/)
  })

  it('不認得的原因寫出代號，不丟掉', () => {
    const r = parse(allVerified)
    r.omitted = [{ rule_id: 'upper_arm_swing', check_ids: ['r5:upper_arm_swing'], reason: 'something_new' }]
    expect(line(coachLines(r, 'zh'), 'omitted:upper_arm_swing:0').basis).toBe('沒列進要改（something_new）')
  })
})

describe('coachLines：查核狀態', () => {
  it('verified → verified；rewritten → rewritten', () => {
    expect(line(coachLines(parse(allVerified), 'zh'), 's2').verdict).toBe('verified')
    const s2 = line(coachLines(parse(withRewritten), 'zh'), 's2')
    expect(s2.verdict).toBe('rewritten')
    expect(s2.basis).toMatch(/^句子說的下數比實際多 · /)
  })

  it('undecidable → blocked，移到同一段最後，依據先寫原因', () => {
    const lines = coachLines(parse(withUndecidable), 'zh')
    expect(lines.slice(0, 2).map((l) => [l.key, l.verdict])).toEqual([
      ['s3', 'verified'],
      ['s2', 'blocked'],
    ])
    expect(line(lines, 's2').basis).toBe('決策模型沒把握 · 身體擺動角度量到 14.2°，門檻 > 10°（暫定） · 決策模型選「是」，機率 0.55（門檻 0.7）')
  })

  it('被移到 removed 的句子 → blocked，放在它原本那一段', () => {
    const lines = coachLines(parse(withRewritten), 'zh')
    expect(line(lines, 's9')).toMatchObject({ tag: '做得好', verdict: 'blocked' })
    expect(lines.map((l) => l.key)).toEqual(['s2', 's3', 'omitted:upper_arm_swing:0', 's1', 's4', 's9', 's5', 'next_set:rest'])
  })
})

describe('coachLines：一行依據', () => {
  it('暫定門檻標「暫定」；出處給的門檻不標', () => {
    expect(line(coachLines(parse(allVerified), 'zh'), 's3').basis).toBe('下放時間量到 0.74 秒，門檻 < 0.8 秒（暫定）')
    expect(line(coachLines(real1213(), 'zh'), 's3').basis).toBe('上臂晃動角度量到 14.5°，門檻 > 35°')
  })

  it('規則加模型：兩邊都寫；被「或」條件觸發時寫出是哪個特徵', () => {
    expect(line(coachLines(parse(allVerified), 'zh'), 's2').basis).toBe(
      '身體擺動角度量到 14.2°，門檻 > 10°（暫定） · 決策模型選「是」，機率 0.86（門檻 0.7）',
    )
    expect(line(coachLines(real1213(), 'zh'), 's2').basis).toBe(
      '規則和決策模型對不上 · 身體擺動角度量到 3.37°，門檻 > 10°，由肩膀位移觸發（暫定） · 決策模型選「沒有」，機率 0.77（門檻 0.7）',
    )
  })

  it('計次的句子寫計入幾下、沒計入幾下；什麼根據都沒有就不給 basis', () => {
    const lines = coachLines(parse(allVerified), 'zh')
    expect(line(lines, 's1').basis).toBe('計次：計入 6 下、沒計入 1 下')
    expect(line(lines, 's4')).not.toHaveProperty('basis')
  })

  it('後端寫進 reason_code 的每個代號（PR #93 審查 P1），中文依據行都沒有英文', () => {
    for (const code of Object.keys(ZH.reason)) {
      const r = parse(withRewritten)
      r.claims.find((c) => c.id === 's2')!.verifier.reason_code = code
      expect(line(coachLines(r, 'zh'), 's2').basis, code).not.toMatch(/[A-Za-z]/)
    }
  })

  it('中文介面：段名和依據裡沒有原始代號（規則、指標、選項、原因都對到中文）', () => {
    for (const r of [parse(allVerified), parse(withRewritten), parse(withUndecidable), real1213()])
      for (const l of coachLines(r, 'zh')) {
        if (l.key === 'next_set:rest') continue // rest_basis 是後端寫的句子，範例檔是英文
        expect(`${l.tag} ${l.basis ?? ''}`).not.toMatch(/[A-Za-z]/)
      }
  })
})

describe('passRate：檢查通過率', () => {
  it('判得出的檢查（ok 或 fix）裡 ok 的比例；undecidable 不算', () => {
    expect(passRate(parse(allVerified))).toBe(13 / 18)
    expect(passRate(parse(withUndecidable))).toBe(13 / 15)
  })

  it('分母是 0（一條都判不出、或沒有任何一下）時回 null', () => {
    const r = parse(allVerified)
    for (const rep of r.reps) for (const c of rep.checks) c.outcome = 'undecidable'
    expect(passRate(r)).toBeNull()
    expect(passRate({ reps: [] })).toBeNull()
  })
})

describe('passCounts：檢查通過率的分子分母（報告頁的說明一行照這個寫）', () => {
  it('每一下的每條規則一項：通過、判得出（通過＋要改）、看不到（不算進分母）', () => {
    // with_undecidable：6 下 × 4 條＝24 項；看不到 9 項（elbow_flare 6 下、trunk_swing 第 4～6 下），判得出 15 項、通過 13 項
    expect(passCounts(parse(withUndecidable))).toEqual({ ok: 13, judged: 15, unseen: 9 })
    const { ok, judged } = passCounts(parse(allVerified))
    expect(ok / judged).toBe(passRate(parse(allVerified)))
  })
})

describe('repVerdicts：每一下查核後的結果（即時頁、報告頁小卡）', () => {
  it('狀態、幾項要改、要改的規則名（中文照對照表、同一下不重複）、每項檢查的色條', () => {
    const v = repVerdicts(parse(withUndecidable), 'zh')
    expect(v.map((x) => [x.n, x.status, x.issues])).toEqual([
      [1, 'ok', 0],
      [2, 'ok', 0],
      [3, 'ok', 0],
      [4, 'undecidable', 0],
      [5, 'fix', 2],
      [6, 'undecidable', 0],
    ])
    expect(v[4]!.names).toEqual(['上臂晃動', '下放太快'])
    expect(v[4]!.segs).toEqual(['fix', 'unknown', 'unknown', 'fix'])
    for (const x of v) expect(x.names.join(''), `第 ${x.n} 下`).not.toMatch(/[A-Za-z]/)
  })
})
