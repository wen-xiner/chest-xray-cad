<script setup>
import { computed, onMounted, reactive, ref } from 'vue'

import {
  downloadReportPdf,
  getReport,
  listReports,
  rejectReport,
  signReport,
} from '@/api/reports'
import PaginationBar from '@/components/PaginationBar.vue'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()

const STATUS = {
  draft: { label: '草稿', cls: 'draft' },
  pending: { label: '待审核', cls: 'pending' },
  rejected: { label: '已驳回', cls: 'rejected' },
  signed: { label: '已签发', cls: 'signed' },
}

const ACTION_LABELS = {
  create: '创建草稿',
  edit: '编辑内容',
  submit: '提交审核',
  reject: '驳回',
  sign: '签发',
  export: '导出归档',
}

const canSign = computed(() => auth.can('report:sign'))
const canReview = computed(() => auth.can('report:review'))
const canExport = computed(() => auth.can('report:export'))

/** 流转记录按最新在前：审核场景最关心刚发生的动作，正序会让最新一条沉到滚动区外 */
const timelineLogs = computed(() => [...(detail.value?.logs || [])].reverse())

// 审核医师进来先看待办，其他人看全部
const TABS = computed(() => {
  const base = [
    { key: '', label: '全部' },
    { key: 'pending', label: '待审核' },
    { key: 'draft', label: '草稿' },
    { key: 'rejected', label: '已驳回' },
    { key: 'signed', label: '已签发' },
  ]
  return base
})

const activeStatus = ref(canSign.value || canReview.value ? 'pending' : '')
const patientKeyword = ref('')

const rows = ref([])
const total = ref(0)
const pages = ref(0)
const page = ref(1)
const pageSize = 15
const loading = ref(false)
const errorText = ref('')
const counts = reactive({ '': 0, pending: 0, draft: 0, rejected: 0, signed: 0 })

const selectedId = ref(null)
const detail = ref(null)
const detailLoading = ref(false)

const rejecting = ref(false)
const rejectComment = ref('')
const acting = ref(false)
const actionError = ref('')
const actionInfo = ref('')

async function loadCounts() {
  const keys = ['', 'pending', 'draft', 'rejected', 'signed']
  await Promise.all(
    keys.map(async (key) => {
      try {
        const params = { page: 1, page_size: 1 }
        if (key) params.status = key
        if (patientKeyword.value.trim()) params.patient_no = patientKeyword.value.trim()
        const data = await listReports(params)
        counts[key] = data.total
      } catch {
        counts[key] = 0
      }
    }),
  )
}

async function loadList() {
  loading.value = true
  errorText.value = ''
  try {
    const params = { page: page.value, page_size: pageSize }
    if (activeStatus.value) params.status = activeStatus.value
    if (patientKeyword.value.trim()) params.patient_no = patientKeyword.value.trim()

    const data = await listReports(params)
    rows.value = data.items
    total.value = data.total
    pages.value = data.pages

    // 若当前选中项已不在列表里，清掉右侧详情
    if (selectedId.value && !data.items.some((item) => item.id === selectedId.value)) {
      selectedId.value = null
      detail.value = null
    }
  } catch (err) {
    errorText.value = err.message || '加载失败'
    rows.value = []
  } finally {
    loading.value = false
  }
}

async function refresh() {
  await Promise.all([loadList(), loadCounts()])
}

/**
 * 处理完审核动作后跟随到新状态的分组。
 *
 * 否则报告会从当前列表（如"待审核"）消失，右侧详情被一起清空，
 * 审核医师刚点完签发就看不到结果了。
 */
async function followStatus(status, reportId) {
  activeStatus.value = status
  page.value = 1
  selectedId.value = reportId
  await Promise.all([loadList(), loadCounts()])
}

function switchTab(key) {
  if (activeStatus.value === key) return
  activeStatus.value = key
  page.value = 1
  loadList()
}

function search() {
  page.value = 1
  refresh()
}

function changePage(target) {
  page.value = target
  loadList()
}

async function selectRow(report) {
  if (selectedId.value === report.id) return
  selectedId.value = report.id
  rejecting.value = false
  rejectComment.value = ''
  actionError.value = ''
  actionInfo.value = ''

  detailLoading.value = true
  try {
    detail.value = await getReport(report.id)
  } catch (err) {
    actionError.value = err.message || '详情加载失败'
    detail.value = null
  } finally {
    detailLoading.value = false
  }
}

async function sign() {
  if (!detail.value || acting.value) return
  if (!window.confirm(`确定签发报告 ${detail.value.report_no}？签发后不可再修改。`)) return

  acting.value = true
  actionError.value = ''
  try {
    const updated = await signReport(detail.value.id)
    detail.value = await getReport(updated.id)
    actionInfo.value = `已签发，审核医师：${updated.reviewer_name || '—'}`
    await followStatus(updated.status, updated.id)
  } catch (err) {
    actionError.value = err.message || '签发失败'
  } finally {
    acting.value = false
  }
}

