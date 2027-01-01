export interface Annotation {
  index: number
  topic: string
  value: string
  state: string
  audience: string
}
export interface Scope {
  school: string
  college: string
  stage: string
  channel: string
  admission_year: number
  major?: string
  special_program?: string
}
export interface Source {
  source_id: string
  filename: string
  url: string
  kind: 'policy' | 'mentor_paper'
  version: number
  locator: string
  text: string
  published_at: string | null
  annotation: Annotation
  scope?: Scope
  author?: string
  mentor_id?: string
  profile_url?: string
  attachment_url?: string
}
export interface Draft {
  id: string
  version: number
  meta: { filename: string; kind: Source['kind'] }
  blocks: { locator: string; text: string }[]
  reviews: Annotation[] | null
  duplicate?: boolean
}
export interface Library {
  sources: Source[]
  drafts: { id: string; title: string; version: number }[]
  done: string[]
  model_enabled: boolean
}

/** 登录态在 localStorage 的存储键（值为 JSON：{ token, user, expires_at }）。 */
export const TOKEN_KEY = 'prepmate_token'

/** 认证请求收到 401 时的全局清理钩子（auth.ts 注册：静默清除登录态）。 */
let unauthorizedHandler: (() => void) | undefined
export function onUnauthorized(handler: () => void) {
  unauthorizedHandler = handler
}

export function bearerToken(): string {
  try {
    const raw = localStorage.getItem(TOKEN_KEY)
    if (!raw) return ''
    const session = JSON.parse(raw) as { token?: unknown }
    return typeof session.token === 'string' ? session.token : ''
  } catch {
    return ''
  }
}

/** 后端错误统一为中文消息；422 校验错误的 detail 是数组，取各条 msg 拼接。 */
function detailText(data: unknown): string {
  const detail = (data as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string' && detail) return detail
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) =>
        item && typeof (item as { msg?: unknown }).msg === 'string'
          ? (item as { msg: string }).msg
          : '',
      )
      .filter(Boolean)
    if (parts.length) return parts.join('；')
  }
  return '请核对必填项和输入长度'
}

export async function api<T>(path: string, method = 'GET', payload?: object, signal?: AbortSignal): Promise<T> {
  const form = payload instanceof FormData
  const headers: Record<string, string> = {}
  if (payload && !form) headers['content-type'] = 'application/json'
  // 统一附加 Bearer Token；登录/注册本身不需要也不应携带旧 Token。
  const token = bearerToken()
  if (token && !path.startsWith('/auth/login') && !path.startsWith('/auth/register')) {
    headers['authorization'] = 'Bearer ' + token
  }
  const response = await fetch('/v1' + path, {
    method,
    signal,
    headers,
    body: form ? payload : payload ? JSON.stringify(payload) : undefined,
  })
  if (response.status === 401 && token && !path.startsWith('/auth/login')) {
    unauthorizedHandler?.()
  }
  // 代理或服务器异常时可能返回纯文本或 HTML，不能将正文或解析错误显示给用户。
  let data
  try {
    data = await response.json()
  } catch (error) {
    if (!(error instanceof SyntaxError)) throw error
    if (response.status >= 500) throw Error('服务器处理失败（HTTP ' + response.status + '），请稍后重试。')
    throw Error('服务返回了无法读取的响应（HTTP ' + response.status + '）。')
  }
  if (!response.ok) throw Error(detailText(data))
  return data
}
export const message = (reason: unknown) =>
  reason instanceof Error ? reason.message : '请求失败，请重试'
