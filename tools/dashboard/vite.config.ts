import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// The board is served by tools/dashboard/server.py, which also answers /api/status.
// In dev, Vite proxies that one path so the page code is identical in both modes.
export default defineConfig({
  plugins: [vue()],
  // Served under the gateway's /status path in production, so assets must be absolute to that prefix.
  base: '/status/',
  build: { outDir: 'dist', emptyOutDir: true },
  server: {
    port: 5273,
    proxy: { '/api': 'http://127.0.0.1:8899' },
  },
})
