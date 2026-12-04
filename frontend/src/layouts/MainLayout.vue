<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useAuthStore } from '@/stores/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

/** 导航项按权限过滤：看不到也点不进，比点进去再报 403 体验好 */
const navItems = [
  { name: 'images', label: '影像管理', permission: 'image:read' },
  { name: 'workbench', label: '阅片工作台', permission: 'image:read' },
  { name: 'reports', label: '诊断报告', permission: 'report:read' },
  { name: 'admin', label: '系统管理', permission: 'user:read' },
]

const visibleNav = computed(() => navItems.filter((item) => auth.can(item.permission)))
const roleNames = computed(() => (auth.user?.roles || []).map((role) => role.name).join(' / '))
// 管理员账号的姓名本身就叫"系统管理员"，此时再并排显示角色会看着像重复
const showRoles = computed(() => Boolean(roleNames.value) && roleNames.value !== auth.displayName)

function signOut() {
  auth.signOut()
  router.replace({ name: 'login' })
}
</script>

<template>
  <div class="layout">
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-mark">CXR</div>
        <div class="brand-text">
          <strong>胸片辅助诊断</strong>
          <span>科研原型</span>
        </div>
      </div>

      <nav class="nav">
        <router-link
          v-for="item in visibleNav"
          :key="item.name"
          :to="{ name: item.name }"
          class="nav-item"
          active-class="is-active"
        >
          {{ item.label }}
        </router-link>
      </nav>

      <div class="sidebar-foot">
        <p>仅供科研与教学使用</p>
        <p>不作为临床诊断依据</p>
      </div>
    </aside>

    <div class="main">
      <header class="topbar">
        <h1>{{ route.meta.title || '' }}</h1>
        <div class="account">
          <div class="account-info">
            <span class="name">{{ auth.displayName }}</span>
            <span v-if="showRoles" class="roles">{{ roleNames }}</span>
          </div>
          <button type="button" class="signout" @click="signOut">退出</button>
        </div>
      </header>

      <main class="content">
        <router-view />
      </main>
    </div>
  </div>
</template>

<style scoped>
.layout {
  display: flex;
  height: 100vh;
  overflow: hidden;
}

/* ---- 侧边栏 ---- */
.sidebar {
  display: flex;
  flex-direction: column;
  width: 216px;
  flex-shrink: 0;
  background: #1b2430;
  color: #cfd6e0;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 18px 16px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.brand-mark {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 8px;
  background: var(--color-primary);
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.5px;
}

.brand-text {
  display: flex;
  flex-direction: column;
  line-height: 1.35;
}

.brand-text strong {
  font-size: 14px;
  color: #fff;
}

.brand-text span {
  font-size: 11px;
  color: #7f8b9c;
}

.nav {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 12px 8px;
  flex: 1;
}

.nav-item {
  padding: 9px 12px;
  border-radius: 6px;
  color: #cfd6e0;
  font-size: 13px;
  text-decoration: none;
  transition: background 0.15s, color 0.15s;
}

.nav-item:hover {
  background: rgba(255, 255, 255, 0.06);
  color: #fff;
}

.nav-item.is-active {
  background: var(--color-primary);
  color: #fff;
}

.sidebar-foot {
  padding: 12px 16px 16px;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
}

.sidebar-foot p {
  margin: 0;
  font-size: 11px;
  line-height: 1.6;
  color: #6b7787;
}

/* ---- 主区 ---- */
.main {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
}

.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 56px;
  padding: 0 20px;
  background: var(--color-panel);
  border-bottom: 1px solid var(--color-border);
  flex-shrink: 0;
}

.topbar h1 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}

.account {
  display: flex;
  align-items: center;
  gap: 12px;
}

.account-info {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  line-height: 1.3;
}

.account-info .name {
  font-size: 13px;
  font-weight: 500;
}

.account-info .roles {
  font-size: 11px;
  color: var(--color-muted);
}

.signout {
  padding: 5px 12px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius);
  background: transparent;
  color: var(--color-muted);
  font-size: 12px;
  cursor: pointer;
}

.signout:hover {
  border-color: var(--color-danger);
  color: var(--color-danger);
}

.content {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 20px;
}
</style>
