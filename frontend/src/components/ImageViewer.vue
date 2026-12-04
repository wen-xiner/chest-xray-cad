<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import { fetchRawPixels, fetchThumbnail } from '@/api/images'

const props = defineProps({
  image: { type: Object, default: null },
  heatmapUrl: { type: String, default: '' },
  maskUrl: { type: String, default: '' },
  lesions: { type: Array, default: () => [] },
  activeLesionId: { type: Number, default: null },
  resultLoading: { type: Boolean, default: false },
})

const emit = defineEmits(['select-lesion'])

const STAGE_PADDING = 20

const stageRef = ref(null)
const displayCanvas = ref(null)
const canvasSize = reactive({ width: 0, height: 0 })

const pixelSrc = ref('')
const pixelLoading = ref(false)
const pixelError = ref('')

const showHeatmap = ref(true)
const showMask = ref(true)
const heatOpacity = ref(0.4)
const showBoxes = ref(true)

const windowCenter = ref(0)
const windowWidth = ref(0)
const dirtyWindow = ref(false)

/**
 * 原始灰度缓存：一次拉取后，调窗是纯浏览器计算。
 *
 * 服务端渲染的根本缺陷是每拖一次滑块都要发一次请求，网络一慢跟手性全无。
 * 这里在后台拉 gzip 压缩的 int16 原始像素，就绪后切换为本地渲染；
 * 未就绪（或浏览器不支持 DecompressionStream）时回退到旧的服务端路径，
 * 保证功能不因改造而退化。
 */
const raw = reactive({
  ready: false,
  loading: false,
  data: null,
  width: 0,
  height: 0,
  invert: false,
  defaultCenter: 0,
  defaultWidth: 1,
  dataLow: 0,
  dataHigh: 1,
})

let objectUrl = ''
let debounceTimer = null
let requestSeq = 0
let rawSeq = 0
let resizeObserver = null
let rafId = null
const offscreen = typeof document !== 'undefined' ? document.createElement('canvas') : null

/** 只有带定位框的病灶才能画在图上 */
const boxLesions = computed(() =>
  props.lesions.filter(
    (item) =>
      item.bbox_x != null && item.bbox_y != null && item.bbox_w != null && item.bbox_h != null,
  ),
)

const hasWindow = computed(() => Boolean(props.image?.window_width))
const canAdjustWindow = computed(() => Boolean(props.image?.id))
const layerReady = computed(() => raw.ready || Boolean(pixelSrc.value))

// 滑块范围跟着影像值域走：8bit PNG 是 0-255 量级，16bit DICOM 是 0-4095 量级，
// 固定 0-4000 会让 PNG 的滑块几乎不可用
const widthMax = computed(() =>
  raw.ready ? Math.max(256, Math.round((raw.dataHigh - raw.dataLow) * 2)) : 4000,
)
const centerMax = computed(() => (raw.ready ? Math.max(512, Math.round(raw.dataHigh)) : 4000))
const centerMin = computed(() => (raw.ready ? Math.min(0, Math.round(raw.dataLow)) : 0))

/**
 * 画布尺寸由容器实测尺寸与影像比例算出。
 *
 * 不能只靠 CSS 的 aspect-ratio + height:100%：在 flex 容器里高度时常算不出确定值，
 * 影像会被压成很小的方块。而且一旦画布比例与影像不一致，
 * object-fit 留下的留白会让按百分比定位的病灶框整体偏移。
 */
function computeCanvasSize() {
  const stage = stageRef.value
  if (!stage || !props.image) return
  const availW = Math.max(stage.clientWidth - STAGE_PADDING, 80)
  const availH = Math.max(stage.clientHeight - STAGE_PADDING, 80)
  const ratio = (props.image.width || 1) / (props.image.height || 1)

  let width = availW
  let height = width / ratio
  if (height > availH) {
    height = availH
    width = height * ratio
  }
  canvasSize.width = Math.round(width)
  canvasSize.height = Math.round(height)
  drawDisplay()
}

// ---------------------------------------------------------------- 服务端渲染（回退路径）

function releasePixels() {
  if (objectUrl) {
    URL.revokeObjectURL(objectUrl)
    objectUrl = ''
  }
  pixelSrc.value = ''
}

