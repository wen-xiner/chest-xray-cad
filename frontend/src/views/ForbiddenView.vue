<script setup>
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()

function goHome() {
  router.replace('/')
}
</script>

<template>
  <div class="state-page">
    <div class="code">403</div>
    <h1>没有访问权限</h1>
    <p>当前账号的角色不包含访问该页面所需的权限。</p>
    <p v-if="route.query.from" class="hint">目标页面：{{ route.query.from }}</p>
    <button type="button" @click="goHome">返回首页</button>
  </div>
</template>

<style scoped>
.state-page {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  height: 100vh;
  padding: 24px;
  text-align: center;
}

.code {
  font-size: 56px;
  font-weight: 600;
  color: var(--color-primary);
  line-height: 1;
}

h1 {
  margin: 4px 0 0;
  font-size: 18px;
  font-weight: 600;
}

p {
  margin: 0;
  font-size: 13px;
  color: var(--color-muted);
}

.hint {
  font-family: Consolas, Monaco, monospace;
  font-size: 12px;
}

button {
  margin-top: 12px;
  padding: 8px 20px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius);
  background: var(--color-panel);
  color: var(--color-text);
  font-size: 13px;
  cursor: pointer;
}

button:hover {
  border-color: var(--color-primary);
  color: var(--color-primary);
}
</style>
