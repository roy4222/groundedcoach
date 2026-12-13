import { defineStrings } from '@/lib/i18n'

/**
 * 總結那一段（summary.ts）的句型：固定 3 句（做得好 → 要改 → 鼓勵＋休息），教練口吻、字要簡單。
 * 不放秒數和角度：休息換成「幾分鐘」，數字只留在「進階」。{cue} 是 cues.ts 的那一句。
 */
export default defineStrings({
  en: {
    open_great: 'Great form.',
    open_good: 'Good set.',
    open_effort: 'Nice effort.',
    good: '{opener} {cue}.',
    goodNone: '{opener} You finished every rep.',
    goodFallback: 'Nice, steady reps',
    fix: 'Next time, {cue}.',
    fixFallback: 'keep every rep smooth and slow',
    fixFallbackNamed: 'keep every rep smooth and slow',
    challenge: 'Next step: try a little more weight.',
    unseen: "We couldn't see your form clearly.",
    unseenFix: 'Next time, step back so your whole body is in view.',
    rest: 'Rest {rest}, then go again!',
    restNone: 'Rest well, then go again!',
    min_half: 'half a minute',
    min_one: '1 minute',
    min_n: '{n} minutes',
    min_n_half: '{n}.5 minutes',
    goodFallbackNamed: 'Nice, steady reps',
  },
  zh: {
    open_great: '動作蠻標準的',
    open_good: '整體做得不錯',
    open_effort: '這組辛苦了',
    good: '{opener}，{cue}。',
    goodNone: '{opener}，每一下都有做完。',
    goodFallback: '動作很穩',
    fix: '不過{cue}。',
    fixFallback: '每一下再穩一點、慢一點',
    fixFallbackNamed: '「{name}」這項再注意一下',
    challenge: '下一步可以挑戰加一點重量，動作一樣保持穩定。',
    unseen: '這組鏡頭看不清楚動作，這次沒辦法打分數。',
    unseenFix: '下次把手機放遠一點，讓全身都入鏡。',
    rest: '下一組先休息 {rest}，加油！',
    restNone: '下一組前先好好休息，加油！',
    min_half: '半分鐘',
    min_one: '1 分鐘',
    min_n: '{n} 分鐘',
    min_n_half: '{n} 分半',
    goodFallbackNamed: '「{name}」這項做得很好',
  },
})