async function submitReject() {
  if (!detail.value || acting.value) return
  if (!rejectComment.value.trim()) {
    actionError.value = '驳回需要填写意见，便于医师知道要改什么'
    return
  }

  acting.value = true
  actionError.value = ''
  try {
    const updated = await rejectReport(detail.value.id, rejectComment.value.trim())
    detail.value = await getReport(updated.id)
    actionInfo.value = '已驳回，报告已退回报告医师修改'
    rejecting.value = false
    rejectComment.value = ''
    await followStatus(updated.status, updated.id)
  } catch (err) {
    actionError.value = err.message || '驳回失败'
  } finally {
    acting.value = false
  }
}

async function exportPdf() {
  if (!detail.value) return
  try {
    await downloadReportPdf(detail.value.id, `${detail.value.report_no}.pdf`)
  } catch (err) {
    actionError.value = err.message || '导出失败'
  }
}

function fmtDate(value) {
  if (!value) return '—'
  return value.replace('T', ' ').slice(0, 16)
}

function fmtTime(value) {
  if (!value) return '—'
  return value.replace('T', ' ').slice(0, 19)
}

onMounted(refresh)
</script>

<template>
  <div class="reports-page">
    <!-- 左：列表 -->
    <section class="list-pane">
      <div class="tabs">
        <button
          v-for="tab in TABS"
          :key="tab.key"
          type="button"
          class="tab"
          :class="{ active: activeStatus === tab.key }"
          @click="switchTab(tab.key)"
        >
          {{ tab.label }}
          <span class="tab-count">{{ counts[tab.key] }}</span>
        </button>
      </div>

      <div class="filters">
        <input v-model="patientKeyword" placeholder="患者标识" @keyup.enter="search" />
        <button type="button" class="primary" @click="search">查询</button>
        <button
          type="button"
          class="ghost"
          @click="
            () => {
              patientKeyword = ''
              page = 1
              refresh()
            }
          "
        >
          重置
        </button>
      </div>

      <p v-if="errorText" class="banner error">{{ errorText }}</p>

      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>报告编号</th>
              <th class="center">状态</th>
              <th>报告医师</th>
              <th>审核医师</th>
              <th>提交时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading">
              <td colspan="5" class="placeholder">加载中…</td>
            </tr>
            <tr v-else-if="!rows.length">
              <td colspan="5" class="placeholder">该分类下没有报告</td>
            </tr>
            <tr
              v-for="item in rows"
              :key="item.id"
              :class="{ selected: item.id === selectedId }"
              @click="selectRow(item)"
            >
              <td>
                <div class="cell-main">{{ item.report_no }}</div>
                <div class="cell-sub">
                  {{ item.patient_name || '—' }}
                  <template v-if="item.patient_no">（{{ item.patient_no }}）</template>
                </div>
              </td>
              <td class="center">
                <span class="status" :class="STATUS[item.status]?.cls">
                  {{ STATUS[item.status]?.label || item.status }}
                </span>
              </td>
              <td class="cell-sub">{{ item.author_name || '—' }}</td>
              <td class="cell-sub">{{ item.reviewer_name || '—' }}</td>
              <td class="cell-sub">{{ fmtDate(item.submitted_at) }}</td>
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
    </section>

    <!-- 右：详情 -->
    <aside class="detail-pane">
      <div v-if="!selectedId" class="empty">
        <p>从左侧选择一份报告查看详情</p>
        <p v-if="counts.pending && (canSign || canReview)" class="empty-hint">
          当前有 {{ counts.pending }} 份报告待审核
        </p>
      </div>

      <div v-else-if="detailLoading" class="empty">加载中…</div>

      <template v-else-if="detail">
        <header class="detail-head">
          <div>
            <h2>{{ detail.report_no }}</h2>
            <p class="head-sub">
              {{ detail.patient_name || detail.author_name }} ·
              v{{ detail.version }} ·
              {{ fmtDate(detail.created_at) }}
            </p>
          </div>
          <span class="status" :class="STATUS[detail.status]?.cls">
            {{ STATUS[detail.status]?.label }}
          </span>
        </header>

        <p v-if="actionError" class="banner error">{{ actionError }}</p>
        <p v-else-if="actionInfo" class="banner info">{{ actionInfo }}</p>

        <div class="detail-scroll">
          <section class="section">
            <h3>影像所见</h3>
            <p class="content">{{ detail.findings || '（未填写）' }}</p>
          </section>
          <section class="section">
            <h3>病灶提示</h3>
            <p class="content">{{ detail.impression || '（未填写）' }}</p>
          </section>
          <section class="section">
            <h3>建议</h3>
            <p class="content">{{ detail.suggestion || '（未填写）' }}</p>
          </section>

          <section v-if="detail.review_comment" class="section reject">
            <h3>驳回意见</h3>
            <p class="content">{{ detail.review_comment }}</p>
          </section>

          <section class="section">
            <h3>流转记录</h3>
            <ul class="timeline">
              <li v-for="log in timelineLogs" :key="log.id">
                <span class="dot"></span>
                <div class="log-body">
                  <div class="log-top">
                    <strong>{{ ACTION_LABELS[log.action] || log.action }}</strong>
                    <span class="log-time">{{ fmtTime(log.created_at) }}</span>
                  </div>
                  <div v-if="log.comment" class="log-comment">{{ log.comment }}</div>
                </div>
              </li>
            </ul>
          </section>
        </div>

        <div v-if="rejecting" class="reject-box">
          <textarea
            v-model="rejectComment"
            rows="3"
            placeholder="请填写驳回原因，医师据此修改后再提交"
          ></textarea>
          <div class="reject-actions">
            <button type="button" class="ghost" :disabled="acting" @click="rejecting = false">
              取消
            </button>
            <button type="button" class="danger" :disabled="acting" @click="submitReject">
              {{ acting ? '提交中…' : '确认驳回' }}
            </button>
          </div>
        </div>

        <footer class="detail-foot">
          <button
            v-if="canExport && detail.status === 'signed'"
            type="button"
            class="ghost"
            @click="exportPdf"
          >
            导出 PDF
          </button>
          <!-- 正在填写驳回意见时隐藏原操作，避免两组按钮同时出现 -->
          <template v-if="detail.status === 'pending' && !rejecting">
            <button
              v-if="canReview"
              type="button"
              class="danger"
              :disabled="acting"
              @click="rejecting = true"
            >
              驳回
            </button>
            <button v-if="canSign" type="button" class="primary" :disabled="acting" @click="sign">
              {{ acting ? '处理中…' : '签发' }}
            </button>
          </template>
        </footer>
      </template>
    </aside>
  </div>
