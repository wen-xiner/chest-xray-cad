<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import {
  createAnalysis,
  fetchHeatmap,
  fetchMask,
  getTask,
  listResultsByImage,
} from '@/api/analyses'
import { listImages } from '@/api/images'
import {
  createReport,
  downloadReportPdf,
  listReports,
  submitReport,
  updateReport,
} from '@/api/reports'
import ImageViewer from '@/components/ImageViewer.vue'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()

const QUALITY = {
  pending: { label: '待初检', cls: 'pending' },
  passed: { label: '已通过', cls: 'passed' },
  rejected: { label: '已驳回', cls: 'rejected' },
}
const REPORT_STATUS = {
  draft: { label: '草稿', cls: 'draft' },
  pending: { label: '待审核', cls: 'pending' },
  rejected: { label: '已驳回', cls: 'rejected' },
  signed: { label: '已签发', cls: 'signed' },
}

const canAnalyze = computed(() => auth.can('analysis:create'))
const canWriteReport = computed(() => auth.can('report:create'))
const canEditReport = computed(() => auth.can('report:edit'))
const canSubmitReport = computed(() => auth.can('report:submit'))
const canExportReport = computed(() => auth.can('report:export'))

// ---- 病例队列 ----
const cases = ref([])
const caseTotal = ref(0)
const caseLoading = ref(false)
const caseKeyword = ref('')
const onlyPending = ref(false)
const selectedId = ref(null)

// ---- 分析结果 ----
const results = ref([])
const currentResult = ref(null)
const heatmapUrl = ref('')
const maskUrl = ref('')
const resultLoading = ref(false)
const activeLesionId = ref(null)

const analysis = reactive({ running: false, taskId: null, progress: 0, status: '', error: '' })
let pollTimer = null

// ---- 影像 / 报告 ----
const report = ref(null)
const reportSaving = ref(false)
const reportForm = reactive({ findings: '', impression: '', suggestion: '' })
const actionError = ref('')
const actionInfo = ref('')

const selectedImage = computed(
  () => cases.value.find((item) => item.id === selectedId.value) || null,
)

// ---------------------------------------------------------------- 病例
async function loadCases() {
  caseLoading.value = true
  try {
    const params = { page: 1, page_size: 30 }
    if (caseKeyword.value.trim()) params.patient_no = caseKeyword.value.trim()
    if (onlyPending.value) params.quality_status = 'passed'
    const data = await listImages(params)
    cases.value = data.items
    caseTotal.value = data.total
    if (!selectedId.value && data.items.length) {
      await selectCase(data.items[0].id)
    }
  } catch (err) {
    actionError.value = err.message || '病例列表加载失败'
  } finally {
    caseLoading.value = false
  }
}

async function selectCase(imageId) {
  if (selectedId.value === imageId) return
  selectedId.value = imageId
  activeLesionId.value = null
  clearResultFiles()
  results.value = []
  currentResult.value = null
  report.value = null
  actionError.value = ''
  actionInfo.value = ''
  stopPolling()
  analysis.running = false
  analysis.taskId = null
  analysis.progress = 0
  analysis.status = ''

  await Promise.all([loadResults(), loadReport()])
}

// ---------------------------------------------------------------- 分析结果
function clearResultFiles() {
  if (heatmapUrl.value) URL.revokeObjectURL(heatmapUrl.value)
  if (maskUrl.value) URL.revokeObjectURL(maskUrl.value)
  heatmapUrl.value = ''
  maskUrl.value = ''
}

async function loadResults() {
  if (!selectedId.value) return
  resultLoading.value = true
  try {
    const rows = await listResultsByImage(selectedId.value, 5)
    results.value = rows
    currentResult.value = rows[0] || null
    await loadResultFiles(rows[0] || null)
  } catch (err) {
    actionError.value = err.message || '分析结果加载失败'
  } finally {
    resultLoading.value = false
  }
}

async function loadResultFiles(result) {
  clearResultFiles()
  if (!result) return
  try {
    const [heat, mask] = await Promise.all([
      result.heatmap_url ? fetchHeatmap(result.id) : Promise.resolve(null),
      result.mask_url ? fetchMask(result.id) : Promise.resolve(null),
    ])
    if (heat) heatmapUrl.value = URL.createObjectURL(heat)
    if (mask) maskUrl.value = URL.createObjectURL(mask)
  } catch (err) {
    actionError.value = err.message || '热力图/掩膜加载失败'
  }
}

