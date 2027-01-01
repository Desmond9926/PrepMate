import { bearerToken } from './api'

export function streamRecording(chat: string, question: string, update: (s: string) => void) {
  const url = new URL('/v1/voice/stream', location.href)
  url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
  const socket = new WebSocket(url)
  const token = bearerToken()
  let queue: ArrayBuffer[] = []
  let block = new Int16Array(1600)
  let used = 0
  let ended = false
  let closed = false
  let resolve!: (ok: boolean) => void
  const result = new Promise<boolean>(done => { resolve = done })
  let timer = window.setTimeout(() => close(false), 7000)

  function close(ok: boolean, reason = '') {
    if (closed) return
    closed = true
    window.clearTimeout(timer)
    queue = []
    socket.close()
    if (!ok) update(reason + '实时识别中断，提交时将重新转写录音。')
    resolve(ok)
  }
  function send(data: ArrayBuffer) {
    if (closed) return
    if (socket.readyState === WebSocket.CONNECTING) queue.push(data)
    else if (socket.readyState === WebSocket.OPEN && socket.bufferedAmount < 512000)
      socket.send(data)
    else close(false)
  }
  const finishMessage = JSON.stringify({ type: 'finish' })
  socket.onopen = () => {
    if (closed) return
    if (!ended) window.clearTimeout(timer)
    socket.send(JSON.stringify({ token, chat_id: chat, question_id: question }))
    queue.forEach(send)
    queue = []
    if (ended && !closed) socket.send(finishMessage)
  }
  socket.onmessage = event => {
    if (closed) return
    const data = JSON.parse(event.data)
    if (data.type === 'partial') update(data.text)
    if (data.type === 'error') close(false, data.message || '')
    if (data.type === 'final' && ended && data.text) close(true)
  }
  socket.onerror = socket.onclose = () => close(false)
  return {
    append(chunk: Float32Array) {
      if (closed || ended) return
      for (const sample of chunk) {
        block[used++] = Math.round(Math.max(-1, Math.min(1, sample)) * 32767)
        if (used === block.length) {
          send(block.buffer)
          block = new Int16Array(1600)
          used = 0
        }
      }
    },
    finish() {
      if (!closed && !ended) {
        ended = true
        if (used) send(block.slice(0, used).buffer)
        if (socket.readyState === WebSocket.OPEN) socket.send(finishMessage)
        window.clearTimeout(timer)
        timer = window.setTimeout(() => close(false), 6500)
      }
      return result
    },
    cancel: () => close(false),
  }
}
