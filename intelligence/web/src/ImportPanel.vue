<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElDrawer, ElMessage } from 'element-plus'
import { Right, Check } from '@element-plus/icons-vue'
import { api, message, type Source, type Draft, type Library, type Annotation } from './api'

const open = defineModel<boolean>({ required: true })
defineProps<{ drafts: Library['drafts']; modelEnabled: boolean }>()
const emit = defineEmits<{ changed: []; published: [source: Source] }>()
const initial = () => ({
  kind: 'policy',
  filename: '',
  url: '',
  published_at: '',
  school: '',
  college: '',
  year: new Date().getFullYear() + 1,
  stage: '预报名',
  channel: '推免接收',
  major: '',
  special: '',
  author: '',
  mentor: '',
  profile: '',
})
const f = reactive(initial()),
  content = ref(''),
  file = ref<File>(),
  mode = ref('粘贴原文'),
  status = ref(''),
  error = ref('')
const draft = ref<Draft>(),
  picks = ref<(Annotation & { checked: boolean })[]>([])
const selected = computed(() => picks.value.filter((i) => i.checked))
async function handle(label: string, fn: () => Promise<void>) {
  if (status.value) return
  status.value = label
  error.value = ''
  try {
    await fn()
  } catch (e) {
    error.value = message(e)
  } finally {
    status.value = ''
  }
}
function edit(d: Draft) {
  draft.value = d
  picks.value = d.blocks.map((b, index) => ({
    index,
    checked: false,
    topic: '',
    value: b.text.length <= 300 ? b.text : '',
    state: d.meta.kind === 'policy' ? '待确认' : '参考',
    audience: '通用',
  }))
}
function readDraft(id: string) {
  handle('读取中', async () => edit(await api<Draft>('/imports/' + id)))
}
function importFile() {
  handle('解析中', async () => {
    const data = new FormData(),
      meta = { kind: f.kind, filename: f.filename, url: f.url, published_at: f.published_at || null }
    data.set(
      'metadata',
      JSON.stringify(
        f.kind === 'policy'
          ? {
              ...meta,
              scope: {
                school: f.school,
                college: f.college,
                admission_year: f.year,
                stage: f.stage,
                channel: f.channel,
                major: f.major || null,
                special_program: f.special || null,
              },
            }
          : { ...meta, mentor_id: f.mentor, author: f.author, profile_url: f.profile },
      ),
    )
    if (mode.value === '粘贴原文') data.set('text', content.value)
    else if (file.value) data.set('file', file.value)
    else throw Error('请选择需要导入的文件')
    const result = await api<Draft>('/imports', 'POST', data)
    if (result.reviews) throw Error('相同材料已发布，无需重复导入。')
    edit(result)
    emit('changed')
    file.value = undefined
    content.value = ''
    Object.assign(f, initial())
  })
}
function discard() {
  handle('放弃中', async () => {
    if (!draft.value || !window.confirm('放弃此未发布草稿？这不会影响已发布的资料。')) return
    await api('/imports/' + draft.value.id, 'DELETE')
    draft.value = undefined
    emit('changed')
  })
}
function suggest() {
  handle('分析中', async () => {
    if (
      !window.confirm(
        '将这份草稿的全部原文片段发送到已配置的外部模型，覆盖相应的候选标注。请确认属于可发送的公开材料。仍需逐条核对和勾选。',
      )
    )
      return
    const data = await api<{ items: Annotation[] }>(`/imports/${draft.value!.id}/suggest`, 'POST')
    for (const item of data.items) Object.assign(picks.value[item.index], item, { checked: false })
    ElMessage.success('已填写候选标注。请勾选核对过的片段。')
  })
}
function publish() {
  handle('发布中', async () => {
    const items = selected.value.map(({ checked, ...i }) => i)
    if (!items.length || items.some((i) => !i.topic.trim() || !i.value.trim()))
      throw Error('请至少勾选一条原文，并填好事项和说明')
    const result = await api<{ sources: Source[] }>(`/imports/${draft.value!.id}/publish`, 'POST', {
      items,
    })
    draft.value = undefined
    open.value = false
    ElMessage.success(`已发布 ${items.length} 条依据`)
    emit('published', result.sources[0])
  })
}
function switchInput(name: string) {
  if (mode.value === name) return
  mode.value = name
  file.value = undefined
}
function showDrafts() {
  draft.value = undefined
  error.value = ''
}
</script>

