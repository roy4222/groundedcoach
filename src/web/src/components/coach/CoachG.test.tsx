import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { CoachG } from './CoachG'
import { COACH_NAME } from './name'

// vitest 跑在 Node、沒有 DOM：用伺服器渲染看外型（動作在 motion.test.ts）。
describe('CoachG 外型（B v3 平面版）', () => {
  const html = renderToStaticMarkup(<CoachG say="今天練什麼？" />)
  it('圓球 #0f766e、萊姆綠頭帶 #a3e635＋閃電、兩條綁帶、兩隻膠囊眼睛，沒有漸層', () => {
    expect(html).toContain('fill="#0f766e"')
    expect(html).toContain('fill="#a3e635"')
    expect(html.match(/data-g="t[12]"/g)).toHaveLength(2)
    expect(html.match(/data-g="eye"/g)).toHaveLength(2)
    expect(html.match(/data-g="pill"/g)).toHaveLength(2)
    expect(html).not.toMatch(/Gradient/)
  })
  it('名字用同一個常數；對話框在頭上（先出現對話框，再出現頭像）', () => {
    expect(COACH_NAME).toBe('Coach G')
    expect(html).toContain(`aria-label="${COACH_NAME}"`)
    expect(html.indexOf('今天練什麼？')).toBeLessThan(html.indexOf('data-testid="coach-g"'))
  })
  it('沒有 say 就不畫對話框；showName=false 不寫名字', () => {
    const quiet = renderToStaticMarkup(<CoachG showName={false} />)
    expect(quiet).not.toContain('data-testid="coach-text"')
    expect(quiet.replace(`aria-label="${COACH_NAME}"`, '')).not.toContain(COACH_NAME)
  })
})
