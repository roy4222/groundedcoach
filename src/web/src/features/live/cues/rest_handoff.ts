import { useEffect, useRef } from 'react'
import { emit } from '@/lib/events'
import type { LiveSnapshot } from '../useLiveSession'
import type { CueProps } from './index'

/**
 * 交給休息倒數：後端說一組做完（`set_end`）時，發 D8a1 的 `set_end` 事件，D8a6 的休息倒數聽到就開始。
 * 按停止、斷線、這組不算都不發。每組最多發一次。回傳這次處理到第幾組。
 */
export function handOffRest(snapshot: LiveSnapshot, exercise: string, lastSetNo: number): number {
  if (snapshot.state !== 'ended' || snapshot.endReason !== 'set_end' || snapshot.setNo === lastSetNo) return lastSetNo
  emit('set_end', { exercise, reps: snapshot.count })
  return snapshot.setNo
}

export default function RestHandoff({ snapshot, exercise }: CueProps) {
  const lastSetNo = useRef(0)
  useEffect(() => {
    lastSetNo.current = handOffRest(snapshot, exercise, lastSetNo.current)
  }, [snapshot, exercise])
  return null
}
