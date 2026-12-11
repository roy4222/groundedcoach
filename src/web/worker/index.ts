// WIP-BASE（ROY-678 本機暫用，rebase 時丟掉）：ROY-650 步驟 3 會正式把 /api/* 交給 mockFetch。
import { type ConceptModule, mockFetch } from '../../../contracts/mock/handler'

const modules: Record<string, ConceptModule> = Object.fromEntries(
  Object.entries(import.meta.glob<ConceptModule>('../../../contracts/src/*.ts', { eager: true }))
    .filter(([, mod]) => 'schemas' in mod)
    .map(([file, mod]) => [file.replace(/^.*\/(\w+)\.ts$/, '$1'), mod]),
)
const fixtures = import.meta.glob<unknown>('../../../contracts/fixtures/*/*.json', { eager: true, import: 'default' })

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
