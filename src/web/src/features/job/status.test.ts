import { describe, expect, it } from 'vitest'
import { JobStatus } from '@contracts/job'
import { errorLabel, formatMs, stageName, stateKey } from '@/components/ProgressLog'
import progressStrings from '@/components/ProgressLog.strings'
import { ApiError, ContractError } from '@/lib/api/errors'
import { describeJobError } from './status'

const fixtures = import.meta.glob<unknown>('../../../../../contracts/fixtures/job/{running_judge,failed}.json', {
  eager: true,
  import: 'default',
})
const job = (name: string) => JobStatus.parse(fixtures[`../../../../../contracts/fixtures/job/${name}.json`])

describe('describeJobError（輪詢的錯 → 畫面）', () => {
  it.each(['unreachable', 'http_502', 'http_503', 'http_504', 'http_522'])('%s 算連不上', (code) => {
    expect(describeJobError(new ApiError(code, 'x', null)).kind).toBe('unreachable')
  })

  it('404 是找不到；格式不合是 contract；其他帶代碼', () => {
    expect(describeJobError(new ApiError('not_found', 'job not found', 404)).kind).toBe('not_found')
    expect(describeJobError(new ContractError('JobStatus', ['$.state: 必填'])).kind).toBe('contract')
    expect(describeJobError(new ApiError('internal', 'boom', 500))).toEqual({ kind: 'other', detail: 'internal: boom' })
  })
})

describe('ProgressLog 的顯示規則', () => {
  it('沒量到的毫秒顯示 TBD，不顯示 0；量到 0 就是 0 ms', () => {
    expect(formatMs(null)).toBe('TBD')
    expect(formatMs(0)).toBe('0 ms')
    expect(formatMs(8420)).toBe('8420 ms')
    expect(formatMs(12.6)).toBe('13 ms')
  })

  it('步驟名照回應：中文用 name.zh，沒有 zh 顯示英文名', () => {
    const stages = job('running_judge').stages
    const persist = stages.find((s) => s.name.zh === undefined)!
    expect(stageName(persist, 'zh')).toBe(persist.name.en)
    expect(stageName(stages[0]!, 'zh')).toBe(stages[0]!.name.zh)
    expect(stageName(stages[0]!, 'en')).toBe(stages[0]!.name.en)
  })

  it('failed＋error.code＝timeout 顯示逾時；其他照 state', () => {
    const failed = job('failed')
    const pose = failed.stages.find((s) => s.state === 'failed')!
    expect(stateKey(pose)).toBe('timeout')
    expect(progressStrings.zh[`state_${stateKey(pose)}`]).toBe('逾時')
    expect(stateKey({ state: 'failed', error: { code: 'internal', message: 'x' } })).toBe('failed')
    expect(stateKey({ state: 'skipped', error: null })).toBe('skipped')
  })

  it('錯誤原因：認得的代碼用白話＋原文，不認得的顯示代碼', () => {
    expect(errorLabel({ code: 'timeout', message: 'pose step exceeded 120 s' }, progressStrings.zh)).toBe(
      '逾時 — pose step exceeded 120 s',
    )
    expect(errorLabel({ code: 'weird', message: 'm' }, progressStrings.en)).toBe('weird — m')
  })
})
