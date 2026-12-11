import { describe, expect, it } from 'vitest'
import { pickTransport, type TransportDef } from './index'

const def = (id: string, priority: number, extra: Partial<TransportDef> = {}): TransportDef => ({
  id,
  label: { en: id, zh: id },
  priority,
  isSupported: () => true,
  create: () => {
    throw new Error('not used')
  },
  ...extra,
})

describe('pickTransport', () => {
  const fixture = def('fixture', 0, { mockOnly: true })
  const ws = def('ws_jpeg', 10)
  const rtc = def('webrtc', 20)

  it('自動：mock 模式用假傳輸；live 模式挑支援的裡面 priority 最大的', () => {
    expect(pickTransport([fixture, ws, rtc], 'auto', 'mock')?.id).toBe('fixture')
    expect(pickTransport([fixture, ws, rtc], 'auto', 'live')?.id).toBe('webrtc')
    expect(pickTransport([fixture, ws, { ...rtc, isSupported: () => false }], 'auto', 'live')?.id).toBe('ws_jpeg')
  })

  it('設定指定了就用它（mock 模式也能指定 ws_jpeg 打 Worker 的 mock）；不支援就退回自動', () => {
    expect(pickTransport([fixture, ws], 'ws_jpeg', 'mock')?.id).toBe('ws_jpeg')
    expect(pickTransport([fixture, { ...ws, isSupported: () => false }], 'ws_jpeg', 'mock')?.id).toBe('fixture')
    expect(pickTransport([fixture, ws], 'no_such', 'live')?.id).toBe('ws_jpeg')
  })

  it('沒有可用的傳輸：回 null（畫面顯示說明，不當掉）', () => {
    expect(pickTransport([fixture], 'auto', 'live')).toBeNull()
  })
})
