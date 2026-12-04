<script setup>
import { onMounted, reactive, ref } from 'vue'

import { listAuditActions, listAuditLogs } from '@/api/audit'
import PaginationBar from '@/components/PaginationBar.vue'

/** 动作码到中文名的映射，未收录的原样显示，避免新增动作时显示空白 */
const ACTION_LABELS = {
  login: '登录',
  change_password: '修改密码',
  user_create: '新增用户',
  user_update: '修改用户',
  user_disable: '停用账号',
  user_enable: '启用账号',
  user_reset_password: '重置密码',
  image_upload: '上传影像',
  image_quality: '影像初检',
  image_delete: '删除影像',
  report_create: '创建报告',
  report_edit: '编辑报告',
  report_submit: '提交报告',
  report_reject: '驳回报告',
  report_sign: '签发报告',
  report_export: '导出报告',
}

const ACTION_TONE = {
  user_disable: 'danger',
  image_delete: 'danger',
  user_reset_password: 'warn',
  report_reject: 'warn',
  report_sign: 'ok',
  login: 'muted',
}

const filters = reactive({ action: '', username: '', days: '' })
const rows = ref([])
const total = ref(0)
const pages = ref(0)
const page = ref(1)
const pageSize = 20
const loading = ref(false)
const errorText = ref('')
const actions = ref([])

function actionLabel(code) {
  return ACTION_LABELS[code] || code
}

async function loadActions() {
  try {
    actions.value = await listAuditActions()
  } catch {
    actions.value = []
  }
}

async function loadList() {
  loading.value = true
  errorText.value = ''
  try {
    const params = { page: page.value, page_size: pageSize }
    if (filters.action) params.action = filters.action
    if (filters.username.trim()) params.username = filters.username.trim()
    if (filters.days) params.days = Number(filters.days)

    const data = await listAuditLogs(params)
    rows.value = data.items
    total.value = data.total
    pages.value = data.pages
  } catch (err) {
    errorText.value = err.message || '加载失败'
    rows.value = []
  } finally {
    loading.value = false
  }
}

function search() {
  page.value = 1
  loadList()
}

function reset() {
  filters.action = ''
  filters.username = ''
  filters.days = ''
  page.value = 1
  loadList()
}

function changePage(target) {
  page.value = target
  loadList()
}

function fmtTime(value) {
  if (!value) return '—'
  return value.replace('T', ' ').slice(0, 19)
}

function detailText(detail) {
  if (!detail) return '—'
  if (typeof detail === 'string') return detail
  return Object.entries(detail)
    .map(([key, value]) => `${key}=${Array.isArray(value) ? value.join('/') : value}`)
    .join('，')
}

onMounted(async () => {
  await Promise.all([loadActions(), loadList()])
})
</script>

<template>
  <div class="panel">
    <div class="toolbar">
      <form class="filters" @submit.prevent="search">
        <select v-model="filters.action">
          <option value="">全部动作</option>
          <option v-for="item in actions" :key="item.action" :value="item.action">
            {{ actionLabel(item.action) }}（{{ item.count }}）
          </option>
        </select>
        <input v-model="filters.username" placeholder="操作人账号" />
        <select v-model="filters.days">
          <option value="">全部时间</option>
          <option value="1">最近 1 天</option>
          <option value="7">最近 7 天</option>
          <option value="30">最近 30 天</option>
        </select>
        <button type="submit" class="primary">查询</button>
        <button type="button" class="ghost" @click="reset">重置</button>
      </form>

      <span class="readonly-note">审计记录只读，不提供修改与删除</span>
    </div>

    <p v-if="errorText" class="banner error">{{ errorText }}</p>

    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th class="col-time">时间</th>
            <th>操作人</th>
            <th>动作</th>
            <th>对象</th>
            <th>详情</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="loading">
            <td colspan="5" class="placeholder">加载中…</td>
          </tr>
          <tr v-else-if="!rows.length">
            <td colspan="5" class="placeholder">没有符合条件的记录</td>
          </tr>
          <tr v-for="log in rows" :key="log.id">
            <td class="col-time">{{ fmtTime(log.created_at) }}</td>
            <td>
              <span class="actor">{{ log.username || '—' }}</span>
            </td>
            <td>
              <span class="action" :class="ACTION_TONE[log.action] || 'default'">
                {{ actionLabel(log.action) }}
              </span>
            </td>
            <td class="cell-sub">
              <template v-if="log.target_type">
                {{ log.target_type }}#{{ log.target_id }}
              </template>
              <template v-else>—</template>
            </td>
            <td class="cell-sub detail" :title="detailText(log.detail)">
              {{ detailText(log.detail) }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <PaginationBar
      :page="page"
      :page-size="pageSize"
      :total="total"
      :pages="pages"
      @update:page="changePage"
    />
  </div>
</template>

<style scoped>
.panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.filters {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.filters input,
.filters select {
  height: 32px;
  padding: 0 9px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  background: #fff;
  color: var(--color-text);
  font-size: 12.5px;
  outline: none;
}

.filters input {
  width: 150px;
}

.filters input:focus,
.filters select:focus {
  border-color: var(--color-primary);
}

button.primary {
  height: 32px;
  padding: 0 14px;
  border: none;
  border-radius: 4px;
  background: var(--color-primary);
  color: #fff;
  font-size: 12.5px;
  cursor: pointer;
}

button.primary:hover {
  background: var(--color-primary-hover);
}

button.ghost {
  height: 32px;
  padding: 0 14px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  background: #fff;
  color: var(--color-text);
  font-size: 12.5px;
  cursor: pointer;
}

button.ghost:hover {
  border-color: var(--color-primary);
  color: var(--color-primary);
}

.readonly-note {
  font-size: 11.5px;
  color: var(--color-muted);
}

.banner {
  margin: 0;
  padding: 8px 11px;
  border-radius: 4px;
  font-size: 12.5px;
}

.banner.error {
  border: 1px solid #f3c6c6;
  background: #fdf2f2;
  color: #b4271f;
}

.table-wrap {
  overflow-x: auto;
  border: 1px solid var(--color-border);
  border-radius: 6px;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
  table-layout: fixed;
}

th {
  padding: 9px 11px;
  text-align: left;
  font-weight: 500;
  color: var(--color-muted);
  background: #f7f8fa;
  border-bottom: 1px solid var(--color-border);
  white-space: nowrap;
}

th:nth-child(1) {
  width: 150px;
}

th:nth-child(2) {
  width: 110px;
}

th:nth-child(3) {
  width: 110px;
}

th:nth-child(4) {
  width: 130px;
}

td {
  padding: 8px 11px;
  border-bottom: 1px solid #f2f4f7;
  vertical-align: middle;
}

tbody tr:last-child td {
  border-bottom: none;
}

tbody tr:hover {
  background: #fafbfc;
}

.col-time {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  color: var(--color-muted);
  font-size: 11.5px;
}

.actor {
  font-size: 12.5px;
}

.action {
  display: inline-block;
  padding: 1px 8px;
  border-radius: 3px;
  font-size: 11.5px;
  background: #eef2f9;
  color: #2f4a70;
}

.action.ok {
  background: #eaf7ee;
  color: #15803d;
}

.action.warn {
  background: #fff4e5;
  color: #b06a00;
}

.action.danger {
  background: #fdf2f2;
  color: #b4271f;
}

.action.muted {
  background: #f2f4f7;
  color: #5b6673;
}

.cell-sub {
  font-size: 11.5px;
  color: var(--color-muted);
}

.detail {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.placeholder {
  padding: 40px 0;
  text-align: center;
  color: var(--color-muted);
}
</style>