async function runAnalysis() {
  if (!selectedId.value || analysis.running || !canAnalyze.value) return
  actionError.value = ''
  actionInfo.value = ''

  try {
    const task = await createAnalysis({ image_ids: [selectedId.value] })
    analysis.running = true
    analysis.taskId = task.id
    analysis.progress = task.progress || 0
    analysis.status = task.status
    pollTask(task.id)
  } catch (err) {
    actionError.value = err.message || '发起分析失败'
  }
}

async function pollTask(taskId) {
  stopPolling()
  try {
    const detail = await getTask(taskId)
    analysis.status = detail.status
    analysis.progress = detail.progress

    if (['success', 'failed', 'canceled'].includes(detail.status)) {
      analysis.running = false
      if (detail.status === 'success') {
        actionInfo.value = '分析完成'
        await loadResults()
      } else if (detail.status === 'failed') {
        actionError.value = detail.error_message || '分析失败'
      } else {
        actionInfo.value = '任务已取消'
      }
      return
    }
    pollTimer = setTimeout(() => pollTask(taskId), 700)
  } catch (err) {
    analysis.running = false
    actionError.value = err.message || '任务状态查询失败'
  }
}

function stopPolling() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

// ---------------------------------------------------------------- 报告
async function loadReport() {
  if (!selectedId.value) return
  try {
    const data = await listReports({ image_id: selectedId.value, page_size: 5 })
    const item = data.items[0] || null
    report.value = item
    syncForm(item)
  } catch {
    report.value = null
  }
}

function syncForm(item) {
  reportForm.findings = item?.findings || ''
  reportForm.impression = item?.impression || ''
  reportForm.suggestion = item?.suggestion || ''
}

const reportEditable = computed(() => {
  if (!report.value) return false
  if (!canEditReport.value) return false
  return ['draft', 'rejected'].includes(report.value.status)
})

async function createDraft() {
  if (!selectedId.value || reportSaving.value) return
  actionError.value = ''
  reportSaving.value = true
  try {
    const created = await createReport({
      image_id: selectedId.value,
      result_id: currentResult.value?.id ?? null,
    })
    report.value = created
    syncForm(created)
    actionInfo.value = '已生成报告草稿，请核对内容后提交'
  } catch (err) {
    actionError.value = err.message || '生成草稿失败'
  } finally {
    reportSaving.value = false
  }
}

async function saveReport() {
  if (!report.value || reportSaving.value) return
  actionError.value = ''
  reportSaving.value = true
  try {
    const updated = await updateReport(report.value.id, {
      findings: reportForm.findings,
      impression: reportForm.impression,
      suggestion: reportForm.suggestion,
    })
    report.value = updated
    syncForm(updated)
    actionInfo.value = '已保存'
  } catch (err) {
    actionError.value = err.message || '保存失败'
  } finally {
    reportSaving.value = false
  }
}

async function submitCurrentReport() {
  if (!report.value || reportSaving.value) return
  actionError.value = ''
  reportSaving.value = true
  try {
    if (report.value.status === 'rejected') {
      const updated = await updateReport(report.value.id, {
        findings: reportForm.findings,
        impression: reportForm.impression,
        suggestion: reportForm.suggestion,
      })
      report.value = updated
    }
    const submitted = await submitReport(report.value.id)
    report.value = submitted
    syncForm(submitted)
    actionInfo.value = '已提交审核'
  } catch (err) {
    actionError.value = err.message || '提交失败'
  } finally {
    reportSaving.value = false
  }
}

async function exportPdf() {
  if (!report.value) return
  try {
    await downloadReportPdf(report.value.id, `${report.value.report_no}.pdf`)
  } catch (err) {
    actionError.value = err.message || '导出失败'
  }
}

// ---------------------------------------------------------------- 工具
function onSelectLesion(lesion) {
  activeLesionId.value = activeLesionId.value === lesion.id ? null : lesion.id
}

function focusLesion(lesion) {
  activeLesionId.value = lesion.id
}

