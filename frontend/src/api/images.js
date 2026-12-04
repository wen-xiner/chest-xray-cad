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

/**
 * 取原始灰度像素（gzip 压缩的 int16 数组），供前端本地重算窗宽窗位。
 *
 * 一次拉取后调窗就是纯浏览器计算，不再每次调窗都往返后端。
 * 元数据在后端置入响应头，需要显式取 headers。
 */
export async function fetchRawPixels(id) {
  const resp = await client.get(`${PREFIX}/${id}/pixels`, { responseType: 'arraybuffer' })
  const headers = resp.headers || {}
  const header = (name) => headers[name] ?? headers[name.toLowerCase()]

  // 浏览器端解 gzip：现代浏览器都支持 DecompressionStream，
  // 不支持时抛出的错误由调用方捕获并回退到服务端渲染
  if (typeof DecompressionStream === 'undefined') {
    throw new Error('当前浏览器不支持本地解压，已回退服务端渲染')
  }
  const stream = new Blob([resp.data]).stream().pipeThrough(new DecompressionStream('gzip'))
  const buffer = await new Response(stream).arrayBuffer()

  return {
    data: new Int16Array(buffer),
    width: Number(header('X-Image-Width')),
    height: Number(header('X-Image-Height')),
    invert: header('X-Image-Invert') === '1',
    defaultCenter: Number(header('X-Default-Center')),
    defaultWidth: Number(header('X-Default-Width')),
    dataLow: Number(header('X-Data-Low')),
    dataHigh: Number(header('X-Data-High')),
  }
}