async function loadPixels() {
  if (!props.image?.id) {
    releasePixels()
    return
  }

  // 连续调窗时只认最后一次请求，避免慢响应覆盖新结果
  const seq = ++requestSeq
  pixelLoading.value = true
  pixelError.value = ''

  const params = { size: 800 }
  if (dirtyWindow.value && !raw.ready) {
    params.window_center = Math.round(windowCenter.value)
    params.window_width = Math.round(windowWidth.value)
  }

  try {
    const blob = await fetchThumbnail(props.image.id, params)
    if (seq !== requestSeq || raw.ready) return
    const nextUrl = URL.createObjectURL(blob)
    const previous = objectUrl
    objectUrl = nextUrl
    pixelSrc.value = nextUrl
    if (previous) URL.revokeObjectURL(previous)
  } catch (err) {
    if (seq !== requestSeq) return
    pixelError.value = err.message || '影像加载失败'
  } finally {
    if (seq === requestSeq) pixelLoading.value = false
  }
}

function scheduleWindowLoad() {
  if (debounceTimer) clearTimeout(debounceTimer)
  debounceTimer = setTimeout(loadPixels, 280)
}

// ---------------------------------------------------------------- 本地渲染

async function loadRaw() {
  if (!props.image?.id || typeof DecompressionStream === 'undefined') return

  const seq = ++rawSeq
  raw.loading = true
  try {
    const pixels = await fetchRawPixels(props.image.id)
    if (seq !== rawSeq) return
    Object.assign(raw, pixels, { ready: true, loading: false })

    // 初次就绪后窗值切到原始值域：DICOM 自带窗值优先，其次用分位数拉伸
    if (!dirtyWindow.value) {
      windowCenter.value = Math.round(props.image.window_center ?? raw.defaultCenter)
      windowWidth.value = Math.round(props.image.window_width ?? raw.defaultWidth)
    }
    renderWindow()
    // 服务端图不再需要，释放掉避免占内存
    releasePixels()
  } catch {
    // 静默降级：继续用服务端渲染路径
    if (seq === rawSeq) raw.loading = false
  }
}

function renderWindow() {
  if (!raw.ready || !raw.data || !offscreen) return
  const w = raw.width
  const h = raw.height
  if (offscreen.width !== w) offscreen.width = w
  if (offscreen.height !== h) offscreen.height = h

  const ctx = offscreen.getContext('2d')
  const imageData = ctx.createImageData(w, h)
  const out = imageData.data
  const src = raw.data
  const low = windowCenter.value - windowWidth.value / 2
  const scale = 255 / Math.max(windowWidth.value, 1)
  const invert = raw.invert

  // VOI 线性映射：低窗截为黑、高窗截为白；MONOCHROME1 在映射后再反转，
  // 与 DICOM 的 presentation LUT 顺序一致，窗值语义不受反转影响
  for (let i = 0, n = src.length; i < n; i += 1) {
    let v = (src[i] - low) * scale
    if (v < 0) v = 0
    else if (v > 255) v = 255
    if (invert) v = 255 - v
    const o = i * 4
    out[o] = v
    out[o + 1] = v
    out[o + 2] = v
    out[o + 3] = 255
  }
  ctx.putImageData(imageData, 0, 0)
  drawDisplay()
}

function drawDisplay() {
  const canvas = displayCanvas.value
  if (!canvas || !raw.ready || !offscreen) return
  if (canvas.width !== canvasSize.width) canvas.width = canvasSize.width
  if (canvas.height !== canvasSize.height) canvas.height = canvasSize.height
  const ctx = canvas.getContext('2d')
  ctx.clearRect(0, 0, canvas.width, canvas.height)
  ctx.drawImage(offscreen, 0, 0, canvas.width, canvas.height)
}

function scheduleLocalRender() {
  if (rafId) return
  rafId = requestAnimationFrame(() => {
    rafId = null
    renderWindow()
  })
}

function onWindowChange() {
  dirtyWindow.value = true
  if (raw.ready) {
    // 本地重算，rAF 节流到每帧一次，拖动全程跟手
    scheduleLocalRender()
  } else {
    scheduleWindowLoad()
  }
}

function resetWindow() {
  if (!props.image) return
  windowCenter.value = Math.round(
    props.image.window_center ?? (raw.ready ? raw.defaultCenter : 2048),
  )
  windowWidth.value = Math.round(props.image.window_width ?? (raw.ready ? raw.defaultWidth : 2000))
  dirtyWindow.value = false
  if (raw.ready) renderWindow()
  else loadPixels()
}

