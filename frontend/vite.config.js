import { fileURLToPath, URL } from 'node:url'

import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

/**
 * 后端地址：默认指向本机的 8000 端口。
 * 前端与后端同机部署时保持 127.0.0.1 即可——开发服务器的代理在服务端转发，
 * 浏览器并不会直连 8000，所以换成局域网地址访问前端也不影响。
 * 前后端分离部署时用 VITE_API_TARGET 覆盖。
 */
const apiTarget = process.env.VITE_API_TARGET || 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    /**
     * 默认绑定 0.0.0.0，让同一局域网内的其他设备可以直接访问。
     *
     * 之前写死 127.0.0.1 有两个坑：一是默认只监听 ::1 导致 IPv4 访问失效，
     * 二是局域网内的手机/另一台电脑根本连不上，没法做真机验收。
     * 只想本机访问时用 VITE_DEV_HOST=127.0.0.1 启动。
     */
    host: process.env.VITE_DEV_HOST || '0.0.0.0',
    port: Number(process.env.VITE_DEV_PORT || 5173),
    strictPort: true,
    // 开发服务器按 Host 头做校验，局域网 IP 需显式放行（内网科研原型，放开即可）
    allowedHosts: true,
    proxy: {
      // /health 属于后端根路径，不在 /api 前缀下，需单独转发；
      // 生产部署时 nginx 同样要为这两个前缀配代理。
      '/api': {
        target: apiTarget,
        changeOrigin: true,
      },
      '/health': {
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },
  preview: {
    host: process.env.VITE_DEV_HOST || '0.0.0.0',
    port: Number(process.env.VITE_PREVIEW_PORT || 4173),
  },
})
