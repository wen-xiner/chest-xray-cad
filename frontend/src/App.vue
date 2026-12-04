<script setup>
// 全局只负责路由出口，带导航的页面由 layouts/MainLayout 承载
</script>

<template>
  <router-view />
</template>

<style>
:root {
  --color-bg: #f5f6f8;
  --color-panel: #ffffff;
  --color-text: #1f2329;
  --color-muted: #6b7280;
  --color-border: #e3e6eb;
  --color-primary: #2563eb;
  --color-primary-hover: #1d4ed8;
  --color-danger: #dc2626;
  --color-success: #16a34a;
  --color-warning: #d97706;
  --radius: 6px;
}

* {
  box-sizing: border-box;
}

html,
body,
#app {
  height: 100%;
}

body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, 'Microsoft YaHei', 'PingFang SC',
    'Helvetica Neue', Arial, sans-serif;
  font-size: 14px;
  line-height: 1.6;
  background: var(--color-bg);
  color: var(--color-text);
  -webkit-font-smoothing: antialiased;
}

a {
  color: var(--color-primary);
  text-decoration: none;
}

button,
input,
select,
textarea {
  font-family: inherit;
}

/* 统一滚动条，避免不同页面宽度跳动 */
::-webkit-scrollbar {
  width: 9px;
  height: 9px;
}

::-webkit-scrollbar-thumb {
  background: #cfd5dd;
  border-radius: 5px;
}

::-webkit-scrollbar-thumb:hover {
  background: #b6bfc9;
}

::-webkit-scrollbar-track {
  background: transparent;
}
</style>
