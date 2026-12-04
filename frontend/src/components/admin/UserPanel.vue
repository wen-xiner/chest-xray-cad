<script setup>
import { computed, onMounted, reactive, ref } from 'vue'

import { listRoles, listUsers, resetUserPassword, updateUserStatus } from '@/api/users'
import PaginationBar from '@/components/PaginationBar.vue'
import UserFormDialog from '@/components/admin/UserFormDialog.vue'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()

const canCreate = computed(() => auth.can('user:create'))
const canUpdate = computed(() => auth.can('user:update'))
const canDisable = computed(() => auth.can('user:disable'))

const filters = reactive({ keyword: '', roleCode: '', activeState: '' })
const rows = ref([])
const total = ref(0)
const pages = ref(0)
const page = ref(1)
const pageSize = 15
const loading = ref(false)
const errorText = ref('')
const infoText = ref('')

const roles = ref([])

const formDialog = reactive({ open: false, mode: 'create', user: null })
const resetDialog = reactive({ open: false, user: null, password: '', submitting: false })

async function loadRoles() {
  try {
    roles.value = await listRoles()
  } catch {
    roles.value = []
  }
}

async function loadList() {
  loading.value = true
  errorText.value = ''
  try {
    const params = { page: page.value, page_size: pageSize }
    if (filters.keyword.trim()) params.keyword = filters.keyword.trim()
    if (filters.roleCode) params.role_code = filters.roleCode
    if (filters.activeState !== '') params.is_active = filters.activeState === 'true'

    const data = await listUsers(params)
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
  filters.keyword = ''
  filters.roleCode = ''
  filters.activeState = ''
  page.value = 1
  loadList()
}

function changePage(target) {
  page.value = target
  loadList()
}

function openCreate() {
  formDialog.mode = 'create'
  formDialog.user = null
  formDialog.open = true
}

function openEdit(user) {
  formDialog.mode = 'edit'
  formDialog.user = user
  formDialog.open = true
}

async function onSaved() {
  formDialog.open = false
  infoText.value = formDialog.mode === 'create' ? '账号已创建' : '已保存修改'
  await loadList()
}

async function toggleStatus(user) {
  const next = !user.is_active
  if (!next && !window.confirm(`确定停用「${user.real_name}」的账号？停用后该账号无法登录。`)) {
    return
  }
  errorText.value = ''
  try {
    await updateUserStatus(user.id, next)
    infoText.value = next ? '账号已启用' : '账号已停用'
    await loadList()
  } catch (err) {
    errorText.value = err.message || '操作失败'
  }
}

function openReset(user) {
  resetDialog.user = user
  resetDialog.password = ''
  resetDialog.open = true
}

async function submitReset() {
  if (resetDialog.submitting) return
  if (resetDialog.password.length < 8) {
    errorText.value = '新密码至少 8 个字符'
    return
  }
  resetDialog.submitting = true
  errorText.value = ''
  try {
    await resetUserPassword(resetDialog.user.id, resetDialog.password)
    infoText.value = `已重置「${resetDialog.user.real_name}」的密码`
    resetDialog.open = false
  } catch (err) {
    errorText.value = err.message || '重置失败'
  } finally {
    resetDialog.submitting = false
  }
}

function fmtDate(value) {
  if (!value) return '—'
  return value.replace('T', ' ').slice(0, 16)
}

function isSelf(user) {
  return user.id === auth.user?.id
}

onMounted(async () => {
  await Promise.all([loadRoles(), loadList()])
})
</script>

<template>
  <div class="panel">
    <div class="toolbar">
      <form class="filters" @submit.prevent="search">
        <input v-model="filters.keyword" placeholder="用户名 / 姓名 / 工号" />
        <select v-model="filters.roleCode">
          <option value="">全部角色</option>
          <option v-for="role in roles" :key="role.code" :value="role.code">{{ role.name }}</option>
        </select>
        <select v-model="filters.activeState">
          <option value="">全部状态</option>
          <option value="true">启用中</option>
          <option value="false">已停用</option>
        </select>
        <button type="submit" class="primary">查询</button>
        <button type="button" class="ghost" @click="reset">重置</button>
      </form>

      <button v-if="canCreate" type="button" class="primary" @click="openCreate">新增用户</button>
    </div>

    <p v-if="errorText" class="banner error">{{ errorText }}</p>
    <p v-else-if="infoText" class="banner info">{{ infoText }}</p>

    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>账号</th>
            <th>姓名 / 工号</th>
            <th>角色</th>
            <th class="center">状态</th>
            <th>上次登录</th>
            <th class="right">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="loading">
            <td colspan="6" class="placeholder">加载中…</td>
          </tr>
          <tr v-else-if="!rows.length">
            <td colspan="6" class="placeholder">没有符合条件的账号</td>
          </tr>
          <tr v-for="user in rows" :key="user.id">
            <td>
              <div class="cell-main">
                {{ user.username }}
                <span v-if="isSelf(user)" class="self-tag">本人</span>
              </div>
              <div class="cell-sub">{{ user.title || '—' }} · {{ user.department || '—' }}</div>
            </td>
            <td>
              <div class="cell-main">{{ user.real_name }}</div>
              <div class="cell-sub">{{ user.employee_no || '—' }}</div>
            </td>
            <td>
              <span v-for="role in user.roles" :key="role.code" class="role-tag">{{ role.name }}</span>
              <span v-if="!user.roles.length" class="muted">未分配</span>
            </td>
            <td class="center">
              <span class="state" :class="user.is_active ? 'on' : 'off'">
                {{ user.is_active ? '启用中' : '已停用' }}
              </span>
            </td>
            <td class="cell-sub">{{ fmtDate(user.last_login_at) }}</td>
            <td class="right actions">
              <button v-if="canUpdate" type="button" class="link" @click="openEdit(user)">编辑</button>
              <button v-if="canUpdate" type="button" class="link" @click="openReset(user)">
                重置密码
              </button>
              <button
                v-if="canDisable && !isSelf(user)"
                type="button"
                class="link"
                :class="user.is_active ? 'danger' : 'ok'"
                @click="toggleStatus(user)"
              >
                {{ user.is_active ? '停用' : '启用' }}
              </button>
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

    <UserFormDialog
      v-if="formDialog.open"
      :mode="formDialog.mode"
      :user="formDialog.user"
      :roles="roles"
      @close="formDialog.open = false"
      @saved="onSaved"
    />

    <Teleport to="body">
      <div v-if="resetDialog.open" class="mask" @click.self="resetDialog.open = false">
        <div class="dialog small">
          <header class="dialog-head">
            <h2>重置密码 · {{ resetDialog.user?.real_name }}</h2>
            <button type="button" class="close" @click="resetDialog.open = false">×</button>
          </header>
          <div class="dialog-body">
            <p class="hint">
              密码以不可逆摘要存储，无法查看原密码，只能设置新值。重置后请线下告知本人。
            </p>
            <label class="field">
              <span>新密码（至少 8 位）</span>
              <input v-model="resetDialog.password" type="text" placeholder="建议包含字母、数字与符号" />
            </label>
          </div>
          <footer class="dialog-foot">
            <button type="button" class="ghost" @click="resetDialog.open = false">取消</button>
            <button
              type="button"
              class="primary"
              :disabled="resetDialog.submitting"
              @click="submitReset"
            >
              {{ resetDialog.submitting ? '提交中…' : '确定重置' }}
            </button>
          </footer>
        </div>
      </div>
    </Teleport>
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
  width: 190px;
}

