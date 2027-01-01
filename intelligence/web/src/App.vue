<script setup lang="ts">
import { defineAsyncComponent, computed, nextTick, onMounted, onUnmounted, reactive, ref, watch, type Component } from 'vue'
import { ElMessage } from 'element-plus'
import {
  Top,
  EditPen,
  Paperclip,
  Close,
  ChatLineRound,
  Plus,
  FolderOpened,
  Setting,
  Collection,
  Delete,
  Microphone,
  TrendCharts,
  Document,
  Connection,
  List,
  Reading,
  DataLine,
  RefreshRight,
  User,
  Expand,
  Fold,
  Search,
  Notebook,
  Star,
} from '@element-plus/icons-vue'
import { api, message } from './api'
import { auth, logout, restoreSession } from './auth'
import type { Center, Conversation, ConversationDetail, Turn, Studio } from './conversation'
import ImportPanel from './ImportPanel.vue'
import ModelSettings from './ModelSettings.vue'
import VoiceReply from './VoiceReply.vue'
import VoiceInput from './VoiceInput.vue'
import VoiceSettings from './VoiceSettings.vue'
import LoginPanel from './LoginPanel.vue'
import EvidenceCard from './EvidenceCard.vue'
import Campus from './Campus.vue'
import Logo from './Logo.vue'
import IntelLibrary from './IntelLibrary.vue'

import type { Summary } from './growth/types'
const GrowthCenter = defineAsyncComponent(() => import('./growth/GrowthCenter.vue'))
const growthPage = ref('overview')
const recentReports = ref<Summary[]>([])
const growthRefresh = ref(0)
function openGrowth(page = 'overview') {
  growthPage.value = page
  switchCenter('growth')
}

