import { afterAll, describe, expect, it } from 'vitest'
import { collectPlugins, fileId } from './plugins'

// 外掛點：多放一個假的 transport、cue、overlay 檔，重新載入 index 就自動多一個（不改任何表）。
// vitest 跑在 Node；app 的 tsconfig 不含 Node 型別，所以用 getBuiltinModule 拿 fs（同 app/registry.test.ts）。
type Fs = {
  writeFileSync(path: URL, data: string): void
  rmSync(path: URL, opts: { force: true }): void
}
const fs = (globalThis as unknown as { process: { getBuiltinModule(id: 'node:fs'): Fs } }).process.getBuiltinModule(
  'node:fs',
)

const dummies = {
  transports: {
    file: new URL('./transports/zz_dummy.ts', import.meta.url),
    source:
      "export default { id: 'zz_dummy', label: { en: 'D', zh: 'D' }, priority: 99, isSupported: () => true, create: () => ({ start() {}, stop() {}, stats: () => null }) }\n",
  },
  cues: {
    file: new URL('./cues/zz_dummy.ts', import.meta.url),
    source: 'export default function Dummy() { return null }\n',
  },
  overlays: {
    file: new URL('./overlays/zz_dummy.tsx', import.meta.url),
    source: 'export const order = 999\nexport default function Dummy() { return null }\n',
  },
}

afterAll(() => {
  for (const d of Object.values(dummies)) fs.rmSync(d.file, { force: true })
})

/** 用不同的查詢字串重新載入 index：vite 會重新轉譯，import.meta.glob 重新掃資料夾。 */
let reloads = 0
async function load(kind: keyof typeof dummies): Promise<{ id: string }[]> {
  const mod = (await import(/* @vite-ignore */ `./${kind}/index.ts?reload=${++reloads}`)) as Record<string, { id: string }[]>
  return mod[kind]!
}

describe('即時外掛點自動載入', () => {
  it.each(Object.keys(dummies) as (keyof typeof dummies)[])('%s：多一個檔就多一個外掛，拿掉就少一個', async (kind) => {
    const before = await load(kind)
    expect(before.map((p) => p.id)).not.toContain('zz_dummy')

    fs.writeFileSync(dummies[kind].file, dummies[kind].source)
    const after = await load(kind)
    expect(after.map((p) => p.id)).toEqual([...before.map((p) => p.id), 'zz_dummy'])

    fs.rmSync(dummies[kind].file, { force: true })
    expect(await load(kind)).toHaveLength(before.length)
  })

  it('本票的外掛都在', async () => {
    expect((await load('transports')).map((p) => p.id)).toEqual(expect.arrayContaining(['fixture']))
    expect((await load('cues')).map((p) => p.id)).toEqual(expect.arrayContaining(['rest_handoff', 'text']))
    expect((await load('overlays')).map((p) => p.id)).toEqual(expect.arrayContaining(['hud']))
  })

  it('格式錯、id 重複：指出是哪個檔', () => {
    const byId = (file: string, mod: unknown) => ((mod as { ok?: boolean }).ok ? { id: fileId(file) } : null)
    expect(() => collectPlugins('cues', { './a.ts': { ok: false } }, byId)).toThrow('cues/./a.ts')
    expect(() => collectPlugins('cues', { './a.ts': { ok: true }, './a.tsx': { ok: true } }, byId)).toThrow(
      'id a 重複（./a.ts、./a.tsx）',
    )
  })
})
