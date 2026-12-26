<script setup lang="ts">
import { ref } from 'vue'
import { ArrowRight, CopyDocument, Link, DocumentChecked, School } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import type { Evidence } from './conversation'
const props = defineProps<{ item: Evidence; index: number; done: boolean }>()
const emit = defineEmits<{ toggle: [sourceId: string] }>()
const opened = ref(false)
const hostname = (raw: string) => {
  try {
    return new URL(raw).hostname
  } catch {
    return ''
  }
}
async function copy() {
  const x = props.item
  try {
    await navigator.clipboard.writeText(
      [x.title, ...x.passages.map((p) => p.locator + '：' + p.text), x.url, x.source_id]
        .filter(Boolean)
        .join('\n'),
    )
    ElMessage.success('已复制依据与链接')
  } catch {
    ElMessage.info('请选中原文手动复制')
  }
}
</script>
<template>
  <div class="evidence">
    <button class="source-open" :aria-expanded="opened" @click="opened = !opened">
      <span class="cite-no">{{ index + 1 }}</span>
      <span class="source-text"
        ><strong>{{ item.title }}</strong
        ><small
          ><School v-if="item.origin === 'official'" /><DocumentChecked v-else />{{
            item.origin === 'official' ? '官网检索' : '本地已审核'
          }}
          · {{ hostname(item.url) }} · {{ item.passages[0]?.locator || '未取得对应正文' }}</small
        ></span
      >
      <ArrowRight :class="{ rotated: opened }" />
    </button>
    <div class="source-more" v-if="opened">
      <p v-if="item.note">
        {{ [item.scope, item.audience, item.topic, item.state].filter(Boolean).join(' · ') }}<br />{{
          item.note
        }}
      </p>
      <blockquote v-for="(p, i) in item.passages" :key="i">
        <small>{{ p.locator }}</small
        >{{ p.text }}
      </blockquote>
      <div class="source-actions">
        <a :href="item.url" target="_blank" rel="noopener noreferrer"><Link />查看原文</a
        ><a
          v-if="item.pdf_url && item.pdf_url !== item.url"
          :href="item.pdf_url"
          target="_blank"
          rel="noopener noreferrer"
          >查看 PDF</a
        ><button @click="copy"><CopyDocument />复制引用</button>
      </div>
    </div>
    <label v-if="item.source_id && ['必做', '参考'].includes(item.state || '')" class="task-line"
      ><input type="checkbox" :checked="done" @change="emit('toggle', item.source_id!)" />{{
        item.topic
      }}
      · {{ done ? '已完成' : '标记完成' }}</label
    >
  </div>
</template>