interface Mode {
  id: Center
  name: string
  icon: Component
  title: string
  intro: string
  placeholder: string
  suggestions: [Component, string, string][]
  tip: string
}
const modes: Mode[] = [
  {
    id: 'intel',
    name: '信息情报中心',
    icon: Search,
    title: '今天想了解什么？',
    intro: '告诉我你的目标院校和问题，我会帮你查找招生通知，定位原文。',
    placeholder: '输入院校、院系或你想了解的推免政策…',
    suggestions: [
      [Document, '查招生政策', '我想查询推免招生政策'],
      [Connection, '对比往年变化', '帮我对比两届推免政策'],
      [List, '整理申请清单', '帮我整理申请材料清单'],
    ],
    tip: '请以院校官网发布的最新通知为准',
  },
  {
    id: 'interview',
    name: '智能面试训练中心',
    icon: Microphone,
    title: '今天想练习什么？',
    intro: '选择面试方向，用文字或语音作答。科研经历面试请先上传简历。',
    placeholder: '比如：开始专业素养面试，练习美赛中的团队协作…',
    suggestions: [
      [Reading, '科研经历', '开始科研经历面试'],
      [ChatLineRound, '英语面试', '用英语面试我'],
      [Notebook, '专业知识', '开始专业知识训练'],
      [Connection, '专业素养', '开始专业素养面试'],
    ],
    tip: '生成面试报告时会将作答和相关项目资料发送至已配置的模型',
  },
  {
    id: 'growth',
    name: '个人能力成长中心',
    icon: TrendCharts,
    title: '成长概览', intro: '', placeholder: '', suggestions: [], tip: '',
  },
]
const modeOf = (id: Center) => modes.find((m) => m.id === id)!
const center = ref<Center>('intel')
const mode = computed(() => modeOf(center.value))
function blank() {
  return { file: null as File | null, id: '', turns: [] as Turn[], input: '', interviewMode: '标准' as '标准' | '压力', pending: '', failed: '', error: '', online: true }
}
const rooms = reactive({ intel: blank(), interview: blank(), growth: blank() })
const room = computed(() => rooms[center.value])
const welcome = computed(() => !room.value.turns.length && !room.value.pending && !room.value.failed)
const history = ref<Conversation[]>([])
const studio = ref<Studio>({ drafts: [], done: [], model_enabled: false })
const voiceEnabled = ref(false)
const realtimeVoice = ref(false)
const micBusy = ref(false)
const submittingVoice = ref(false)
const voiceBusy = computed(() => micBusy.value || submittingVoice.value)
const preview = ref<Blob | null>(null)
function showPreview(blob: Blob | null) {
  preview.value = blob
  if (blob) scrollToLast()
}
const activeQuestion = computed(() => {
  const turns = room.value.turns
  const context = turns[turns.length - 1]?.reply.context
  return context?.stage === 'answer' ? context : undefined
})
const readAloud = ref(false)
function stopReading() { window.speechSynthesis?.cancel() }
function speakQuestion(text: string) {
  document.querySelectorAll('audio').forEach(audio => audio.pause())
  if (!window.speechSynthesis) return ElMessage.warning('浏览器不支持朗读')
  window.speechSynthesis.cancel()
  const speech = new SpeechSynthesisUtterance(text)
  speech.lang = /[一-龥]/.test(text) ? 'zh-CN' : 'en-US'
  speech.rate = 0.78
  window.speechSynthesis.speak(speech)
}
function playNext(turn: Turn) {
  if (readAloud.value && center.value === 'interview' && turn.reply.context?.stage === 'answer')
    speakQuestion(turn.reply.answer)
}
function acceptVoice(turn: Turn) {
  const current = rooms.interview
  if (current.id !== turn.chat_id) return
  current.failed = current.error = ''
  current.turns.push(turn)
  if (turn.reply.finished) growthRefresh.value++
  refreshHistory()
  scrollToLast(true)
  playNext(turn)
}
async function submitVoice(blob: Blob, chat: string, question: string) {
  const owner = currentUser.value?.id
  submittingVoice.value = true
  try {
    if (owner !== currentUser.value?.id || rooms.interview.id !== chat) return
    showPreview(blob)
    const form = new FormData()
    form.append('file', blob, 'answer.wav')
    form.append('chat_id', chat)
    form.append('question_id', question)
    const turn = await api<Turn>('/chat/voice', 'POST', form, AbortSignal.timeout(120_000))
    if (owner === currentUser.value?.id) acceptVoice(turn)
  } catch (e) {
    if (owner !== currentUser.value?.id) return
    const detail = message(e)
    if (/没听清|录音太短|没有音频信号/.test(detail))
      ElMessage.warning('录音音量不足。请切换麦克风，再点「停止并试听」检查录音。本题已保留。')
    else if (/语音转写|语音服务|没有识别/.test(detail))
      ElMessage.error(detail.includes('本题已保留') ? detail : detail + ' 本题已保留。')
    else ElMessage.error('语音提交未完成，请先从最近对话确认结果。' + detail)
  } finally {
    showPreview(null)
    submittingVoice.value = false
  }
}
watch([center, () => room.value.id], () => window.speechSynthesis?.cancel(), { flush: 'sync' })
const modelPanel = ref(false)
const voicePanel = ref(false)
const loginPanel = ref(false)
const currentUser = computed(() => auth.current?.user ?? null)
const archivePanel = ref(false)
const archiveItemId = ref<number>()
const panel = ref(false),
  loading = ref(false)
const narrow = window.matchMedia('(max-width: 900px)')
const sidebar = ref(!narrow.matches)
const input = ref<HTMLTextAreaElement>(),
  stream = ref<HTMLElement>()
