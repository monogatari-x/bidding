import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
const apiTarget = process.env.BIDPOC_API_TARGET || 'http://127.0.0.1:8901'

// 构建目标 chrome109：兼容 Win7 最后一代 Chromium（统一基线 §2）
// base：部署在客户 nginx 子路径 /apps/techbid/ 下；开发环境用 BIDPOC_BASE_URL 覆盖（默认 '/'）
export default defineConfig({
  plugins: [vue()],
  base: process.env.BIDPOC_BASE_URL || '/',
  build: { target: 'chrome109', outDir: 'dist' },
  server: {
    port: 5173,
    proxy: {
      '/api': { target: apiTarget, changeOrigin: true },
      '/healthz': { target: apiTarget, changeOrigin: true },
    },
  },
})
