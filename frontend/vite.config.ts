import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'

export default defineConfig({
  plugins: [react()],
  server: { host: '127.0.0.1', port: 5173, strictPort: true, cors: false,
    fs: { allow: [fileURLToPath(new URL('.', import.meta.url))] }, proxy: {
    '/api': { target: 'http://127.0.0.1:'+(Number(process.env.JOBPILOT_BACKEND_PORT)||8000), changeOrigin: false },
  } },
  test: { environment: 'jsdom', css: false },
})