function lesionStyle(lesion) {
  return {
    left: `${lesion.bbox_x * 100}%`,
    top: `${lesion.bbox_y * 100}%`,
    width: `${lesion.bbox_w * 100}%`,
    height: `${lesion.bbox_h * 100}%`,
  }
}

watch(
  () => props.image?.id,
  () => {
    releasePixels()
    dirtyWindow.value = false
    rawSeq += 1 // 让在途的 raw 响应作废
    raw.ready = false
    raw.data = null
    raw.loading = false
    if (props.image) {
      windowCenter.value = props.image.window_center ?? Math.round((props.image.width || 0) / 2)
      windowWidth.value = props.image.window_width ?? 2000
      computeCanvasSize()
      loadPixels()
      loadRaw()
    }
  },
  { immediate: true },
)

onMounted(() => {
  if (typeof ResizeObserver !== 'undefined' && stageRef.value) {
    resizeObserver = new ResizeObserver(computeCanvasSize)
    resizeObserver.observe(stageRef.value)
  }
  computeCanvasSize()
})

onBeforeUnmount(() => {
  if (debounceTimer) clearTimeout(debounceTimer)
  if (rafId) cancelAnimationFrame(rafId)
  if (resizeObserver) resizeObserver.disconnect()
  releasePixels()
})
</script>

<template>
  <div class="viewer">
    <div ref="stageRef" class="stage">
      <div v-if="!image" class="empty">从左侧选择一例待阅影像</div>

      <div
        v-else-if="canvasSize.width"
        class="canvas"
        :style="{ width: `${canvasSize.width}px`, height: `${canvasSize.height}px` }"
      >
        <!-- 本地渲染就绪后 canvas 接管，img 仅作首屏快速显示与降级 -->
        <canvas v-show="raw.ready" ref="displayCanvas" class="layer pixel"></canvas>
        <img v-if="!raw.ready && pixelSrc" class="layer pixel" :src="pixelSrc" alt="影像" />

        <!-- 热力图与掩膜由后端按原图尺寸渲染，三层同尺寸叠加即对齐 -->
        <img
          v-if="layerReady && heatmapUrl && showHeatmap"
          class="layer heat"
          :src="heatmapUrl"
          :style="{ opacity: heatOpacity }"
          alt="模型热力图"
        />
        <img
          v-if="layerReady && maskUrl && showMask"
          class="layer mask"
          :src="maskUrl"
          alt="病灶掩膜"
        />

        <div
          v-for="lesion in showBoxes ? boxLesions : []"
          :key="lesion.id"
          class="bbox"
          :class="{ active: lesion.id === activeLesionId }"
          :style="lesionStyle(lesion)"
          @click.stop="emit('select-lesion', lesion)"
        >
          <span class="bbox-label">{{ lesion.label_name }} {{ (lesion.confidence * 100).toFixed(0) }}%</span>
        </div>

        <div v-if="pixelLoading || raw.loading" class="overlay">
          <span>{{ raw.loading ? '加载原始像素…' : '渲染中…' }}</span>
        </div>
        <div v-else-if="pixelError && !layerReady" class="overlay error">{{ pixelError }}</div>
        <div v-else-if="resultLoading" class="overlay">
          <span>分析结果加载中…</span>
        </div>
      </div>

      <div v-if="image && !layerReady && !pixelLoading && !raw.loading && !pixelError" class="empty">
        影像文件缺失
      </div>
    </div>

    <div v-if="image" class="controls">
      <div class="group">
        <label class="check">
          <input v-model="showHeatmap" type="checkbox" :disabled="!heatmapUrl" />
          热力图
        </label>
        <input
          v-model.number="heatOpacity"
          type="range"
          min="0.1"
          max="0.9"
          step="0.05"
          class="slider short"
          :disabled="!heatmapUrl || !showHeatmap"
          title="热力图透明度"
        />
        <span class="value">{{ Math.round(heatOpacity * 100) }}%</span>
      </div>

      <div class="group">
        <label class="check">
          <input v-model="showMask" type="checkbox" :disabled="!maskUrl" />
          掩膜
        </label>
        <label class="check">
          <input v-model="showBoxes" type="checkbox" :disabled="!boxLesions.length" />
          定位框
        </label>
      </div>

      <div class="group window">
        <span class="label">窗宽</span>
        <input
          v-model.number="windowWidth"
          type="range"
          min="1"
          :max="widthMax"
          step="10"
          class="slider"
          :disabled="!canAdjustWindow"
          @input="onWindowChange"
        />
        <span class="value">{{ Math.round(windowWidth) }}</span>

        <span class="label">窗位</span>
        <input
          v-model.number="windowCenter"
          type="range"
          :min="centerMin"
          :max="centerMax"
          step="10"
          class="slider"
          :disabled="!canAdjustWindow"
          @input="onWindowChange"
        />
        <span class="value">{{ Math.round(windowCenter) }}</span>

        <button type="button" class="reset" :disabled="!dirtyWindow" @click="resetWindow">
          复位
        </button>
      </div>

      <span v-if="raw.ready" class="note ok">本地调窗</span>
      <span v-else-if="!hasWindow" class="note">该影像无 DICOM 窗值，当前按分位数拉伸显示</span>
    </div>
  </div>
