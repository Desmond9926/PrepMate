<script setup lang="ts">
import { computed, ref, defineAsyncComponent } from 'vue'
import { ArrowRight, Refresh, Warning, Clock } from '@element-plus/icons-vue'
import { type Report, type Summary, percent, date, states, busy } from './types'
import VoiceReply from '../VoiceReply.vue'
function practice(text: string) {
  if (!window.speechSynthesis) return
  window.speechSynthesis.cancel()
  const demo = new SpeechSynthesisUtterance(text)
  demo.lang = 'en-US'
  demo.rate = .82
  window.speechSynthesis.speak(demo)
}
const GrowthChart = defineAsyncComponent(() => import('./GrowthChart.vue'))
const props = defineProps<{
  report: Report
  overview: boolean
  sessions: Summary[]
  rubric: Record<string, number>
  configured: boolean
  sending: boolean
}>()
const emit = defineEmits<{ open: [id: string]; generate: []; settings: [] }>()
const history = computed(() =>
  props.sessions
    .filter(
      (r) =>
        r.module === props.report.module &&
        r.rubric_version === props.report.rubric_version &&
        r.score != null &&
        r.completed_at <= props.report.completed_at,
    )
    .slice(0, 10)
    .reverse(),
)
const benefits = computed(() => [...new Set(props.report.items.flatMap((i) => i.met))])
const gaps = computed(() => [...new Set(props.report.items.flatMap((i) => i.missing))])
const assessed = computed(() => Object.keys(props.report.dimensions).length)
const chains = computed(() =>
  [...new Set(props.report.turns.map((t) => t.chain_id))].map((key) => ({
    key,
    turns: props.report.turns.filter((t) => t.chain_id === key),
    items: props.report.items.filter((i) => i.chain_id === key),
  })),
)
const selected = ref('')
const latestFeedback = computed(() => [...props.report.turns].reverse().find((t) => t.feedback))
const ready = computed(() => props.report.report_status === 'ready')
const statusText = computed(() => {
  const s = props.report.report_status
  if (busy(props.report)) return '正在分析作答，完成后这里会自动更新。你可以先回看逐题记录。'
  if (s === 'insufficient') return '没有有效作答，本场不计分。'
  if (!props.configured) return '尚未配置文本模型，仍可回看问答。请在模型设置中配置后生成报告。'
  if (s === 'needs_review')
    return '评分已保存，后续诊断未完成。可以先查看已有评分，或重试生成完整报告。'
  if (s === 'failed') return '分析未完成。请检查模型连接及额度后重试，原始作答已保存。'
  return '这场面试尚无报告。生成时会将相关资料与作答发送给已配置的模型。'
})
</script>
<template>
  <section class="panel lead">
    <div class="line">
      <span class="eyebrow">{{ overview ? '最近一次面试' : '面试分析报告' }}</span
      ><button v-if="overview" class="link" @click="emit('open', report.public_id)">
        查看完整报告<ArrowRight />
      </button>
    </div>
    <div class="headline">
      <div
        v-if="report.score != null"
        class="ring"
        :style="{ background: `conic-gradient(#17866c ${report.score}%, #dfede7 0)` }"
      >
        <div>
          <b>{{ report.score }}</b
          ><small>综合得分</small>
        </div>
      </div>
      <div class="intro">
        <h2>
          {{ report.module }} <span class="pill">{{ report.mode }}模式</span>
        </h2>
        <p v-if="report.project">{{ report.project }}</p>
        <small
          >{{ date(report.completed_at) }} · {{ report.total - report.followups }} 道主问题 ·
          {{ report.followups }} 次追问 · {{ report.answered }} 次作答</small
        >
        <p v-if="ready" class="hint">
          {{ report.score == null ? '证据不足，暂不计分 · ' : '' }}评价覆盖率
          {{ percent(report.coverage) }} · {{ assessed }} /
          {{ Object.keys(rubric).length }} 个维度已评估
        </p>
      </div>
    </div>
    <div v-if="!ready" class="notice" role="status">
      <Clock v-if="busy(report)" /><Warning v-else />
      <div>
        <b>{{ states[report.report_status] }}</b>
        <p>{{ statusText }}</p>
      </div>
      <template v-if="!busy(report) && report.answered">
        <button v-if="!configured" class="link" @click="emit('settings')">模型设置</button>
        <button v-else class="link" :disabled="sending" @click="emit('generate')">
          <Refresh />{{
            ['failed', 'needs_review'].includes(report.report_status) ? '重试生成' : '生成报告'
          }}
        </button>
      </template>
    </div>
    <div v-if="overview && !ready && latestFeedback" class="review">
      <small>最近一题的点评 · 非整场评分</small>
      <p>
        <b>{{ latestFeedback.question }}</b>
      </p>
      <p>{{ latestFeedback.feedback }}</p>
    </div>
    <div v-if="benefits.length || gaps.length" class="pair notes">
      <div v-if="benefits.length">
        <b>已做到</b>
        <p>{{ benefits.slice(0, overview ? 2 : 6).join('；') }}</p>
      </div>
      <div v-if="gaps.length">
        <b>待加强</b>
        <p>{{ gaps.slice(0, overview ? 2 : 6).join('；') }}</p>
      </div>
    </div>
    <div v-if="report.next_step" class="advice"><b>下次练习</b> {{ report.next_step }}</div>
  </section>
  <div class="pair" v-if="assessed || ready || history.length">
    <section class="panel">
      <h2>能力画像</h2>
      <small>{{ report.module }} · 本场有效维度</small>
      <GrowthChart v-if="assessed >= 3" :dimensions="report.dimensions" />
      <div v-else class="mini">
        <small>至少评估 3 个维度后展示雷达图</small>
        <div v-for="(v, k) in report.dimensions" :key="k" class="bar">
          <span>{{ k }}</span
          ><i><em :style="{ width: v + '%' }" /></i><b>{{ v }}</b>
        </div>
      </div>
    </section>
    <section class="panel">
      <h2>成绩趋势</h2>
      <small>{{ report.module }} · 截至本场，最近 10 次同量表评分</small>
      <GrowthChart v-if="history.length >= 2" :series="history" @open="emit('open', $event)" />
      <div v-else class="mini">
        <b>{{ history.length ? '已记录首次有效评分' : '暂无可比较的得分' }}</b
        ><small>两次同类评分后可查看变化趋势</small>
      </div>
    </section>
  </div>
  <template v-if="!overview">
    <section v-if="ready || report.items.length" class="panel">
      <h2>分维度评分</h2>
      <small>同一维度取各追问链的平均等级，按量表权重计算总分。未评估不计为零分。</small>
      <div class="dimensions">
        <div v-for="(weight, k) in rubric" :key="k" class="bar">
          <span
            >{{ k }} <small>{{ percent(weight) }}</small></span
          ><i><em :style="{ width: (report.dimensions[k] || 0) + '%' }" /></i
          ><b>{{ report.dimensions[k] ?? '未评估' }}</b>
        </div>
      </div>
      <small v-if="report.module === '英语面试'">没有语音证据时，不评价流利度和发音。</small>
    </section>
    <section class="panel">
      <div class="line">
        <h2>逐题复盘</h2>
        <select aria-label="按评分维度筛选" v-model="selected">
          <option value="">全部维度</option>
          <option v-for="k in Object.keys(report.dimensions)" :key="k">{{ k }}</option>
        </select>
      </div>
      <p v-if="!chains.length" class="hint">本场没有问题记录。</p>
      <details
        v-for="(c, i) in chains"
        :key="c.key"
        v-show="!selected || c.items.some((x) => x.dimension === selected)"
        class="chain"
        :open="i === 0 || !!selected"
      >
        <summary>
          {{ i + 1 }}. {{ c.turns[0].question }}
          <small v-if="c.turns.length > 1"> · {{ c.turns.length - 1 }} 次追问</small>
        </summary>
        <div v-for="t in c.turns" class="review" :key="t.question_id">
          <b v-if="t.parent_id">追问 · {{ t.question }}</b>
          <small>{{ t.question_id }} · 你的回答</small>
          <p>{{ t.answer_status === 'skipped' ? '已跳过' : t.answer || '无有效回答' }}</p>
          <template v-if="t.voice">
            <VoiceReply :clip="t.voice" />
            <small>语音复盘 · 停顿仅供练习参考</small>
            <p v-for="tip in t.voice.tips" :key="tip">{{ tip }}</p>
            <button v-if="t.practice_phrase" @click="practice(t.practice_phrase)">▶ 慢速跟读改进示例</button>
          </template>
          <template v-if="t.feedback"
            ><small>AI 点评</small>
            <p>{{ t.feedback }}</p></template
          >
        </div>
        <div v-for="item in c.items" :key="item.dimension" class="evidence">
          <b>{{ item.dimension }} · {{ item.level == null ? '未评估' : item.level + ' / 4' }}</b>
          <p>{{ item.null_reason || item.reason }}</p>
          <blockquote v-for="(q, n) in item.quotes" :key="n">
            {{ q.question_id }} · “{{ q.text }}”
          </blockquote>
          <p v-if="item.met.length">已做到：{{ item.met.join('；') }}</p>
          <p v-if="item.missing.length">待加强：{{ item.missing.join('；') }}</p>
        </div>
      </details>
    </section>
    <section class="panel" v-if="report.weaknesses.length">
      <h2>项目薄弱点</h2>
      <div class="evidence" v-for="(w, i) in report.weaknesses" :key="i">
        <b>{{ w.category }}</b>
        <p>{{ w.reason }}</p>
        <p>建议：{{ w.task }}</p>
      </div>
    </section>
  </template>
</template>
