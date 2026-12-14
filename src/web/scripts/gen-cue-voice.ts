/**
 * 即時頁建議句的語音（ROY-796）：做錯那一下，Coach G 念那條規則的建議句（src/lib/coach/cues.ts 的 live 句，例：「放下太快了，慢慢放、控制住」）。
 * 和稱讚語音（gen-praise-voice.ts）同一個做法：用 OpenRouter 的 google/gemini-3.1-flash-tts-preview 預先生成，
 * 轉成小 mp3 放進 src/web/public/audio/cue/<lang>/<動作>.<規則>.mp3（進 git）；頁面打開就先載入，不在頁面上即時呼叫 TTS。
 * 要錄哪些句子由 src/lib/coach/cueVoice.ts 決定：第 1 批 liveCueClips（每個動作的前端規則 × 中英），
 * 第 2 批 extraCueClips（ROY-796 第 2 個 PR：趨勢句、整組總結的不寫數字版本）。句子一樣的只錄一次，複製成各自的檔名；
 * 已經有檔的跳過（第 1 批錄好了，再跑只錄第 2 批）。
 *
 *   node src/web/scripts/gen-cue-voice.ts --dry-run                 只列要錄的句子、估計秒數和花費；不讀金鑰、不連網
 *   GC_ENV_FILE=<環境檔> node src/web/scripts/gen-cue-voice.ts        錄還沒有檔的句子
 *   GC_ENV_FILE=<環境檔> node src/web/scripts/gen-cue-voice.ts --force 全部重錄
 *   加 --max-usd=<美元> 改花費上限（預設 0.4：Boss 給語音的總上限 1 美元，第 1 批用了約 0.065）
 *
 * - 花費先估：每句的秒數照字數估（中文每秒 4 個字、英文每秒 14 個字元，再加 0.4 秒），
 *   語音大約每秒 25 token、每百萬輸出 token 20 美元（同 gen-praise-voice.ts）。估計超過上限就停下來（結束碼 3），一句都不錄。
 * - 金鑰：環境變數 OPENROUTER_API_KEY；沒有就從 GC_ENV_FILE 指的環境檔讀 `OPENROUTER_API_KEY=` 那一行。
 *   只放進 Authorization 標頭，不印、不寫進任何檔或 log。--dry-run 完全不讀。
 * - 要 ffmpeg：去掉頭尾的靜音、轉成單聲道 mp3。原始 wav 放 mkdtemp 的暫存目錄，結束就刪。
 * - 錄完印出實際句數、總秒數（原始 wav）和照實際秒數算的花費。
 * 結束碼：0 完成；1 呼叫或轉檔失敗；2 沒有金鑰或用法錯誤；3 估計花費超過上限。
 */
import { execFileSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { extraCueClips, liveCueClips, type CueClip } from '../src/lib/coach/cueVoice.ts'

const MODEL = 'google/gemini-3.1-flash-tts-preview'
const VOICE = 'Kore'
const ENDPOINT = 'https://openrouter.ai/api/v1/audio/speech'
const TOKENS_PER_SEC = 25
const USD_PER_M_TOKENS = 20
/** 方括號是語氣標記，不會念出來（同稱讚詞）：像教練在旁邊提醒，清楚、不兇。 */
const STYLE = '[encouraging, clear]'

const out = fileURLToPath(new URL('../public/audio/cue/', import.meta.url))

export type Plan = { text: string; lang: CueClip['lang']; files: string[]; estSec: number }

/** 估計一句念幾秒：中文照字數（每秒 4 字），英文照字元（每秒 14 個），再加 0.4 秒的頭尾。 */
export function estimateSec(text: string, lang: CueClip['lang']): number {
  const chars = lang === 'zh' ? [...text.replace(/[，。、！？\s]/g, '')].length / 4 : text.length / 14
  return chars + 0.4
}

export const usd = (sec: number) => (sec * TOKENS_PER_SEC * USD_PER_M_TOKENS) / 1e6

/** 句子一樣（同語言）的只錄一次：回每一句要錄的文字、要寫成哪些檔、估計秒數。force＝已經有檔的也重錄。 */
export function plan(clips: CueClip[], has: (file: string) => boolean, force: boolean): Plan[] {
  const byText = new Map<string, Plan>()
  for (const c of clips) {
    const file = `${c.name}.mp3`
    const k = `${c.lang}\n${c.text}`
    const p = byText.get(k) ?? { text: c.text, lang: c.lang, files: [], estSec: estimateSec(c.text, c.lang) }
    p.files.push(file)
    byText.set(k, p)
  }
  return [...byText.values()].filter((p) => force || p.files.some((f) => !has(f)))
}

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

async function main(args: string[]) {
  const known = (a: string) => a === '--dry-run' || a === '--force' || /^--max-usd=\d+(\.\d+)?$/.test(a)
  if (args.some((a) => !known(a))) {
    console.error('用法：node src/web/scripts/gen-cue-voice.ts [--dry-run] [--force] [--max-usd=0.4]')
    process.exit(2)
  }
  const dry = args.includes('--dry-run')
  const force = args.includes('--force')
  const maxUsd = Number(args.find((a) => a.startsWith('--max-usd='))?.split('=')[1] ?? 0.4)
  const clips = [...liveCueClips(), ...extraCueClips()]
  const todo = plan(clips, (f) => existsSync(join(out, f)), force)
  const estSec = todo.reduce((s, p) => s + p.estSec, 0)
  const files = todo.reduce((n, p) => n + p.files.length, 0)
  for (const p of todo) console.log(`${p.lang}  ~${p.estSec.toFixed(1)} s  ${p.text}  → ${p.files.join(', ')}`)
  console.log(`共 ${clips.length} 個檔（${new Set(clips.map((c) => `${c.lang}\n${c.text}`)).size} 句不同的話）；這次要錄 ${todo.length} 句、寫 ${files} 個檔`)
  console.log(`估計：語音 ${estSec.toFixed(1)} 秒 × ${TOKENS_PER_SEC} token/秒 × ${USD_PER_M_TOKENS} 美元/百萬 token ≈ ${usd(estSec).toFixed(4)} 美元（上限 ${maxUsd} 美元，不含輸入）`)
  if (!todo.length) return console.log('都已經有了（要重錄加 --force）')
  if (usd(estSec) > maxUsd) {
    console.error(`估計花費 ${usd(estSec).toFixed(4)} 美元超過上限 ${maxUsd} 美元：不錄`)
    process.exit(3)
  }
  if (dry) return console.log('--dry-run：沒有讀金鑰、沒有連網、沒有寫檔')

  const key = apiKey()
  const tmp = mkdtempSync(join(tmpdir(), 'gc-cue-'))
  let total = 0
  let done = 0
  try {
    for (const [i, p] of todo.entries()) {
      const res = await fetch(ENDPOINT, {
        method: 'POST',
        headers: { Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ model: MODEL, input: `${STYLE} ${p.text}`, voice: VOICE, response_format: 'wav' }),
      })
      if (!res.ok) {
        console.error(`${p.files[0]}: HTTP ${res.status} ${(await res.text()).slice(0, 300)}`)
        process.exitCode = 1
        return
      }
      const wav = join(tmp, `${i}.wav`)
      writeFileSync(wav, Buffer.from(await res.arrayBuffer()))
      const [first, ...rest] = p.files.map((f) => join(out, f))
      mkdirSync(dirname(first), { recursive: true })
      // 頭尾低於 -45 dB 的靜音去掉：做錯當下就要聽到，不要先空一段
      const trim = 'silenceremove=start_periods=1:start_threshold=-45dB,areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse'
      execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', '-i', wav, '-af', trim, '-ac', '1', '-ar', '44100', '-c:a', 'libmp3lame', '-b:a', '64k', first])
      for (const f of rest) {
        mkdirSync(dirname(f), { recursive: true })
        copyFileSync(first, f)
      }
      const sec = seconds(wav)
      total += sec
      done++
      console.log(`${p.files.join(', ')}  原始 ${sec.toFixed(2)} s → ${seconds(first).toFixed(2)} s, ${statSync(first).size} bytes`)
    }
    console.log(`錄了 ${done} 句、寫了 ${files} 個檔；語音共 ${total.toFixed(1)} 秒 ≈ ${usd(total).toFixed(4)} 美元（照實際秒數算，不含輸入）`)
  } finally {
    rmSync(tmp, { recursive: true, force: true })
  }
}

// 被 import（單元測試）時不跑
if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  await main(process.argv.slice(2)).catch((e: unknown) => {
    console.error(e instanceof Error ? e.message : String(e))
    process.exitCode = 1
  })
}
