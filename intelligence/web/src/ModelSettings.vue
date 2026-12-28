<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElDrawer, ElMessage } from 'element-plus'
import { CircleCheck, Connection, Hide, Lock, Search, View } from '@element-plus/icons-vue'
import { api, message } from './api'
import { isAuthed, auth } from './auth'

const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ changed: []; 'need-login': [] }>()
const isAdmin = computed(() => auth.current?.user?.role === 'admin')
const sources = { none: '未配置', env: '环境变量', local: '本机配置', invalid: '配置异常' }
interface PublicSettings {
  source: keyof typeof sources
  enabled: boolean
  endpoint: string
  model: string
  has_key: boolean
  timeout: number
  temperature: number
}
type Action = 'load' | 'test' | 'save' | 'clear' | 'search-test' | 'search-save' | 'search-clear'
interface SearchSettings {
  source: keyof typeof sources
  enabled: boolean
  has_key: boolean
  provider: 'Tavily' | 'Bing RSS'
}
const saved = ref<PublicSettings>()
const searchSaved = ref<SearchSettings>()
const form = reactive({ endpoint: '', model: '', api_key: '', timeout: 30, temperature: 0.2 })
const searchForm = reactive({ api_key: '' })
const busy = ref<Action | ''>('')
const writing = computed(() => ['save', 'clear', 'search-save', 'search-clear'].includes(busy.value))
const reveal = ref(false)
const searchReveal = ref(false)
const tested = ref(false)
const searchTested = ref(false)
const error = ref('')
const searchError = ref('')
let request: AbortController | undefined

const keepKey = computed(() => {
  if (!saved.value?.has_key || !saved.value.endpoint) return false
  const base = form.endpoint.replace(/\/+$/, '')
  const suffix = /\/v\d+$/.test(base) ? '/chat/completions' : '/v1/chat/completions'
  return base === saved.value.endpoint || base + suffix === saved.value.endpoint
})

function forgetKey() {
  form.api_key = ''
  reveal.value = false
}
function resetFeedback() {
  error.value = ''
  tested.value = false
}
function close() {
  request?.abort()
  forgetKey()
  searchForm.api_key = ''
  searchReveal.value = false
  resetFeedback()
}
function openPanel() {
  // 全部功能要求登录；配置写操作仅限管理员（后端强制，前端按角色隐藏）。
  if (!isAuthed()) {
    open.value = false
    emit('need-login')
    return
  }
  run('load')
}
async function run(action: Action) {
  if (busy.value) return
  if (action === 'clear' && !window.confirm('清除本机模型设置和密钥？如有环境变量配置，将恢复使用它，否则将使用规则模式。')) return
  if (action === 'search-clear' && !window.confirm('清除本机 Tavily 搜索密钥？如已配置环境变量，将恢复使用它，否则联网搜索会回到 Bing RSS。')) return
  const controller = new AbortController()
  request = controller
  const { signal } = controller
  let timedOut = false
  const timeoutId = action.startsWith('search-')
    ? window.setTimeout(() => {
        timedOut = true
        controller.abort()
      }, 15000)
    : undefined
  busy.value = action
  resetFeedback()
  searchError.value = ''
  searchTested.value = false
  reveal.value = false
  searchReveal.value = false
  try {
    if (action === 'load') {
      saved.value = undefined
      searchSaved.value = undefined
      const [data, searchData] = await Promise.all([
        api<PublicSettings>('/model/settings', 'GET', undefined, signal),
        api<SearchSettings>('/search/settings', 'GET', undefined, signal),
      ])
      saved.value = data
      searchSaved.value = searchData
      const { endpoint, model, timeout, temperature } = data
      Object.assign(form, { endpoint, model, timeout, temperature, api_key: '' })
    } else if (action === 'test') {
      await api('/model/test', 'POST', form, signal)
      tested.value = true
    } else if (action === 'search-test') {
      await api('/search/test', 'POST', searchForm, signal)
      searchTested.value = true
    } else if (action === 'search-save') {
      searchSaved.value = await api<SearchSettings>('/search/settings', 'PUT', searchForm, signal)
      searchForm.api_key = ''
      searchReveal.value = false
      ElMessage.success('联网搜索设置已保存')
    } else if (action === 'search-clear') {
      searchSaved.value = await api<SearchSettings>('/search/settings', 'DELETE', undefined, signal)
      searchForm.api_key = ''
      searchReveal.value = false
      ElMessage.success(searchSaved.value.enabled ? '已恢复环境变量配置' : '已清除密钥，联网搜索回到 Bing RSS')
    } else {
      const result = action === 'save'
        ? await api<PublicSettings>('/model/settings', 'PUT', form)
        : await api<PublicSettings>('/model/settings', 'DELETE')
      forgetKey()
      emit('changed')
      open.value = false
      ElMessage.success(action === 'save' ? '模型设置已保存并启用' :
        result.enabled ? '已恢复环境变量配置' : '已清除本机配置，当前使用规则模式')
    }
  } catch (e) {
    if (timedOut) searchError.value = '请求超过 15 秒仍未完成，请检查服务状态后重试。'
    else if (!signal.aborted) {
      if (action.startsWith('search-')) searchError.value = message(e)
      else error.value = message(e)
    }
  } finally {
    if (timeoutId !== undefined) window.clearTimeout(timeoutId)
    busy.value = ''
    request = undefined
  }
}
function submitModel(event: SubmitEvent) {
  run((event.submitter as HTMLButtonElement)?.value === 'test' ? 'test' : 'save')
}
function submitSearch(event: SubmitEvent) {
  run((event.submitter as HTMLButtonElement)?.value === 'test' ? 'search-test' : 'search-save')
}
</script>

