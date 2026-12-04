<script setup>
import { onMounted, ref } from 'vue'

import { listModelVersions } from '@/api/analyses'

const versions = ref([])
const loading = ref(false)
const errorText = ref('')

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    versions.value = await listModelVersions()
  } catch (err) {
    errorText.value = err.message || '加载失败'
  } finally {
    loading.value = false
  }
}

function metricText(metrics) {
  if (!metrics || typeof metrics !== 'object') return '—'
  const entries = Object.entries(metrics)
  if (!entries.length) return '—'
  return entries.map(([key, value]) => `${key} ${value}`).join(' · ')
}

function fmtDate(value) {
  if (!value) return '—'
  return value.replace('T', ' ').slice(0, 16)
}

onMounted(load)
</script>

<template>
  <div class="panel">
    <div class="toolbar">
      <p class="note">
        模型以版本为单位管理，业务侧只依赖版本标识，切换权重不需要改业务代码。
      </p>
      <button type="button" class="ghost" :disabled="loading" @click="load">刷新</button>
    </div>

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
          </div>
          <span class="framework">{{ item.framework.toUpperCase() }}</span>
        </header>

        <dl>
          <div><dt>输入尺寸</dt><dd>{{ item.input_size }} px</dd></div>
          <div><dt>框架</dt><dd>{{ item.framework }}</dd></div>
          <div><dt>指标</dt><dd>{{ metricText(item.metrics) }}</dd></div>
          <div><dt>登记时间</dt><dd>{{ fmtDate(item.created_at) }}</dd></div>
        </dl>

        <p v-if="item.description" class="desc">{{ item.description }}</p>

        <p v-if="item.framework === 'mock'" class="mock-warn">
          当前为链路联调用的假模型，输出与输入相关且可复现，但没有任何医学意义。
        </p>
      </article>
    </div>

    <section class="todo">
      <h3>尚未开放的配置项</h3>
      <ul>
        <li>导入新模型版本（上传 ONNX 权重并登记指标）</li>
        <li>启用 / 回退版本（切换 is_active，支持不重启服务换权重）</li>
        <li>按类别配置推理阈值（替代全局 0.5）</li>
      </ul>
      <p class="todo-note">
        这三项依赖真实训练产物：没有权重时导入只能建空壳，阈值也没有实际模型可调，
        待 ONNX 导出后补齐。数据库表与字段已就绪。
      </p>
    </section>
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

button.ghost:hover:not(:disabled) {
  border-color: var(--color-primary);
  color: var(--color-primary);
}

.banner {
  margin: 0;
  padding: 8px 11px;
  border: 1px solid #f3c6c6;
  border-radius: 4px;
  background: #fdf2f2;
  color: #b4271f;
  font-size: 12.5px;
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

.framework {
  font-size: 11px;
  color: var(--color-muted);
  font-family: Consolas, Monaco, monospace;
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

.todo {
  padding: 14px 16px;
  border: 1px dashed var(--color-border);
  border-radius: 8px;
  background: #fafbfc;
}

.todo h3 {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-muted);
}

.todo ul {
  margin: 0;
  padding-left: 18px;
  font-size: 12.5px;
  line-height: 1.9;
  color: var(--color-text);
}

.todo-note {
  margin: 8px 0 0;
  font-size: 11.5px;
  line-height: 1.75;
  color: var(--color-muted);
}

@media (max-width: 1100px) {
  dl {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
