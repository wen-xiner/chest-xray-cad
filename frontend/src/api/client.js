import axios from 'axios'

// 基础地址留空走 vite 代理，生产环境由 nginx 同源转发
const client = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '',
  timeout: 60000,
})

/** 这些接口返回 401 属于业务结果（账号密码错误），不应触发跳转登录页 */
const AUTH_ENDPOINTS = ['/auth/login', '/auth/token']

/**
 * 把后端的各种错误形态统一成一句可读文本。
 *
 * 后端有两种 detail：
 * - 业务错误：字符串，直接展示
 * - Pydantic 校验失败（422）：数组 [{loc: ['body','password'], msg: '...'}]，
 *   直接塞进界面会显示成 [object Object]，因此需要拼装
 */
function extractMessage(error) {
  const data = error.response?.data
  const detail = data?.detail

  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const parts = detail.map((item) => {
      const loc = Array.isArray(item?.loc)
        ? item.loc.filter((key) => key !== 'body' && key !== 'query')
        : []
      const field = loc.join('.')
      return field ? `${field}: ${item?.msg ?? '格式不正确'}` : (item?.msg ?? '格式不正确')
    })
    return parts.join('；') || '请求参数有误'
  }
  if (data?.message) return data.message
  if (error.code === 'ECONNABORTED') return '请求超时，请检查网络或稍后重试'
  return error.message || '请求失败'
}

// 请求拦截：附加 token
client.interceptors.request.use((config) => {
  const token = localStorage.getItem('access_token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// 响应拦截：直接返回 data；401 交由路由处理
client.interceptors.response.use(
  (response) => response.data,
  (error) => {
    const status = error.response?.status
    const url = error.config?.url || ''
    const isAuthEndpoint = AUTH_ENDPOINTS.some((path) => url.includes(path))

    if (status === 401 && !isAuthEndpoint) {
      // 这里不直接改 location：整页刷新会丢掉未提交的表单内容。
      // 通过事件通知上层，由路由做无刷新跳转。
      localStorage.removeItem('access_token')
      window.dispatchEvent(new CustomEvent('auth:expired'))
    }

    return Promise.reject(new Error(extractMessage(error)))
  },
)

export default client
