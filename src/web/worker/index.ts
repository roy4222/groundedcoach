// WIP-BASE（ROY-643 暫用，PR 前丟掉）：C1c 的步驟 3 會把 /api/* 交給 mockFetch，這裡先照票面接上。
import { type ConceptModule, mockFetch } from '../../../contracts/mock/handler.ts'

const modules: Record<string, ConceptModule> = Object.fromEntries(
  Object.entries(import.meta.glob<ConceptModule>('../../../contracts/src/*.ts', { eager: true }))
    .filter(([, mod]) => 'schemas' in mod)
    .map(([file, mod]) => [file.replace(/^.*\/(\w+)\.ts$/, '$1'), mod]),
)
const fixtures = import.meta.glob<unknown>('../../../contracts/fixtures/**/*.json', { eager: true, import: 'default' })

export default {
  fetch(request) {
    const url = new URL(request.url)
    if (url.pathname.startsWith('/api/'))
      return mockFetch(request, {
        modules,
        loadFixture: (concept, file) => fixtures[`../../../contracts/fixtures/${concept}/${file}`],
      })
    return new Response(null, { status: 404 })
  },
} satisfies ExportedHandler<Env>
