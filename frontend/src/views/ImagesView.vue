<script setup>
import { computed, onMounted, reactive, ref } from 'vue'

import {
  deleteImage,
  fetchPixel,
  getImageStats,
  listImages,
  updateQuality,
} from '@/api/images'
import ImageUploadDialog from '@/components/ImageUploadDialog.vue'
import PaginationBar from '@/components/PaginationBar.vue'
import ThumbImage from '@/components/ThumbImage.vue'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()

const QUALITY = {
  pending: { label: '待初检', cls: 'pending' },
  passed: { label: '已通过', cls: 'passed' },
  rejected: { label: '已驳回', cls: 'rejected' },
}

const filters = reactive({
  keyword: '',
  study_no: '',
  view_position: '',
  quality_status: '',
  start_date: '',
  end_date: '',
})

const rows = ref([])
const total = ref(0)
const pages = ref(0)
const page = ref(1)
const pageSize = 15
const loading = ref(false)
const errorText = ref('')

const stats = ref({ total: 0, pending: 0, passed: 0, rejected: 0, today_uploaded: 0 })

const showUpload = ref(false)

// 质量初检对话框
const qualityDialog = reactive({ open: false, image: null, status: 'passed', note: '' })
const qualitySubmitting = ref(false)

// 预览对话框
const preview = reactive({ open: false, image: null, src: '', loading: false, error: '' })

const canUpload = computed(() => auth.can('image:upload'))
const canVerify = computed(() => auth.can('image:verify'))
const canDelete = computed(() => auth.can('image:delete'))

async function loadStats() {
  try {
    stats.value = await getImageStats()
  } catch {
    /* 统计失败不影响列表主流程 */
  }
}

async function loadList() {
  loading.value = true
  errorText.value = ''
  try {
    const params = { page: page.value, page_size: pageSize }
    // 患者标识与姓名共用一个输入框，后端支持模糊匹配
    if (filters.keyword.trim()) params.patient_no = filters.keyword.trim()
    if (filters.study_no.trim()) params.study_no = filters.study_no.trim()
    if (filters.view_position) params.view_position = filters.view_position
    if (filters.quality_status) params.quality_status = filters.quality_status
    if (filters.start_date) params.start_date = filters.start_date
    if (filters.end_date) params.end_date = filters.end_date

    const data = await listImages(params)
    rows.value = data.items
    total.value = data.total
    pages.value = data.pages
  } catch (err) {
    errorText.value = err.message || '加载失败'
    rows.value = []
    total.value = 0
    pages.value = 0
  } finally {
    loading.value = false
  }
}

function search() {
  page.value = 1
  loadList()
}

function reset() {
  Object.assign(filters, {
    keyword: '',
    study_no: '',
    view_position: '',
    quality_status: '',
    start_date: '',
    end_date: '',
  })
  page.value = 1
  loadList()
}

function changePage(target) {
  page.value = target
  loadList()
}

async function refresh() {
  await Promise.all([loadList(), loadStats()])
}

function openQuality(image, status) {
  qualityDialog.image = image
  qualityDialog.status = status
  qualityDialog.note = ''
  qualityDialog.open = true
}

async function submitQuality() {
  if (qualitySubmitting.value) return
  if (qualityDialog.status === 'rejected' && !qualityDialog.note.trim()) {
    errorText.value = '驳回时需要填写原因，便于技师了解问题'
    return
  }

  qualitySubmitting.value = true
  try {
    await updateQuality(qualityDialog.image.id, {
      status: qualityDialog.status,
      note: qualityDialog.note.trim() || null,
    })
    qualityDialog.open = false
    await refresh()
  } catch (err) {
    errorText.value = err.message || '操作失败'
  } finally {
    qualitySubmitting.value = false
  }
}

async function removeImage(image) {
  if (!window.confirm(`确定删除影像「${image.file_name}」？原文件与缩略图会一并清理，且不可恢复。`)) {
    return
  }
  try {
    await deleteImage(image.id)
    if (rows.value.length === 1 && page.value > 1) page.value -= 1
    await refresh()
  } catch (err) {
    errorText.value = err.message || '删除失败'
  }
}

async function openPreview(image) {
  preview.image = image
  preview.open = true
  preview.loading = true
  preview.error = ''
  preview.src = ''
  try {
    const blob = await fetchPixel(image.id)
    preview.src = URL.createObjectURL(blob)
  } catch (err) {
    preview.error = err.message || '原图加载失败'
  } finally {
    preview.loading = false
  }
}

function closePreview() {
  if (preview.src) URL.revokeObjectURL(preview.src)
  preview.open = false
  preview.src = ''
  preview.image = null
}

function fmtDate(value) {
  if (!value) return '—'
  return value.replace('T', ' ').slice(0, 16)
}

