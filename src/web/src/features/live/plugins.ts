/**
 * 即時畫面的三個外掛點共用的收集器：`transports/`、`cues/`、`overlays/` 底下每個檔預設匯出一個外掛，
 * 放進資料夾就自動載入，不用改任何表。格式錯或 id 重複直接丟錯（開頁就看得到）。
 */
export function collectPlugins<T extends { id: string }>(
  folder: string,
  modules: Record<string, unknown>,
  isValid: (value: unknown) => value is T,
): T[] {
  const seen = new Map<string, string>()
  return Object.keys(modules)
    .sort()
    .map((file) => {
      const plugin = modules[file]
      if (!isValid(plugin)) throw new Error(`${folder}/${file}：預設匯出的格式不對`)
      const other = seen.get(plugin.id)
      if (other) throw new Error(`${folder}：id ${plugin.id} 重複（${other}、${file}）`)
      seen.set(plugin.id, file)
      return plugin
    })
}

export function hasId(value: unknown): value is { id: string } {
  return typeof value === 'object' && value !== null && typeof (value as { id?: unknown }).id === 'string'
}
