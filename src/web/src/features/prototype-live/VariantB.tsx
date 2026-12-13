/** PROTOTYPE 版本 B「shadcn Dashboard」：照 ui.shadcn.com/examples/dashboard 的骨架：側邊欄＋頁首＋數字卡＋影片卡＋AI 卡＋圖表＋表格。 */
import {
  CircleHelp,
  Dumbbell,
  History,
  LayoutDashboard,
  PanelLeft,
  Pause,
  Play,
  Radio,
  Settings,
  ShieldCheck,
  TrendingDown,
  TrendingUp,
  Upload,
} from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { AngleChart, Stage } from './Stage'
import { MARKERS, fmt, liveText, type CheckStatus } from './engine'
import type { VariantProps } from './LivePrototype'

const NAV = [
  { group: '訓練', items: [[LayoutDashboard, '總覽'], [Radio, '即時訓練'], [Upload, '上傳分析']] },
  { group: '資料', items: [[History, '訓練紀錄'], [Dumbbell, '動作庫']] },
] as const

const STATUS: Record<CheckStatus, { label: string; cls: string }> = {
  ok: { label: '通過', cls: 'border-emerald-200 bg-emerald-50 text-emerald-700' },
  fix: { label: '要改', cls: 'border-orange-200 bg-orange-50 text-orange-700' },
  unknown: { label: '看不到', cls: 'border-slate-200 bg-slate-50 text-slate-600' },
  waiting: { label: '等待', cls: 'border-slate-200 bg-white text-slate-400' },
}