function fmtStudyDate(value) {
  if (!value) return '—'
  return value.slice(0, 10)
}

onMounted(async () => {
  await Promise.all([loadList(), loadStats()])
})
</script>

<template>
  <div class="images-page">
    <section class="stat-row">
      <div class="stat">
        <span class="label">影像总数</span>
        <strong>{{ stats.total }}</strong>
      </div>
      <div class="stat warn">
        <span class="label">待初检</span>
        <strong>{{ stats.pending }}</strong>
      </div>
      <div class="stat ok">
        <span class="label">已通过</span>
        <strong>{{ stats.passed }}</strong>
      </div>
      <div class="stat danger">
        <span class="label">已驳回</span>
        <strong>{{ stats.rejected }}</strong>
      </div>
      <div class="stat">
        <span class="label">今日上传</span>
        <strong>{{ stats.today_uploaded }}</strong>
      </div>
    </section>

    <section class="panel">
      <div class="toolbar">
        <form class="filters" @submit.prevent="search">
          <input v-model="filters.keyword" placeholder="患者标识" />
          <input v-model="filters.study_no" placeholder="检查号" />
          <select v-model="filters.view_position">
            <option value="">全部体位</option>
            <option value="PA">PA</option>
            <option value="AP">AP</option>
            <option value="LL">LL</option>
          </select>
          <select v-model="filters.quality_status">
            <option value="">全部状态</option>
            <option value="pending">待初检</option>
            <option value="passed">已通过</option>
            <option value="rejected">已驳回</option>
          </select>
          <input v-model="filters.start_date" type="date" title="检查起始日期" />
          <span class="range-sep">至</span>
          <input v-model="filters.end_date" type="date" title="检查结束日期" />
          <button type="submit" class="primary">查询</button>
          <button type="button" class="ghost" @click="reset">重置</button>
        </form>

        <button v-if="canUpload" type="button" class="upload-btn" @click="showUpload = true">
          上传影像
        </button>
      </div>

      <p v-if="errorText" class="alert">{{ errorText }}</p>

      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th class="col-thumb">预览</th>
              <th>患者</th>
              <th>检查</th>
              <th class="col-center">体位</th>
              <th>影像</th>
              <th class="col-center">质量</th>
              <th>上传时间</th>
              <th class="col-actions">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading">
              <td colspan="8" class="placeholder-cell">加载中…</td>
            </tr>
            <tr v-else-if="!rows.length">
              <td colspan="8" class="placeholder-cell">
                没有符合条件的影像{{ canUpload ? '，可点击右上角上传' : '' }}
              </td>
            </tr>
            <tr v-for="image in rows" :key="image.id">
              <td class="col-thumb">
                <button type="button" class="thumb-btn" @click="openPreview(image)">
                  <ThumbImage :image-id="image.id" :alt="image.file_name" />
                </button>
              </td>
              <td>
                <div class="cell-main">{{ image.patient?.name || '—' }}</div>
                <div class="cell-sub">{{ image.patient?.patient_no || '—' }}</div>
              </td>
              <td>
                <!-- 检查号优先用申请号：DICOM 的 study_no 是 StudyInstanceUID，
                     几十位长，直接展示会把整张表撑开 -->
                <div class="cell-main ellipsis" :title="image.study?.study_no || ''">
                  {{ image.study?.accession_no || image.study?.study_no || '—' }}
                </div>
                <div class="cell-sub">{{ fmtStudyDate(image.study?.study_date) }}</div>
              </td>
              <td class="col-center">
                <span v-if="image.study?.view_position" class="tag">{{ image.study.view_position }}</span>
                <span v-else class="muted">—</span>
              </td>
              <td>
                <div class="cell-main">{{ image.width }} × {{ image.height }}</div>
                <div class="cell-sub">
                  {{ image.file_format.toUpperCase() }}
                  <template v-if="image.window_width">
                    · WW{{ Math.round(image.window_width) }}/WL{{ Math.round(image.window_center) }}
                  </template>
                </div>
              </td>
              <td class="col-center">
                <span class="quality" :class="QUALITY[image.quality_status]?.cls">
                  {{ QUALITY[image.quality_status]?.label || image.quality_status }}
                </span>
              </td>
              <td class="col-time">{{ fmtDate(image.created_at) }}</td>
              <td class="col-actions">
                <button type="button" class="link" @click="openPreview(image)">查看</button>
                <template v-if="canVerify">
                  <button
                    v-if="image.quality_status !== 'passed'"
                    type="button"
                    class="link ok"
                    @click="openQuality(image, 'passed')"
                  >
                    通过
                  </button>
                  <button
                    v-if="image.quality_status !== 'rejected'"
                    type="button"
                    class="link danger"
                    @click="openQuality(image, 'rejected')"
                  >
                    驳回
                  </button>
                </template>
                <button v-if="canDelete" type="button" class="link danger" @click="removeImage(image)">
                  删除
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
    </section>

    <!-- 上传 -->
    <ImageUploadDialog v-if="showUpload" @close="showUpload = false" @uploaded="refresh" />

    <!-- 质量初检 -->
    <Teleport to="body">
      <div v-if="qualityDialog.open" class="mask" @click.self="qualityDialog.open = false">
        <div class="dialog small">
          <header class="dialog-head">
            <h2>{{ qualityDialog.status === 'passed' ? '确认通过' : '驳回影像' }}</h2>
            <button type="button" class="close" @click="qualityDialog.open = false">×</button>
          </header>
          <div class="dialog-body">
            <p class="dialog-text">
              影像：{{ qualityDialog.image?.file_name }}
            </p>
            <label class="field">
              <span>
                {{ qualityDialog.status === 'passed' ? '备注（选填）' : '驳回原因（必填）' }}
              </span>
              <textarea
                v-model="qualityDialog.note"
                rows="3"
                :placeholder="qualityDialog.status === 'passed' ? '可留空' : '如：体位偏斜，建议重拍'"
              ></textarea>
            </label>
          </div>
          <footer class="dialog-foot">
            <button type="button" class="ghost" @click="qualityDialog.open = false">取消</button>
            <button type="button" class="primary" :disabled="qualitySubmitting" @click="submitQuality">
              {{ qualitySubmitting ? '提交中…' : '确定' }}
            </button>
          </footer>
        </div>
      </div>
    </Teleport>

    <!-- 原图预览 -->
    <Teleport to="body">
      <div v-if="preview.open" class="mask" @click.self="closePreview">
        <div class="dialog viewer">
          <header class="dialog-head">
            <h2>{{ preview.image?.file_name }}</h2>
            <button type="button" class="close" @click="closePreview">×</button>
          </header>
          <div class="viewer-body">
            <div class="viewer-canvas">
              <span v-if="preview.loading" class="hint">加载中…</span>
              <span v-else-if="preview.error" class="hint error">{{ preview.error }}</span>
              <img v-else :src="preview.src" alt="原始影像" />
            </div>
            <dl class="viewer-meta">
              <div><dt>患者</dt><dd>{{ preview.image?.patient?.name || '—' }}（{{ preview.image?.patient?.patient_no || '—' }}）</dd></div>
              <div><dt>检查号</dt><dd>{{ preview.image?.study?.study_no || '—' }}</dd></div>
              <div><dt>检查日期</dt><dd>{{ fmtStudyDate(preview.image?.study?.study_date) }}</dd></div>
              <div><dt>体位</dt><dd>{{ preview.image?.study?.view_position || '—' }}</dd></div>
              <div><dt>尺寸</dt><dd>{{ preview.image?.width }} × {{ preview.image?.height }}</dd></div>
              <div><dt>格式</dt><dd>{{ preview.image?.file_format?.toUpperCase() }}</dd></div>
              <div><dt>位深</dt><dd>{{ preview.image?.bits_allocated || '—' }} bit</dd></div>
              <div><dt>窗宽 / 窗位</dt><dd>{{ preview.image?.window_width ? `${Math.round(preview.image.window_width)} / ${Math.round(preview.image.window_center)}` : '—' }}</dd></div>
              <div><dt>像素间距</dt><dd>{{ preview.image?.pixel_spacing || '—' }}</dd></div>
            </dl>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.images-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

