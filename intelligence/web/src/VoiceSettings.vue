<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElDrawer, ElMessage } from 'element-plus'
import { Lock, Microphone } from '@element-plus/icons-vue'
import { api, message } from './api'
import { auth, isAuthed } from './auth'

const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ changed: []; 'need-login': [] }>()
const sources = { none: '未配置', env: '环境变量', local: '已保存配置', invalid: '配置异常' }
interface PublicSettings {
  source: keyof typeof sources
  enabled: boolean
  provider: '' | 'siliconflow' | 'whisper_local' | 'dashscope_realtime'
  workspace_id: string
  endpoint: string
  model: string
  timeout: number
  has_key: boolean
}
type Action = 'load' | 'save' | 'clear'
const saved = ref<PublicSettings>()
const form = reactive({ provider: 'siliconflow', workspace_id: '', endpoint: '', model: '', api_key: '', timeout: 60 })
const realtime = computed(() => form.provider === 'dashscope_realtime')
const endpoint = computed(() => realtime.value
  ? 'wss://' + form.workspace_id + '.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference'
  : form.endpoint)
const busy = ref<Action | ''>('')
const writing = computed(() => ['save', 'clear'].includes(busy.value))
const error = ref('')
let request: AbortController | undefined

const providerName = computed(() =>
  saved.value?.provider === 'dashscope_realtime' ? '百炼实时' :
  saved.value?.provider === 'whisper_local' ? '本地离线转写' : 'SiliconFlow',
)
const keepKey = computed(() => {
  if (!saved.value?.has_key || !saved.value.endpoint) return false
  return form.provider === saved.value.provider && endpoint.value === saved.value.endpoint
})

function forgetKey() {
  form.api_key = ''
}
function resetFeedback() {
  error.value = ''
}
function close() {
  request?.abort()
  forgetKey()
  resetFeedback()
}
function openPanel() {
  // 语音设置接口要求登录：访客模式只显示登录引导，不发请求。
  if (isAuthed()) run('load')
}
function requestLogin() {
  open.value = false
  emit('need-login')
}
async function run(action: Action) {
  if (busy.value) return
  if (action === 'clear' && !window.confirm('清除当前语音设置和密钥？清除后将使用可用的默认设置。')) return
  const controller = new AbortController()
  request = controller
  const { signal } = controller
  busy.value = action
  resetFeedback()
  try {
    if (action === 'load') {
      saved.value = undefined
      const data = await api<PublicSettings>('/voice/settings', 'GET', undefined, signal)
      saved.value = data
      const batch = data.provider === 'siliconflow'
      Object.assign(form, {
        provider: data.provider === 'dashscope_realtime' || !data.enabled ? 'dashscope_realtime' : 'siliconflow',
        workspace_id: data.workspace_id || '',
        endpoint: batch ? data.endpoint : 'https://api.siliconflow.cn/v1/audio/transcriptions',
        model: batch ? data.model : 'FunAudioLLM/SenseVoiceSmall',
        timeout: data.timeout, api_key: '',
      })
    } else {
      const result = action === 'save'
        ? await api<PublicSettings>('/voice/settings', 'PUT', {
            provider: form.provider,
            workspace_id: realtime.value ? form.workspace_id : '',
            endpoint: endpoint.value,
            model: realtime.value ? 'qwen-audio-4-asr-streaming' : form.model,
            api_key: form.api_key || null,
            timeout: form.timeout,
          })
        : await api<PublicSettings>('/voice/settings', 'DELETE')
      forgetKey()
      emit('changed')
      open.value = false
      ElMessage.success(action === 'save' ? '语音设置已保存并启用' :
        result.enabled ? '已恢复默认配置' : '已清除已保存配置，录音回答将无法转写')
    }
  } catch (e) {
    if (!signal.aborted) error.value = message(e)
  } finally {
    busy.value = ''
    request = undefined
  }
}
function submit(event: SubmitEvent) {
  void event
  run('save')
}
</script>

