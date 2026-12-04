<script setup>
import { computed } from 'vue'

const props = defineProps({
  page: { type: Number, default: 1 },
  pageSize: { type: Number, default: 20 },
  total: { type: Number, default: 0 },
  pages: { type: Number, default: 0 },
})

const emit = defineEmits(['update:page'])

/** 最多显示 7 个页码，两侧用省略号，避免页数多时撑满一行 */
const pageList = computed(() => {
  const total = props.pages
  const current = props.page
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1)

  if (current <= 4) return [1, 2, 3, 4, 5, '...', total]
  if (current >= total - 3) return [1, '...', total - 4, total - 3, total - 2, total - 1, total]
  return [1, '...', current - 1, current, current + 1, '...', total]
})

const rangeText = computed(() => {
  if (props.total === 0) return '共 0 条'
  const start = (props.page - 1) * props.pageSize + 1
  const end = Math.min(props.page * props.pageSize, props.total)
  return `第 ${start}–${end} 条，共 ${props.total} 条`
})

function go(target) {
  if (target === '...' || target === props.page) return
  if (target < 1 || target > props.pages) return
  emit('update:page', target)
}
</script>

<template>
  <div class="pagination">
    <span class="range">{{ rangeText }}</span>
    <div class="pager">
      <button type="button" :disabled="page <= 1" @click="go(page - 1)">上一页</button>
      <button
        v-for="(item, index) in pageList"
        :key="`${item}-${index}`"
        type="button"
        class="page"
        :class="{ active: item === page, ellipsis: item === '...' }"
        :disabled="item === '...'"
        @click="go(item)"
      >
        {{ item }}
      </button>
      <button type="button" :disabled="page >= pages" @click="go(page + 1)">下一页</button>
    </div>
  </div>
</template>

<style scoped>
.pagination {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 4px 2px;
  flex-wrap: wrap;
}

.range {
  font-size: 12.5px;
  color: var(--color-muted);
}

.pager {
  display: flex;
  align-items: center;
  gap: 4px;
}

.pager button {
  min-width: 30px;
  height: 28px;
  padding: 0 9px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  background: var(--color-panel);
  color: var(--color-text);
  font-size: 12.5px;
  cursor: pointer;
}

.pager button:hover:not(:disabled):not(.active) {
  border-color: var(--color-primary);
  color: var(--color-primary);
}

.pager button:disabled {
  color: #b9c0c9;
  cursor: not-allowed;
}

.pager button.active {
  border-color: var(--color-primary);
  background: var(--color-primary);
  color: #fff;
}

.pager button.ellipsis {
  border: none;
  background: transparent;
  cursor: default;
}
</style>