</template>

<style scoped>
.reports-page {
  display: flex;
  gap: 12px;
  height: 100%;
  min-height: 0;
}

/* ---- 列表 ---- */
.list-pane {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
  min-height: 0;
  padding: 0 14px 8px;
  background: var(--color-panel);
  border: 1px solid var(--color-border);
  border-radius: 8px;
  overflow: hidden;
}

.tabs {
  display: flex;
  gap: 2px;
  border-bottom: 1px solid var(--color-border);
  flex-shrink: 0;
  margin: 0 -14px;
  padding: 0 14px;
}

.tab {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 10px 12px;
  border: none;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--color-muted);
  font-size: 12.5px;
  cursor: pointer;
}

.tab:hover {
  color: var(--color-text);
}

.tab.active {
  color: var(--color-primary);
  border-bottom-color: var(--color-primary);
  font-weight: 500;
}

.tab-count {
  padding: 0 5px;
  border-radius: 8px;
  background: #f2f4f7;
  color: var(--color-muted);
  font-size: 10.5px;
  line-height: 15px;
}

.tab.active .tab-count {
  background: #e6effd;
  color: var(--color-primary);
}

.filters {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 0;
  flex-shrink: 0;
}

.filters input {
  width: 160px;
  height: 30px;
  padding: 0 9px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  font-size: 12.5px;
  outline: none;
}

.filters input:focus {
  border-color: var(--color-primary);
}

.filters button {
  height: 30px;
  padding: 0 13px;
  border-radius: 4px;
  font-size: 12.5px;
  cursor: pointer;
}

.primary {
  border: none;
  background: var(--color-primary);
  color: #fff;
}

.primary:hover:not(:disabled) {
  background: var(--color-primary-hover);
}

.ghost {
  border: 1px solid var(--color-border);
  background: #fff;
  color: var(--color-text);
}

.ghost:hover:not(:disabled) {
  border-color: var(--color-primary);
  color: var(--color-primary);
}

.danger {
  border: 1px solid #edc6c6;
  background: #fff;
  color: var(--color-danger);
}

.danger:hover:not(:disabled) {
  border-color: var(--color-danger);
  background: #fdf2f2;
}

button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.banner {
  margin: 0 0 8px;
  padding: 8px 11px;
  border-radius: 4px;
  font-size: 12.5px;
  flex-shrink: 0;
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
  flex: 1;
  min-height: 0;
  overflow: auto;
  border-top: 1px solid var(--color-border);
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}

th {
  position: sticky;
  top: 0;
  z-index: 1;
  padding: 9px 10px;
  text-align: left;
  font-weight: 500;
  color: var(--color-muted);
  background: #f7f8fa;
  border-bottom: 1px solid var(--color-border);
  white-space: nowrap;
}

