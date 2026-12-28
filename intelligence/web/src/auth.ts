import { reactive, readonly } from 'vue'
import { api, onUnauthorized, TOKEN_KEY } from './api'

export interface AuthUser {
  id: string
  username: string
  role: string
}
interface AuthSession {
  token: string
  user: AuthUser
  expires_at: string
}

const state = reactive({ current: null as AuthSession | null })

/** 全局只读登录态：组件用 auth.current 渲染用户名 / 登录入口。 */
export const auth = readonly(state)

export function isAuthed(): boolean {
  return state.current !== null
}

function readStored(): AuthSession | null {
  try {
    const raw = localStorage.getItem(TOKEN_KEY)
    if (!raw) return null
    const session = JSON.parse(raw) as AuthSession
    if (!session || typeof session.token !== 'string' || !session.token || !session.user?.username) {
      return null
    }
    return session
  } catch {
    return null
  }
}

function persist(session: AuthSession | null) {
  state.current = session
  if (session) localStorage.setItem(TOKEN_KEY, JSON.stringify(session))
  else localStorage.removeItem(TOKEN_KEY)
}

// 带 Token 的请求被 401：静默清除登录态。
// 具体提示由发起请求的页面展示后端消息（如「登录已过期，请重新登录」），避免全局弹窗噪音。
onUnauthorized(() => {
  localStorage.removeItem(TOKEN_KEY)
  state.current = null
})

/** App 启动时恢复登录态：本地有 Token 就向 /v1/auth/me 校验；失败一律清除，回到访客模式。 */
export async function restoreSession(): Promise<AuthUser | null> {
  const stored = readStored()
  if (!stored) return null
  try {
    const user = await api<AuthUser>('/auth/me')
    state.current = { ...stored, user }
    return user
  } catch {
    persist(null)
    return null
  }
}

/** 登录成功：保存后端签发的 JWT 与用户信息，建立全局登录态。 */
export async function login(username: string, password: string): Promise<AuthUser> {
  const session = await api<AuthSession>('/auth/login', 'POST', { username, password })
  persist(session)
  return session.user
}

export function logout() {
  persist(null)
}

/** 注册账号（后端不签发 Token，注册成功后仍需登录）。 */
export function register(username: string, password: string) {
  return api('/auth/register', 'POST', { username, password })
}