<template>
  <ElDrawer
    v-model="open"
    size="min(650px, 100%)"
    :title="draft ? '核对与发布' : '导入公开资料'"
    :close-on-click-modal="false"
    :close-on-press-escape="!status"
    :show-close="!status"
    @close="error = ''"
  >
    <div v-if="!draft">
      <section v-if="drafts.length" class="draftlist">
        <b>待审核</b
        ><button v-for="d in drafts" :key="d.id" @click="readDraft(d.id)">
          {{ d.title }} · v{{ d.version }}<Right />
        </button>
      </section>
      <p class="note">手动提供内容，来源链接仅用于引用，不自动读取网页。请排除个人信息。</p>
      <form id="upload" @submit.prevent="importFile">
        <div class="fields">
          <label
            >资料类型<select v-model="f.kind">
              <option value="policy">招生政策</option>
              <option value="mentor_paper">导师论文</option>
            </select></label
          >
          <label>发布日期（可空）<input type="date" v-model="f.published_at" /></label>
          <label class="wide"
            >资料标题<input
              required
              maxlength="250"
              v-model.trim="f.filename"
              placeholder="填写原始通知或论文标题"
          /></label>
          <label class="wide"
            >来源链接<input required type="url" v-model.trim="f.url" placeholder="https://…"
          /></label>
          <template v-if="f.kind === 'policy'">
            <label>学校<input required v-model.trim="f.school" /></label
            ><label>院系<input required v-model.trim="f.college" /></label>
            <label
              >入学年度<input type="number" required min="2000" max="2100" v-model.number="f.year"
            /></label>
            <label
              >通知阶段<input required v-model.trim="f.stage" list="stages" /><datalist id="stages">
                <option>预报名</option>
                <option>接收细则</option>
                <option>复试</option>
              </datalist></label
            >
            <label>招生渠道<input required v-model.trim="f.channel" /></label
            ><label>限定专业（可空）<input v-model.trim="f.major" /></label>
            <label class="wide">限定专项（可空）<input v-model.trim="f.special" /></label>
          </template>
          <template v-else
            ><label>作者姓名<input required v-model.trim="f.author" /></label
            ><label
              >导师编号<input
                required
                v-model.trim="f.mentor"
                placeholder="为同一导师填写相同编号" /></label
            ><label class="wide"
              >核对作者的主页<input type="url" required v-model.trim="f.profile" /></label
          ></template>
        </div>
        <div class="switch">
          <button
            v-for="m in ['粘贴原文', '上传文件']"
            type="button"
            :class="{ active: mode === m }"
            @click="switchInput(m)"
          >
            {{ m }}
          </button>
        </div>
        <textarea
          v-if="mode === '粘贴原文'"
          maxlength="120000"
          v-model="content"
          required
          rows="5"
          placeholder="每行作为一条片段。请保留适用对象、否定和例外条件。"
        ></textarea>
        <label v-else class="drop"
          >文字 PDF、DOCX、UTF-8 TXT · 最多 8 MB<input
            type="file"
            accept=".pdf,.docx,.txt"
            @change="file = ($event.target as HTMLInputElement).files?.[0]"
        /></label>
      </form>
    </div>
    <div v-else>
      <h2>{{ draft.meta.filename }}</h2>
      <p class="note">
        版本 {{ draft.version }} · 共
        {{
          draft.blocks.length
        }}
        个片段。仅发布勾选的原文。新版本发布将替代本资料在检索中的旧版，请选全需要保留的条款。跨年度用相同事项名方便对比。
      </p>
      <div class="row">
        <button
          class="text"
          :disabled="!!status"
          @click="showDrafts"
        >
          返回草稿列表</button
        ><button v-if="modelEnabled" :disabled="!!status" class="secondary" @click="suggest">
          请求模型建议
        </button>
      </div>
      <div class="review" v-for="(p, index) in picks" :key="index">
        <label class="check"
          ><input type="checkbox" v-model="p.checked" />{{ draft.blocks[index].locator }}
          <span v-if="!p.checked && p.topic" class="tag">有建议</span></label
        >
        <p class="excerpt">{{ draft.blocks[index].text }}</p>
        <div v-if="p.checked" class="fields">
          <label class="wide"
            >{{ draft.meta.kind === 'policy' ? '事项' : '研究主题'
            }}<input v-model="p.topic" maxlength="70" placeholder="例如：专家推荐信"
          /></label>
          <template v-if="draft.meta.kind === 'policy'"
            ><label
              >适用对象<select v-model="p.audience">
                <option>通用</option>
                <option>硕士</option>
                <option>直博</option>
              </select></label
            ><label
              >清单分类<select v-model="p.state">
                <option>待确认</option>
                <option>必做</option>
                <option>免交</option>
                <option>参考</option>
              </select></label
            ></template
          >
          <label class="wide"
            >核对后的说明<textarea
              maxlength="300"
              rows="2"
              v-model="p.value"
              placeholder="保留具体的条件、日期和单位"
            ></textarea>
          </label>
        </div>
      </div>
      <button :disabled="!!status" class="danger" @click="discard">放弃此草稿</button>
    </div>
    <template #footer
      ><div class="err" role="alert" v-if="error">{{ error }}</div>
      <div class="row">
        <small>{{ draft ? `已核对 ${selected.length} 条` : '仅保存到本机' }}</small>
        <button class="primary" type="submit" form="upload" v-if="!draft" :disabled="!!status">
          {{ status || '解析并核对' }}<Right />
        </button>
        <button v-else class="primary" :disabled="!selected.length || !!status" @click="publish">
          <Check />{{ status || '确认发布' }}
        </button>
      </div></template
    >
  </ElDrawer>
</template>