function fmtDate(value) {
  if (!value) return '—'
  return value.replace('T', ' ').slice(0, 16)
}

function studyNoOf(image) {
  return image?.study?.accession_no || image?.study?.study_no || '—'
}

watch(caseKeyword, () => {
  loadCases()
})
watch(onlyPending, () => {
  loadCases()
})

onMounted(loadCases)

onBeforeUnmount(() => {
  stopPolling()
  clearResultFiles()
})
</script>

<template>
  <div class="workbench">
    <!-- 左：病例队列 -->
    <aside class="col-cases">
      <div class="cases-head">
        <input v-model="caseKeyword" placeholder="搜索患者标识" />
        <label class="filter">
          <input v-model="onlyPending" type="checkbox" />
          仅看已通过
        </label>
      </div>

      <div class="cases-list">
        <p v-if="caseLoading" class="cases-hint">加载中…</p>
        <p v-else-if="!cases.length" class="cases-hint">没有影像</p>
        <button
          v-for="item in cases"
          :key="item.id"
          type="button"
          class="case"
          :class="{ active: item.id === selectedId }"
          @click="selectCase(item.id)"
        >
          <div class="case-top">
            <span class="case-name">{{ item.patient?.name || '未知患者' }}</span>
            <span class="quality-dot" :class="QUALITY[item.quality_status]?.cls"></span>
          </div>
          <div class="case-sub">
            {{ studyNoOf(item) }} · {{ item.study?.view_position || '—' }}
          </div>
          <div class="case-sub muted">{{ fmtDate(item.created_at) }}</div>
        </button>
      </div>

      <div class="cases-foot">共 {{ caseTotal }} 条，显示前 {{ cases.length }} 条</div>
    </aside>

    <!-- 中：影像 -->
    <section class="col-viewer">
      <ImageViewer
        :image="selectedImage"
        :heatmap-url="heatmapUrl"
        :mask-url="maskUrl"
        :lesions="currentResult?.lesions || []"
        :active-lesion-id="activeLesionId"
        :result-loading="resultLoading"
        @select-lesion="onSelectLesion"
      />
    </section>

    <!-- 右：分析 + 报告 -->
    <aside class="col-side">
      <div v-if="actionError" class="banner error">{{ actionError }}</div>
      <div v-else-if="actionInfo" class="banner info">{{ actionInfo }}</div>

      <section class="card">
        <header class="card-head">
          <h3>分析结果</h3>
          <button
            v-if="canAnalyze"
            type="button"
            class="mini primary"
            :disabled="!selectedId || analysis.running"
            @click="runAnalysis"
          >
            {{ analysis.running ? `分析中 ${analysis.progress}%` : currentResult ? '重新分析' : '发起分析' }}
          </button>
        </header>

        <div v-if="!selectedImage" class="card-empty">未选择影像</div>
        <div v-else-if="analysis.running" class="progress">
          <div class="bar"><span :style="{ width: `${analysis.progress}%` }"></span></div>
          <span class="pct">{{ analysis.status }}</span>
        </div>
        <div v-else-if="!currentResult" class="card-empty">
          该影像还没有分析结果{{ canAnalyze ? '，点击右上角发起' : '' }}
        </div>
        <template v-else>
          <div class="result-head">
            <span class="badge" :class="currentResult.has_finding ? 'danger' : 'ok'">
              {{ currentResult.has_finding ? '检出' : '未见异常' }}
            </span>
            <span class="result-meta">{{ currentResult.inference_ms }} ms</span>
            <span class="result-meta">{{ fmtDate(currentResult.created_at) }}</span>
          </div>
          <p class="summary">{{ currentResult.summary }}</p>

          <ul v-if="currentResult.lesions.length" class="lesions">
            <li
              v-for="lesion in currentResult.lesions"
              :key="lesion.id"
              :class="{ active: lesion.id === activeLesionId }"
              @click="focusLesion(lesion)"
            >
              <span class="lesion-name">{{ lesion.label_name }}</span>
              <span class="lesion-code">{{ lesion.label_code }}</span>
              <span class="lesion-conf">{{ (lesion.confidence * 100).toFixed(1) }}%</span>
              <span v-if="lesion.area_ratio" class="lesion-area">
                面积 {{ (lesion.area_ratio * 100).toFixed(1) }}%
              </span>
            </li>
          </ul>
          <p v-else class="card-empty small">无超过阈值的病灶</p>

          <div v-if="results.length > 1" class="history">
            另有 {{ results.length - 1 }} 次历史分析结果
          </div>
        </template>
      </section>

      <section class="card report">
        <header class="card-head">
          <h3>诊断报告</h3>
          <span v-if="report" class="status" :class="REPORT_STATUS[report.status]?.cls">
            {{ REPORT_STATUS[report.status]?.label }}
          </span>
        </header>

        <div v-if="!selectedImage" class="card-empty">未选择影像</div>
        <div v-else-if="!report" class="card-empty">
          <p>尚未创建报告</p>
          <button
            v-if="canWriteReport"
            type="button"
            class="mini primary"
            :disabled="reportSaving"
            @click="createDraft"
          >
            生成报告草稿
          </button>
        </div>

        <template v-else>
          <div class="report-meta">
            <span>{{ report.report_no }}</span>
            <span>{{ report.author_name || '—' }} · v{{ report.version }}</span>
          </div>

          <p v-if="report.status === 'rejected' && report.review_comment" class="reject-note">
            驳回意见：{{ report.review_comment }}
          </p>

          <label class="field">
            <span>影像所见</span>
            <textarea
              v-model="reportForm.findings"
              rows="3"
              :readonly="!reportEditable"
            ></textarea>
          </label>
          <label class="field">
            <span>病灶提示</span>
            <textarea
              v-model="reportForm.impression"
              rows="3"
              :readonly="!reportEditable"
            ></textarea>
          </label>
          <label class="field">
            <span>建议</span>
            <textarea
              v-model="reportForm.suggestion"
              rows="2"
              :readonly="!reportEditable"
            ></textarea>
          </label>

          <div class="report-actions">
            <template v-if="reportEditable">
              <button type="button" class="mini" :disabled="reportSaving" @click="saveReport">
                保存
              </button>
              <button
                v-if="canSubmitReport"
                type="button"
                class="mini primary"
                :disabled="reportSaving"
                @click="submitCurrentReport"
              >
                提交审核
              </button>
            </template>
            <button
              v-if="canExportReport"
              type="button"
              class="mini"
              :disabled="reportSaving"
              @click="exportPdf"
            >
              导出 PDF
            </button>
          </div>
        </template>
      </section>
    </aside>
  </div>