.filters input:focus,
.filters select:focus {
  border-color: var(--color-primary);
}

button.primary,
button.ghost {
  height: 32px;
  padding: 0 14px;
  border-radius: 4px;
  font-size: 12.5px;
  cursor: pointer;
}

button.primary {
  border: none;
  background: var(--color-primary);
  color: #fff;
}

button.primary:hover:not(:disabled) {
  background: var(--color-primary-hover);
}

button.ghost {
  border: 1px solid var(--color-border);
  background: #fff;
  color: var(--color-text);
}

button.ghost:hover {
  border-color: var(--color-primary);
  color: var(--color-primary);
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

.banner.info {
  border: 1px solid #c9e5d2;
  background: #f2faf5;
  color: #15803d;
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

td {
  padding: 9px 11px;
  border-bottom: 1px solid #f2f4f7;
  vertical-align: middle;
}

tbody tr:last-child td {
  border-bottom: none;
}

tbody tr:hover {
  background: #fafbfc;
}

.center {
  text-align: center;
}

.right {
  text-align: right;
  white-space: nowrap;
}

.cell-main {
  font-size: 12.5px;
}

.cell-sub {
  font-size: 11.5px;
  color: var(--color-muted);
}

.muted {
  color: #b9c0c9;
  font-size: 11.5px;
}

.self-tag {
  margin-left: 5px;
  padding: 0 5px;
  border-radius: 3px;
  background: #eef2f9;
  color: #2f4a70;
  font-size: 10.5px;
}

.role-tag {
  display: inline-block;
  margin-right: 4px;
  padding: 1px 7px;
  border-radius: 3px;
  background: #eef2f9;
  color: #2f4a70;
  font-size: 11.5px;
}

.state {
  display: inline-block;
  padding: 1px 8px;
  border-radius: 10px;
  font-size: 11.5px;
}

.state.on {
  background: #eaf7ee;
  color: #15803d;
}

.state.off {
  background: #f2f4f7;
  color: #5b6673;
}

.actions {
  display: flex;
  justify-content: flex-end;
  gap: 2px;
}

.link {
  padding: 0 5px;
  border: none;
  background: transparent;
  color: var(--color-primary);
  font-size: 12px;
  cursor: pointer;
}

.link.ok {
  color: var(--color-success);
}

.link.danger {
  color: var(--color-danger);
}

.link:hover {
  text-decoration: underline;
}

.placeholder {
  padding: 40px 0;
  text-align: center;
  color: var(--color-muted);
}

/* ---- 重置密码对话框 ---- */
.mask {
  position: fixed;
  inset: 0;
  z-index: 100;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(16, 24, 34, 0.45);
}

.dialog {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-width: 400px;
  background: var(--color-panel);
  border-radius: 10px;
  box-shadow: 0 18px 48px rgba(16, 24, 34, 0.24);
  overflow: hidden;
}

.dialog-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 18px;
  border-bottom: 1px solid var(--color-border);
}

.dialog-head h2 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.close {
  width: 26px;
  height: 26px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--color-muted);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}

.close:hover {
  background: #f2f4f7;
  color: var(--color-text);
}

.dialog-body {
  padding: 16px 18px;
}

.hint {
  margin: 0 0 12px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--color-muted);
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.field > span {
  font-size: 12px;
  color: var(--color-muted);
}

.field input {
  height: 32px;
  padding: 0 9px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  font-size: 12.5px;
  outline: none;
}

.field input:focus {
  border-color: var(--color-primary);
}

.dialog-foot {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 12px 18px;
  border-top: 1px solid var(--color-border);
  background: #fafbfc;
}
</style>