/* ---- 统计 ---- */
.stat-row {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
}

.stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 14px 16px;
  background: var(--color-panel);
  border: 1px solid var(--color-border);
  border-left: 3px solid #cbd3dc;
  border-radius: 6px;
}

.stat .label {
  font-size: 12px;
  color: var(--color-muted);
}

.stat strong {
  font-size: 21px;
  font-weight: 600;
  line-height: 1.2;
}

.stat.warn {
  border-left-color: var(--color-warning);
}

.stat.ok {
  border-left-color: var(--color-success);
}

.stat.danger {
  border-left-color: var(--color-danger);
}

/* ---- 面板 ---- */
.panel {
  padding: 14px 16px 8px;
  background: var(--color-panel);
  border: 1px solid var(--color-border);
  border-radius: 8px;
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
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

.filters input[placeholder="患者标识"] {
  width: 120px;
}

.filters input[placeholder="检查号"] {
  width: 140px;
}

.filters input[type='date'] {
  width: 132px;
}

.filters input:focus,
.filters select:focus {
  border-color: var(--color-primary);
}

.range-sep {
  font-size: 12px;
  color: var(--color-muted);
}

.filters button {
  height: 32px;
  padding: 0 14px;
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

.ghost:hover {
  border-color: var(--color-primary);
  color: var(--color-primary);
}

.upload-btn {
  height: 32px;
  padding: 0 16px;
  border: none;
  border-radius: 4px;
  background: var(--color-primary);
  color: #fff;
  font-size: 12.5px;
  cursor: pointer;
}

.upload-btn:hover {
  background: var(--color-primary-hover);
}

.alert {
  margin: 0 0 10px;
  padding: 8px 11px;
  border: 1px solid #f3c6c6;
  border-radius: 4px;
  background: #fdf2f2;
  color: #b4271f;
  font-size: 12.5px;
}

/* ---- 表格 ---- */
.table-wrap {
  overflow-x: auto;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}

th {
  padding: 9px 10px;
  text-align: left;
  font-weight: 500;
  color: var(--color-muted);
  background: #f7f8fa;
  border-bottom: 1px solid var(--color-border);
  white-space: nowrap;
}

td {
  padding: 8px 10px;
  border-bottom: 1px solid #f2f4f7;
  vertical-align: middle;
}

tbody tr:hover {
  background: #fafbfc;
}

.col-thumb {
  width: 62px;
}

.col-center {
  text-align: center;
}

.col-actions {
  text-align: right;
  white-space: nowrap;
}

.cell-main {
  font-size: 12.5px;
  color: var(--color-text);
}

.cell-sub {
  font-size: 11.5px;
  color: var(--color-muted);
  white-space: nowrap;
}

/* 检查号可能是长 UID，截断显示，完整值放 title */
.ellipsis {
  max-width: 168px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.col-time {
  white-space: nowrap;
  color: var(--color-muted);
  font-size: 11.5px;
}

.muted {
  color: #b9c0c9;
}

.tag {
  display: inline-block;
  padding: 1px 7px;
  border-radius: 3px;
  background: #eef2f9;
  color: #2f4a70;
  font-size: 11.5px;
}

.thumb-btn {
  padding: 0;
  border: none;
  background: transparent;
  cursor: pointer;
  display: block;
}

.quality {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 10px;
  font-size: 11.5px;
  white-space: nowrap;
}

.quality.pending {
  background: #fff4e5;
  color: #b06a00;
}

.quality.passed {
  background: #eaf7ee;
  color: #15803d;
}

.quality.rejected {
  background: #fdf2f2;
  color: #b4271f;
}

.link {
  padding: 0 4px;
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

.placeholder-cell {
  padding: 48px 0;
  text-align: center;
  color: var(--color-muted);
  font-size: 13px;
}

/* ---- 对话框 ---- */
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
  max-width: 560px;
  max-height: 88vh;
  background: var(--color-panel);
  border-radius: 10px;
  box-shadow: 0 18px 48px rgba(16, 24, 34, 0.24);
  overflow: hidden;
}

.dialog.small {
  max-width: 420px;
}

.dialog.viewer {
  max-width: 960px;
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
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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
  flex-shrink: 0;
}

.close:hover {
  background: #f2f4f7;
  color: var(--color-text);
}

.dialog-body {
  padding: 16px 18px;
  overflow: auto;
}

.dialog-text {
  margin: 0 0 12px;
  font-size: 12.5px;
  color: var(--color-muted);
}

.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.field > span {
  font-size: 12px;
  color: var(--color-muted);
}

.field textarea {
  padding: 8px 10px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  font-size: 12.5px;
  resize: vertical;
  outline: none;
}

.field textarea:focus {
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

.dialog-foot button {
  height: 32px;
  padding: 0 16px;
  border-radius: 4px;
  font-size: 12.5px;
  cursor: pointer;
}

.dialog-foot button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

/* ---- 预览 ---- */
.viewer-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 236px;
  gap: 16px;
  padding: 16px 18px;
  overflow: auto;
}

.viewer-canvas {
  display: grid;
  place-items: center;
  min-height: 320px;
  background: #11161d;
  border-radius: 6px;
  overflow: hidden;
}

.viewer-canvas img {
  max-width: 100%;
  max-height: 62vh;
  display: block;
  image-rendering: auto;
}

.hint {
  font-size: 12.5px;
  color: #8b96a5;
}

.hint.error {
  color: #f08c8c;
}

.viewer-meta {
  display: flex;
  flex-direction: column;
  gap: 9px;
  margin: 0;
  font-size: 12.5px;
}

.viewer-meta > div {
  display: flex;
  gap: 8px;
}

.viewer-meta dt {
  width: 76px;
  flex-shrink: 0;
  color: var(--color-muted);
}

.viewer-meta dd {
  margin: 0;
  word-break: break-all;
}

@media (max-width: 900px) {
  .stat-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .viewer-body {
    grid-template-columns: 1fr;
  }
}
</style>
