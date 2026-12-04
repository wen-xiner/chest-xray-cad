<script setup>
import { computed, ref } from 'vue'

import { batchUpload } from '@/api/images'

const emit = defineEmits(['close', 'uploaded'])

const ACCEPTED = ['.dcm', '.dicom', '.png', '.jpg', '.jpeg', '.bmp', '.tif', '.tiff']
const MAX_MB = 200

const files = ref([])
const dragging = ref(false)
const form = ref({
  patient_no: '',
  patient_name: '',
  gender: '',
  study_no: '',
  study_date: '',
  view_position: '',
})

const uploading = ref(false)
const progress = ref(0)
const errorText = ref('')
const result = ref(null)
const fileInput = ref(null)

const totalSizeMb = computed(() =>
  (files.value.reduce((sum, item) => sum + item.size, 0) / 1048576).toFixed(1),
)

/** 本批是否全是位图：位图没有 DICOM 标签，必须由表单补患者与检查标识 */
const hasRaster = computed(() => files.value.some((item) => !item.isDicom))
const needMeta = computed(
  () => hasRaster.value && (!form.value.patient_no.trim() || !form.value.study_no.trim()),
)

function extOf(name) {
  const index = name.lastIndexOf('.')
  return index === -1 ? '' : name.slice(index).toLowerCase()
}

