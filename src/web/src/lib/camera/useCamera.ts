import { useCallback, useEffect, useRef, useState } from 'react'
import { cameraErrorKind, type CameraErrorKind } from './camera'

export type CameraStatus = 'idle' | 'starting' | 'ready' | 'error'

export type Camera = {
  status: CameraStatus
  stream: MediaStream | null
  /** status 是 error 時的原因 */
  error: CameraErrorKind | null
  /** 開相機（已開就重開）；權限被拒等錯誤寫進 error，不丟出來。 */
  start: () => Promise<void>
  /** 關相機（停掉每一軌，手機的相機燈會熄）。 */
  stop: () => void
}

function stopTracks(stream: MediaStream | null) {
  for (const track of stream?.getTracks() ?? []) track.stop()
}

/**
 * 開關相機與錯誤狀態。元件卸載時自動關相機。
 * 開到一半就 stop（或卸載、React 嚴格模式的重跑）時，晚到的串流直接關掉，不會留著相機燈。
 */
export function useCamera(constraints: MediaStreamConstraints): Camera {
  const [state, setState] = useState<Pick<Camera, 'status' | 'stream' | 'error'>>({
    status: 'idle',
    stream: null,
    error: null,
  })
  const streamRef = useRef<MediaStream | null>(null)
  const requestRef = useRef(0)
  const constraintsRef = useRef(constraints)
  useEffect(() => {
    constraintsRef.current = constraints
  }, [constraints])

  const stop = useCallback(() => {
    requestRef.current += 1
    stopTracks(streamRef.current)
    streamRef.current = null
    setState({ status: 'idle', stream: null, error: null })
  }, [])

  const start = useCallback(async () => {
    const request = ++requestRef.current
    stopTracks(streamRef.current)
    streamRef.current = null
    setState({ status: 'starting', stream: null, error: null })
    try {
      const media = globalThis.navigator?.mediaDevices
      if (typeof media?.getUserMedia !== 'function') throw new TypeError('getUserMedia is not available')
      const stream = await media.getUserMedia(constraintsRef.current)
      if (request !== requestRef.current) {
        stopTracks(stream)
        return
      }
      streamRef.current = stream
      setState({ status: 'ready', stream, error: null })
      // 相機被系統收回（iOS 切 App、別的 App 搶走）：轉成錯誤，畫面給「再試一次」，不留一個黑畫面
      for (const track of stream.getVideoTracks())
        track.addEventListener('ended', () => {
          if (request !== requestRef.current || streamRef.current !== stream) return
          stopTracks(stream)
          streamRef.current = null
          setState({ status: 'error', stream: null, error: 'busy' })
        })
    } catch (error) {
      if (request !== requestRef.current) return
      setState({ status: 'error', stream: null, error: cameraErrorKind(error) })
    }
  }, [])

  useEffect(
    () => () => {
      requestRef.current += 1
      stopTracks(streamRef.current)
      streamRef.current = null
    },
    [],
  )

  return { ...state, start, stop }
}
