import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import * as authApi from '@/api/auth'

const TOKEN_KEY = 'access_token'

export const useAuthStore = defineStore('auth', () => {
  const token = ref(localStorage.getItem(TOKEN_KEY) || '')
  const user = ref(null)
  const loadingUser = ref(false)

  const isLoggedIn = computed(() => Boolean(token.value))
  const permissions = computed(() => new Set(user.value?.permissions || []))
  const roleCodes = computed(() => (user.value?.roles || []).map((role) => role.code))
  const displayName = computed(() => user.value?.real_name || user.value?.username || '')

  function setToken(value) {
    token.value = value || ''
    if (value) {
      localStorage.setItem(TOKEN_KEY, value)
    } else {
      localStorage.removeItem(TOKEN_KEY)
    }
  }

  async function signIn(credentials) {
    const data = await authApi.login(credentials)
    setToken(data.access_token)
    // 登录响应里已带完整用户信息，不必再请求一次 /me
    user.value = data.user
    return data.user
  }

  async function loadUser(force = false) {
    if (!token.value) return null
    if (user.value && !force) return user.value
    if (loadingUser.value) return user.value

    loadingUser.value = true
    try {
      user.value = await authApi.fetchMe()
      return user.value
    } finally {
      loadingUser.value = false
    }
  }

  function signOut() {
    setToken('')
    user.value = null
  }

  /** 是否具备某项权限 */
  function can(code) {
    if (!code) return true
    return permissions.value.has(code)
  }

  /** 是否具备其中任意一项权限 */
  function canAny(codes) {
    if (!codes || codes.length === 0) return true
    return codes.some((code) => permissions.value.has(code))
  }

  function hasRole(code) {
    return roleCodes.value.includes(code)
  }

  return {
    token,
    user,
    loadingUser,
    isLoggedIn,
    permissions,
    roleCodes,
    displayName,
    setToken,
    signIn,
    loadUser,
    signOut,
    can,
    canAny,
    hasRole,
  }
})
