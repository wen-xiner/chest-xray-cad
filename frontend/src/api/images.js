import client from './client'

const PREFIX = '/api/v1/images'

/** 影像列表与组合检索 */
export function listImages(params) {
  return client.get(PREFIX, { params })
}

/** 待初检 / 通过 / 驳回 / 今日上传统计 */
export function getImageStats() {
  return client.get(`${PREFIX}/stats`)
}

export function getImage(id) {
  return client.get(`${PREFIX}/${id}`)
}

/**
 * 批量上传。
 * 后端要求同一批属于同一次检查，表单字段只用于补齐 DICOM 缺失的信息。
 */
export function batchUpload(formData, onProgress) {
  return client.post(`${PREFIX}/batch-upload`, formData, {
    onUploadProgress: (event) => {
      if (!onProgress || !event.total) return
      onProgress(Math.round((event.loaded / event.total) * 100))
    },
  })
}

/** 质量初检：passed / rejected / pending */
export function updateQuality(id, payload) {
  return client.patch(`${PREFIX}/${id}/quality`, payload)
}

export function deleteImage(id) {
  return client.delete(`${PREFIX}/${id}`)
}

/**
 * 取缩略图/原图的二进制。
 *
 * 这两个接口需要 Bearer 令牌，而 <img src> 无法携带请求头，
 * 因此统一走 axios 取 blob，再由调用方转成 object URL 显示。
 */
export function fetchThumbnail(id, params) {
  return client.get(`${PREFIX}/${id}/thumbnail`, { params, responseType: 'blob' })
}

export function fetchPixel(id) {
  return client.get(`${PREFIX}/${id}/pixel`, { responseType: 'blob' })
}
