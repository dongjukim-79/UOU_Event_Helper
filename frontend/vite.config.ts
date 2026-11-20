import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 개발 중에는 백엔드(127.0.0.1:8765)로 프록시한다. 빌드 결과는 백엔드가 직접 제공한다.
const backend = 'http://127.0.0.1:8765'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': { target: backend, changeOrigin: false },
      '/auth': { target: backend, changeOrigin: false },
    },
  },
  build: { outDir: 'dist', emptyOutDir: true },
})
