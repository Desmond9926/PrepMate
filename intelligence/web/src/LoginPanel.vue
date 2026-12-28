<script setup lang="ts">
import { ref } from 'vue'
import { ElDrawer, ElMessage } from 'element-plus'
import { login, register } from './auth'
import { message } from './api'

const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ changed: [] }>()
type Tab = 'login' | 'register'
type Action = 'login' | 'register'
const tab = ref<Tab>('login')
const username = ref('')
const password = ref('')
const confirm = ref('')
const busy = ref<Action | ''>('')
const error = ref('')

function switchTab(next: Tab) {
  if (busy.value) return
  tab.value = next
  error.value = ''
  password.value = ''
  confirm.value = ''
}
function close() {
  if (busy.value) return
  error.value = ''
  password.value = ''
  confirm.value = ''
}
async function run(action: Action) {
  if (busy.value) return
  if (action === 'register' && password.value !== confirm.value) {
    error.value = '两次输入的密码不一致'
    return
  }
  busy.value = action
  error.value = ''
  try {
    if (action === 'login') {
      const user = await login(username.value.trim(), password.value)
      emit('changed')
      ElMessage.success('已登录：' + user.username)
      open.value = false
      password.value = ''
    } else {
      await register(username.value.trim(), password.value)
      tab.value = 'login'
      password.value = ''
      confirm.value = ''
      ElMessage.success('注册成功，请使用该账号登录')
    }
  } catch (e) {
    error.value = message(e)
  } finally {
    busy.value = ''
  }
}
function submitLogin(event: SubmitEvent) {
  void event
  run('login')
}
function submitRegister(event: SubmitEvent) {
  void event
  run('register')
}
</script>

<template>
  <ElDrawer
    v-model="open"
    :title="tab === 'login' ? '登录' : '注册账号'"
    size="min(420px, 100%)"
    destroy-on-close
    :close-on-click-modal="false"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @close="close"
  >
    <div class="switch">
      <button type="button" :class="{ active: tab === 'login' }" @click="switchTab('login')">登录</button>
      <button type="button" :class="{ active: tab === 'register' }" @click="switchTab('register')">注册</button>
    </div>
    <p v-if="tab === 'login'" class="note">登录后可使用语音设置等按账号隔离的功能；不登录也可以继续使用本机原有功能。</p>
    <p v-else class="note">注册即创建个人账号。语音转写与训练记录按账号隔离保存，密码只以哈希形式存储。</p>

    <form v-if="tab === 'login'" id="login-form" autocomplete="on" @submit.prevent="submitLogin" @input="error = ''">
      <fieldset class="fields" :disabled="!!busy">
        <label class="wide">用户名
          <input v-model.trim="username" required minlength="3" maxlength="32" pattern="[A-Za-z0-9_]{3,32}"
            autocomplete="username" spellcheck="false" placeholder="3–32 位字母、数字或下划线" />
        </label>
        <label class="wide">密码
          <input v-model="password" type="password" required minlength="1" maxlength="128" autocomplete="current-password" />
        </label>
      </fieldset>
    </form>
    <form v-else id="register-form" autocomplete="off" @submit.prevent="submitRegister" @input="error = ''">
      <fieldset class="fields" :disabled="!!busy">
        <label class="wide">用户名
          <input v-model.trim="username" required minlength="3" maxlength="32" pattern="[A-Za-z0-9_]{3,32}"
            autocomplete="username" spellcheck="false" placeholder="3–32 位字母、数字或下划线" />
        </label>
        <label class="wide">密码（至少 8 位）
          <input v-model="password" type="password" required minlength="8" maxlength="128" autocomplete="new-password" />
        </label>
        <label class="wide">确认密码
          <input v-model="confirm" type="password" required minlength="8" maxlength="128" autocomplete="new-password" />
        </label>
      </fieldset>
    </form>

    <p v-if="error" role="alert" class="err">{{ error }}</p>

    <template #footer>
      <div class="row actions-row">
        <button
          class="primary"
          type="submit"
          :form="tab === 'login' ? 'login-form' : 'register-form'"
          :disabled="!!busy"
        >
          {{ busy === 'login' ? '登录中…' : busy === 'register' ? '注册中…' : tab === 'login' ? '登录' : '注册' }}
        </button>
      </div>
    </template>
  </ElDrawer>
</template>

<style scoped>
.switch { margin-bottom: 16px; }
fieldset {
  min-width: 0;
  border: none;
  padding: 0;
  row-gap: 19px;
}
.err { text-align: left; }
.actions-row { margin-top: 14px; }
.actions-row button { flex: 1; }
</style>
