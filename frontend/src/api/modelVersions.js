import client from './client'

const PREFIX = '/api/v1/model-versions'

/** 版本列表（管理视角，含文件状态与阈值数） */
export function listVersions() {
  return client.get(PREFIX)
}

/** 登记一个已在服务器存储中的版本（与 export_onnx.py --register 契约一致） */
export function createVersion(payload) {
  return client.post(PREFIX, payload)
}

/** 上传 ONNX 文件并登记版本 */
export function uploadVersion(formData, onProgress) {
  return client.post(`${PREFIX}/upload`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress: (event) => {
      if (!onProgress || !event.total) return
      onProgress(Math.round((event.loaded / event.total) * 100))
    },
  })
}

/** 启用该版本（全局唯一启用） */
export function activateVersion(id) {
  return client.post(`${PREFIX}/${id}/activate`)
}

/** 回退到最近的历史版本 */
export function rollbackVersion(id) {
  return client.post(`${PREFIX}/${id}/rollback`)
}

/** 该版本的 14 类阈值（未配置的给默认值 0.5） */
export function listThresholds(id) {
  return client.get(`${PREFIX}/${id}/thresholds`)
}

/** 批量保存阈值，任一类别非法则整组拒绝 */
export function saveThresholds(id, items) {
  return client.put(`${PREFIX}/${id}/thresholds`, { items })
}
