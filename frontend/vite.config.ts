import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import path from 'path'

// 构建日期：欢迎页页脚展示用（版本号来自 package.json，不手写）。
// 用本地日期而不是 toISOString()：内网部署按本地时区看日期，UTC 会差一天。
const now = new Date()
const buildDate = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`

export default defineConfig({
  plugins: [vue()],
  define: {
    __AIAS_BUILD_DATE__: JSON.stringify(buildDate)
  },
  // P9：构建产物目录不能叫 assets —— 产品路由 /assets（资产页）会和 nginx 的
  // 静态目录 /assets/ 撞名，nginx try_files 命中目录后 301 到 /assets/ 再 403。
  // 换成 static 后，/assets 走 SPA fallback 正常出页面。
  build: {
    assetsDir: 'static'
  },
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, 'src')
    }
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    allowedHosts: true,
    proxy: {
      '/api': {
        target: 'http://localhost:8080',
        changeOrigin: true
      }
    },
    hmr: false
  },
  preview: {
    host: '0.0.0.0',
    port: 5173,
    allowedHosts: true,
    proxy: {
      '/api': {
        target: 'http://localhost:8080',
        changeOrigin: true
      }
    }
  }


})