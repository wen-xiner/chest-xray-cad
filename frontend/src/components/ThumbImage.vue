<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'

import { fetchThumbnail } from '@/api/images'

const props = defineProps({
  imageId: { type: Number, required: true },
  alt: { type: String, default: '影像缩略图' },
})

const src = ref('')
const state = ref('loading')
let objectUrl = ''

function release() {
  if (objectUrl) {
    URL.revokeObjectURL(objectUrl)
    objectUrl = ''
  }
}

async function load() {
  state.value = 'loading'
  src.value = ''
  release()
  try {
    const blob = await fetchThumbnail(props.imageId)
    objectUrl = URL.createObjectURL(blob)
    src.value = objectUrl
    state.value = 'ok'
  } catch {
    state.value = 'error'
  }
}

watch(() => props.imageId, load, { immediate: true })
onBeforeUnmount(release)
</script>

<template>
  <div class="thumb">
    <img v-if="state === 'ok'" :src="src" :alt="alt" loading="lazy" />
    <span v-else-if="state === 'loading'" class="placeholder">…</span>
    <span v-else class="placeholder error" title="缩略图加载失败">!</span>
  </div>
</template>

<style scoped>
.thumb {
  width: 46px;
  height: 46px;
  display: grid;
  place-items: center;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  background: #f2f4f7;
  overflow: hidden;
  flex-shrink: 0;
}

.thumb img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}

.placeholder {
  font-size: 13px;
  color: var(--color-muted);
}

.placeholder.error {
  color: var(--color-danger);
  font-weight: 600;
}
</style>