<template>
  <ElDrawer
    v-model="open"
    title="语音设置"
    size="min(480px, 100%)"
    destroy-on-close
    :close-on-click-modal="false"
    :close-on-press-escape="!writing"
    :show-close="!writing"
    @open="openPanel"
    @close="close"
  >
    <template v-if="!isAuthed()">
      <p class="note">语音设置需要登录：语音转写服务与录音记录按账号保存。登录后即可配置。</p>
      <button class="primary" @click="requestLogin">去登录</button>
    </template>
    <template v-else-if="saved">
      <div class="row">
        <h2 class="provider"><Microphone />语音转写</h2>
        <span class="state" :class="{ enabled: saved.enabled }">
          {{ saved.enabled ? providerName : '未配置' }}<template v-if="saved.source !== 'none'"> · {{ sources[saved.source] }}</template>
        </span>
      </div>
      <p class="note">{{ auth.current?.user.role === 'admin' ? '管理员修改的是本机默认配置。' : '修改只对当前账号生效，清除后恢复本机默认设置。' }}</p>
      <p class="note">启用后，面试训练中的录音回答会发送到该服务进行语音转写。语音配置与文本模型完全独立，不影响模型设置。请使用可信的服务地址。</p>
      <p v-if="saved.source === 'invalid'" class="err" role="alert">无法读取已保存配置，请重新填写或清除配置。</p>
      <form id="voice-settings" autocomplete="off" @submit.prevent="submit" @input="resetFeedback">
        <fieldset class="fields" :disabled="!!busy">
          <label class="wide">识别服务
            <select v-model="form.provider" @change="forgetKey">
              <option value="dashscope_realtime">阿里云百炼 · 实时识别（北京）</option>
              <option value="siliconflow">SiliconFlow · 提交后识别</option>
            </select>
          </label>
          <label v-if="realtime" class="wide">业务空间 ID（Workspace ID）
            <input v-model.trim="form.workspace_id" required maxlength="63" placeholder="ws-…"
              spellcheck="false" @input="forgetKey" />
            <small>Qwen-Audio-4-ASR · 自动识别中英文。录音开始即发送音频，试听或取消前已发送的部分也会转写。</small>
          </label>
          <label v-if="!realtime" class="wide">服务地址（完整转写接口地址）
            <input v-model.trim="form.endpoint" type="url" required maxlength="2048"
              placeholder="https://api.siliconflow.cn/v1/audio/transcriptions" spellcheck="false" @input="forgetKey" />
            <small>SiliconFlow 默认使用上方地址；外部服务必须 HTTPS，本机服务可使用 HTTP。</small>
          </label>
          <label v-if="!realtime" class="wide">模型名称
            <input v-model.trim="form.model" required maxlength="200" spellcheck="false"
              placeholder="FunAudioLLM/SenseVoiceSmall" />
          </label>
          <div class="wide key-field">
            <label for="voice-key">API Key</label>
            <div class="key-input">
              <input id="voice-key" v-model="form.api_key" type="password"
                autocomplete="new-password" spellcheck="false" maxlength="4096"
                :placeholder="keepKey ? '已配置，留空保留原密钥' : realtime ? '粘贴北京地域的百炼 API Key' : '粘贴 SiliconFlow API Key，本机服务可留空'" />
            </div>
            <small v-if="saved.has_key && !keepKey" class="warning">服务地址已更改，不会沿用原密钥。外部服务请重新填写。</small>
            <small v-else class="security"><Lock />密钥保存在本机，保存后不再显示。</small>
          </div>
          <details class="wide">
            <summary>高级参数</summary>
            <div class="fields advanced">
              <label>超时时间（秒）
                <input v-model.number="form.timeout" type="number" min="10" max="300" step="any" required />
              </label>
            </div>
          </details>
        </fieldset>
      </form>
      <button v-if="saved.source === 'local' || saved.source === 'invalid'" class="danger"
        :disabled="!!busy" @click="run('clear')">{{ busy === 'clear' ? '清除中…' : '清除已保存配置' }}</button>
    </template>
    <p v-else-if="busy" class="note" role="status">正在读取语音设置…</p>
    <button v-else class="secondary" @click="run('load')">重新加载</button>
    <template #footer>
      <p v-if="error" role="alert" class="err">{{ error }}</p>
      <template v-if="saved">
        <small class="test-note">保存后下次录音生效，转写服务只接收音频，不接收对话历史。</small>
        <div class="row actions-row">
          <button class="primary" type="submit" form="voice-settings" :disabled="!!busy">
            {{ busy === 'save' ? '保存中…' : '保存并启用' }}
          </button>
        </div>
      </template>
    </template>
  </ElDrawer>
</template>

<style scoped>
.provider, .security {
  display: flex;
  align-items: center;
  gap: 6px;
}
.provider svg { color: var(--green); }
.state {
  font-size: 12px;
  padding: 3px 9px;
  border-radius: 12px;
  color: var(--muted);
  background: #f1f5f3;
  white-space: nowrap;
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
select { width: 100%; border: 1px solid var(--border); border-radius: 8px; background: white; padding: 10px; font: inherit; }
.security svg { width: 15px; height: 15px; }
.warning { color: #975512; }
details { border-top: 1px solid var(--border); padding-top: 15px; }
summary { font-size: 14px; font-weight: 550; cursor: pointer; }
summary:hover { color: var(--green); }
.advanced { margin-bottom: 0; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.err, .test-note { text-align: left; font-size: 13px; }
.test-note { display: block; }
.actions-row { margin-top: 14px; }
.actions-row button { flex: 1; padding-inline: 6px; }
</style>