</template>

<style scoped>
.viewer {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  background: var(--color-panel);
  border: 1px solid var(--color-border);
  border-radius: 8px;
  overflow: hidden;
}

.stage {
  position: relative;
  flex: 1;
  min-height: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 10px;
  background: #0d1218;
}

.empty {
  font-size: 13px;
  color: #7c8899;
}

.canvas {
  position: relative;
  margin: auto;
  flex-shrink: 0;
}

.layer {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  display: block;
  /* 画布尺寸已按影像比例算出，fill 不会产生形变 */
  object-fit: fill;
}

.layer.pixel {
  image-rendering: auto;
}

.layer.heat {
  /* 原先用 screen 混合偏淡，热区不够显眼；直接按不透明度叠加更直观 */
  pointer-events: none;
}

.layer.mask {
  opacity: 0.8;
  pointer-events: none;
  filter: drop-shadow(0 0 1px rgba(0, 0, 0, 0.6));
}

.bbox {
  position: absolute;
  border: 1.5px solid rgba(255, 214, 102, 0.9);
  border-radius: 2px;
  box-shadow: 0 0 0 1px rgba(0, 0, 0, 0.35);
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.bbox:hover {
  border-color: #ffd666;
  box-shadow: 0 0 6px rgba(255, 214, 102, 0.6);
}

.bbox.active {
  border-color: #ff7a45;
  border-width: 2px;
  box-shadow: 0 0 0 2px rgba(255, 122, 69, 0.35);
}

.bbox-label {
  position: absolute;
  top: -17px;
  left: -1px;
  padding: 0 4px;
  background: rgba(255, 214, 102, 0.92);
  color: #2a2000;
  font-size: 10px;
  line-height: 15px;
  white-space: nowrap;
  border-radius: 2px;
}

.bbox.active .bbox-label {
  background: #ff7a45;
  color: #fff;
}

.overlay {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  background: rgba(13, 18, 24, 0.55);
  color: #cfd8e3;
  font-size: 12.5px;
}

.overlay.error {
  color: #f08c8c;
}

/* ---- 控制条 ---- */
.controls {
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
  padding: 8px 12px;
  border-top: 1px solid var(--color-border);
  background: #fafbfc;
  font-size: 12px;
  color: var(--color-muted);
}

.group {
  display: flex;
  align-items: center;
  gap: 7px;
}

.check {
  display: flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  user-select: none;
}

.check input {
  margin: 0;
  cursor: pointer;
}

.slider {
  width: 110px;
  accent-color: var(--color-primary);
}

.slider.short {
  width: 70px;
}

.slider:disabled {
  opacity: 0.4;
}

.value {
  min-width: 34px;
  font-variant-numeric: tabular-nums;
  color: var(--color-text);
  font-size: 11.5px;
}

.label {
  color: var(--color-muted);
}

.reset {
  padding: 2px 9px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  background: #fff;
  color: var(--color-text);
  font-size: 11.5px;
  cursor: pointer;
}

.reset:hover:not(:disabled) {
  border-color: var(--color-primary);
  color: var(--color-primary);
}

.reset:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.note {
  margin-left: auto;
  font-size: 11px;
  color: var(--color-warning);
}

.note.ok {
  color: #15803d;
}

@media (max-width: 1180px) {
  .note {
    display: none;
  }
}
</style>
