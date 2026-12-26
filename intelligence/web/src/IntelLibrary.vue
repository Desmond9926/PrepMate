<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElDrawer, ElMessage, ElMessageBox } from 'element-plus'
import { Collection, Delete, Link, Search, Star, StarFilled } from '@element-plus/icons-vue'
import { api, message } from './api'
import type { Evidence } from './conversation'

interface IntelItem {
  id: number
  created: string
  favorite: boolean
  message: string
  topic: string
  category: string
  school: string
  college: string
  years: number[]
  stage: string
  degree: string
  special: boolean
  preview: string
  evidence_count: number
  official: boolean
}
interface IntelDetail extends IntelItem {
  reply: {
    answer: string
    heading?: string
    results: Evidence[]
  }
}

const open = defineModel<boolean>({ required: true })
const props = defineProps<{ initialId?: number }>()
const items = ref<IntelItem[]>([])
const selected = ref<IntelDetail>()
const query = ref('')
const activeSchool = ref('')
const favoritesOnly = ref(false)
const loading = ref(false)
const detailLoading = ref(false)
const deleting = ref(false)
const error = ref('')
let searchRevision = 0
let detailRevision = 0

const schools = computed(() => [...new Set(items.value.map((item) => item.school).filter(Boolean))].sort())
const visibleItems = computed(() =>
  items.value.filter(
    (item) => (!favoritesOnly.value || item.favorite) && (!activeSchool.value || item.school === activeSchool.value),
  ),
)
const grouped = computed(() => {
  const groups = new Map<string, IntelItem[]>()
  for (const item of visibleItems.value) {
    const key = item.school || '其他情报'
    groups.set(key, [...(groups.get(key) || []), item])
  }
  return [...groups.entries()]
})
const date = (raw: string) =>
  new Date(raw).toLocaleString('zh-CN', {
    year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
  })
const target = (item: IntelItem) =>
  [item.school, item.college, item.years.map((year) => `${year}级`).join('、'), item.category, item.degree].filter(Boolean).join(' · ')

async function loadList(term = query.value) {
  const revision = ++searchRevision
  loading.value = true
  error.value = ''
  try {
    const result = await api<IntelItem[]>('/intel' + (term.trim() ? '?q=' + encodeURIComponent(term.trim()) : ''))
    if (revision !== searchRevision) return
    items.value = result
    if (selected.value && !result.some((item) => item.id === selected.value?.id)) selected.value = undefined
  } catch (e) {
    if (revision === searchRevision) error.value = message(e)
  } finally {
    if (revision === searchRevision) loading.value = false
  }
}
async function selectItem(id: number) {
  const revision = ++detailRevision
  detailLoading.value = true
  selected.value = undefined
  try {
    selected.value = await api<IntelDetail>('/intel/' + id)
  } catch (e) {
    if (revision === detailRevision) ElMessage.warning('这条情报可能已移除：' + message(e))
  } finally {
    if (revision === detailRevision) detailLoading.value = false
  }
}
async function toggleFavorite(item: IntelItem | IntelDetail) {
  try {
    const result = await api<{ favorite: boolean }>(`/intel/${item.id}/favorite?value=${!item.favorite}`, 'PUT')
    item.favorite = result.favorite
    const listed = items.value.find((candidate) => candidate.id === item.id)
    if (listed) listed.favorite = result.favorite
  } catch (e) {
    ElMessage.error(message(e))
  }
}
async function removeItem(item: IntelDetail) {
  try {
    await ElMessageBox.confirm('删除后这条情报会从情报库移除，对话内容仍保留。', '删除情报', {
      confirmButtonText: '删除', cancelButtonText: '保留', type: 'warning',
    })
    deleting.value = true
    await api('/intel/' + item.id, 'DELETE')
    items.value = items.value.filter((candidate) => candidate.id !== item.id)
    selected.value = undefined
    ElMessage.success('已从情报库删除')
  } catch (e) {
    if (e !== 'cancel' && e !== 'close') ElMessage.error(message(e))
  } finally {
    deleting.value = false
  }
}
watch(query, () => {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => loadList(), 220)
})
let searchTimer = 0
watch(open, (isOpen) => {
  if (!isOpen) {
    selected.value = undefined
    query.value = ''
    activeSchool.value = ''
    favoritesOnly.value = false
    return
  }
  loadList('').then(() => {
    if (props.initialId) selectItem(props.initialId)
  })
}, { immediate: true })
watch(() => props.initialId, (id) => {
  if (open.value && id) selectItem(id)
})
</script>

