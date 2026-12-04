<script setup>
import { computed, onMounted, reactive, ref } from 'vue'

import { useAuthStore } from '@/stores/auth'
import {
  activateVersion,
  listThresholds,
  listVersions,
  rollbackVersion,
  saveThresholds,
  uploadVersion,
} from '@/api/modelVersions'

const auth = useAuthStore()
const canManage = computed(() => auth.can('model:manage'))
const canThreshold = computed(() => auth.can('model:threshold'))

const versions = ref([])
const loading = ref(false)
const errorText = ref('')
const noticeText = ref('')

// ---- 上传对话框 ----
const showUpload = ref(false)
const uploading = ref(false)
const uploadForm = reactive({ name: '', version: '', description: '', input_size: 224 })
const uploadFile = ref(null)
const uploadProgress = ref(0)
const uploadError = ref('')

// ---- 阈值编辑 ----
const thresholdPanel = reactive({ open: false, versionId: null, loading: false, items: [] })
const savingThresholds = ref(false)

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    versions.value = await listVersions()
  } catch (err) {
    errorText.value = err.message || '加载失败'
  } finally {
    loading.value = false
  }
}

function metricText(metrics) {
  if (!metrics || typeof metrics !== 'object') return '—'
  const auc = metrics.auc_macro ?? metrics.eval?.auc_macro
  const dice = metrics.seg?.dice ?? metrics.dice
  const parts = []
  if (auc != null) parts.push(`AUC ${auc}`)
  if (dice != null) parts.push(`Dice ${dice}`)
  if (!parts.length) {
    const entries = Object.entries(metrics)
    return entries.length ? entries.map(([k, v]) => `${k} ${v}`).join(' · ') : '—'
  }
  return parts.join(' · ')
}

function fmtDate(value) {
  if (!value) return '—'
  return String(value).replace('T', ' ').slice(0, 16)
}

// ---- 启用与回退 ----

async function onActivate(item) {
  if (!window.confirm(`确认启用 ${item.display_name}？当前启用的版本会被停用。`)) return
  noticeText.value = ''
  errorText.value = ''
  try {
    await activateVersion(item.id)
    noticeText.value = `已启用 ${item.display_name}`
    await load()
  } catch (err) {
    errorText.value = err.message || '启用失败'
  }
}

async function onRollback(item) {
  if (!window.confirm(`确认从 ${item.display_name} 回退到上一个历史版本？`)) return
  noticeText.value = ''
  errorText.value = ''
  try {
    const previous = await rollbackVersion(item.id)
    noticeText.value = `已回退到 ${previous.display_name}`
    await load()
  } catch (err) {
    errorText.value = err.message || '回退失败'
  }
}

// ---- 上传 ----

function openUpload() {
  uploadForm.name = ''
  uploadForm.version = ''
  uploadForm.description = ''
  uploadFile.value = null
  uploadProgress.value = 0
  uploadError.value = ''
  showUpload.value = true
}

function onFileChange(event) {
  uploadFile.value = event.target.files?.[0] || null
}

async function submitUpload() {
  if (!uploadFile.value) {
    uploadError.value = '请选择 .onnx 权重文件'
    return
  }
  if (!uploadForm.name.trim() || !uploadForm.version.trim()) {
    uploadError.value = '请填写模型名与版本号'
    return
  }
  uploading.value = true
  uploadError.value = ''
  try {
    const form = new FormData()
    form.append('file', uploadFile.value)
    form.append('name', uploadForm.name.trim())
    form.append('version', uploadForm.version.trim())
    form.append('input_size', String(uploadForm.input_size))
    if (uploadForm.description.trim()) form.append('description', uploadForm.description.trim())
    await uploadVersion(form, (progress) => {
      uploadProgress.value = progress
    })
    showUpload.value = false
    noticeText.value = '版本已登记（默认停用，确认无误后手动启用）'
    await load()
  } catch (err) {
    uploadError.value = err.message || '上传失败'
  } finally {
    uploading.value = false
  }
}

// ---- 阈值 ----

async function openThresholds(item) {
  thresholdPanel.open = true
  thresholdPanel.versionId = item.id
  thresholdPanel.loading = true
  thresholdPanel.items = []
  try {
    thresholdPanel.items = await listThresholds(item.id)
  } catch (err) {
    errorText.value = err.message || '阈值加载失败'
  } finally {
    thresholdPanel.loading = false
  }
}

function closeThresholds() {
  thresholdPanel.open = false
  thresholdPanel.versionId = null
}

