// WIP-BASE（ROY-631 本機用）：ROY-650 步驟 3 會把 /api/* 接到 mockFetch；它合併後這個 commit 丟掉。
import { type ConceptModule, mockFetch } from '../../../contracts/mock/handler.ts'

const modules: Record<string, ConceptModule> = {}
for (const [file, mod] of Object.entries(import.meta.glob<ConceptModule>('../../../contracts/src/*.ts', { eager: true })))
  if (mod.schemas) modules[file.replace(/^.*\/|\.ts$/g, '')] = mod

const fixtures = import.meta.glob('../../../contracts/fixtures/**/*.json', { eager: true, import: 'default' })

const host = {
  modules,
  loadFixture: (concept: string, file: string) => structuredClone(fixtures[`../../../contracts/fixtures/${concept}/${file}`]),
}

export default {
  fetch(request) {
    const url = new URL(request.url)
    if (url.pathname.startsWith('/api/')) return mockFetch(request, host)
    return new Response(null, { status: 404 })
  },
} satisfies ExportedHandler<Env>
