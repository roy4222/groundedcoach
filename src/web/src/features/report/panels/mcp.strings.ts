import { defineStrings } from '@/lib/i18n'

/** 「細節」裡這次用到的 MCP（ROY-762）。namespace 名稱照原樣，不翻。 */
export default defineStrings({
  en: {
    mcpTitle: 'MCP servers used',
    mcpTotal: '{calls} calls',
    mcpNamespace: 'Namespace',
    mcpCalls: 'Calls',
    mcpFailed: 'Failed',
    mcpLoading: 'Loading MCP calls…',
    mcpUnavailable: "Couldn't load this job's MCP calls.",
    mcpLog: 'See the full pipeline log',
  },
  zh: {
    mcpTitle: '這次用到的 MCP',
    mcpTotal: '共 {calls} 次',
    mcpNamespace: 'MCP 服務',
    mcpCalls: '呼叫次數',
    mcpFailed: '失敗',
    mcpLoading: '讀取 MCP 呼叫中…',
    mcpUnavailable: '讀不到這次的 MCP 呼叫紀錄。',
    mcpLog: '看完整流程紀錄',
  },
})
