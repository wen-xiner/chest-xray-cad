import { createRouter, createWebHistory } from 'vue-router'

import { useAuthStore } from '@/stores/auth'

const routes = [
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/LoginView.vue'),
    meta: { public: true, title: '登录' },
  },
  {
    path: '/',
    component: () => import('@/layouts/MainLayout.vue'),
    redirect: '/workbench',
    children: [
      {
        path: 'images',
        name: 'images',
        component: () => import('@/views/ImagesView.vue'),
        meta: { title: '影像管理', permission: 'image:read' },
      },
      {
        path: 'workbench',
        name: 'workbench',
        component: () => import('@/views/WorkbenchView.vue'),
        meta: { title: '阅片工作台', permission: 'image:read' },
      },
      {
        path: 'reports',
        name: 'reports',
        component: () => import('@/views/ReportView.vue'),
        meta: { title: '诊断报告', permission: 'report:read' },
      },
      {
        path: 'admin',
        name: 'admin',
        component: () => import('@/views/AdminView.vue'),
        meta: { title: '系统管理', permission: 'user:read' },
      },
    ],
  },
  {
    path: '/403',
    name: 'forbidden',
    component: () => import('@/views/ForbiddenView.vue'),
    meta: { public: true, title: '无访问权限' },
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: () => import('@/views/NotFoundView.vue'),
    meta: { public: true, title: '页面不存在' },
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

/**
 * 只接受站内相对路径，挡掉 ?redirect=//evil.com 这类开放重定向。
 */
export function safeRedirect(target) {
  if (typeof target !== 'string') return '/'
  if (!target.startsWith('/') || target.startsWith('//')) return '/'
  return target
}

router.beforeEach(async (to) => {
  const auth = useAuthStore()

  // 公开页面
  if (to.meta.public) {
    // 已登录再访问登录页直接回首页，避免重复登录
    if (to.name === 'login' && auth.isLoggedIn) {
      try {
        await auth.loadUser()
        return { path: '/' }
      } catch {
        auth.signOut()
      }
    }
    return true
  }

  if (!auth.isLoggedIn) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }

  // 刷新页面后 store 里没有用户信息，先补拉；
  // 令牌失效会在这里抛错，清掉本地状态回登录页
  try {
    await auth.loadUser()
  } catch {
    auth.signOut()
    return { name: 'login', query: { redirect: to.fullPath } }
  }

  if (to.meta.permission && !auth.can(to.meta.permission)) {
    return { name: 'forbidden', query: { from: to.fullPath } }
  }

  return true
})

router.afterEach((to) => {
  const base = '胸片病灶分析与辅助诊断系统'
  document.title = to.meta.title ? `${to.meta.title} · ${base}` : base
})

export default router
