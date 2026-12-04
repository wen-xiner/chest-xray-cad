import { createPinia, setActivePinia } from 'pinia'
import { createApp } from 'vue'

import App from './App.vue'
import router from './router'

const app = createApp(App)
const pinia = createPinia()

app.use(pinia)
// 路由守卫在导航时要用到 store，先激活 pinia，避免"no active Pinia"报错
setActivePinia(pinia)
app.use(router)

/**
 * 令牌失效由 axios 拦截器派发事件，这里做无刷新跳转。
 * 不在拦截器里直接改 location：整页刷新会丢表单内容，也丢掉当前路由。
 */
window.addEventListener('auth:expired', () => {
  const current = router.currentRoute.value
  if (current.name === 'login') return

  const redirect = current.fullPath
  router.replace({
    name: 'login',
    query: redirect && redirect !== '/' ? { redirect } : {},
  })
})

app.mount('#app')