export default function VariantB({ an, live, player, source, sourcePicker, nav }: VariantProps) {
  const done = live?.done ?? []
  const last = done[done.length - 1]
  const prev = done[done.length - 2]
  const delta = last && prev ? last.score - prev.score : null
  const fixes = done.flatMap((r) => r.checks.filter((c) => c.status === 'fix'))
  const topFix = Object.entries(
    fixes.reduce<Record<string, number>>((a, c) => ({ ...a, [c.label]: (a[c.label] ?? 0) + 1 }), {}),
  ).sort((a, b) => b[1] - a[1])[0]
  const avgTempo = done.length ? done.reduce((a, r) => a + r.conSec + r.eccSec, 0) / done.length : null

  return (
    <div className="flex h-dvh w-full bg-sidebar font-sans text-foreground">
      {/* 側邊欄 */}
      <aside className="hidden w-64 shrink-0 flex-col p-2 md:flex">
        <div className="flex items-center gap-2 px-2 py-2">
          <div className="grid size-8 place-items-center rounded-lg bg-primary text-sm font-bold text-primary-foreground">GC</div>
          <div className="leading-tight">
            <div className="text-sm font-semibold">GroundedCoach</div>
            <div className="text-xs text-muted-foreground">有出處的 AI 健身教練</div>
          </div>
        </div>
        <Button className="mx-2 mt-3 justify-start gap-2" size="sm">
          <Radio className="size-4" /> 開始一組
        </Button>
        {NAV.map((g) => (
          <div key={g.group} className="mt-4">
            <div className="px-3 pb-1 text-xs font-medium text-muted-foreground">{g.group}</div>
            {g.items.map(([Icon, label]) => (
              <button
                key={label}
                type="button"
                onClick={() => nav(label)}
                className={`flex w-full items-center gap-2 rounded-md px-3 py-1.5 text-sm ${label === '即時訓練' ? 'bg-sidebar-accent font-medium text-sidebar-accent-foreground' : 'text-sidebar-foreground/80 hover:bg-sidebar-accent/60'}`}
              >
                <Icon className="size-4" /> {label}
              </button>
            ))}
          </div>
        ))}
        <div className="flex-1" />
        <button type="button" onClick={() => nav('設定')} className="flex items-center gap-2 rounded-md px-3 py-1.5 text-sm text-sidebar-foreground/80 hover:bg-sidebar-accent/60">
          <Settings className="size-4" /> 設定
        </button>
        <button type="button" onClick={() => nav('說明')} className="flex items-center gap-2 rounded-md px-3 py-1.5 text-sm text-sidebar-foreground/80 hover:bg-sidebar-accent/60">
          <CircleHelp className="size-4" /> 說明
        </button>
        <div className="mt-2 flex items-center gap-2 rounded-md p-2">
          <div className="grid size-8 place-items-center rounded-full bg-muted text-xs font-semibold">新</div>
          <div className="text-sm leading-tight">
            <div className="font-medium">示範：新手</div>
            <div className="text-xs text-muted-foreground">一週練 2 次 · 無傷痛</div>
          </div>
        </div>
      </aside>

      {/* 內容（shadcn 的 inset 卡片樣式） */}
      <div className="m-2 ml-0 flex min-w-0 flex-1 flex-col overflow-hidden rounded-xl border bg-background shadow-sm">
        <header className="flex h-12 shrink-0 items-center gap-2 border-b px-4">
          <PanelLeft className="size-4 text-muted-foreground" />
          <span className="mx-1 h-4 w-px bg-border" />
          <h1 className="text-base font-medium">即時訓練</h1>
          <span className="text-sm text-muted-foreground">· 啞鈴彎舉</span>
          <Badge variant="outline" className="ml-2 gap-1 border-red-200 text-red-600">
            <span className="size-1.5 animate-pulse rounded-full bg-red-500" /> LIVE · 模擬
          </Badge>
          <div className="ml-auto flex items-center gap-2">{sourcePicker('light')}</div>
        </header>

        <div className="flex-1 overflow-y-auto">
          <div className="flex flex-col gap-4 p-4 pb-24 lg:p-6">
            {/* 數字卡 */}
            <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
              <Card className="bg-gradient-to-t from-primary/5 to-card shadow-xs">
                <CardHeader>
                  <CardDescription>本組分數</CardDescription>
                  <CardTitle className="text-3xl font-semibold tabular-nums">{live?.setScore ?? '—'}</CardTitle>
                  <CardAction>
                    {delta != null && (
                      <Badge variant="outline" className="gap-1">
                        {delta >= 0 ? <TrendingUp className="size-3" /> : <TrendingDown className="size-3" />}
                        {delta >= 0 ? '+' : ''}
                        {delta}
                      </Badge>
                    )}
                  </CardAction>
                </CardHeader>
                <CardFooter className="flex-col items-start gap-1 text-sm">
                  <div className="font-medium">{last ? `上一下 ${last.score} 分` : '還沒做完第一下'}</div>
                  <div className="text-muted-foreground">每下滿分 100，5 項檢查</div>
                </CardFooter>
              </Card>
              <Card className="bg-gradient-to-t from-primary/5 to-card shadow-xs">
                <CardHeader>
                  <CardDescription>次數</CardDescription>
                  <CardTitle className="text-3xl font-semibold tabular-nums">
                    {done.length}
                    <span className="text-lg text-muted-foreground"> / {an?.reps.length ?? '—'}</span>
                  </CardTitle>
                  <CardAction>
                    <Badge variant="outline">{live?.phase ?? '—'}</Badge>
                  </CardAction>
                </CardHeader>
                <CardFooter className="flex-col items-start gap-1 text-sm">
                  <div className="font-medium">手肘 {fmt(live?.elbow, '°')}</div>
                  <div className="text-muted-foreground">從影片骨架即時算</div>
                </CardFooter>
              </Card>
              <Card className="bg-gradient-to-t from-primary/5 to-card shadow-xs">
                <CardHeader>
                  <CardDescription>平均一下</CardDescription>
                  <CardTitle className="text-3xl font-semibold tabular-nums">{fmt(avgTempo, ' s', 1)}</CardTitle>
                  <CardAction>
                    <Badge variant="outline">建議 2–3 s</Badge>
                  </CardAction>
                </CardHeader>
                <CardFooter className="flex-col items-start gap-1 text-sm">
                  <div className="font-medium">下放 {last ? `${last.eccSec.toFixed(1)} s` : '—'}</div>
                  <div className="text-muted-foreground">下放少於 0.8 秒算太快</div>
                </CardFooter>
              </Card>
              <Card className="bg-gradient-to-t from-primary/5 to-card shadow-xs">
                <CardHeader>
                  <CardDescription>最常要改</CardDescription>
                  <CardTitle className="text-2xl font-semibold">{topFix ? topFix[0] : '沒有'}</CardTitle>
                  <CardAction>{topFix && <Badge variant="outline" className="border-orange-200 text-orange-700">{topFix[1]} 次</Badge>}</CardAction>
                </CardHeader>
                <CardFooter className="flex-col items-start gap-1 text-sm">
                  <div className="font-medium">共 {fixes.length} 項要改</div>
                  <div className="text-muted-foreground">低嚴重度也列出來</div>
                </CardFooter>
              </Card>
            </div>

            {/* 影片＋AI */}
            <div className="grid gap-4 lg:grid-cols-3">
              <Card className="gap-3 overflow-hidden py-0 lg:col-span-2">
                <Stage videoRef={player.ref} an={an} live={live} source={source} fit="contain" className="aspect-video w-full" />
                <div className="flex items-center gap-3 px-4 pb-3">
                  {source !== 'camera' && (
                    <Button size="icon" variant="outline" className="size-8" onClick={player.toggle}>
                      {player.playing ? <Pause className="size-4" /> : <Play className="size-4" />}
                    </Button>
                  )}
                  <div className="flex flex-1 flex-wrap gap-x-4 gap-y-1 text-sm">
                    {MARKERS.map((m) => (
                      <span key={m.n} className="inline-flex items-center gap-1.5">
                        <span className="grid size-4 place-items-center rounded-full text-[10px] font-bold text-black" style={{ background: m.color }}>
                          {m.n}
                        </span>
                        <span className="text-muted-foreground">{m.label}</span>
                        <span className="font-medium tabular-nums">
                          {liveText(live, m.n)}
                        </span>
                      </span>
                    ))}
                  </div>
                  {player.camError && <span className="text-sm text-red-600">開不了鏡頭</span>}
                </div>
              </Card>
              <Card className="flex flex-col">
                <CardHeader>
                  <CardTitle>AI 教練</CardTitle>
                  <CardDescription>每做完一下就給一句；每句都對得到一條檢查</CardDescription>
                </CardHeader>
                <CardContent className="flex max-h-[420px] flex-1 flex-col gap-3 overflow-y-auto">
                  {(live?.advice ?? []).map((a, i) => (
                    <div key={a.rep} className={`rounded-lg border p-3 ${i === 0 ? 'bg-muted/40' : 'opacity-70'}`}>
                      <div className="mb-1 flex items-center gap-2 text-xs">
                        <Badge variant="outline" className={a.tone === 'fix' ? STATUS.fix.cls : STATUS.ok.cls}>
                          第 {a.rep} 下 · {a.tone === 'fix' ? '要改' : '很好'}
                        </Badge>
                        <span className="inline-flex items-center gap-1 text-muted-foreground">
                          <ShieldCheck className="size-3.5" /> 已查核
                        </span>
                      </div>
                      <p className="text-sm leading-relaxed">{a.text}</p>
                      <p className="mt-1 text-xs text-muted-foreground">{a.basis}</p>
                    </div>
                  ))}
                  {!live?.advice.length && <p className="text-sm text-muted-foreground">做完第一下就會出現建議。</p>}
                </CardContent>
              </Card>
            </div>

            {/* 圖表 */}
            <Card>
              <CardHeader>
                <CardTitle>手肘角度</CardTitle>
                <CardDescription>灰色帶是每一下；點圖可以跳到那個時間</CardDescription>
                <CardAction>
                  <span className="text-sm tabular-nums text-muted-foreground">
                    {player.t.toFixed(1)} / {an ? an.duration.toFixed(1) : '—'} s
                  </span>
                </CardAction>
              </CardHeader>
              <CardContent>
                {an && (
                  <AngleChart
                    an={an}
                    t={player.t}
                    onSeek={player.seek}
                    height={180}
                    stroke="oklch(0.205 0 0)"
                    fill="oklch(0.205 0 0 / .08)"
                    grid="oklch(0 0 0 / .08)"
                    band="oklch(0 0 0 / .035)"
                    label="oklch(0 0 0 / .45)"
                  />
                )}
              </CardContent>
            </Card>

            {/* 每一下 */}
            <Card>
              <CardHeader>
                <CardTitle>每一下</CardTitle>
                <CardDescription>點一列跳到那一下</CardDescription>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>#</TableHead>
                      <TableHead>分數</TableHead>
                      <TableHead>幅度</TableHead>
                      <TableHead>舉起</TableHead>
                      <TableHead>下放</TableHead>
                      <TableHead>上臂晃動</TableHead>
                      <TableHead>結果</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(an?.reps ?? []).map((r) => {
                      const isDone = done.length >= r.n
                      const isCur = live?.current?.n === r.n
                      const fix = r.checks.find((c) => c.status === 'fix')
                      const st: CheckStatus = !isDone ? 'waiting' : fix ? 'fix' : 'ok'
                      return (
                        <TableRow key={r.n} onClick={() => player.seek(r.tStart)} className={`cursor-pointer ${isCur ? 'bg-muted' : ''}`}>
                          <TableCell className="font-medium">{r.n}</TableCell>
                          <TableCell className="tabular-nums">{isDone ? r.score : '—'}</TableCell>
                          <TableCell className="tabular-nums">{isDone ? `${Math.round(r.minAngle)}°–${Math.round(r.maxAngle)}°` : '—'}</TableCell>
                          <TableCell className="tabular-nums">{isDone ? `${r.conSec.toFixed(1)} s` : '—'}</TableCell>
                          <TableCell className="tabular-nums">{isDone ? `${r.eccSec.toFixed(1)} s` : '—'}</TableCell>
                          <TableCell className="tabular-nums">{isDone ? fmt(r.swing, '°') : '—'}</TableCell>
                          <TableCell>
                            <Badge variant="outline" className={STATUS[st].cls}>
                              {isCur ? '進行中' : st === 'fix' ? fix!.label : STATUS[st].label}
                            </Badge>
                          </TableCell>
                        </TableRow>
                      )
                    })}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          </div>
        </div>
      </div>
    </div>
  )
}