</template>

<style scoped>
.workbench {
  display: flex;
  gap: 12px;
  height: 100%;
  min-height: 0;
}

/* ---- 病例队列 ---- */
.col-cases {
  display: flex;
  flex-direction: column;
  width: 232px;
  flex-shrink: 0;
  background: var(--color-panel);
  border: 1px solid var(--color-border);
  border-radius: 8px;
  overflow: hidden;
}

.cases-head {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 10px;
  border-bottom: 1px solid var(--color-border);
}

.cases-head input {
  height: 30px;
  padding: 0 9px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  font-size: 12.5px;
  outline: none;
}

.cases-head input:focus {
  border-color: var(--color-primary);
}

.filter {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--color-muted);
  cursor: pointer;
}

.cases-list {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

.cases-hint {
  padding: 24px 12px;
  text-align: center;
  font-size: 12.5px;
  color: var(--color-muted);
}

.case {
  display: block;
  width: 100%;
  padding: 9px 11px;
  border: none;
  border-bottom: 1px solid #f2f4f7;
  border-left: 3px solid transparent;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.case:hover {
  background: #fafbfc;
}

.case.active {
  background: #f1f6fe;
  border-left-color: var(--color-primary);
}

.case-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.case-name {
  font-size: 12.5px;
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
  background: #c9d0d9;
}

.quality-dot.pending {
  background: var(--color-warning);
}

.quality-dot.passed {
  background: var(--color-success);
}

.quality-dot.rejected {
  background: var(--color-danger);
}

.case-sub {
  font-size: 11.5px;
  color: var(--color-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.case-sub.muted {
  color: #a8b0ba;
}

.cases-foot {
  padding: 7px 10px;
  border-top: 1px solid var(--color-border);
  font-size: 11px;
  color: var(--color-muted);
  text-align: center;
}

/* ---- 中栏 ---- */
.col-viewer {
  flex: 1;
  min-width: 0;
  min-height: 0;
}

/* ---- 右栏 ---- */
.col-side {
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 344px;
  flex-shrink: 0;
  min-height: 0;
  overflow: auto;
}

.banner {
  padding: 8px 11px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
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

.card {
  padding: 12px 14px;
  background: var(--color-panel);
  border: 1px solid var(--color-border);
  border-radius: 8px;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.card-head h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
}

.mini {
  height: 26px;
  padding: 0 11px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  background: #fff;
  color: var(--color-text);
  font-size: 12px;
  cursor: pointer;
}

.mini.primary {
  border: none;
  background: var(--color-primary);
  color: #fff;
}

.mini.primary:hover:not(:disabled) {
  background: var(--color-primary-hover);
}

.mini:hover:not(:disabled) {
  border-color: var(--color-primary);
  color: var(--color-primary);
}

.mini.primary:hover:not(:disabled) {
  color: #fff;
}

.mini:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.card-empty {
  padding: 14px 0;
  text-align: center;
  font-size: 12.5px;
  color: var(--color-muted);
}

.card-empty.small {
  padding: 8px 0;
  font-size: 12px;
}

.card-empty p {
  margin: 0 0 8px;
}

.progress {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 6px 0;
}

.bar {
  flex: 1;
  height: 5px;
  border-radius: 3px;
  background: #eef0f3;
  overflow: hidden;
}

.bar span {
  display: block;
  height: 100%;
  background: var(--color-primary);
  transition: width 0.25s;
}

.pct {
  font-size: 11.5px;
  color: var(--color-muted);
}

.result-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 7px;
}

.badge {
  padding: 1px 7px;
  border-radius: 3px;
  font-size: 11px;
}

.badge.danger {
  background: #fdf2f2;
  color: #b4271f;
}

.badge.ok {
  background: #eaf7ee;
  color: #15803d;
}

.result-meta {
  font-size: 11px;
  color: var(--color-muted);
}

.summary {
  margin: 0 0 9px;
  font-size: 12px;
  line-height: 1.65;
  color: var(--color-text);
}

.lesions {
  margin: 0;
  padding: 0;
  list-style: none;
  max-height: 190px;
  overflow: auto;
}

.lesions li {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 5px 7px;
  border-radius: 4px;
  font-size: 12px;
  cursor: pointer;
}

.lesions li:hover {
  background: #f7f8fa;
}

.lesions li.active {
  background: #fff4e8;
  box-shadow: inset 2px 0 0 #ff7a45;
}

.lesion-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lesion-code {
  font-family: Consolas, Monaco, monospace;
  font-size: 10.5px;
  color: #8b95a1;
}

.lesion-conf {
  font-variant-numeric: tabular-nums;
  color: var(--color-text);
  font-size: 11.5px;
}

.lesion-area {
  font-size: 10.5px;
  color: var(--color-muted);
}

.history {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--color-border);
  font-size: 11.5px;
  color: var(--color-muted);
}

/* ---- 报告 ---- */
.status {
  padding: 1px 7px;
  border-radius: 3px;
  font-size: 11px;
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

.report-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 9px;
  font-size: 11.5px;
  color: var(--color-muted);
}

.reject-note {
  margin: 0 0 10px;
  padding: 7px 9px;
  border-left: 2px solid var(--color-danger);
  background: #fdf7f7;
  font-size: 11.5px;
  line-height: 1.6;
  color: #b4271f;
}

.field {
  display: block;
  margin-bottom: 9px;
}

.field > span {
  display: block;
  margin-bottom: 4px;
  font-size: 11.5px;
  color: var(--color-muted);
}

.field textarea {
  width: 100%;
  padding: 7px 9px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  background: #fff;
  color: var(--color-text);
  font-family: inherit;
  font-size: 12px;
  line-height: 1.65;
  resize: vertical;
  outline: none;
}

.field textarea:focus {
  border-color: var(--color-primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.08);
}

.field textarea[readonly] {
  background: #f7f8fa;
  color: #5b6673;
}

.report-actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  margin-top: 4px;
}

@media (max-width: 1280px) {
  .col-cases {
    width: 196px;
  }

  .col-side {
    width: 306px;
  }
}
</style>