const resizeSidebar = () => {
  sidebar.value = !narrow.matches
}
function closeMobile() {
  if (narrow.matches) sidebar.value = false
}
function resizeInput() {
  const el = input.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = Math.min(el.scrollHeight, 180) + 'px'
}
async function scrollToLast(start = false) {
  await nextTick()
  const el = stream.value
  if (!el) return
  const end = el.scrollHeight - el.clientHeight
  const last = el.querySelector<HTMLElement>('article:last-child')
  el.scrollTop = start && last ? Math.min(end, Math.max(0, last.offsetTop - 14)) : end
}
function focusEditor() {
  if (!narrow.matches) nextTick(() => input.value?.focus())
}
let opening: AbortController | undefined
function cancelOpening() {
  if (!opening) return
  opening.abort()
  opening = undefined
  loading.value = false
}
function switchCenter(id: Center) {
  cancelOpening()
  center.value = id
  closeMobile()
  scrollToLast(true)
}
function start(id: Center = center.value) {
  if (id === 'growth') return openGrowth()
  cancelOpening()
  if ((id === 'interview' && voiceBusy.value) || rooms[id].pending || loading.value) {
    ElMessage.info('请等本轮对话结束')
    return
  }
  rooms[id] = blank()
  switchCenter(id)
  focusEditor()
}
async function refreshHistory() {
  if (!currentUser.value) return
  try {
    const owner = currentUser.value?.id
    if (!owner) return
    const list = await api<Conversation[]>('/chats')
    if (owner === currentUser.value?.id) history.value = list.filter(c => c.center !== 'growth')
  } catch (e) {
    ElMessage.warning('对话记录加载失败：' + message(e))
  }
}
async function refreshStudio() {
  if (!currentUser.value) return
  try {
    studio.value = await api<Studio>('/studio')
  } catch (e) {
    ElMessage.warning('资料状态加载失败：' + message(e))
  }
}
async function refreshVoice() {
  if (!currentUser.value) return
  try {
    const settings = await api<{ enabled: boolean; provider: string }>('/voice/settings')
    voiceEnabled.value = settings.enabled
    realtimeVoice.value = settings.enabled && settings.provider === 'dashscope_realtime'
  } catch {
    voiceEnabled.value = false
    realtimeVoice.value = false
  }
}
async function openChat(c: Conversation) {
  cancelOpening()
  if (loading.value) return
  if (rooms[c.center].id === c.id) {
    switchCenter(c.center)
    return
  }
  if ((c.center === 'interview' && voiceBusy.value) || rooms[c.center].pending) {
    ElMessage.info('这个中心的上一条消息仍在处理')
    return
  }
  const ctrl = new AbortController()
  opening = ctrl
  loading.value = true
  try {
    const owner = currentUser.value?.id
    const detail = await api<ConversationDetail>('/chats/' + c.id, 'GET', undefined, ctrl.signal)
    if (ctrl.signal.aborted || owner !== currentUser.value?.id) return
    rooms[detail.center] = {
      ...blank(),
      id: detail.id,
      turns: detail.turns,
      online: rooms[c.center].online,
    }
    switchCenter(detail.center)
  } catch (e) {
    if (!ctrl.signal.aborted) {
      ElMessage.error(message(e))
      refreshHistory()
    }
  } finally {
    if (opening === ctrl) cancelOpening()
  }
}
async function remove(c: Conversation) {
  if (loading.value || rooms[c.center].pending) return
  const notice = c.center === 'interview' ? '删除这段对话？独立保存的面试场次、项目和报告仍会保留。' : '删除这段对话？此操作无法撤销。'
  if (!window.confirm(notice)) return
  loading.value = true
  try {
    await api('/chats/' + c.id, 'DELETE')
    if (rooms[c.center].id === c.id) rooms[c.center] = blank()
    history.value = history.value.filter((item) => item.id !== c.id)
  } catch (e) {
    ElMessage.error(message(e))
  } finally {
    loading.value = false
  }
}
function openStudio() {
  closeMobile()
  if (!currentUser.value) { loginPanel.value = true; return }
  panel.value = true
  refreshStudio()
}
function openModelSettings() {
  closeMobile()
  if (!currentUser.value) { loginPanel.value = true; return }
  modelPanel.value = true
}
function openVoiceSettings() {
  closeMobile()
  if (!currentUser.value) { loginPanel.value = true; return }
  voicePanel.value = true
}
function openLogin() {
  closeMobile()
  loginPanel.value = true
}
watch(() => currentUser.value?.id, () => {
  cancelOpening()
  modelPanel.value = voicePanel.value = voiceEnabled.value = false
  recentReports.value = []
  growthPage.value = 'overview'
  history.value = []
  for (const m of modes) rooms[m.id] = blank()
  studio.value = { drafts: [], done: [], model_enabled: false }
  archivePanel.value = false
  panel.value = false
})
function doLogout() {
  logout()
  refreshVoice()
  ElMessage.success('已退出登录')
}
function openArchive(itemId?: number) {
  if (!currentUser.value) { loginPanel.value = true; closeMobile(); return }
  archiveItemId.value = itemId
  archivePanel.value = true
  closeMobile()
}
async function toggleFavorite(turn: Turn) {
  if (!turn.intel_id) return
  try {
    const result = await api<{ favorite: boolean }>(
      `/intel/${turn.intel_id}/favorite?value=${!turn.favorite}`,
      'PUT',
    )
    turn.favorite = result.favorite
  } catch (e) {
    ElMessage.error(message(e))
  }
}
async function toggle(id: string) {
  const done = !studio.value.done.includes(id)
  try {
    await api('/checklist/' + encodeURIComponent(id) + '?done=' + done, 'PUT')
    studio.value.done = done ? [...studio.value.done, id] : studio.value.done.filter((v) => v !== id)
  } catch (e) {
    ElMessage.error(message(e))
  }
}
const picker = ref<HTMLInputElement>()
const canAttach = computed(() => {
  if (center.value === 'intel') return true
  const ctx = room.value.turns.at(-1)?.reply.context
  return !ctx?.round && (!ctx?.stage || ['material', 'review'].includes(ctx.stage))
})
const previewUrl = ref('')
watch(() => room.value.file, (file, _, onCleanup) => {
  previewUrl.value = ''
  if (!file || !/\.(png|jpe?g|webp)$/i.test(file.name)) return
  const url = URL.createObjectURL(file)
  previewUrl.value = url
  onCleanup(() => URL.revokeObjectURL(url))
})
function pasteAttachment(event: ClipboardEvent) {
  const data = event.clipboardData
  if (!data || event.defaultPrevented || !currentUser.value || center.value === 'growth' ||
    panel.value || archivePanel.value || loginPanel.value || modelPanel.value || voicePanel.value) return
  if (event.target instanceof HTMLElement && event.target !== input.value &&
    event.target.closest('input,textarea,[contenteditable=true],[role=dialog]')) return
  const files = data.files.length ? Array.from(data.files) : Array.from(data.items || [])
    .filter(item => item.kind === 'file').map(item => item.getAsFile()).filter((f): f is File => !!f)
  if (!files.length) return
  event.preventDefault()
  selectFile(files)
}
function selectFile(files?: FileList | File[] | null) {
  if (!files?.length) return
  if (room.value.pending || loading.value) return ElMessage.info('请等待当前请求完成后再添加附件')
  if (!canAttach.value) return ElMessage.info('请在开始面试或补充科研材料时添加附件')
  let f = files[0]
  const ext = { 'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp' }[f.type]
  if (ext && !/\.(png|jpe?g|webp)$/i.test(f.name)) {
    f = new File([f], `剪贴板图片.${ext}`, { type: f.type })
  }
  if (files.length !== 1) return ElMessage.warning('每次请选择一个附件')
  if (!/\.(pdf|docx|pptx|txt|png|jpe?g|webp)$/i.test(f.name)) return ElMessage.warning('支持 PNG、JPG、WebP、文字 PDF、DOCX、PPTX 和 UTF-8 TXT')
  if (!f.size || f.size > 8 * 1024 * 1024) return ElMessage.warning('请选择非空且不超过 8 MB 的文件')
  room.value.file = f
  room.value.error = room.value.failed = ''
  focusEditor()
}
function pickFile() {
  if (!picker.value) return
  selectFile(picker.value.files)
  picker.value.value = ''
}
function removeFile() {
  const current = room.value
  current.file = null
  if (current.failed && !current.input) current.input = current.failed
  current.failed = current.error = ''
}
async function send(text = room.value.input) {
  const current = room.value,
    target = center.value,
    file = current.file,
    question = text.trim() || (file ? (target === 'intel' ? '请概括附件要点' : '根据附件开始科研面试') : '')
  if (voiceBusy.value || question.length > 2000 || !question || current.pending || loading.value) return
  const selectedMode = target === "interview" ? current.interviewMode : undefined
  current.pending = question
  current.failed = current.error = ''
  if (text === current.input) current.input = ''
  scrollToLast()
  try {
    let turn: Turn
    const deadline = AbortSignal.timeout(120_000)
    if (file) {
      const form = new FormData()
      form.append('file', file)
      form.append('message', question)
      form.append('center', target)
      if (selectedMode) form.append('interview_mode', selectedMode)
      if (current.id) form.append('chat_id', current.id)
      turn = await api<Turn>('/chat/attachment', 'POST', form, deadline)
      if (target === 'interview') current.file = null
    } else turn = await api<Turn>('/chat', 'POST', {
      center: target,
      chat_id: current.id || null,
      message: question,
      online: target === 'intel' && current.online,
      interview_mode: selectedMode,
    }, deadline)
    if (current !== rooms[target]) return
    current.id = turn.chat_id
    current.turns.push(turn)
    if (current === room.value) playNext(turn)
    if (target === 'interview' && turn.reply.finished) {
      growthPage.value = 'overview'
      growthRefresh.value++
    }
    refreshHistory()
  } catch (e) {
    current.failed = question
    current.error = e instanceof DOMException && e.name === "TimeoutError"
      ? "等待响应超时，请从最近对话确认结果，或重试。" : message(e)
  } finally {
    current.pending = ''
    if (current === room.value) {
      scrollToLast(true)
      focusEditor()
    }
  }
}
function onEnter(e: KeyboardEvent) {
  if (e.shiftKey || e.isComposing || e.keyCode === 229) return
  e.preventDefault()
  send()
}
const date = (iso: string) =>
  new Date(iso).toLocaleString('zh-CN', {
    year: 'numeric',
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
watch(
  () => [room.value.input, center.value, welcome.value],
  () => nextTick(resizeInput),
)
watch(
  mode,
  (m) => {
    document.title = `${m.name} · PrepMate`
  },
  { immediate: true },
)
onMounted(() => {
  window.addEventListener('paste', pasteAttachment)
  // 全部功能强制登录：先恢复登录态，再加载个人数据；未登录直接弹出登录/注册面板。
  restoreSession().then(() => {
    if (!currentUser.value) {
      loginPanel.value = true
    } else {
      refreshHistory()
      refreshStudio()
    }
    refreshVoice()
  })
  resizeInput()
  narrow.addEventListener('change', resizeSidebar)
})
function onAuthChanged() {
  refreshVoice()
  if (currentUser.value) {
    refreshHistory()
    refreshStudio()
  }
}
onUnmounted(() => {
  window.speechSynthesis?.cancel()
  narrow.removeEventListener('change', resizeSidebar)
  window.removeEventListener('paste', pasteAttachment)
})
</script>

<template>
  <div class="shell" @keydown.esc="closeMobile">
    <button v-if="sidebar" class="shade" @click="closeMobile" aria-label="收起侧栏"></button>
    <aside v-if="sidebar" class="sidebar">
      <div class="brand-row">
        <div class="brand"><Logo />PrepMate</div>
        <button class="icon-button" title="收起侧栏" aria-label="收起侧栏" @click="sidebar = false">
          <Fold />
        </button>
      </div>
      <template v-if="center === 'growth' && currentUser">
        <button class="new-chat" @click="start('interview')"><Plus />开始新面试</button>
        <div class="recent">个人成长</div>
        <div class="history-line" :class="{selected:growthPage === 'overview'}"><button class="past" @click="openGrowth()"><DataLine />成长概览</button></div>
        <div class="history-line" :class="{selected:growthPage === 'reports'}"><button class="past" @click="openGrowth('reports')"><Document />面试报告</button></div>
        <div class="recent">最近面试</div>
        <div class="history">
          <div v-if="!recentReports.length" class="no-history">暂无已完成的面试</div>
          <div v-for="r in recentReports" :key="r.public_id" class="history-line" :class="{selected:growthPage === r.public_id}">
            <button class="past" @click="openGrowth(r.public_id)"><Reading /><span>{{r.module}} · {{new Date(r.completed_at).toLocaleDateString('zh-CN')}}</span></button>
          </div>
        </div>
      </template>
      <template v-else>
      <button class="new-chat" @click="start()"><Plus />新对话</button>
      <button class="manage archive-entry" @click="openArchive()">
        <Collection />我的情报库<span>已归档内容</span>
      </button>
      <div class="recent"><span>最近对话</span><span v-if="loading" role="status">加载中…</span></div>
      <div class="history">
        <div v-if="!history.length" class="no-history"><ChatLineRound />暂无对话记录</div>
        <div v-for="c in history" :key="c.id" :class="['history-line', { selected: c.id === room.id }]">
          <button
            class="past"
            :title="`${modeOf(c.center).name} · ${date(c.updated)}\n${c.title}`"
            @click="openChat(c)"
          >
            <component :is="modeOf(c.center).icon" /><span>{{ c.title }}</span>
          </button>
          <button
            class="delete icon-button"
            :aria-label="`删除对话 ${c.title}`"
            title="删除对话"
            @click="remove(c)"
          >
            <Delete />
          </button>
        </div>
      </div>
      </template>
      <div class="side-foot">
        <button class="manage" @click="openStudio">
          <FolderOpened />资料管理<span v-if="studio.drafts.length"
            >{{ studio.drafts.length }} 待审核</span
          >
        </button>
        <button class="manage" @click="openModelSettings" aria-haspopup="dialog">
          <Setting />模型设置
          <span :class="{ inactive: !studio.model_enabled }">
            {{ studio.model_enabled ? '已配置' : '未配置' }}
          </span>
        </button>
        <button class="manage" @click="openVoiceSettings" aria-haspopup="dialog">
          <Microphone />语音设置
          <span :class="{ inactive: !voiceEnabled }">
            {{ voiceEnabled ? '已配置' : '未配置' }}
          </span>
        </button>
        <button v-if="!currentUser" class="manage" @click="openLogin" aria-haspopup="dialog">
          <User />登录 / 注册
        </button>
        <button v-else class="manage" @click="doLogout" aria-haspopup="dialog">
          <User />退出登录
        </button>
        <div class="profile">
          <span class="profile-icon"><User /></span>
          <span v-if="currentUser">{{ currentUser.username }}<small>已登录 · 语音与训练记录按账号保存</small></span>
          <span v-else>未登录<small>登录后使用全部功能</small></span>
        </div>
      </div>
    </aside>
    <main v-if="currentUser">
      <header class="top">
        <button
          v-if="!sidebar"
          class="icon-button expand"
          title="展开侧栏"
          aria-label="展开侧栏"
          @click="sidebar = true"
        >
          <Expand />
        </button>
        <div class="mobile-brand"><Logo />PrepMate</div>
        <nav aria-label="功能中心">
          <button
            v-for="m in modes"
            :key="m.id"
            :class="{ active: m.id === center }"
            :aria-current="m.id === center ? 'page' : undefined"
            @click="m.id === 'growth' ? openGrowth() : switchCenter(m.id)"
          >
            <component :is="m.icon" />{{ m.name }}<i v-if="rooms[m.id].pending"></i>
          </button>
        </nav>
        <div v-if="center !== 'growth'" class="top-actions">
          <button
            class="icon-button"
            title="我的情报库"
            aria-label="打开我的情报库"
            @click="openArchive()"
          ><Collection /></button>
          <button
            v-if="!sidebar"
            class="icon-button"
            title="新对话"
            aria-label="新对话"
            @click="start()"
          ><EditPen /></button>
        </div>
      </header>
      <GrowthCenter v-if="center === 'growth'" :key="currentUser.id" v-model:page="growthPage"
        :refresh="growthRefresh" :configured="studio.model_enabled" @recent="recentReports = $event"
        @train="start('interview')" @settings="openModelSettings" />
      <section v-else :class="['stage', { welcome }]">
        <div v-if="welcome" class="hero">
          <Campus />
          <h1>{{ mode.title }}</h1>
          <p>{{ mode.intro }}</p>
          <p v-if="center === 'interview' && !studio.model_enabled">可直接开始面试。配置文本模型后可生成面试报告。</p>
        </div>
        <div v-else class="stream" ref="stream" role="log" aria-label="对话内容" aria-live="polite">
          <div class="thread measure">
            <article v-for="(turn, i) in room.turns" :key="turn.id">
              <div class="question" v-if="turn.reply.voice"><VoiceReply :clip="turn.reply.voice" /></div>
              <div class="question" v-else><span v-if="turn.reply.attachment" class="sent-file"><Paperclip />{{ turn.reply.attachment }}</span>{{ turn.message }}</div>
              <div class="response">
                <Logo />
                <div class="content">
                  <div class="sender">
                    PrepMate
                    <button
                      v-if="turn.intel_id"
                      class="archive-action"
                      :class="{ saved: turn.favorite }"
                      :title="turn.favorite ? '已收藏，点击取消收藏' : '已归档，点击收藏'"
                      :aria-label="turn.favorite ? '取消收藏情报' : '收藏情报'"
                      @click="toggleFavorite(turn)"
                    ><Star />{{ turn.favorite ? '已收藏' : '收藏' }}</button>
                    <button
                      v-if="turn.intel_id"
                      class="archive-action"
                      title="在我的情报库查看"
                      @click="openArchive(turn.intel_id!)"
                    >查看归档</button>
                    <span v-if="turn.reply.answer_mode === 'model'" class="model-mark">模型辅助</span>
                    <span v-if="center === 'interview' && turn.reply.answer_mode === 'rules'" class="model-mark">本地规则 · 未调用模型</span>
                    <time :datetime="turn.created">{{ turn.reply.status ? '查询于 ' : '' }}{{ date(turn.created) }}</time>
                  </div>
                  <details v-if="!turn.reply.voice && turn.reply.feedback" class="feedback">
                    <summary>上一题 · AI 点评</summary>
                    <p class="answer">{{ turn.reply.feedback }}</p>
                  </details>
                  <h2 v-if="turn.reply.heading">{{ turn.reply.heading }}</h2>
                  <p class="answer">{{ turn.reply.answer }}</p>
                  <div class="sources" v-if="turn.reply.results.length">
                    <div class="source-label">
                      <Collection />参考来源 · {{ turn.reply.results.length }}
                    </div>
                    <EvidenceCard
                      v-for="(item, idx) in turn.reply.results"
                      :key="idx"
                      :item="item"
                      :index="idx"
                      :done="studio.done.includes(item.source_id || '')"
                      @toggle="toggle"
                    />
                  </div>
                  <div
                    class="actions"
                    v-if="i === room.turns.length - 1 && !room.pending && !room.failed"
                  >
                    <button v-if="center === 'interview' && ['material', 'review'].includes(turn.reply.context?.stage || '') && !room.file" @click="picker?.click()">
                      <Paperclip />{{ turn.reply.context?.stage === 'review' ? '重新上传简历' : '上传简历' }}
                    </button>
                    <button v-for="s in turn.reply.actions" :key="s" :disabled="center === 'interview' && !!room.file" @click="send(s)">{{ s }}</button>
                    <button v-if="turn.reply.train" @click="start('interview')">
                      <Microphone />开始新的面试
                    </button>
                    <button v-if="turn.reply.finished" @click="openGrowth(turn.reply.context?.completed_session || 'overview')">
                      <TrendCharts />查看面试报告
                    </button>
                    <button
                      v-if="turn.reply.status && room.online"
                      title="按上一轮识别的院校、年度和问题重新查询"
                      @click="send('重新检索刚才的问题')"
                    >
                      <RefreshRight />重新检索
                    </button>
                  </div>
                </div>
              </div>
            </article>
            <article v-if="preview && center === 'interview'">
              <div class="question"><VoiceReply :clip="{id:'', blob:preview, duration:(preview.size-44)/32000}" /></div>
              <div class="pending"><Logo />正在听取回答，准备下一题…</div>
            </article>
            <article v-if="room.pending || room.failed">
              <div class="question">{{ room.pending || room.failed }}</div>
              <div v-if="room.pending" class="pending">
                <Logo />{{ room.file ? '正在分析附件' : center === 'intel' && room.online ? '正在查找相关资料' : center === 'interview' ? '正在处理面试，请稍候' : '正在整理回复'
                }}<span class="dots"><i></i><i></i><i></i></span>
              </div>
              <div v-else role="alert" class="failure">
                发送失败：{{ room.error
                }}<button @click="send(room.failed)"><RefreshRight />重试</button>
              </div>
            </article>
          </div>
        </div>
        <div class="compose measure">
          <div v-if="center === 'interview'" class="speech-tools">
            <label><input type="checkbox" :disabled="voiceBusy" v-model="readAloud" @change="readAloud ? activeQuestion && speakQuestion(room.turns[room.turns.length-1].reply.answer) : stopReading()" /> 自动读题</label>
            <button v-if="activeQuestion && !voiceBusy" type="button" @click="speakQuestion(room.turns[room.turns.length-1].reply.answer)">重听问题</button>
            <span>{{ voiceBusy ? '录音或分析中，请稍候' : activeQuestion ? (realtimeVoice ? '录音时将音频发送到百炼实时转写，提交后计入面试' : '试听仅在本机播放，提交后才转写') : '开始面试后可录音作答' }}</span>
          </div>
          <form class="composer" @submit.prevent="send()" @dragover.prevent @drop.prevent="selectFile($event.dataTransfer?.files)">
            <div v-if="room.file" class="file-preview">
              <img v-if="previewUrl" :src="previewUrl" alt="待发送图片预览" />
              <Document v-else />
              <div><strong>{{ room.file.name }}</strong>
                <small>{{ Math.ceil(room.file.size / 1024) }} KB · {{ center === 'intel' ? '仅分析附件，后续提问将继续携带，移除后恢复检索' : '请发送简历以提取科研项目经历' }}</small>
                <small>{{ previewUrl ? '发送图片需要支持识图的模型' : center === 'intel' ? '发送后正文将交给已配置的模型' : '简历文字在本机提取' }}，请先移除敏感信息。</small>
              </div>
              <button type="button" :disabled="!!room.pending" aria-label="移除附件" @click="removeFile"><Close /></button>
            </div>
            <VoiceInput v-if="center === 'interview' && activeQuestion?.question_id" :key="currentUser.id + ':' + room.id + ':' + activeQuestion.question_id"
              :enabled="voiceEnabled" :realtime="realtimeVoice" :disabled="!!room.pending || loading || submittingVoice"
              :chat="room.id" :question="activeQuestion.question_id"
              @setup="openVoiceSettings" @busy="micBusy = $event" @submit="submitVoice" />
            <textarea
              :disabled="voiceBusy"
              ref="input"
              v-model="room.input"
              :rows="welcome ? 2 : 1"
              :placeholder="
                room.file ? (center === 'intel' ? '想了解附件中的哪些内容？' : '点击发送，核对简历中的项目经历') : welcome
                  ? mode.placeholder
                  : room.pending
                    ? '可以先写下一个问题…'
                    : center === 'interview'
                      ? '输入你的回答…'
                      : '继续对话…'
              "
              maxlength="2000"
              aria-label="输入消息"
              @keydown.enter="onEnter"
            ></textarea>
            <div class="tools">
              <input ref="picker" type="file" hidden accept=".pdf,.docx,.pptx,.txt,.png,.jpg,.jpeg,.webp" @change="pickFile" />
              <button v-if="canAttach" class="attach-btn" type="button" aria-label="上传附件" :disabled="!!room.pending || loading"
                title="选择、拖放或 Ctrl+V 粘贴一个附件：PNG、JPG、WebP、文字 PDF、DOCX、PPTX、UTF-8 TXT，最大 8 MB、正文 16000 字" @click="picker?.click()"><Paperclip /></button>
              <button
                v-if="center === 'intel' && !room.file"
                type="button"
                :class="['web-toggle', { on: room.online }]"
                :disabled="!!room.pending"
                :aria-pressed="room.online"
                :title="
                  room.online
                    ? '已开启：查询院校官网和本地已审核资料。点击切换为仅本地。'
                    : '仅查询本地已审核资料。点击开启联网检索。'
                "
                @click="room.online = !room.online"
              >
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.7"
                  aria-hidden="true"
                >
                  <circle cx="12" cy="12" r="9.3" />
                  <ellipse cx="12" cy="12" rx="4.2" ry="9.3" />
                  <path d="M3 9h18M3 15h18" /></svg
                >{{ room.online ? '联网检索' : '仅本地资料' }}<i v-if="room.online"></i>
              </button>
              <span v-else class="mode-label"><component :is="mode.icon" />{{ center === 'intel' ? '附件解读' : mode.name }}</span>
              <span class="key-hint">{{
                room.input.length > 1700 ? `${room.input.length} / 2000` : canAttach ? 'Ctrl + V 粘贴附件' : 'Shift + Enter 换行'
              }}</span>
              <select v-if="center === 'interview' && !room.turns.at(-1)?.reply.context?.stage && !room.turns.at(-1)?.reply.context?.round"
                v-model="room.interviewMode" class="interview-mode" aria-label="面试模式" :disabled="!!room.pending || loading">
                <option value="标准">标准面试</option>
                <option value="压力">压力面试</option>
              </select>
              <button
                class="send"
                type="submit"
                :disabled="voiceBusy || room.input.length > 2000 || (!room.input.trim() && !room.file) || !!room.pending || loading"
                title="发送（Enter）"
                aria-label="发送"
              >
                <Top />
              </button>
            </div>
          </form>
          <div v-if="welcome && !room.file" class="suggestions">
            <button
              v-for="[icon, label, question] in mode.suggestions"
              :key="label"
              @click="send(question)"
            >
              <component :is="icon" />{{ label }}
            </button>
          </div>
        </div>
      </section>
      <footer v-if="center !== 'growth'">{{ mode.tip }}</footer>
    </main>
    <section v-else class="lock-screen">
      <div class="hero">
        <Campus />
        <h1>PrepMate · 智面</h1>
        <p>登录后使用情报中心、面试训练与个人成长中心。语音与训练记录按账号保存。</p>
        <button class="primary" @click="openLogin">登录 / 注册</button>
      </div>
    </section>
    <ModelSettings :key="currentUser?.id" v-model="modelPanel" @changed="refreshStudio" @need-login="openLogin" />
    <VoiceSettings :key="currentUser?.id" v-model="voicePanel" @changed="refreshVoice" @need-login="openLogin" />
    <LoginPanel v-model="loginPanel" @changed="onAuthChanged" />
    <IntelLibrary v-model="archivePanel" :initial-id="archiveItemId" />
    <ImportPanel
      v-model="panel"
      :drafts="studio.drafts"
      :model-enabled="studio.model_enabled"
      @changed="refreshStudio"
      @published="refreshStudio"
    />
  </div>
</template>
