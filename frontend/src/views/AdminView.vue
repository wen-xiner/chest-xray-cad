<script setup>
import { computed, ref } from 'vue'

import AuditPanel from '@/components/admin/AuditPanel.vue'
import ModelPanel from '@/components/admin/ModelPanel.vue'
import UserPanel from '@/components/admin/UserPanel.vue'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()

const TABS = [
  { key: 'users', label: '用户与权限', permission: 'user:read' },
  { key: 'audit', label: '审计日志', permission: 'audit:read' },
  { key: 'models', label: '模型版本', permission: 'model:read' },
]

const visibleTabs = computed(() => TABS.filter((tab) => auth.can(tab.permission)))
const activeTab = ref(visibleTabs.value[0]?.key || 'users')
</script>

<template>
  <div class="admin-page">
    <nav class="tabs">
      <button
        v-for="tab in visibleTabs"
        :key="tab.key"
        type="button"
        class="tab"
        :class="{ active: activeTab === tab.key }"
        @click="activeTab = tab.key"
      >
        {{ tab.label }}
      </button>
    </nav>

    <section class="tab-panel">
      <UserPanel v-if="activeTab === 'users'" />
      <AuditPanel v-else-if="activeTab === 'audit'" />
      <ModelPanel v-else-if="activeTab === 'models'" />
    </section>
  </div>
</template>

<style scoped>
.admin-page {
  display: flex;
  flex-direction: column;
  gap: 0;
  height: 100%;
  min-height: 0;
}

.tabs {
  display: flex;
  gap: 2px;
  border-bottom: 1px solid var(--color-border);
  flex-shrink: 0;
}

.tab {
  padding: 9px 18px;
  border: none;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--color-muted);
  font-size: 13px;
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s;
}

.tab:hover {
  color: var(--color-text);
}

.tab.active {
  color: var(--color-primary);
  border-bottom-color: var(--color-primary);
  font-weight: 500;
}

.tab-panel {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 14px 0 8px;
}
</style>
