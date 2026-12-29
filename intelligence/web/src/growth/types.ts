export interface Summary {
  public_id: string
  module: string
  mode: string
  project: string | null
  completed_at: string
  rubric_version: string
  total: number
  answered: number
  followups: number
  score: number | null
  coverage: number | null
  report_status: string
}
export interface Overview {
  sessions: Summary[]
  configured: boolean
  rubrics: Record<string, Record<string, number>>
}
export interface Item {
  dimension: string
  chain_id: string
  level: number | null
  reason: string
  null_reason: string | null
  quotes: { question_id: string; text: string }[]
  met: string[]
  missing: string[]
}
export interface Report extends Summary {
  dimensions: Record<string, number>
  items: Item[]
  weaknesses: { category: string; reason: string; task: string }[]
  next_step: string
  turns: {
    chain_id: string
    question_id: string
    parent_id: string | null
    question: string
    answer: string | null
    answer_status: string
    voice?: import('../conversation').Answer['voice']
    practice_phrase?: string
    feedback: string
  }[]
}
export const states: Record<string, string> = {
  pending: '待生成',
  queued: '排队中',
  running: '分析中',
  ready: '已生成',
  insufficient: '无有效作答',
  failed: '生成失败',
  needs_review: '需核对',
  unconfigured: '未生成',
}
export const date = (t: string) =>
  new Date(t).toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
export const percent = (v: number | null) => (v == null ? '—' : `${Math.round(v * 100)}%`)
export const busy = (s: Summary) => ['queued', 'running'].includes(s.report_status)
