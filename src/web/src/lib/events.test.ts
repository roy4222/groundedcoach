import { describe, expect, it, vi } from 'vitest'
import { emit, on } from './events'

describe('events', () => {
  it('on 收到 emit 的內容；取消後不再收到；別的事件不會收到', () => {
    const ended = vi.fn()
    const off = on('set_end', ended)
    const jobs = vi.fn()
    const offJobs = on('job_done', jobs)

    emit('set_end', { exercise: 'bicep_curl', reps: 8 })
    expect(ended).toHaveBeenCalledExactlyOnceWith({ exercise: 'bicep_curl', reps: 8 })
    expect(jobs).not.toHaveBeenCalled()

    off()
    emit('set_end', { exercise: 'bicep_curl', reps: 9 })
    expect(ended).toHaveBeenCalledTimes(1)
    offJobs()
  })

  it('一個訂閱者丟錯，其他訂閱者照樣收到', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
    const good = vi.fn()
    const offBad = on('job_done', () => {
      throw new Error('boom')
    })
    const offGood = on('job_done', good)
    emit('job_done', { jobId: 'j', state: 'done', sessionId: 's' })
    expect(good).toHaveBeenCalledOnce()
    expect(spy).toHaveBeenCalledOnce()
    offBad()
    offGood()
    spy.mockRestore()
  })
})
