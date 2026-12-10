import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  // Where the dev server forwards /api requests. Same-origin from the browser's view, so no CORS needed in dev.
  const apiTarget = env.API_PROXY_TARGET || 'http://localhost:8001'

  return {
    plugins: [vue()],
    server: {
      port: 3000,
      proxy: {
        '/api': { target: apiTarget, changeOrigin: true }
      }
    }
  }
})
