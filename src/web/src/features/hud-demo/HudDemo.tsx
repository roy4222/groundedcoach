import { useEffect, useState, type CSSProperties } from 'react'
import { AngleCurve, type CurveBand } from '@/components/hud/AngleCurve'
import { BigAngle, CheckList, Details, LiveReadout, NumberGrid, Panel, Phases, ScoreHeader, SectionTitle, StatCard } from '@/components/hud/blocks'
import { CoachColumn, type CoachLine } from '@/components/hud/CoachColumn'
import { RepStrip, type RepCard } from '@/components/hud/RepStrip'
import { Stage } from '@/components/hud/Stage'
import type { CurvePoint } from '@/components/hud/geometry'
import type { Bone, Keypoint, Marker } from '@/components/hud/skeleton'

// tokens.css 還沒有這些變數（T1a 加）：先在外層照 Spec 色碼表定義。
const VARS = {
  '--gc-stage': '#000000', '--gc-page': '#141724', '--gc-rail': '#0d0f16', '--gc-panel': '#22263a', '--gc-accent': '#38bdf8',
  '--gc-ok': '#a3e635', '--gc-fix': '#fb923c', '--gc-unknown': '#64748b', '--gc-wait': '#334155',
  '--gc-mark-1': '#facc15', '--gc-mark-2': '#c084fc', '--gc-mark-3': '#2dd4bf', '--gc-bone': '#5eead4', '--gc-bone-hi': '#fb923c',
  '--gc-font-num': "'Barlow Condensed', system-ui, sans-serif", color: '#f8fafc',
} as CSSProperties

// 側面彎舉的 MediaPipe 33 點（只填身體）；30 號可見度低、32 號在畫面外：兩個都不該畫出來。
const XY: Record<number, [number, number, number?]> = {
  11: [0.48, 0.3], 12: [0.53, 0.3], 13: [0.47, 0.46], 14: [0.55, 0.46], 15: [0.5, 0.33], 16: [0.57, 0.6], 17: [0.505, 0.31], 18: [0.575, 0.63],
  19: [0.51, 0.315], 20: [0.58, 0.625], 23: [0.49, 0.6], 24: [0.53, 0.6], 25: [0.49, 0.76], 26: [0.53, 0.76], 27: [0.49, 0.91], 28: [0.53, 0.91],
  29: [0.48, 0.93], 31: [0.52, 0.94], 30: [0.52, 0.93, 0.3], 32: [0.56, 1.05],
}
const POSE: (Keypoint | null)[] = Array.from({ length: 33 }, (_, i) => {
  const p = XY[i]
  return p ? { x: p[0], y: p[1], vis: p[2] ?? 0.9 } : null
})
const MARKERS: Marker[] = [{ n: 1, idx: 13 }, { n: 2, idx: 11 }, { n: 3, idx: 15 }]
const ARM: Bone[] = [[11, 13], [13, 15]]
const CURVE: CurvePoint[] = Array.from({ length: 400 }, (_, i) => ({ t: i / 20, v: i % 97 > 90 ? null : 110 + 50 * Math.cos((i / 20) * 2.6) }))
const BANDS: CurveBand[] = Array.from({ length: 8 }, (_, i) => ({ n: i + 1, a: i * 2.42 + 0.3, b: i * 2.42 + 2.2, tone: i === 3 ? 'fix' : 'ok' }))
const REPS: RepCard[] = Array.from({ length: 10 }, (_, i) => ({
  n: i + 1,
  value: i === 0 ? '—' : i % 3 ? 100 : 85,
  segs: i === 0 ? ['unknown', 'unknown', 'unknown', 'unknown'] : ['ok', i % 3 ? 'ok' : 'fix', 'ok', 'ok'],
  note: i === 0 ? '幅度不完整，沒算' : i % 3 ? undefined : '1 項要改：下放太快',
  dim: i === 0,
}))
const COACH: CoachLine[] = [
  { key: 'a', tone: 'fix', tag: '要改', text: '第 3、6、9 下放得太快，下放至少數到 2。', basis: '下放 0.5 s，門檻 ≥ 0.8 s（暫定）', verdict: 'verified' },
  { key: 'b', tone: 'info', tag: '小提醒', text: '上臂有點晃：10 下都有。', basis: '新手模式不列為要改', verdict: 'rewritten' },
  { key: 'c', tone: 'ok', tag: '做得好', text: '每一下都舉到頂。', basis: '肘 < 60°：9 / 9 下', verdict: 'verified' },
  { key: 'd', tone: 'info', tag: '下一組', text: '保持身體不動，休息 90 秒。', basis: '引用的檢查不能講', verdict: 'blocked' },
]

/** /dev/hud：每個 HUD 元件擺一次。播放頭每幀動，用來看曲線只重畫播放頭。 */
export default function HudDemo() {
  const [t, setT] = useState(0)
  const [rep, setRep] = useState(8)
  useEffect(() => {
    let raf = 0
    const tick = (ms: number) => {
      setT((ms / 1000) % 20)
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [])
  return (
    <div style={VARS} className="fixed inset-0 z-50 flex flex-col overflow-auto bg-(--gc-page) lg:flex-row lg:overflow-hidden" data-testid="hud-demo">
      <Stage points={POSE} mediaSize={{ w: 1280, h: 720 }} markers={MARKERS} highlight={ARM} className="aspect-video shrink-0 lg:aspect-auto lg:flex-1" />
      <Panel>
        <ScoreHeader title="Bicep curl" sub="啞鈴彎舉・第 2 組" score={82} unit="%" label="檢查通過率" />
        <CoachColumn lines={COACH} right="LLM 寫報告…" />
        <RepStrip reps={REPS} current={rep} onSelect={setRep} />
        <BigAngle value={72} label="手肘角度" phase="頂點" />
        <Phases names={['舉起', '頂點', '下放', '底部']} active="頂點" />
        <LiveReadout items={[{ n: 1, label: '手肘角度', value: '72°' }, { n: 2, label: '上臂晃動', value: null }, { n: 3, label: '角速度', value: '140°/s' }]} />
        <SectionTitle right="20 s">曲線</SectionTitle>
        <AngleCurve points={CURVE} bands={BANDS} t={t} t1={20} />
        <SectionTitle right="第 8 下">檢查</SectionTitle>
        <CheckList items={[{ key: 'top', label: '舉到頂', value: '48°', status: 'ok' }, { key: 'slow', label: '慢慢放', value: '0.5 s', status: 'fix', note: '門檻 ≥ 0.8 s' }, { key: 'arm', label: '上臂不晃', status: 'unknown' }, { key: 'body', label: '身體不晃', status: 'wait' }]} />
        <div className="mt-4 grid grid-cols-2 gap-2">
          <StatCard label="次數" value={10} note="計入 9 下" accent />
          <StatCard label="平均下放" value="0.9" unit="s" />
        </div>
        <Details>
          <NumberGrid items={[{ label: '幅度', value: '112°' }, { label: '舉起', value: '1.1 s' }, { label: '下放', value: '0.5 s' }, { label: '最快角速度', value: '260°/s' }]} />
        </Details>
      </Panel>
    </div>
  )
}