<template>
  <ElDrawer
    v-model="open"
    title="模型设置"
    size="min(480px, 100%)"
    destroy-on-close
    :close-on-click-modal="false"
    :close-on-press-escape="!writing"
    :show-close="!writing"
    @open="openPanel"
    @close="close"
  >
    <template v-if="saved && !isAdmin">
      <div class="row">
        <h2 class="provider"><Connection />OpenAI 兼容接口</h2>
        <span class="state" :class="{ enabled: saved.enabled }">{{ sources[saved.source] }}</span>
      </div>
      <p class="note">当前账号为普通用户：仅可查看模型与搜索配置状态。修改、清除与连接测试需要管理员权限。</p>
      <div class="row">
        <h2 class="provider"><Search />联网搜索</h2>
        <span class="state" :class="{ enabled: searchSaved?.enabled }">
          {{ searchSaved?.provider || '—' }}<template v-if="searchSaved && searchSaved.source !== 'none'"> · {{ sources[searchSaved.source] }}</template>
        </span>
      </div>
    </template>
    <template v-else-if="saved">
      <div class="row">
        <h2 class="provider"><Connection />OpenAI 兼容接口</h2>
        <span class="state" :class="{ enabled: saved.enabled }">{{ sources[saved.source] }}</span>
      </div>
      <p class="note">启用后，信息情报中心会将问题和相关原文发送到该服务。请使用可信的服务地址。</p>
      <p v-if="saved.source === 'invalid'" class="err" role="alert">无法读取本机配置，请重新填写或清除配置。</p>
      <form id="model-settings" autocomplete="off" @submit.prevent="submitModel" @input="resetFeedback">
        <fieldset class="fields" :disabled="!!busy">
          <label class="wide">服务地址（Base URL）
            <input v-model.trim="form.endpoint" type="url" required maxlength="2048"
              placeholder="https://api.example.com/v1" spellcheck="false" @input="forgetKey" />
            <small>支持基础地址或完整的 /chat/completions 地址。</small>
          </label>
          <label class="wide">模型名称
            <input v-model.trim="form.model" required maxlength="200" spellcheck="false"
              placeholder="填写服务商提供的模型 ID" />
          </label>
          <div class="wide key-field">
            <label for="model-key">API Key</label>
            <div class="key-input">
              <input id="model-key" v-model="form.api_key" :type="reveal ? 'text' : 'password'"
                autocomplete="new-password" spellcheck="false" maxlength="4096"
                :placeholder="keepKey ? '已配置，留空保留原密钥' : '粘贴 API Key，本机服务可留空'" />
              <button type="button" class="icon-button" :disabled="!form.api_key"
                :aria-label="reveal ? '隐藏密钥' : '显示密钥'" @click="reveal = !reveal">
                <Hide v-if="reveal" /><View v-else />
              </button>
            </div>
            <small v-if="saved.has_key && !keepKey" class="warning">服务地址已更改，不会沿用原密钥。外部服务请重新填写。</small>
            <small v-else class="security"><Lock />密钥保存在本机，保存后不再显示。</small>
          </div>
          <details class="wide">
            <summary>高级参数</summary>
            <div class="fields advanced">
              <label>超时时间（秒）
                <input v-model.number="form.timeout" type="number" min="3" max="120" step="any" required />
              </label>
              <label>温度（0 – 1.5）
                <input v-model.number="form.temperature" type="number" min="0" max="1.5" step="any" required />
              </label>
            </div>
          </details>
        </fieldset>
      </form>
      <button v-if="saved.source === 'local' || saved.source === 'invalid'" class="danger"
        :disabled="!!busy" @click="run('clear')">{{ busy === 'clear' ? '清除中…' : '清除本机配置' }}</button>

      <section v-if="searchSaved" class="search-panel">
        <div class="row">
          <h2 class="provider"><Search />联网搜索</h2>
          <span class="state" :class="{ enabled: searchSaved.enabled }">
            {{ searchSaved.provider }}<template v-if="searchSaved.source !== 'none'"> · {{ sources[searchSaved.source] }}</template>
          </span>
        </div>
        <p class="note">已配置时使用 Tavily 搜索结果定位院校官网；未配置时使用 Bing RSS。搜索摘要不会直接作为政策依据。</p>
        <form id="search-settings" autocomplete="off" @submit.prevent="submitSearch" @input="searchTested = false; searchError = ''">
          <div class="key-field">
            <label for="search-key">Tavily API Key</label>
            <div class="key-input">
              <input id="search-key" v-model="searchForm.api_key" :type="searchReveal ? 'text' : 'password'"
                autocomplete="new-password" spellcheck="false" maxlength="4096"
                :placeholder="searchSaved.has_key ? '已配置，留空保留现有密钥' : '填写 Tavily API Key'" :disabled="!!busy" />
              <button type="button" class="icon-button" :disabled="!searchForm.api_key || !!busy"
                :aria-label="searchReveal ? '隐藏搜索密钥' : '显示搜索密钥'" @click="searchReveal = !searchReveal">
                <Hide v-if="searchReveal" /><View v-else />
              </button>
            </div>
            <small class="security"><Lock />密钥单独保存在本机，不会回显或写入对话。</small>
          </div>
          <div v-if="searchError" class="err search-feedback" role="alert">{{ searchError }}</div>
          <p v-if="searchTested" class="success search-feedback" role="status"><CircleCheck />Tavily 连接成功，搜索接口可用。</p>
          <small v-else class="test-note">测试会向 Tavily 发送固定的示例关键词，不会发送对话内容。</small>
          <div class="row actions-row">
            <button class="secondary" type="submit" form="search-settings" value="test" :disabled="!!busy">
              {{ busy === 'search-test' ? '测试中…' : '测试搜索' }}
            </button>
            <button class="primary" type="submit" form="search-settings" value="save" :disabled="!!busy">
              {{ busy === 'search-save' ? '保存中…' : '保存搜索设置' }}
            </button>
          </div>
        </form>
        <button v-if="searchSaved.source === 'local' || searchSaved.source === 'invalid'" class="danger search-clear"
          :disabled="!!busy" @click="run('search-clear')">{{ busy === 'search-clear' ? '清除中…' : '清除本机搜索密钥' }}</button>
      </section>
    </template>
    <p v-else-if="busy" class="note" role="status">正在读取模型设置…</p>
    <button v-else class="secondary" @click="run('load')">重新加载</button>
    <template #footer>
      <p v-if="error" role="alert" class="err">{{ error }}</p>
      <template v-if="saved && isAdmin">
        <p v-if="tested" class="success" role="status"><CircleCheck />连接成功，模型已返回有效的 JSON。</p>
        <small v-else class="test-note">测试只发送固定消息，不发送历史对话，也不保存设置。</small>
        <div class="row actions-row">
          <button class="secondary" type="submit" form="model-settings" value="test" :disabled="!!busy">
            {{ busy === 'test' ? '测试中…' : '测试连接' }}
          </button>
          <button class="primary" type="submit" form="model-settings" value="save" :disabled="!!busy">
            {{ busy === 'save' ? '保存中…' : '保存并启用' }}
          </button>
        </div>
      </template>
    </template>
  </ElDrawer>