async function submitThresholds() {
  savingThresholds.value = true
  errorText.value = ''
  try {
    const items = thresholdPanel.items.map((row) => ({
      label_code: row.label_code,
      threshold: Number(row.threshold),
    }))
    thresholdPanel.items = await saveThresholds(thresholdPanel.versionId, items)
    noticeText.value = '阈值已保存'
  } catch (err) {
    errorText.value = err.message || '保存失败'
  } finally {
    savingThresholds.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="panel">
    <div class="toolbar">
      <p class="note">
        模型以版本为单位管理，业务侧只依赖版本标识；启用全局唯一，回退只是启用另一个历史版本，任何记录与权重都不会被删除。
      </p>
      <div class="actions">
        <button v-if="canManage" type="button" class="ghost" @click="openUpload">上传新版本</button>
        <button type="button" class="ghost" :disabled="loading" @click="load">刷新</button>
      </div>
    </div>

    <p v-if="noticeText" class="banner ok">{{ noticeText }}</p>
    <p v-if="errorText" class="banner error">{{ errorText }}</p>

    <div v-if="loading" class="placeholder">加载中…</div>
    <div v-else-if="!versions.length" class="placeholder">还没有登记任何模型版本</div>

    <div v-else class="cards">
      <article v-for="item in versions" :key="item.id" class="version-card">
        <header>
          <div class="title">
            <strong>{{ item.name }}</strong>
            <span class="ver">v{{ item.version }}</span>
            <span v-if="item.is_active" class="badge on">启用中</span>
            <span v-else class="badge off">未启用</span>
            <span v-if="!item.file_exists" class="badge missing">文件缺失</span>
          </div>
          <div class="card-actions">
            <button
              v-if="canThreshold"
              type="button"
              class="ghost small"
              @click="openThresholds(item)"
            >
              阈值
            </button>
            <button
              v-if="canManage && !item.is_active && item.file_exists"
              type="button"
              class="ghost small"
              @click="onActivate(item)"
            >
              启用
            </button>
            <button
              v-if="canManage && item.is_active"
              type="button"
              class="ghost small warn"
              @click="onRollback(item)"
            >
              回退
            </button>
          </div>
        </header>

        <dl>
          <div><dt>输入尺寸</dt><dd>{{ item.input_size }} px</dd></div>
          <div><dt>框架</dt><dd>{{ item.framework }}</dd></div>
          <div><dt>权重文件</dt><dd>{{ item.file_exists ? `${item.file_size_mb} MB` : '缺失' }}</dd></div>
          <div><dt>阈值条目</dt><dd>{{ item.thresholds_count }} / 14</dd></div>
          <div><dt>指标</dt><dd>{{ metricText(item.metrics) }}</dd></div>
          <div><dt>训练数据</dt><dd>{{ item.train_data_desc || '—' }}</dd></div>
          <div><dt>训练时间</dt><dd>{{ fmtDate(item.trained_at) }}</dd></div>
          <div><dt>登记时间</dt><dd>{{ fmtDate(item.created_at) }}</dd></div>
        </dl>

        <p v-if="item.description" class="desc">{{ item.description }}</p>

        <p v-if="item.framework === 'mock'" class="mock-warn">
          当前为链路联调用的假模型，输出与输入相关且可复现，但没有任何医学意义。
        </p>
      </article>
    </div>

    <!-- 上传对话框 -->
    <div v-if="showUpload" class="modal-mask" @click.self="showUpload = false">
      <div class="modal">
        <h3>上传新模型版本</h3>
        <label class="field">
          <span>权重文件（.onnx）</span>
          <input type="file" accept=".onnx" @change="onFileChange" />
        </label>
        <label class="field">
          <span>模型名</span>
          <input v-model="uploadForm.name" type="text" placeholder="如 baseline" />
        </label>
        <label class="field">
          <span>版本号</span>
          <input v-model="uploadForm.version" type="text" placeholder="如 0.1.0" />
        </label>
        <label class="field">
          <span>输入尺寸</span>
          <input v-model.number="uploadForm.input_size" type="number" min="32" max="1024" />
        </label>
        <label class="field">
          <span>描述（可选）</span>
          <input v-model="uploadForm.description" type="text" />
        </label>
        <p v-if="uploadProgress && uploading" class="progress">上传中 {{ uploadProgress }}%</p>
        <p v-if="uploadError" class="banner error">{{ uploadError }}</p>
        <div class="modal-actions">
          <button type="button" class="ghost" :disabled="uploading" @click="showUpload = false">
            取消
          </button>
          <button type="button" class="primary" :disabled="uploading" @click="submitUpload">
            {{ uploading ? '上传中…' : '上传并登记' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 阈值编辑 -->
    <div v-if="thresholdPanel.open" class="modal-mask" @click.self="closeThresholds">
      <div class="modal wide">
        <h3>按类别配置判定阈值</h3>
        <p class="note">
          阈值是 sigmoid 概率的判定线。样本少的类别（如疝）建议上调以减少误报，
          修改会记入审计日志。
        </p>
        <div v-if="thresholdPanel.loading" class="placeholder">加载中…</div>
        <div v-else class="threshold-grid">
          <label v-for="row in thresholdPanel.items" :key="row.label_code" class="threshold-row">
            <span class="code">{{ row.label_name }}</span>
            <span class="code mono">{{ row.label_code }}</span>
            <input v-model.number="row.threshold" type="number" min="0" max="1" step="0.01" />
          </label>
        </div>
        <div class="modal-actions">
          <button type="button" class="ghost" :disabled="savingThresholds" @click="closeThresholds">
            取消
          </button>
          <button type="button" class="primary" :disabled="savingThresholds" @click="submitThresholds">
            {{ savingThresholds ? '保存中…' : '保存全部' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.note {
  margin: 0;
  font-size: 12px;
  color: var(--color-muted);
}

button.ghost {
  height: 30px;
  padding: 0 14px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  background: #fff;
  color: var(--color-text);
  font-size: 12.5px;
  cursor: pointer;
  flex-shrink: 0;
}

button.ghost.small {
  height: 26px;
  padding: 0 10px;
  font-size: 12px;
}

button.ghost.warn {
  color: #a26100;
  border-color: #ecd2a6;
}

button.primary {
  height: 30px;
  padding: 0 16px;
  border: 1px solid var(--color-primary);
  border-radius: 4px;
  background: var(--color-primary);
  color: #fff;
  font-size: 12.5px;
  cursor: pointer;
}

button.ghost:hover:not(:disabled),
button.primary:hover:not(:disabled) {
  opacity: 0.92;
}

button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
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

.banner.ok {
  border: 1px solid #bfe4c8;
  background: #f2fbf4;
  color: #15803d;
}

.placeholder {
  padding: 36px 0;
  text-align: center;
  color: var(--color-muted);
  font-size: 12.5px;
}

.cards {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.version-card {
  padding: 14px 16px;
  border: 1px solid var(--color-border);
  border-radius: 8px;
  background: var(--color-panel);
}

.version-card header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.title strong {
  font-size: 13.5px;
  font-weight: 600;
}

.ver {
  font-size: 12px;
  color: var(--color-muted);
  font-family: Consolas, Monaco, monospace;
}

.badge {
  padding: 1px 8px;
  border-radius: 10px;
  font-size: 11px;
}

.badge.on {
  background: #eaf7ee;
  color: #15803d;
}

.badge.off {
  background: #f2f4f7;
  color: #5b6673;
}

.badge.missing {
  background: #fdf2f2;
  color: #b4271f;
}

.card-actions {
  display: flex;
  gap: 6px;
}

dl {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px 14px;
  margin: 0 0 10px;
}

dl > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

dt {
  font-size: 11px;
  color: var(--color-muted);
}

dd {
  margin: 0;
  font-size: 12.5px;
}

.desc {
  margin: 0;
  padding-top: 10px;
  border-top: 1px solid #f2f4f7;
  font-size: 12px;
  line-height: 1.75;
  color: var(--color-muted);
}

.mock-warn {
  margin: 8px 0 0;
  padding: 7px 10px;
  border-radius: 4px;
  background: #fff8ec;
  color: #a26100;
  font-size: 11.5px;
  line-height: 1.7;
}

/* ---- 弹层 ---- */
.modal-mask {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.45);
  display: grid;
  place-items: center;
  z-index: 60;
}

.modal {
  width: min(440px, calc(100vw - 48px));
  max-height: calc(100vh - 80px);
  overflow: auto;
  background: #fff;
  border-radius: 10px;
  padding: 18px 20px;
  box-shadow: 0 18px 50px rgba(15, 23, 42, 0.25);
}

.modal.wide {
  width: min(680px, calc(100vw - 48px));
}

.modal h3 {
  margin: 0 0 12px;
  font-size: 14px;
  font-weight: 600;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 10px;
  font-size: 12px;
  color: var(--color-muted);
}

.field input {
  height: 32px;
  padding: 0 10px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  font-size: 13px;
}

.progress {
  margin: 0 0 8px;
  font-size: 12px;
  color: var(--color-primary);
}

.modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 14px;
}

.threshold-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 16px;
}

.threshold-row {
  display: grid;
  grid-template-columns: 72px 1fr 74px;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.threshold-row .code.mono {
  font-family: Consolas, Monaco, monospace;
  color: var(--color-muted);
  font-size: 11px;
}

.threshold-row input {
  height: 28px;
  padding: 0 8px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  font-size: 12.5px;
}

@media (max-width: 1100px) {
  dl {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .threshold-grid {
    grid-template-columns: 1fr;
  }
}
</style>
