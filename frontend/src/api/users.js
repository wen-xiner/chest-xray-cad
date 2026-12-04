import client from './client'

const PREFIX = '/api/v1/users'

/** 用户列表，支持关键词、角色、启用状态筛选 */
export function listUsers(params) {
  return client.get(PREFIX, { params })
}

export function getUser(id) {
  return client.get(`${PREFIX}/${id}`)
}

/** 新增用户，role_codes 为角色 code 数组 */
export function createUser(payload) {
  return client.post(PREFIX, payload)
}

/** 修改用户资料与角色；用户名不可改 */
export function updateUser(id, payload) {
  return client.put(`${PREFIX}/${id}`, payload)
}

export function updateUserStatus(id, isActive) {
  return client.patch(`${PREFIX}/${id}/status`, { is_active: isActive })
}

export function resetUserPassword(id, newPassword) {
  return client.post(`${PREFIX}/${id}/reset-password`, { new_password: newPassword })
}

/** 角色清单，含每个角色的权限码 */
export function listRoles() {
  return client.get(`${PREFIX}/roles`)
}

/** 权限清单，按模块分组 */
export function listPermissions() {
  return client.get(`${PREFIX}/permissions`)
}

/** 某个账号的操作记录 */
export function getUserLogs(id, limit = 50) {
  return client.get(`${PREFIX}/${id}/logs`, { params: { limit } })
}
