import client from './client'

const PREFIX = '/api/v1/reports'

export function listReports(params) {
  return client.get(PREFIX, { params })
}

export function getReport(id) {
  return client.get(`${PREFIX}/${id}`)
}

export function createReport(payload) {
  return client.post(PREFIX, payload)
}

export function updateReport(id, payload) {
  return client.put(`${PREFIX}/${id}`, payload)
}

export function submitReport(id) {
  return client.post(`${PREFIX}/${id}/submit`)
}

export function signReport(id) {
  return client.post(`${PREFIX}/${id}/sign`)
}

export function rejectReport(id, comment) {
  return client.post(`${PREFIX}/${id}/reject`, { comment })
}

/** PDF 导出需要令牌，用 blob 再触发下载 */
export async function downloadReportPdf(id, fileName) {
  const blob = await client.get(`${PREFIX}/${id}/pdf`, { responseType: 'blob' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = fileName || `report-${id}.pdf`
  document.body.appendChild(link)
  link.click()
  link.remove()
  // 立刻 revoke 会让部分浏览器的下载中断，延后释放
  setTimeout(() => URL.revokeObjectURL(url), 4000)
}
