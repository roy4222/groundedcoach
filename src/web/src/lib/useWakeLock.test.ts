import { describe, expect, it, vi } from 'vitest'
import { holdWakeLock, type WakeLockEnv } from './useWakeLock'

class FakeDoc extends EventTarget {
  visibilityState: DocumentVisibilityState = 'visible'
  setVisible(visible: boolean) {
    this.visibilityState = visible ? 'visible' : 'hidden'
    this.dispatchEvent(new Event('visibilitychange'))
  }
}

class FakeSentinel extends EventTarget {
  release = vi.fn(async () => {
    this.dispatchEvent(new Event('release'))
  })
}

function setup(request: () => Promise<FakeSentinel>) {
  const doc = new FakeDoc()
  const wakeLock = { request: vi.fn(request) }
  const env = { wakeLock, doc } as unknown as WakeLockEnv
  return { doc, wakeLock, env }
}

const flush = () => new Promise((r) => setTimeout(r, 0))

describe('holdWakeLock', () => {
  it('拿住螢幕鎖，放開時 release', async () => {
    const sentinel = new FakeSentinel()
    const { wakeLock, env } = setup(async () => sentinel)
    const release = holdWakeLock(env)
    await flush()
    expect(wakeLock.request).toHaveBeenCalledExactlyOnceWith('screen')
    release()
    await flush()
    expect(sentinel.release).toHaveBeenCalledOnce()
  })

  it('被拒不丟錯；回前景時重拿', async () => {
    const sentinel = new FakeSentinel()
    let deny = true
    const { doc, wakeLock, env } = setup(async () => {
      if (deny) throw Object.assign(new Error('denied'), { name: 'NotAllowedError' })
      return sentinel
    })
    const release = holdWakeLock(env)
    await flush()
    expect(wakeLock.request).toHaveBeenCalledTimes(1)

    deny = false
    doc.setVisible(false)
    doc.setVisible(true)
    await flush()
    expect(wakeLock.request).toHaveBeenCalledTimes(2)
    release()
    await flush()
    expect(sentinel.release).toHaveBeenCalledOnce()
  })

  it('被瀏覽器放掉（切到背景）後，回前景或點畫面時重拿；拿著時不重複拿', async () => {
    const sentinels: FakeSentinel[] = []
    const { doc, wakeLock, env } = setup(async () => {
      const s = new FakeSentinel()
      sentinels.push(s)
      return s
    })
    const release = holdWakeLock(env)
    await flush()
    doc.dispatchEvent(new Event('pointerdown'))
    await flush()
    expect(wakeLock.request).toHaveBeenCalledTimes(1)

    doc.setVisible(false)
    sentinels[0]!.dispatchEvent(new Event('release')) // 瀏覽器自己放掉
    doc.dispatchEvent(new Event('pointerdown'))
    await flush()
    expect(wakeLock.request).toHaveBeenCalledTimes(1) // 背景中不拿

    doc.setVisible(true)
    await flush()
    expect(wakeLock.request).toHaveBeenCalledTimes(2)
    release()
  })

  it('放開後才拿到的鎖直接放掉；不支援 Wake Lock 時什麼都不做', async () => {
    const sentinel = new FakeSentinel()
    let resolve!: (s: FakeSentinel) => void
    const { env } = setup(() => new Promise((r) => (resolve = r)))
    const release = holdWakeLock(env)
    release()
    resolve(sentinel)
    await flush()
    expect(sentinel.release).toHaveBeenCalledOnce()

    expect(() => holdWakeLock({ doc: new FakeDoc() as unknown as Document })()).not.toThrow()
  })
})
