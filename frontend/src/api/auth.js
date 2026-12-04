import client from './client'

const PREFIX = '/api/v1'

/** 登录，返回 { access_token, token_type, expires_in, user } */
export function login(payload) {
  return client.post(`${PREFIX}/auth/login`, payload)
}

/** 取当前登录用户，含角色与权限并集 */
export function fetchMe() {
  return client.get(`${PREFIX}/auth/me`)
}

/** 修改本账号密码 */
export function changePassword(payload) {
  return client.post(`${PREFIX}/auth/change-password`, payload)
}
