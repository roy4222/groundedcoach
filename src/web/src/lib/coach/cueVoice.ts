/**
 * 即時頁建議句的預錄語音（ROY-796）：做錯那一下，Coach G 念那條規則的建議句（cues.ts 的 live 句）。
 * - 檔案：`public/audio/cue/<lang>/<動作>.<規則>.mp3`，檔名由句子的 id（動作＋前端規則＋語言）決定。
 *   用 `scripts/gen-cue-voice.ts` 預先生成（和稱讚詞同一個 TTS），頁面上不即時呼叫 TTS。
 * - 只錄即時頁會講的：每個動作的前端規則（exercises.ts 的 checks）× 中英。句子一樣的（例：每個動作的「慢慢放」）只錄一次、複製成各自的檔名。
 * - 播放端（features/live/audio.ts）找得到檔就播，找不到（還沒錄）就不出聲，畫面照常。
 * - 第 2 批（ROY-796 第 2 個 PR，C）：趨勢句（`trend.<key>.<gentle|firm>`，泡泡講的那句）、整組總結的不寫數字版本
 *   （`<動作>.set.<後端規則>`、`set.ok`）。做到一半的提醒（cues.ts 的 MID）和「為什麼」（WHY）只顯示、不錄；
 *   有傷病時加的「不舒服就停」也只顯示。
 * 這個檔也給 node 腳本直接 import，所以用相對路徑＋副檔名，不用 `@/` 別名。
 */
import { EXERCISES } from '../live/exercises.ts'
import type { ExerciseId } from '../live/types.ts'
import { CUES, SET_VOICE, TRENDS, type Lang } from './cues.ts'

export const CUE_VOICE_DIR = '/audio/cue'
export const CUE_LANGS: readonly Lang[] = ['zh', 'en']

/** 語音的名字（也是 public/audio/cue 底下去掉 .mp3 的路徑）：`zh/bicep_curl.slow_lower`。 */
export const cueVoiceName = (exercise: string, rule: string, lang: Lang) => `${lang}/${exercise}.${rule}`
export const cueVoiceUrl = (exercise: string, rule: string, lang: Lang) => `${CUE_VOICE_DIR}/${cueVoiceName(exercise, rule, lang)}.mp3`
/** 第 2 批用的通用名字：key 是語言底下那一段（例 `trend.faster.gentle`、`bicep_curl.set.trunk_swing`）。 */
export const clipName = (key: string, lang: Lang) => `${lang}/${key}`
export const clipUrl = (key: string, lang: Lang) => `${CUE_VOICE_DIR}/${clipName(key, lang)}.mp3`
export const trendClipKey = (key: string, tone: 'gentle' | 'firm') => `trend.${key}.${tone}`
export const setClipKey = (exercise: string, rule: string) => `${exercise}.set.${rule}`
export const SET_OK_KEY = 'set.ok'

export type CueClip = { name: string; lang: Lang; text: string; exercise?: ExerciseId; rule?: string }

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

/** 這個動作的後端規則（cues.ts 裡不是前端規則的那些，總結頁、整組總結用）。 */
const backendRules = (exercise: ExerciseId) => Object.keys(CUES[exercise] ?? {}).filter((id) => !EXERCISES[exercise].checks.some((c) => c.id === id))

/**
 * 第 2 批（ROY-796 C）：趨勢句（每種 × 溫和／直接 × 中英）、整組總結（每個動作的後端規則＋都過關 × 中英）。
 * 總結那句的文字＝SET_VOICE.top 套上後端規則的「要改時怎麼講」（cues.ts 的 fix），不寫數字。
 */
export function extraCueClips(langs: readonly Lang[] = CUE_LANGS): CueClip[] {
  const out: CueClip[] = []
  for (const [key, tones] of Object.entries(TRENDS))
    for (const tone of ['gentle', 'firm'] as const) for (const lang of langs) out.push({ name: clipName(trendClipKey(key, tone), lang), lang, text: tones[tone][lang] })
  for (const lang of langs) out.push({ name: clipName(SET_OK_KEY, lang), lang, text: SET_VOICE.ok[lang] })
  for (const exercise of Object.keys(EXERCISES) as ExerciseId[])
    for (const rule of backendRules(exercise))
      for (const lang of langs) out.push({ name: clipName(setClipKey(exercise, rule), lang), exercise, rule, lang, text: SET_VOICE.top[lang].replace('{fix}', CUES[exercise][rule].fix[lang]) })
  return out
}

/** 這個動作講得到的趨勢句 key（同 insights.ts 的 trendOf：深蹲的越做越快另一句、沒有借力的量就不講借力、單手也能做的不講左右）。 */
function trendKeys(exercise: ExerciseId): string[] {
  const cfg = EXERCISES[exercise]
  const swing = cfg.checks.some((c) => c.metric === 'upper_arm_swing' || c.metric === 'trunk_sway')
  return [cfg.eccFirst ? 'faster_squat' : 'faster', ...(swing ? ['swing'] : []), 'shrink', ...(cfg.bilateral ? ['uneven'] : [])]
}

/** 這個動作在這個語言第 2 批要先載入的網址（趨勢句、整組總結）。 */
export const extraCueUrls = (exercise: ExerciseId, lang: Lang) => [
  ...trendKeys(exercise).flatMap((key) => (['gentle', 'firm'] as const).map((tone) => clipUrl(trendClipKey(key, tone), lang))),
  clipUrl(SET_OK_KEY, lang),
  ...backendRules(exercise).map((rule) => clipUrl(setClipKey(exercise, rule), lang)),
]