<template>
  <ElDrawer v-model="open" title="我的情报库" size="min(1120px, 100%)" destroy-on-close :close-on-click-modal="false">
    <div class="intel-library">
      <section class="intel-catalog" aria-label="已归档情报">
        <p class="note">有原文依据的检索结果自动保存。下次打开可直接回看，不会重新检索。</p>
        <label class="intel-search"><Search /><input v-model="query" placeholder="搜索院校、通知、问题或原文" aria-label="搜索情报" /></label>
        <div class="intel-filter-row">
          <button :class="{ active: !favoritesOnly }" @click="favoritesOnly = false">全部 · {{ items.length }}</button>
          <button :class="{ active: favoritesOnly }" @click="favoritesOnly = true"><Star />收藏</button>
        </div>
        <div class="intel-school-filters">
          <button :class="{ active: !activeSchool }" @click="activeSchool = ''">所有院校</button>
          <button v-for="school in schools" :key="school" :class="{ active: activeSchool === school }" @click="activeSchool = activeSchool === school ? '' : school">{{ school }}</button>
        </div>
        <p v-if="error" class="err" role="alert">{{ error }}</p>
        <p v-else-if="loading" class="intel-empty">正在查找本机保存的情报…</p>
        <template v-else-if="grouped.length">
          <div v-for="[school, entries] in grouped" :key="school" class="intel-group">
            <h3>{{ school }} <small>{{ entries.length }} 条</small></h3>
            <button v-for="item in entries" :key="item.id" class="intel-card" :class="{ chosen: selected?.id === item.id }" @click="selectItem(item.id)">
              <span class="intel-card-title">{{ item.category }}<StarFilled v-if="item.favorite" /></span>
              <span v-if="item.school || item.college || item.years.length" class="intel-card-target">{{ target(item) }}</span>
              <span class="intel-card-preview">{{ item.preview }}</span>
              <small>{{ date(item.created) }} · {{ item.evidence_count }} 条依据</small>
            </button>
          </div>
        </template>
        <div v-else class="intel-empty"><Collection /><strong>{{ favoritesOnly ? '还没有收藏的情报' : '没有找到相关情报' }}</strong><span>{{ query ? '试试学校名称、年份或通知里的关键词。' : '查到有原文依据的招生信息后，会自动保存在这里。' }}</span></div>
      </section>

      <section class="intel-detail" aria-label="情报详情">
        <div v-if="detailLoading" class="intel-empty">正在从本机载入归档…</div>
        <div v-else-if="selected" class="intel-detail-content">
          <div class="intel-detail-actions">
            <button class="secondary" @click="toggleFavorite(selected)"><StarFilled v-if="selected.favorite" /><Star v-else />{{ selected.favorite ? '已收藏' : '收藏' }}</button>
            <button class="secondary danger-button" :disabled="deleting" @click="removeItem(selected)"><Delete />删除</button>
          </div>
          <p class="intel-detail-time">归档于 {{ date(selected.created) }}</p>
          <h2>{{ selected.reply.heading || selected.category }}</h2>
          <p class="intel-detail-target">{{ target(selected) }}</p>
          <p class="intel-original-question">{{ selected.message }}</p>
          <p class="answer intel-detail-answer">{{ selected.reply.answer }}</p>
          <div class="intel-detail-sources">
            <h3>当时使用的原文依据 <small>{{ selected.evidence_count }} 条</small></h3>
            <article v-for="(source, index) in selected.reply.results" :key="`${source.url}-${index}`" class="evidence">
              <div class="source-open intel-source-title"><span class="cite-no">{{ index + 1 }}</span><span class="source-text"><strong>{{ source.title }}</strong><small>{{ source.origin === 'official' ? '官网检索' : '本地已审核' }} · {{ source.year || '' }} {{ source.passages[0]?.locator || '未取得正文定位' }}</small></span></div>
              <div class="source-more">
                <p v-if="source.note">{{ source.scope }}{{ source.scope && source.note ? ' · ' : '' }}{{ source.note }}</p>
                <blockquote v-for="(passage, partIndex) in source.passages" :key="partIndex"><small>{{ passage.locator }}</small>{{ passage.text || '本次未能提取正文，可通过原始链接核对。' }}</blockquote>
                <div class="source-actions"><a :href="source.url" target="_blank" rel="noopener noreferrer"><Link />查看原文</a><a v-if="source.pdf_url && source.pdf_url !== source.url" :href="source.pdf_url" target="_blank" rel="noopener noreferrer">查看 PDF</a></div>
              </div>
            </article>
          </div>
        </div>
        <div v-else class="intel-empty intel-detail-placeholder"><Collection /><strong>选择一条情报查看详情</strong><span>回答和来源摘录保存在本机，可随时回看。</span></div>
      </section>
    </div>
  </ElDrawer>
</template>
