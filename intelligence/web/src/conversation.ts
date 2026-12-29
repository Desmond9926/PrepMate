export type Center = 'intel' | 'interview' | 'growth'
export interface Conversation {
  id: string
  center: Center
  title: string
  updated: string
}
export interface Evidence {
  title: string
  url: string
  pdf_url?: string
  year?: number
  topic?: string
  note?: string
  audience?: string
  scope?: string
  origin: 'local' | 'official'
  source_id?: string
  state?: string
  passages: { locator: string; text: string }[]
}
export interface Answer {
  heading?: string
  answer: string
  actions: string[]
  results: Evidence[]
  attachment?: string
  context?: { session_id?: string; question_id?: string; completed_session?: string; stage?: string; round?: number }
  practice_phrase?: string
  voice?: { id: string; duration: number; tips?: string[]; english?: boolean; blob?: Blob }
  feedback?: string
  finished?: boolean
  train?: boolean
  answer_mode?: 'model' | 'rules+intent' | 'rules'
  status?: string
}
export interface Turn {
  id: number
  chat_id: string
  message: string
  created: string
  reply: Answer
  intel_id?: number | null
  favorite?: boolean
}
export interface ConversationDetail extends Conversation {
  turns: Turn[]
}
export interface Studio {
  drafts: { id: string; title: string; version: number }[]
  done: string[]
  model_enabled: boolean
}