td {
  padding: 9px 10px;
  border-bottom: 1px solid #f2f4f7;
  vertical-align: middle;
}

tbody tr {
  cursor: pointer;
}

tbody tr:hover {
  background: #fafbfc;
}

tbody tr.selected {
  background: #f1f6fe;
  box-shadow: inset 2px 0 0 var(--color-primary);
}

.center {
  text-align: center;
}

.cell-main {
  font-family: Consolas, Monaco, monospace;
  font-size: 12px;
}

.cell-sub {
  font-size: 11.5px;
  color: var(--color-muted);
  white-space: nowrap;
}

.status {
  display: inline-block;
  padding: 1px 8px;
  border-radius: 10px;
  font-size: 11.5px;
  white-space: nowrap;
}

.status.draft {
  background: #f2f4f7;
  color: #5b6673;
}

.status.pending {
  background: #fff4e5;
  color: #b06a00;
}

.status.rejected {
  background: #fdf2f2;
  color: #b4271f;
}

.status.signed {
  background: #eaf7ee;
  color: #15803d;
}

.placeholder {
  padding: 48px 0;
  text-align: center;
  color: var(--color-muted);
}

/* ---- 详情 ---- */
.detail-pane {
  display: flex;
  flex-direction: column;
  width: 440px;
  flex-shrink: 0;
  min-height: 0;
  /* 内容区自己滚动，头部与底部操作栏常驻，避免按钮被长内容挤出视口 */
  overflow: hidden;
  padding: 14px 16px;
  background: var(--color-panel);
  border: 1px solid var(--color-border);
  border-radius: 8px;
}

.detail-scroll {
  flex: 1;
  min-height: 0;
  overflow: auto;
  margin: 0 -4px;
  padding: 0 4px;
}

.detail-head,
.banner,
.reject-box,
.detail-foot {
  flex-shrink: 0;
}

.empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--color-muted);
  text-align: center;
}

.empty p {
  margin: 0;
}

.empty-hint {
  color: var(--color-warning);
  font-size: 12px;
}

.detail-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--color-border);
}

.detail-head h2 {
  margin: 0 0 3px;
  font-size: 14px;
  font-weight: 600;
  font-family: Consolas, Monaco, monospace;
}

.head-sub {
  margin: 0;
  font-size: 11.5px;
  color: var(--color-muted);
}

.section {
  padding: 12px 0;
  border-bottom: 1px solid #f2f4f7;
}

.section h3 {
  margin: 0 0 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--color-muted);
  letter-spacing: 0.3px;
}

.content {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.85;
  white-space: pre-wrap;
  word-break: break-word;
}

.section.reject .content {
  color: #b4271f;
}

/* 时间线 */
.timeline {
  margin: 0;
  padding: 0;
  list-style: none;
}

.timeline li {
  display: flex;
  gap: 9px;
  padding-bottom: 10px;
  position: relative;
}

.timeline li:last-child {
  padding-bottom: 0;
}

.timeline li::before {
  content: '';
  position: absolute;
  left: 3px;
  top: 12px;
  bottom: 0;
  width: 1px;
  background: #e8ebef;
}

.timeline li:last-child::before {
  display: none;
}

.dot {
  width: 7px;
  height: 7px;
  margin-top: 5px;
  border-radius: 50%;
  background: #c9d0d9;
  flex-shrink: 0;
}

/* 时间线：最新一条在最上面，用主色点标记 */
.timeline li:first-child .dot {
  background: var(--color-primary);
}

.log-body {
  flex: 1;
  min-width: 0;
}

.log-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.log-top strong {
  font-size: 12px;
  font-weight: 500;
}

.log-time {
  font-size: 11px;
  color: var(--color-muted);
  font-variant-numeric: tabular-nums;
}

.log-comment {
  margin-top: 2px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--color-muted);
}

/* 驳回输入 */
.reject-box {
  margin-top: 12px;
  padding: 10px;
  border: 1px solid #edc6c6;
  border-radius: 6px;
  background: #fffafa;
}

.reject-box textarea {
  width: 100%;
  padding: 7px 9px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  font-family: inherit;
  font-size: 12px;
  line-height: 1.7;
  resize: vertical;
  outline: none;
}

.reject-box textarea:focus {
  border-color: var(--color-danger);
}

.reject-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 8px;
}

.reject-actions button {
  height: 30px;
  padding: 0 14px;
  border-radius: 4px;
  font-size: 12.5px;
  cursor: pointer;
}

.detail-foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 12px;
  border-top: 1px solid var(--color-border);
}

.detail-foot button {
  height: 32px;
  padding: 0 18px;
  border-radius: 4px;
  font-size: 12.5px;
  cursor: pointer;
}

@media (max-width: 1280px) {
  .detail-pane {
    width: 380px;
  }
}
</style>
