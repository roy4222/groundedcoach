/**
 * 即時頁建議句的預錄語音（ROY-796）：做錯那一下，Coach G 念那條規則的建議句（cues.ts 的 live 句）。
 * - 檔案：`public/audio/cue/<lang>/<動作>.<規則>.mp3`，檔名由句子的 id（動作＋前端規則＋語言）決定。
 *   用 `scripts/gen-cue-voice.ts` 預先生成（和稱讚詞同一個 TTS），頁面上不即時呼叫 TTS。
 * - 只錄即時頁會講的：每個動作的前端規則（exercises.ts 的 checks）× 中英。句子一樣的（例：每個動作的「慢慢放」）只錄一次、複製成各自的檔名。
 * - 播放端（features/live/audio.ts）找得到檔就播，找不到（還沒錄）就不出聲，畫面照常。
 * 這個檔也給 node 腳本直接 import，所以用相對路徑＋副檔名，不用 `@/` 別名。
 */
import { EXERCISES } from '../live/exercises.ts'
import type { ExerciseId } from '../live/types.ts'
import { CUES, type Lang } from './cues.ts'

export const CUE_VOICE_DIR = '/audio/cue'
export const CUE_LANGS: readonly Lang[] = ['zh', 'en']

/** 語音的名字（也是 public/audio/cue 底下去掉 .mp3 的路徑）：`zh/bicep_curl.slow_lower`。 */
export const cueVoiceName = (exercise: string, rule: string, lang: Lang) => `${lang}/${exercise}.${rule}`
export const cueVoiceUrl = (exercise: string, rule: string, lang: Lang) => `${CUE_VOICE_DIR}/${cueVoiceName(exercise, rule, lang)}.mp3`

export type CueClip = { name: string; exercise: ExerciseId; rule: string; lang: Lang; text: string }

/** 即時頁每一句會念的建議句（照動作、規則、語言排）。cues.ts 查不到 live 句的規則不列（測試會擋）。 */
export function liveCueClips(langs: readonly Lang[] = CUE_LANGS): CueClip[] {
  const out: CueClip[] = []
  for (const exercise of Object.keys(EXERCISES) as ExerciseId[])
    for (const { id } of EXERCISES[exercise].checks) {
      const cue = CUES[exercise]?.[id]
      if (!cue) continue
      for (const lang of langs) out.push({ name: cueVoiceName(exercise, id, lang), exercise, rule: id, lang, text: cue.live[lang] })
    }
  return out
}

/** 這個動作在這個語言要先載入的語音網址（頁面打開就下載解碼，做錯當下直接播）。 */
export const liveCueUrls = (exercise: ExerciseId, lang: Lang) => EXERCISES[exercise].checks.map((c) => cueVoiceUrl(exercise, c.id, lang))
