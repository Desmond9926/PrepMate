<script setup lang="ts">
import { ref, watch } from 'vue'
import { bearerToken } from './api'
import type { Answer } from './conversation'

const props = defineProps<{ clip: NonNullable<Answer['voice']> }>()
const src = ref('')
const loading = ref(false)
const failed = ref(false)
let request: AbortController | undefined

watch(() => props.clip, (clip, _, cleanup) => {
  failed.value = loading.value = false
  src.value = clip.blob ? URL.createObjectURL(clip.blob) : ''
  cleanup(() => {
    request?.abort()
    if (src.value) URL.revokeObjectURL(src.value)
  })
}, { immediate: true })

async function loadClip() {
  if (loading.value || !props.clip.id) return
  const ctrl = new AbortController()
  request = ctrl
  loading.value = true
  failed.value = false
  try {
    const response = await fetch('/v1/audio/' + encodeURIComponent(props.clip.id) + '/file', {
      headers: { authorization: 'Bearer ' + bearerToken() },
      signal: ctrl.signal,
    })
    if (!response.ok) throw new Error()
    const blob = await response.blob()
    if (!ctrl.signal.aborted) src.value = URL.createObjectURL(blob)
  } catch {
    if (!ctrl.signal.aborted) failed.value = true
  } finally {
    if (!ctrl.signal.aborted) loading.value = false
  }
}
</script>

<template>
  <audio v-if="src" controls :src="src" :autoplay="!clip.blob" aria-label="回听录音" />
  <button v-else type="button" class="listen" :disabled="loading" @click="loadClip">
    {{ loading ? '正在加载…' : failed ? '加载失败，重新加载' : '▶ 回听录音' }}
    · {{ Math.ceil(clip.duration) }} 秒
  </button>
</template>

<style scoped>
audio { display: block; width: min(270px, 60vw); max-width: 100%; height: 40px; }
.listen { color: inherit; font: inherit; padding: 5px 8px; }
</style>
