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
export async function api<T>(path: string, method = 'GET', payload?: object, signal?: AbortSignal): Promise<T> {
  const form = payload instanceof FormData
  const response = await fetch('/v1' + path, {
    method,
    signal,
    headers: payload && !form ? { 'content-type': 'application/json' } : {},
    body: form ? payload : payload ? JSON.stringify(payload) : undefined,
  })
  const data = await response.json()
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : '请核对必填项和输入长度')
  return data
}
export const message = (reason: unknown) =>
  reason instanceof Error ? reason.message : '请求失败，请重试'
