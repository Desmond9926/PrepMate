<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import workletUrl from './pcm-recorder.js?url&no-inline'
import { ElMessage } from 'element-plus'
import { Microphone } from '@element-plus/icons-vue'
import { streamRecording } from './realtimeAsr'

const props = defineProps<{ enabled: boolean; disabled: boolean; chat: string; question: string; realtime: boolean }>()
const emit = defineEmits<{
  setup: []
  busy: [busy: boolean]
  submit: [audio: Blob, chat: string, question: string]
}>()
const state = ref<'idle' | 'asking' | 'recording' | 'finishing'>('idle')
const caption = ref('')
let live: ReturnType<typeof streamRecording> | undefined
const seconds = ref(0)
const rate = 16000
const maxSamples = 300 * rate
const inputs = ref<MediaDeviceInfo[]>([])
const selected = ref(sessionStorage.getItem('prepmate-mic') || '')
const currentMic = ref('')
const level = ref(0)
const signal = ref(false)
const preview = ref('')
let clip: Blob | undefined
let peak = 0
let windowPeak = 0

async function listInputs() {
  if (!navigator.mediaDevices?.enumerateDevices) return
  try {
    const devices = await navigator.mediaDevices.enumerateDevices()
    inputs.value = devices.filter(d => d.kind === 'audioinput' && d.deviceId && d.deviceId !== 'default')
    if (inputs.value.length && !inputs.value.some(d => d.deviceId === selected.value)) {
      selected.value = ''
    }
  } catch {
    // 权限授予前某些浏览器只允许打开系统默认设备。
    inputs.value = []
  }
}

onMounted(() => {
  void listInputs()
  navigator.mediaDevices?.addEventListener('devicechange', listInputs)
})

function changeDevice() {
  sessionStorage.setItem('prepmate-mic', selected.value)
  discardPreview()
}

function discardPreview() {
  if (preview.value) URL.revokeObjectURL(preview.value)
  preview.value = ''
  clip = undefined
}

function submitClip() {
  if (!clip || props.disabled) return
  // 成功换题时组件卸载并释放录音；失败时同一题可直接回听或再次提交。
  if (!preview.value) preview.value = URL.createObjectURL(clip)
  emit('submit', clip, props.chat, props.question)
}
let context: AudioContext | undefined
let stream: MediaStream | undefined
let recorder: AudioWorkletNode | undefined
let timer: number | undefined
let disposed = false
let chunks: Float32Array[] = []
let samples = 0

// 直接封装小端 PCM，避免依赖浏览器对 WebM、Opus 等录音格式的解码支持。
function toWav(streamed: boolean) {
  const bytes = samples * 2
  const buffer = new ArrayBuffer(44 + bytes)
  const view = new DataView(buffer)
  function tag(offset: number, text: string) {
    for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i))
  }
  tag(0, 'RIFF')
  view.setUint32(4, 36 + bytes, true)
  tag(8, 'WAVEfmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, rate, true)
  view.setUint32(28, rate * 2, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  tag(36, 'data')
  view.setUint32(40, bytes, true)
  // 仅提升小音量，最大增益 64 倍，并为峰值保留余量。
  const gain = streamed ? 1 : Math.max(1, Math.min(64, 0.8 / peak))
  let offset = 44
  for (const chunk of chunks) {
    for (const sample of chunk) {
      const value = Math.max(-1, Math.min(1, sample * gain))
      view.setInt16(offset, Math.round(value * 32767), true)
      offset += 2
    }
  }
  return new Blob([buffer], { type: 'audio/wav' })
}

function stopMic() {
  window.clearInterval(timer)
  if (recorder) {
    recorder.port.close()
    recorder.disconnect()
    recorder = undefined
  }
  stream?.getTracks().forEach(track => track.stop())
  stream = undefined
  if (context) void context.close()
  context = undefined
}

function release() {
  stopMic()
  live?.cancel()
  live = undefined
  caption.value = ''
  chunks = []
  samples = peak = windowPeak = level.value = 0
  signal.value = false
  state.value = 'idle'
  emit('busy', false)
}

async function finish(action: 'cancel' | 'preview' | 'submit') {
  if (state.value !== 'recording') return
  try {
    if (action === 'cancel') return
    if (samples < rate / 4) {
      ElMessage.warning('录音太短，请至少说一句话再停止。')
      return
    }
    if (!peak) {
      ElMessage.warning('麦克风没有输入信号。请切换录音设备或解除静音。')
      return
    }
    state.value = 'finishing'
    stopMic()
    const streamed = live ? await live.finish() : false
    if (disposed) return
    clip = toWav(streamed)
    if (action === 'preview') preview.value = URL.createObjectURL(clip)
    else submitClip()
  } finally {
    release()
  }
}

async function start() {
  if (state.value !== 'idle' || props.disabled) return
  if (!props.enabled) return emit('setup')
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext || !window.AudioWorkletNode) {
    ElMessage.warning('当前浏览器不支持录音，请使用本机 Chrome 或 Edge。')
    return
  }
  discardPreview()
  window.speechSynthesis?.cancel()
  document.querySelectorAll('audio').forEach(audio => audio.pause())
  emit('busy', true)
  state.value = 'asking'
  try {
    const ctx = new AudioContext({ sampleRate: rate })
    context = ctx
    await Promise.all([ctx.resume(), ctx.audioWorklet.addModule(workletUrl)])
    if (disposed) return
    const mic = await navigator.mediaDevices.getUserMedia({
      audio: {
        deviceId: selected.value ? { exact: selected.value } : undefined,
        channelCount: 1, autoGainControl: true, echoCancellation: false, noiseSuppression: false,
      },
    })
    if (disposed) {
      mic.getTracks().forEach(track => track.stop())
      return
    }
    stream = mic
    currentMic.value = mic.getAudioTracks()[0].label || '默认麦克风'
    void listInputs()
    const node = new AudioWorkletNode(ctx, 'prepmate-pcm', {
      channelCount: 1, channelCountMode: 'explicit', outputChannelCount: [1],
    })
    recorder = node
    if (props.realtime) {
      try {
        live = streamRecording(props.chat, props.question, text => { caption.value = text })
      } catch {
        caption.value = '实时识别不可用，提交时将转写录音。'
      }
    }
    const interrupted = () => {
      if (recorder !== node) return
      release()
      ElMessage.warning('录音中断，本次未提交。请检查麦克风后重新录音。')
    }
    node.onprocessorerror = interrupted
    mic.getAudioTracks()[0].onended = interrupted
    node.port.onmessage = ({ data }: MessageEvent<Float32Array>) => {
      if (recorder !== node) return
      const chunk = data.subarray(0, maxSamples - samples)
      for (const sample of chunk) windowPeak = Math.max(windowPeak, Math.abs(sample))
      peak = Math.max(peak, windowPeak)
      chunks.push(chunk)
      live?.append(chunk)
      samples += chunk.length
      if (samples === maxSamples) finish('submit')
    }
    ctx.createMediaStreamSource(mic).connect(node).connect(ctx.destination)
    state.value = 'recording'
    seconds.value = 0
    const beginning = performance.now()
    timer = window.setInterval(() => {
      seconds.value = Math.floor((performance.now() - beginning) / 1000)
      level.value = Math.max(0, Math.min(100, (80 + 20 * Math.log10(windowPeak)) * 1.25))
      if (peak > 0.0001) signal.value = true
      windowPeak = 0
      if (seconds.value >= 300) finish('submit')
    }, 100)
  } catch (error) {
    if (disposed) return
    release()
    if (error instanceof DOMException && ['NotFoundError', 'OverconstrainedError'].includes(error.name)) {
      selected.value = ''
      sessionStorage.removeItem('prepmate-mic')
      void listInputs()
      ElMessage.warning('未找到所选麦克风，请重新选择录音设备。')
      return
    }
    const denied = error instanceof DOMException && error.name === 'NotAllowedError'
    ElMessage.warning(denied ? '请允许此页面使用麦克风。' : '无法开始录音，请检查麦克风或刷新页面重试。')
  }
}

