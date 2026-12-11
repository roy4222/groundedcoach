import type { ComponentType } from 'react'

/**
 * 即時畫面的三個外掛點共用的收集器：`transports/`、`cues/`、`overlays/` 底下每個檔是一個外掛，
 * 放進資料夾就自動載入，不用改任何表。格式錯或 id 重複直接丟錯（開頁就看得到）。
 * `toPlugin` 把模組轉成外掛；格式不對回 null。
 */
export function collectPlugins<T extends { id: string }>(
  folder: string,
  modules: Record<string, unknown>,
  toPlugin: (file: string, mod: unknown) => T | null,
): T[] {
  const seen = new Map<string, string>()
  return Object.keys(modules)
    .sort()
    .map((file) => {
      const plugin = toPlugin(file, modules[file])
      if (!plugin) throw new Error(`${folder}/${file}：匯出的格式不對`)
      const other = seen.get(plugin.id)
      if (other) throw new Error(`${folder}：id ${plugin.id} 重複（${other}、${file}）`)
      seen.set(plugin.id, file)
      return plugin
    })
}

/** `./text.tsx` → `text` */
export function fileId(file: string): string {
  return file.replace(/^.*\//, '').replace(/\.[^.]+$/, '')
}

/** 預設匯出元件的模組（cues、overlays）：取出元件；不是元件回 null。 */
export function defaultComponent<P>(mod: unknown): ComponentType<P> | null {
  const value = (mod as { default?: unknown } | null)?.default
  return typeof value === 'function' ? (value as ComponentType<P>) : null
}

/**
 * 頁面給 cues／overlays 的相機（ROY-655 加，選填）：
 * - `track()`：目前的相機影像軌（重開相機後是新的一條；沒開是 null）
 * - `video()`：顯示相機的 `<video>`（疊圖用它的實際大小換算 object-cover 後的座標）
 * - `restart()`：重開相機並接回這一組（跟切背景回來一樣，算一次重連）；沒在進行中就不做事
 */
export type LiveCamera = {
  track(): MediaStreamTrack | null
  video(): HTMLVideoElement | null
  restart(): Promise<void>
}