function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(0)} KB`
  return `${(bytes / 1048576).toFixed(1)} MB`
}

function addFiles(list) {
  errorText.value = ''
  const rejected = []
  for (const file of list) {
    const ext = extOf(file.name)
    if (!ACCEPTED.includes(ext)) {
      rejected.push(`${file.name}（格式不支持）`)
      continue
    }
    if (file.size > MAX_MB * 1048576) {
      rejected.push(`${file.name}（超过 ${MAX_MB}MB）`)
      continue
    }
    if (files.value.some((item) => item.name === file.name && item.size === file.size)) {
      continue
    }
    files.value.push({
      file,
      name: file.name,
      size: file.size,
      isDicom: ext === '.dcm' || ext === '.dicom',
    })
  }
  if (rejected.length) {
    errorText.value = `已忽略：${rejected.join('、')}`
  }
}

function onDrop(event) {
  dragging.value = false
  addFiles(Array.from(event.dataTransfer?.files || []))
}

function onPick(event) {
  addFiles(Array.from(event.target.files || []))
  event.target.value = ''
}

function removeFile(index) {
  files.value.splice(index, 1)
}

async function submit() {
  if (uploading.value) return
  errorText.value = ''

  if (!files.value.length) {
    errorText.value = '请先选择要上传的影像文件'
    return
  }
  if (needMeta.value) {
    errorText.value = '本批包含 PNG/JPG 影像，这些文件不含患者与检查信息，请填写患者标识和检查号'
    return
  }

  const data = new FormData()
  files.value.forEach((item) => data.append('files', item.file))
  // 空字段不提交，避免覆盖 DICOM 自带的标签
  for (const [key, value] of Object.entries(form.value)) {
    if (value && value.trim()) data.append(key, value.trim())
  }

  uploading.value = true
  progress.value = 0
  try {
    const res = await batchUpload(data, (percent) => {
      progress.value = percent
    })
    result.value = res
    files.value = []
    if (res.succeeded > 0) emit('uploaded')
  } catch (err) {
    errorText.value = err.message || '上传失败'
  } finally {
    uploading.value = false
  }
}

function close() {
  if (uploading.value) return
  emit('close')
}
</script>

<template>
  <Teleport to="body">
    <div class="mask" @click.self="close">
      <div class="dialog" role="dialog" aria-modal="true">
        <header class="dialog-head">
          <h2>上传影像</h2>
          <button type="button" class="close" :disabled="uploading" @click="close">×</button>
        </header>

        <div class="dialog-body">
          <div
            class="dropzone"
            :class="{ dragging, disabled: uploading }"
            @dragover.prevent="dragging = true"
            @dragleave.prevent="dragging = false"
            @drop.prevent="onDrop"
            @click="!uploading && fileInput.click()"
          >
            <p class="drop-title">拖拽影像到此处，或点击选择文件</p>
            <p class="drop-hint">支持 DICOM（.dcm）与 PNG / JPG，单个文件不超过 {{ MAX_MB }}MB</p>
            <input
              ref="fileInput"
              type="file"
              multiple
              :accept="ACCEPTED.join(',')"
              hidden
              @change="onPick"
            />
          </div>

          <div v-if="files.length" class="file-list">
            <div class="file-head">
              <span>已选 {{ files.length }} 个文件，共 {{ totalSizeMb }} MB</span>
              <button type="button" :disabled="uploading" @click="files = []">清空</button>
            </div>
            <ul>
              <li v-for="(item, index) in files" :key="`${item.name}-${index}`">
                <span class="fname" :title="item.name">{{ item.name }}</span>
                <span class="ftype">{{ item.isDicom ? 'DICOM' : '位图' }}</span>
                <span class="fsize">{{ formatSize(item.size) }}</span>
                <button type="button" :disabled="uploading" @click="removeFile(index)">移除</button>
              </li>
            </ul>
          </div>

          <section class="meta">
            <h3>
              检查信息
              <span class="tip">DICOM 会自动读取，留空即可；PNG / JPG 必须填写</span>
            </h3>
            <div class="fields">
              <label>
                <span>患者标识 <b v-if="hasRaster">*</b></span>
                <input v-model="form.patient_no" :disabled="uploading" placeholder="如 P1001" />
              </label>
              <label>
                <span>患者姓名</span>
                <input v-model="form.patient_name" :disabled="uploading" placeholder="选填" />
              </label>
              <label>
                <span>性别</span>
                <select v-model="form.gender" :disabled="uploading">
                  <option value="">未指定</option>
                  <option value="M">男</option>
                  <option value="F">女</option>
                  <option value="O">其他</option>
                </select>
              </label>
              <label>
                <span>检查号 <b v-if="hasRaster">*</b></span>
                <input v-model="form.study_no" :disabled="uploading" placeholder="如 STU-001" />
              </label>
              <label>
                <span>检查日期</span>
                <input
                  v-model="form.study_date"
                  type="date"
                  :disabled="uploading"
                  placeholder="YYYY-MM-DD"
                />
              </label>
              <label>
                <span>体位</span>
                <select v-model="form.view_position" :disabled="uploading">
                  <option value="">未指定</option>
                  <option value="PA">PA（后前位）</option>
                  <option value="AP">AP（前后位）</option>
                  <option value="LL">LL（侧位）</option>
                </select>
              </label>
            </div>
            <p class="batch-note">
              同一批上传会归入同一次检查，请勿把不同检查的影像混在一批。
            </p>
          </section>

          <div v-if="errorText" class="alert">{{ errorText }}</div>

          <div v-if="uploading" class="progress">
            <div class="bar"><span :style="{ width: `${progress}%` }"></span></div>
            <span class="pct">{{ progress }}%</span>
          </div>

          <div v-if="result" class="result">
            <div class="result-sum">
              共 {{ result.total }} 个，成功 {{ result.succeeded }}，
              跳过 {{ result.skipped }}，失败 {{ result.failed }}
            </div>
            <ul>
              <li v-for="(item, index) in result.items" :key="index" :class="item.success ? 'ok' : item.skipped ? 'skip' : 'fail'">
                <span class="fname" :title="item.file_name">{{ item.file_name }}</span>
                <span class="msg">
                  {{ item.success ? '已入库' : item.skipped ? '已跳过' : item.error }}
                </span>
              </li>
            </ul>
          </div>
        </div>

        <footer class="dialog-foot">
          <button type="button" class="ghost" :disabled="uploading" @click="close">关闭</button>
          <button type="button" class="primary" :disabled="uploading || !files.length" @click="submit">
            {{ uploading ? `上传中 ${progress}%` : '开始上传' }}
          </button>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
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
  max-width: 660px;
  max-height: 88vh;
  background: var(--color-panel);
  border-radius: 10px;
  box-shadow: 0 18px 48px rgba(16, 24, 34, 0.24);
  overflow: hidden;
}

.dialog-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 20px;
  border-bottom: 1px solid var(--color-border);
}

.dialog-head h2 {
  margin: 0;
  font-size: 15px;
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

.close:hover:not(:disabled) {
  background: #f2f4f7;
  color: var(--color-text);
}

.dialog-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 18px 20px;
}

/* ---- 拖拽区 ---- */
.dropzone {
  padding: 26px 16px;
  border: 1.5px dashed #c8d0da;
  border-radius: 8px;
  background: #fafbfc;
  text-align: center;
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s;
}

.dropzone:hover,
.dropzone.dragging {
  border-color: var(--color-primary);
  background: #f3f7fe;
}

.dropzone.disabled {
  cursor: not-allowed;
  opacity: 0.6;
}

.drop-title {
  margin: 0 0 6px;
  font-size: 13.5px;
  font-weight: 500;
}

.drop-hint {
  margin: 0;
  font-size: 12px;
  color: var(--color-muted);
}

/* ---- 文件列表 ---- */
.file-list {
  margin-top: 14px;
  border: 1px solid var(--color-border);
  border-radius: 6px;
  overflow: hidden;
}

.file-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  background: #f7f8fa;
  border-bottom: 1px solid var(--color-border);
  font-size: 12px;
  color: var(--color-muted);
}

.file-head button {
  border: none;
  background: transparent;
  color: var(--color-primary);
  font-size: 12px;
  cursor: pointer;
}

.file-list ul {
  max-height: 148px;
  margin: 0;
  padding: 0;
  list-style: none;
  overflow: auto;
}

.file-list li {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 12px;
  font-size: 12.5px;
  border-bottom: 1px solid #f2f4f7;
}

.file-list li:last-child {
  border-bottom: none;
}

.fname {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ftype {
  padding: 1px 6px;
  border-radius: 3px;
  background: #eef2f9;
  color: #2f4a70;
  font-size: 11px;
}

.fsize {
  color: var(--color-muted);
  font-size: 11.5px;
}

.file-list li button {
  border: none;
  background: transparent;
  color: var(--color-muted);
  font-size: 12px;
  cursor: pointer;
}

.file-list li button:hover:not(:disabled) {
  color: var(--color-danger);
}

/* ---- 表单 ---- */
.meta {
  margin-top: 18px;
}

.meta h3 {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: 0 0 10px;
  font-size: 13px;
  font-weight: 600;
}

.tip {
  font-size: 11.5px;
  font-weight: 400;
  color: var(--color-muted);
}

.fields {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px 12px;
}

.fields label {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.fields label > span {
  font-size: 12px;
  color: var(--color-muted);
}

.fields b {
  color: var(--color-danger);
  font-weight: 600;
}

.fields input,
.fields select {
  height: 32px;
  padding: 0 9px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  background: #fff;
  color: var(--color-text);
  font-size: 12.5px;
  outline: none;
}

.fields input:focus,
.fields select:focus {
  border-color: var(--color-primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.1);
}

.batch-note {
  margin: 10px 0 0;
  font-size: 11.5px;
  color: var(--color-warning);
}

.alert {
  margin-top: 14px;
  padding: 9px 12px;
  border: 1px solid #f3c6c6;
  border-radius: 4px;
  background: #fdf2f2;
  color: #b4271f;
  font-size: 12.5px;
  line-height: 1.6;
}

/* ---- 进度 ---- */
.progress {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 14px;
}

.bar {
  flex: 1;
  height: 6px;
  border-radius: 3px;
  background: #eef0f3;
  overflow: hidden;
}

.bar span {
  display: block;
  height: 100%;
  background: var(--color-primary);
  transition: width 0.2s;
}

.pct {
  font-size: 12px;
  color: var(--color-muted);
  min-width: 34px;
  text-align: right;
}

/* ---- 结果 ---- */
.result {
  margin-top: 14px;
  border: 1px solid var(--color-border);
  border-radius: 6px;
  padding: 10px 12px;
}

.result-sum {
  font-size: 12.5px;
  font-weight: 500;
  margin-bottom: 8px;
}

.result ul {
  max-height: 140px;
  margin: 0;
  padding: 0;
  list-style: none;
  overflow: auto;
}

.result li {
  display: flex;
  gap: 10px;
  padding: 3px 0;
  font-size: 12px;
}

.result li .msg {
  flex-shrink: 0;
  font-size: 11.5px;
}

.result li.ok .msg {
  color: var(--color-success);
}

.result li.skip .msg {
  color: var(--color-warning);
}

.result li.fail .msg {
  color: var(--color-danger);
}

/* ---- 底部 ---- */
.dialog-foot {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 12px 20px;
  border-top: 1px solid var(--color-border);
  background: #fafbfc;
}

.dialog-foot button {
  height: 34px;
  padding: 0 18px;
  border-radius: var(--radius);
  font-size: 13px;
  cursor: pointer;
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

.primary {
  border: none;
  background: var(--color-primary);
  color: #fff;
}

.primary:hover:not(:disabled) {
  background: var(--color-primary-hover);
}

.dialog-foot button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

@media (max-width: 720px) {
  .fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
