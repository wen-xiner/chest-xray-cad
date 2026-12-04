<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import { fetchThumbnail } from '@/api/images'

const props = defineProps({
  image: { type: Object, default: null },
  heatmapUrl: { type: String, default: '' },
  maskUrl: { type: String, default: '' },
  lesions: { type: Array, default: () => [] },
  activeLesionId: { type: Number, default: null },
  resultLoading: { type: Boolean, default: false },
})

const emit = defineEmits(['select-lesion'])

const PREVIEW_SIZE = 800
const STAGE_PADDING = 20

const stageRef = ref(null)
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

let objectUrl = ''
let debounceTimer = null
let requestSeq = 0
let resizeObserver = null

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
}

/** 只有带定位框的病灶才能画在图上 */
const boxLesions = computed(() =>
  props.lesions.filter(
    (item) =>
      item.bbox_x != null && item.bbox_y != null && item.bbox_w != null && item.bbox_h != null,
  ),
)

const hasWindow = computed(() => Boolean(props.image?.window_width))
const canAdjustWindow = computed(() => Boolean(props.image?.id))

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

  const params = { size: PREVIEW_SIZE }
  if (dirtyWindow.value) {
    params.window_center = Math.round(windowCenter.value)
    params.window_width = Math.round(windowWidth.value)
  }

  try {
    const blob = await fetchThumbnail(props.image.id, params)
    if (seq !== requestSeq) return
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

function onWindowChange() {
  dirtyWindow.value = true
  scheduleWindowLoad()
}

function resetWindow() {
  if (!props.image) return
  windowCenter.value = props.image.window_center ?? Math.round((props.image.width || 0) / 2)
  windowWidth.value = props.image.window_width ?? 2000
  dirtyWindow.value = false
  loadPixels()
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
    if (props.image) {
      windowCenter.value = props.image.window_center ?? Math.round((props.image.width || 0) / 2)
      windowWidth.value = props.image.window_width ?? 2000
      computeCanvasSize()
      loadPixels()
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
        <img v-if="pixelSrc" class="layer pixel" :src="pixelSrc" alt="影像" />

        <!-- 热力图与掩膜由后端按原图尺寸渲染，三层同尺寸叠加即对齐 -->
        <img
          v-if="pixelSrc && heatmapUrl && showHeatmap"
          class="layer heat"
          :src="heatmapUrl"
          :style="{ opacity: heatOpacity }"
          alt="模型热力图"
        />
        <img
          v-if="pixelSrc && maskUrl && showMask"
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

        <div v-if="pixelLoading" class="overlay">
          <span>渲染中…</span>
        </div>
        <div v-else-if="pixelError" class="overlay error">{{ pixelError }}</div>
        <div v-else-if="resultLoading" class="overlay">
          <span>分析结果加载中…</span>
        </div>
      </div>

      <div v-if="image && !pixelSrc && !pixelLoading && !pixelError" class="empty">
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
          min="100"
          max="4000"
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
          min="0"
          max="4000"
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

      <span v-if="!hasWindow" class="note">该影像无 DICOM 窗值，当前按分位数拉伸显示</span>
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

@media (max-width: 1180px) {
  .note {
    display: none;
  }
}
</style>
