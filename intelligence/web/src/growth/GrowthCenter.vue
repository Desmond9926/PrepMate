<script setup lang="ts">
import { computed, ref, watch, onBeforeUnmount } from 'vue'
import {
  ArrowRight,
  ArrowLeft,
  Plus,
  Refresh,
  Document,
  ChatLineRound,
  Collection,
  TrendCharts,
} from '@element-plus/icons-vue'
import { api, message } from '../api'
import { type Summary, type Report, type Overview, date, states, busy } from './types'
import ReportView from './ReportView.vue'
import './growth.css'
const page = defineModel<string>('page', { required: true })
const props = defineProps<{ refresh: number; configured: boolean }>()
const emit = defineEmits<{ train: []; settings: []; recent: [rows: Summary[]] }>()
const data = ref<Overview>()
const rows = computed(() => data.value?.sessions || [])
const report = ref<Report>()
const error = ref(''),
  sending = ref(false),
  root = ref<HTMLElement>()
const tab = ref(''),
  mode = ref(''),
  status = ref(''),
  project = ref(''),
  days = ref(0),
  limit = ref(10)
const isHome = computed(() => page.value === 'overview')
const isList = computed(() => page.value === 'reports')
const activeId = computed(() =>
  isList.value ? '' : isHome.value ? rows.value[0]?.public_id : page.value,
)
const filtered = computed(() =>
  rows.value.filter(
    (r) =>
      (!tab.value || r.module === tab.value) &&
      (!mode.value || mode.value === r.mode) &&
      (!status.value || status.value === r.report_status) &&
      (!project.value || project.value === r.project) &&
      (!days.value || Date.now() - Date.parse(r.completed_at) < days.value * 86400000),
  ),
)
const metrics = computed(() => [
  { icon: Collection, name: '已完成面试', value: rows.value.length, unit: '场' },
  {
    icon: ChatLineRound,
    name: '有效作答',
    value: rows.value.reduce((a, r) => a + r.answered, 0),
    unit: '次',
  },
  {
    icon: Document,
    name: '已生成报告',
    value: rows.value.filter((r) => r.report_status === 'ready').length,
    unit: '份',
  },
  {
    icon: TrendCharts,
    name: '最近有效得分',
    value: rows.value.find((r) => r.score != null)?.score ?? '—',
    unit: rows.value.find((r) => r.score != null)?.module || '',
  },
])
let timer: number | undefined, request: AbortController | undefined
async function load() {
  clearTimeout(timer)
  request?.abort()
  const ctrl = new AbortController()
  request = ctrl
  error.value = ''
  try {
    // A directly selected report is known before the overview arrives.
    const selected = !isHome.value && activeId.value !== report.value?.public_id ? activeId.value : ''
    const [response] = await Promise.all([
      api<Overview>('/growth/overview', 'GET', undefined, ctrl.signal),
      selected ? api<Report>('/growth/reports/' + selected, 'GET', undefined, ctrl.signal)
        .then(detail => { if (!ctrl.signal.aborted) report.value = detail }) : undefined,
    ])
    if (ctrl.signal.aborted) return
    data.value = response
    emit('recent', response.sessions.slice(0, 8))
    const id = activeId.value
    if (
      id && id !== selected &&
      (id !== report.value?.public_id ||
        report.value.report_status !== rows.value.find((r) => r.public_id === id)?.report_status)
    ) {
      const detail = await api<Report>('/growth/reports/' + id, 'GET', undefined, ctrl.signal)
      if (!ctrl.signal.aborted) report.value = detail
    }
    if (!ctrl.signal.aborted && (rows.value.some(busy) || (report.value && busy(report.value)))) timer = window.setTimeout(load, 3000)
  } catch (e) {
    if (!ctrl.signal.aborted) error.value = message(e)
  }
}
async function generate() {
  if (!activeId.value || sending.value) return
  sending.value = true
  try {
    await api('/growth/reports/' + activeId.value + '/generate', 'POST')
    if (!disposed) await load()
  } catch (e) {
    error.value = message(e)
  } finally {
    sending.value = false
  }
}
let disposed = false
watch(
  () => [page.value, props.refresh, props.configured],
  () => {
    if (root.value) root.value.scrollTop = 0
    if (report.value?.public_id !== activeId.value) report.value = undefined
    load()
  },
  { immediate: true },
)
watch([tab, mode, status, project, days], () => (limit.value = 10))
onBeforeUnmount(() => {
  disposed = true
  clearTimeout(timer)
  request?.abort()
})
const open = (id: string) => (page.value = id)
const titles = computed(() => (isHome.value ? '成长概览' : isList.value ? '面试报告' : '面试复盘'))
</script>
<template>
  <div class="growth" ref="root">
    <div class="growth-inner">
      <div class="line title-row">
        <div>
          <button v-if="!isHome && !isList" class="link" @click="open('reports')">
            <ArrowLeft />全部报告
          </button>
          <h1>{{ titles }}</h1>
        </div>
        <div class="links">
          <button class="reload" title="刷新报告" aria-label="刷新报告" @click="load">
            <Refresh /></button
          ><button class="solid" @click="emit('train')"><Plus />开始新面试</button>
        </div>
      </div>
      <div class="tabs" v-if="isHome || isList">
        <button :class="{ on: isHome }" @click="open('overview')">成长概览</button
        ><button :class="{ on: isList }" @click="open('reports')">全部报告</button>
      </div>
      <section v-if="error" class="panel line" role="alert">
        {{ error }}<button class="link" @click="load">重新加载</button>
      </section>
      <div class="panel mini" v-else-if="!data" role="status">正在读取面试记录…</div>
      <section v-else-if="!rows.length" class="panel empty">
        <div class="illustration"><TrendCharts /></div>
        <h2>完成第一场面试，看看你的表现</h2>
        <p>正式面试结束后，你可以在这里查看逐题点评、能力画像和下一次练习建议。</p>
        <button class="solid" @click="emit('train')">开始第一次面试 <ArrowRight /></button>
        <small>进行中的面试和旧版规则练习不计入报告。</small>
      </section>
      <template v-else>
        <div v-if="isHome" class="metrics">
          <div class="panel metric" v-for="m in metrics" :key="m.name">
            <span><component :is="m.icon" />{{ m.name }}</span>
            <div>
              <b>{{ m.value }}</b> <small>{{ m.unit }}</small>
            </div>
          </div>
        </div>
        <ReportView
          v-if="report && report.public_id === activeId"
          :key="report.public_id"
          :report="report"
          :overview="isHome"
          :sessions="rows"
          :rubric="data.rubrics[report.module]"
          :configured="data.configured"
          :sending="sending"
          @open="open"
          @settings="emit('settings')"
          @generate="generate"
        />
        <div class="panel mini" v-else-if="!isList">正在读取本场分析…</div>
        <section v-if="isHome || isList" class="panel listing">
          <div class="line">
            <h2>{{ isHome ? '近期面试' : `全部面试 · ${filtered.length}` }}</h2>
            <button v-if="isHome" class="link" @click="open('reports')">
              查看全部<ArrowRight />
            </button>
          </div>
          <div v-if="isList" class="filters">
            <select v-model="tab" aria-label="面试方向">
              <option value="">全部方向</option>
              <option v-for="k in Object.keys(data.rubrics)" :key="k">{{ k }}</option>
            </select>
            <select v-model="mode" aria-label="面试模式">
              <option value="">全部模式</option>
              <option v-for="k in new Set(rows.map((r) => r.mode))" :key="k">{{ k }}</option>
            </select>
            <select v-model="status" aria-label="报告状态">
              <option value="">全部状态</option>
              <option v-for="k in new Set(rows.map((r) => r.report_status))" :key="k" :value="k">
                {{ states[k] }}
              </option>
            </select>
            <select v-model="days" aria-label="时间范围">
              <option :value="0">全部时间</option>
              <option v-for="n in [7, 30, 90]" :key="n" :value="n">近 {{ n }} 天</option>
            </select>
            <select v-if="rows.some((r) => r.project)" v-model="project" aria-label="科研项目">
              <option value="">全部项目</option>
              <option v-for="p in new Set(rows.map((r) => r.project).filter(Boolean))" :key="p!">
                {{ p }}
              </option>
            </select>
          </div>
          <button
            class="entry"
            v-for="r in isHome ? rows.slice(0, 4) : filtered.slice(0, limit)"
            :key="r.public_id"
            @click="open(r.public_id)"
          >
            <span
              ><b>{{ r.module }}</b> · {{ r.mode }}<small v-if="r.project">{{ r.project }}</small
              ><small>{{ date(r.completed_at) }} · {{ r.answered }} 次作答</small></span
            >
            <b :class="{ fade: r.score == null }">{{
              r.score != null
                ? r.score + ' 分'
                : r.report_status === 'ready'
                  ? '暂未评分'
                  : states[r.report_status]
            }}</b><ArrowRight />
          </button>
          <p class="hint" v-if="isList && !filtered.length">当前条件下没有面试记录。</p>
          <button v-if="isList && filtered.length > limit" class="link" @click="limit += 10">
            加载更多
          </button>
        </section>
      </template>
    </div>
  </div>
</template>
