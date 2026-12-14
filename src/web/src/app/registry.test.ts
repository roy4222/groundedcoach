import { afterAll, describe, expect, it } from 'vitest'
import { PATHS } from './paths'
import { collectRoutes, navEntries, type RouteDef } from './registry'

// vitest 跑在 Node。app 的 tsconfig 不含 Node 型別（不讓 Node 型別混進畫面程式），所以用 getBuiltinModule 拿 fs。
type Fs = {
  mkdirSync(path: URL, opts: { recursive: true }): void
  writeFileSync(path: URL, data: string): void
  rmSync(path: URL, opts: { recursive: true; force: true }): void
}
const fs = (globalThis as unknown as { process: { getBuiltinModule(id: 'node:fs'): Fs } }).process.getBuiltinModule(
  'node:fs',
)
const dummyDir = new URL('../features/zz-dummy/', import.meta.url)

afterAll(() => fs.rmSync(dummyDir, { recursive: true, force: true }))

/** 用不同的查詢字串重新載入 registry：vite 會重新轉譯，import.meta.glob 重新掃資料夾。 */
let reloads = 0
async function loadRoutes(): Promise<RouteDef[]> {
  const mod = (await import(/* @vite-ignore */ `./registry.ts?reload=${++reloads}`)) as { routes: RouteDef[] }
  return mod.routes
}

describe('路由自動註冊', () => {
  it('多放一個 features/zz-dummy/route.tsx，路由表就多一條（不改任何表）', async () => {
    const before = await loadRoutes()
    expect(before.map((r) => r.path)).toContain(PATHS.settings)
    expect(before.map((r) => r.path)).not.toContain('/zz-dummy')

    fs.mkdirSync(dummyDir, { recursive: true })
    fs.writeFileSync(
      new URL('route.tsx', dummyDir),
      "export default { path: '/zz-dummy', Component: () => null, nav: { label: { en: 'Dummy', zh: '假' }, order: 1 } }\n",
    )
    const after = await loadRoutes()
    expect(after).toHaveLength(before.length + 1)
    expect(after.map((r) => r.path)).toContain('/zz-dummy')
    // 只看有沒有進導覽列，不綁排第幾（之後的畫面票 order 多小都不影響）
    expect(navEntries(after).map((r) => r.path)).toContain('/zz-dummy')

    fs.rmSync(dummyDir, { recursive: true, force: true })
    expect(await loadRoutes()).toHaveLength(before.length)
  })

  it('預設匯出格式錯、路徑重複：開站就丟錯，指出是哪個檔', () => {
    const A = () => null
    expect(() => collectRoutes({ 'x/route.tsx': { path: 'no-slash', Component: A } })).toThrow('x/route.tsx')
    expect(() =>
      collectRoutes({ 'a/route.tsx': { path: '/same', Component: A }, 'b/route.tsx': { path: '/same', Component: A } }),
    ).toThrow('路徑 /same 重複：a/route.tsx、b/route.tsx')
  })

  it('導覽列照 order 排，沒有 nav 的不列', () => {
    const A = () => null
    const label = { en: 'x', zh: 'x' }
    const routes = collectRoutes({
      'a/route.tsx': { path: '/a', Component: A, nav: { label, order: 20 } },
      'b/route.tsx': { path: '/b', Component: A },
      'c/route.tsx': { path: '/c', Component: A, nav: { label, order: 10 } },
    })
    expect(navEntries(routes).map((r) => r.path)).toEqual(['/c', '/a'])
  })

  it('路徑常數：票面列的 14 條加 ROY-755 的動作庫、ROY-619 的伺服器串流、ROY-787 的流程紀錄、ROY-796 的流程紀錄入口都在、彼此不重複', () => {
    const names = ['home', 'profile', 'exercise', 'setup', 'capture', 'upload', 'job', 'report', 'agentLog', 'agentLogHome', 'history', 'weekly', 'live', 'stream', 'exercises', 'preview', 'probe', 'settings']
    expect(Object.keys(PATHS).sort()).toEqual(names.sort())
    expect(new Set(Object.values(PATHS)).size).toBe(names.length)
  })
})