onBeforeUnmount(() => {
  navigator.mediaDevices?.removeEventListener('devicechange', listInputs)
  discardPreview()
  disposed = true
  release()
})
</script>

<template>
  <div class="voice-input">
    <div v-if="caption" class="caption">{{ caption }}</div>
    <template v-if="state === 'recording'">
      <div class="monitor">
        <span :title="currentMic">{{ currentMic }}</span>
        <meter min="0" max="100" :value="level" aria-label="麦克风实时音量" />
        <strong v-if="seconds >= 2 && !signal">无明显输入，请检查静音或换麦克风</strong>
      </div>
      <button type="button" class="stop" @click="finish('submit')">■ 提交 {{ seconds }}s</button>
      <button type="button" @click="finish('preview')">停止并试听</button>
      <button type="button" @click="finish('cancel')">取消</button>
    </template>
    <span v-else-if="state === 'finishing'" role="status">正在确认转写结果…</span>
    <template v-else>
      <select v-if="enabled" v-model="selected" :disabled="disabled || state !== 'idle'"
        aria-label="选择麦克风" @change="changeDevice">
        <option value="">系统默认麦克风</option>
        <option v-for="(mic, index) in inputs" :key="mic.deviceId" :value="mic.deviceId">
          {{ mic.label || '麦克风 ' + (index + 1) }}
        </option>
      </select>
      <button type="button" :disabled="disabled || state === 'asking'" @click="start">
        <Microphone />{{ state === 'asking' ? '等待授权' : !enabled ? '设置语音' : preview ? '重录' : '录音' }}
      </button>
      <template v-if="preview && !disabled">
        <audio :src="preview" controls aria-label="本地试听录音" />
        <button type="button" :disabled="disabled" @click="submitClip">提交录音</button>
        <button type="button" @click="discardPreview">放弃</button>
      </template>
    </template>
  </div>
</template>

<style scoped>
.voice-input, .monitor, .voice-input button { display: flex; align-items: center; gap: 7px; }
.voice-input, .monitor { flex-wrap: wrap; font-size: 13px; color: #476059; }
.voice-input { margin-bottom: 10px; }
.caption { width: 100%; overflow-wrap: anywhere; line-height: 1.55; color: #206454; }
.voice-input button, select { color: #107561; background: #e9f6f1; padding: 6px 10px; border-radius: 14px; white-space: nowrap; font-size: 13px; }
select { max-width: min(300px, 60vw); border: 1px solid #cedbd6; text-overflow: ellipsis; }
.monitor { width: 100%; }
.monitor span { max-width: 60%; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.monitor meter { flex: 1; min-width: 64px; max-width: 180px; height: 16px; }
.monitor strong { color: #9b5013; font-weight: 500; }
audio { width: min(280px, 100%); height: 36px; }
.voice-input svg { width: 16px; height: 16px; }
.voice-input .stop { background: #ffefee; color: #ae3934; }
</style>
