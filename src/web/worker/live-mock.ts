/**
 * 即時 WebSocket 的 mock（`WS /api/live/ws`，訊息格式照 C1f 草案；mock 模式與 e2e 用，真後端在 Pi）。
 * - 連上就送 `hello`。
 * - 每收 FRAMES_PER_REP 張 JPEG（二進位、開頭是 FF D8）送一個 `rep_counted`；不是 JPEG 的算丟掉。
 * - 收到 `{"type":"ping"}` 回 `stats`（收到幾張、丟幾張），前端拿它當心跳。
 * Worker 原生支援 WebSocket（WebSocketPair），不用另起伺服器。
 */
export const FRAMES_PER_REP = 10

export function liveMock(request: Request): Response {
  if (request.headers.get('Upgrade')?.toLowerCase() !== 'websocket')
    return Response.json({ error: 'expected a websocket upgrade' }, { status: 426 })
  const exercise = new URL(request.url).searchParams.get('exercise') ?? 'bicep_curl'
  const { 0: client, 1: server } = new WebSocketPair()
  server.accept()

  let frames = 0
  let rejected = 0
  const send = (event: Record<string, unknown>) => server.send(JSON.stringify(event))
  send({ type: 'hello', live_id: `live_mock_${crypto.randomUUID().slice(0, 8)}`, exercise })

  const onMessage = async (data: string | ArrayBuffer | Blob) => {
    if (typeof data === 'string') {
      try {
        if ((JSON.parse(data) as { type?: unknown }).type === 'ping')
          send({ type: 'stats', frames_received: frames, frames_dropped: rejected })
      } catch {
        // 不是 JSON：不理
      }
      return
    }
    // 正式的 Workers 給 ArrayBuffer；本機 dev（miniflare）給 Blob
    const head = new Uint8Array(data instanceof Blob ? await data.slice(0, 2).arrayBuffer() : data.slice(0, 2))
    if (head[0] !== 0xff || head[1] !== 0xd8) {
      rejected += 1
      return
    }
    frames += 1
    if (frames % FRAMES_PER_REP === 0) send({ type: 'rep_counted', count: frames / FRAMES_PER_REP })
  }
  // 照收到的順序一則一則處理（讀 Blob 是非同步的）
  let queue = Promise.resolve()
  server.addEventListener('message', ({ data }) => {
    queue = queue.then(() => onMessage(data as string | ArrayBuffer | Blob)).catch(() => {}) // 一則出錯不影響後面的
  })

  return new Response(null, { status: 101, webSocket: client })
}
