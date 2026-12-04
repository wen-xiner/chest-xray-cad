<script setup>
import { useRouter } from 'vue-router'

const router = useRouter()
</script>

<template>
  <div class="state-page">
    <div class="code">404</div>
    <h1>页面不存在</h1>
    <p>该地址没有对应的页面，可能是链接过期或输入有误。</p>
    <button type="button" @click="router.replace('/')">返回首页</button>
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
  color: var(--color-muted);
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
