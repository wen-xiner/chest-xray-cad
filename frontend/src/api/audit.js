import client from './client'

const PREFIX = '/api/v1/audit-logs'

/** 审计日志列表，支持动作、操作人、对象、最近天数筛选 */
export function listAuditLogs(params) {
  return client.get(PREFIX, { params })
}

/** 出现过的动作类型及次数，用于筛选下拉 */
export function listAuditActions() {
  return client.get(`${PREFIX}/actions`)
}