</template>

<style scoped>
.provider, .security, .success {
  display: flex;
  align-items: center;
  gap: 6px;
}
.provider svg, .success { color: var(--green); }
.state {
  font-size: 12px;
  padding: 3px 9px;
  border-radius: 12px;
  color: var(--muted);
  background: #f1f5f3;
}
.state.enabled { color: var(--green); background: var(--wash); }
fieldset {
  min-width: 0;
  border: none;
  padding: 0;
  row-gap: 19px;
}
small { font-weight: 400; }
.key-field { display: grid; gap: 6px; }
.key-input { position: relative; }
.key-input input { padding-right: 44px; }
.key-input button { position: absolute; right: 4px; top: 50%; transform: translateY(-50%); }
.security svg { width: 15px; height: 15px; }
.warning { color: #975512; }
details { border-top: 1px solid var(--border); padding-top: 15px; }
summary { font-size: 14px; font-weight: 550; cursor: pointer; }
summary:hover { color: var(--green); }
.advanced { margin-bottom: 0; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.err, .success, .test-note { text-align: left; font-size: 13px; }
.test-note { display: block; }
.actions-row { margin-top: 14px; }
.actions-row button { flex: 1; padding-inline: 6px; }
.search-panel { border-top: 1px solid var(--border); margin-top: 25px; padding-top: 22px; }
.search-feedback { margin: 12px 0 0; }
.search-clear { margin-top: 14px; }
</style>
