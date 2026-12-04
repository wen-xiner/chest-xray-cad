import client from './client'

const PREFIX = '/api/v1/analyses'

/** 创建分析任务（单张或批量），返回 202 与任务信息 */
export function createAnalysis(payload) {
  return client.post(PREFIX, payload)
}

export function getTask(taskId) {
  return client.get(`${PREFIX}/${taskId}`)
}

export function listTasks(params) {
  return client.get(PREFIX, { params })
}

export function getTaskResults(taskId) {
  return client.get(`${PREFIX}/${taskId}/results`)
}

/** 某张影像的历史分析结果，最新在前 */
export function listResultsByImage(imageId, limit = 10) {
  return client.get(`${PREFIX}/images/${imageId}/results`, { params: { limit } })
}

export function cancelTask(taskId) {
  return client.post(`${PREFIX}/${taskId}/cancel`)
}

export function listModelVersions() {
  return client.get(`${PREFIX}/model-versions`)
}

/**
 * 热力图与掩膜同样需要令牌，用 blob 方式取。
 * 这两张图由后端按原图尺寸渲染，与像素层尺寸一致，叠加时无需换算坐标。
 */
export function fetchHeatmap(resultId) {
  return client.get(`${PREFIX}/results/${resultId}/heatmap`, { responseType: 'blob' })
}

export function fetchMask(resultId) {
  return client.get(`${PREFIX}/results/${resultId}/mask`, { responseType: 'blob' })
}
