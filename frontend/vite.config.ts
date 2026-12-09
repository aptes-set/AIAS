import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import path from 'path'

export default defineConfig({
  plugins: [vue()],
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