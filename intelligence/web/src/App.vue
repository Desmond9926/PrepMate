<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch, type Component } from 'vue'
import { ElMessage } from 'element-plus'
import {
  Top,
  EditPen,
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
  Timer,
  DataLine,
  RefreshRight,
  User,
  Expand,
  Fold,
  Search,
  Notebook,
  Brush,
  Star,
} from '@element-plus/icons-vue'
import { api, message } from './api'
import { auth, logout, restoreSession } from './auth'
import type { Center, Conversation, ConversationDetail, Turn, Studio } from './conversation'
import ImportPanel from './ImportPanel.vue'
import ModelSettings from './ModelSettings.vue'
import VoiceSettings from './VoiceSettings.vue'
import LoginPanel from './LoginPanel.vue'
import EvidenceCard from './EvidenceCard.vue'
import Campus from './Campus.vue'
import Logo from './Logo.vue'
import IntelLibrary from './IntelLibrary.vue'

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
    intro: '从科研、英语或专业知识中选个方向，回答一道面试题，再试试追问。',
    placeholder: '比如：我想练习用英语介绍科研项目…',
    suggestions: [
      [Reading, '科研经历', '开始科研经历面试'],
      [ChatLineRound, '英语面试', '用英语面试我'],
      [Notebook, '专业知识', '开始专业知识训练'],
    ],
    tip: '练习记录可在个人能力成长中心回顾',
  },
  {
    id: 'growth',
    name: '个人能力成长中心',
    icon: TrendCharts,
    title: '一起回顾你的练习吧',
    intro: '从你在面试训练中的真实作答出发，回看原题和回答，安排下一步练习。',
    placeholder: '比如：回顾我上一次科研面试的表现…',
    suggestions: [
      [Timer, '最近一次作答', '回顾最近一次作答'],
      [DataLine, '科研练习记录', '回顾科研练习'],
      [Brush, '英语提升建议', '下次英语面试怎么练？'],
    ],
    tip: '回顾仅使用本机保存的面试作答',
  },
]
const modeOf = (id: Center) => modes.find((m) => m.id === id)!
const center = ref<Center>('intel')
const mode = computed(() => modeOf(center.value))
function blank() {
  return { id: '', turns: [] as Turn[], input: '', pending: '', failed: '', error: '', online: true }
}
const rooms = reactive({ intel: blank(), interview: blank(), growth: blank() })
const room = computed(() => rooms[center.value])
const welcome = computed(() => !room.value.turns.length && !room.value.pending && !room.value.failed)
const history = ref<Conversation[]>([])
const studio = ref<Studio>({ drafts: [], done: [], model_enabled: false })
const voiceEnabled = ref(false)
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
function switchCenter(id: Center) {
  center.value = id
  closeMobile()
  scrollToLast(true)
}
function start(id: Center = center.value) {
  if (rooms[id].pending || loading.value) {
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
    history.value = await api<Conversation[]>('/chats')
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
  // 语音设置接口需要登录（JWT）；登录页未上线前静默保持“未配置”，打开语音设置页会显示具体原因。
  try {
    const settings = await api<{ enabled: boolean }>('/voice/settings')
    voiceEnabled.value = settings.enabled
  } catch {
    voiceEnabled.value = false
  }
}
async function openChat(c: Conversation) {
  if (loading.value) return
  if (rooms[c.center].id === c.id) {
    switchCenter(c.center)
    return
  }
  if (rooms[c.center].pending) {
    ElMessage.info('这个中心的上一条消息仍在处理')
    return
  }
  loading.value = true
  try {
    const detail = await api<ConversationDetail>('/chats/' + c.id)
    rooms[detail.center] = {
      ...blank(),
      id: detail.id,
      turns: detail.turns,
      online: rooms[c.center].online,
    }
    switchCenter(detail.center)
  } catch (e) {
    ElMessage.error(message(e))
    refreshHistory()
  } finally {
    loading.value = false
  }
}
async function remove(c: Conversation) {
  if (loading.value || rooms[c.center].pending) return
  if (!window.confirm('删除这段对话及其中的作答记录？此操作无法撤销。')) return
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
async function send(text = room.value.input) {
  const current = room.value,
    target = center.value,
    question = text.trim()
  if (!question || current.pending || loading.value) return
  current.pending = question
  current.failed = current.error = ''
  if (text === current.input) current.input = ''
  scrollToLast()
  try {
    const turn = await api<Turn>('/chat', 'POST', {
      center: target,
      chat_id: current.id || null,
      message: question,
      online: target === 'intel' && current.online,
    })
    current.id = turn.chat_id
    current.turns.push(turn)
    refreshHistory()
  } catch (e) {
    current.failed = question
    current.error = message(e)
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
onUnmounted(() => narrow.removeEventListener('change', resizeSidebar))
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
            @click="switchCenter(m.id)"
          >
            <component :is="m.icon" />{{ m.name }}<i v-if="rooms[m.id].pending"></i>
          </button>
        </nav>
        <div class="top-actions">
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
      <section :class="['stage', { welcome }]">
        <div v-if="welcome" class="hero">
          <Campus />
          <h1>{{ mode.title }}</h1>
          <p>{{ mode.intro }}</p>
        </div>
        <div v-else class="stream" ref="stream" role="log" aria-label="对话内容" aria-live="polite">
          <div class="thread measure">
            <article v-for="(turn, i) in room.turns" :key="turn.id">
              <div class="question">{{ turn.message }}</div>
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
                    <time :datetime="turn.created">{{ turn.reply.status ? '查询于 ' : '' }}{{ date(turn.created) }}</time>
                  </div>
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
                    <button v-for="s in turn.reply.actions" :key="s" @click="send(s)">{{ s }}</button>
                    <button v-if="turn.reply.train" @click="start('interview')">
                      <Microphone />开始新的面试
                    </button>
                    <button v-if="turn.reply.finished" @click="switchCenter('growth')">
                      <TrendCharts />去个人能力成长中心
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
            <article v-if="room.pending || room.failed">
              <div class="question">{{ room.pending || room.failed }}</div>
              <div v-if="room.pending" class="pending">
                <Logo />{{ center === 'intel' && room.online ? '正在查找相关资料' : '正在整理回复'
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
          <form class="composer" @submit.prevent="send()">
            <textarea
              ref="input"
              v-model="room.input"
              :rows="welcome ? 2 : 1"
              :placeholder="
                welcome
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
              <button
                v-if="center === 'intel'"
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
              <span v-else class="mode-label"><component :is="mode.icon" />{{ mode.name }}</span>
              <span class="key-hint">{{
                room.input.length > 1700 ? `${room.input.length} / 2000` : 'Shift + Enter 换行'
              }}</span>
              <button
                class="send"
                type="submit"
                :disabled="!room.input.trim() || !!room.pending || loading"
                title="发送（Enter）"
                aria-label="发送"
              >
                <Top />
              </button>
            </div>
          </form>
          <div v-if="welcome" class="suggestions">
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
      <footer>{{ mode.tip }}</footer>
    </main>
    <section v-else class="lock-screen">
      <div class="hero">
        <Campus />
        <h1>PrepMate · 智面</h1>
        <p>登录后使用情报中心、面试训练与个人成长中心。语音与训练记录按账号保存。</p>
        <button class="primary" @click="openLogin">登录 / 注册</button>
      </div>
    </section>
    <ModelSettings v-model="modelPanel" @changed="refreshStudio" @need-login="openLogin" />
    <VoiceSettings v-model="voicePanel" @changed="refreshVoice" @need-login="openLogin" />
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
