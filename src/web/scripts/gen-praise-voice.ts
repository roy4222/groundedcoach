/**
 * 即時頁的英文稱讚語音（ROY-781）：做對一下就播，連續做對越多下越強（Good → Nice → Great → Perfect，src/lib/coach/cues.ts 的 praiseFor）。
 * 用 OpenRouter 的 google/gemini-3.1-flash-tts-preview 預先生成，轉成小 mp3 放進 src/web/public/audio/voice/（進 git）；
 * 頁面打開就先載入，不在頁面上即時呼叫 TTS。
 *
 *   GC_ENV_FILE=<環境檔> node src/web/scripts/gen-praise-voice.ts           已經有的檔跳過
 *   GC_ENV_FILE=<環境檔> node src/web/scripts/gen-praise-voice.ts --force   全部重做
 *
 * - 金鑰：環境變數 OPENROUTER_API_KEY；沒有就從 GC_ENV_FILE 指的環境檔讀 `OPENROUTER_API_KEY=` 那一行（同 groundedcoach.config）。
 *   只放進 Authorization 標頭，不印、不寫進任何檔。
 * - 要 ffmpeg：去掉頭尾的靜音、轉成單聲道 mp3。原始 wav 放 mkdtemp 的暫存目錄，結束就刪。
 * - 花費：模型每百萬輸出 token 20 美元，語音大約每秒 25 token；4 個詞加起來不到 5 秒，約 0.003 美元。
 * 結束碼：0 完成；1 呼叫或轉檔失敗；2 沒有金鑰或用法錯誤。
 */
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const MODEL = 'google/gemini-3.1-flash-tts-preview'
const VOICE = 'Kore'
const ENDPOINT = 'https://openrouter.ai/api/v1/audio/speech'
/** 檔名（cues.ts 的 PRAISE_TIERS 那 4 個字的小寫）→ 念的字（方括號是語氣標記，不會念出來）。只錄這 4 個字。 */
export const PRAISE: Record<string, string> = {
  good: '[excited] Good!',
  nice: '[excited] Nice!',
  great: '[very excited] Great!',
  perfect: '[very excited] Perfect!',
}

const out = fileURLToPath(new URL('../public/audio/voice/', import.meta.url))
const args = process.argv.slice(2)
if (args.some((a) => a !== '--force')) {
  console.error('用法：node src/web/scripts/gen-praise-voice.ts [--force]')
  process.exit(2)
}
const force = args.includes('--force')

/** 金鑰只回傳給呼叫端放進標頭；找不到就結束（訊息不含任何檔案內容）。 */
function apiKey(): string {
  const fromEnv = process.env.OPENROUTER_API_KEY?.trim()
  if (fromEnv) return fromEnv
  const file = process.env.GC_ENV_FILE || '.env'
  if (existsSync(file)) {
    for (const raw of readFileSync(file, 'utf8').split(/\r?\n/)) {
      const m = raw.match(/^\s*(?:export\s+)?OPENROUTER_API_KEY\s*=\s*(.*)$/)
      if (m) {
        const v = m[1].trim().replace(/^(['"])(.*)\1$/, '$2')
        if (v) return v
      }
    }
  }
  console.error('找不到 OPENROUTER_API_KEY：設環境變數，或用 GC_ENV_FILE 指到有這一行的環境檔')
  process.exit(2)
}

const seconds = (file: string) => Number(execFileSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', file]).toString().trim())

async function main() {
  mkdirSync(out, { recursive: true })
  const todo = Object.entries(PRAISE).filter(([name]) => force || !existsSync(join(out, `${name}.mp3`)))
  if (!todo.length) return console.log('都已經有了（要重做加 --force）')
  const key = apiKey()
  const tmp = mkdtempSync(join(tmpdir(), 'gc-praise-'))
  let total = 0
  try {
    for (const [name, input] of todo) {
      const res = await fetch(ENDPOINT, {
        method: 'POST',
        headers: { Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ model: MODEL, input, voice: VOICE, response_format: 'wav' }),
      })
      if (!res.ok) {
        console.error(`${name}: HTTP ${res.status} ${(await res.text()).slice(0, 300)}`)
        process.exitCode = 1
        return
      }
      const wav = join(tmp, `${name}.wav`)
      writeFileSync(wav, Buffer.from(await res.arrayBuffer()))
      const mp3 = join(out, `${name}.mp3`)
      // 頭尾低於 -45 dB 的靜音去掉：做對當下就要聽到，不要先空一段
      const trim = 'silenceremove=start_periods=1:start_threshold=-45dB,areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse'
      execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', '-i', wav, '-af', trim, '-ac', '1', '-ar', '44100', '-c:a', 'libmp3lame', '-b:a', '64k', mp3])
      const sec = seconds(wav)
      total += sec
      console.log(`${name}.mp3  ${input}  原始 ${sec.toFixed(2)} s → ${seconds(mp3).toFixed(2)} s, ${statSync(mp3).size} bytes, content-type ${res.headers.get('content-type')}`)
    }
    console.log(`估計花費：語音 ${total.toFixed(1)} 秒 × 25 token/秒 × 20 美元/百萬 token ≈ ${((total * 25 * 20) / 1e6).toFixed(4)} 美元（不含輸入）`)
  } finally {
    rmSync(tmp, { recursive: true, force: true })
  }
}

await main().catch((e: unknown) => {
  console.error(e instanceof Error ? e.message : String(e))
  process.exitCode = 1
})
