import { isValidElement } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

/** 換 import.meta.env.DEV 之後重新載入 route.tsx（它在載入時就決定要哪個元件）。 */
async function loadRoute(dev: boolean) {
  vi.stubEnv('DEV', dev)
  vi.resetModules()
  const { default: route } = await import('./route')
  const { Navigate } = await import('react-router')
  return { route, Navigate }
}

afterEach(() => vi.unstubAllEnvs())

describe('/dev/figure 只在開發模式出現', () => {
  it('非開發模式：轉回首頁（<Navigate to="/" replace />），不顯示空白頁', async () => {
    const { route, Navigate } = await loadRoute(false)
    expect(route.path).toBe('/dev/figure')
    const el: unknown = (route.Component as () => unknown)()
    expect(isValidElement(el)).toBe(true)
    if (!isValidElement<{ to: string; replace: boolean }>(el)) return
    expect(el.type).toBe(Navigate)
    expect(el.props).toMatchObject({ to: '/', replace: true })
  })

  it('開發模式：延後載入的展示頁', async () => {
    const { route } = await loadRoute(true)
    expect((route.Component as unknown as { $$typeof: symbol }).$$typeof).toBe(Symbol.for('react.lazy'))
  })
})
