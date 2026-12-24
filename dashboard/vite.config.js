import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// In dev, proxy API + WebSocket to the coordinator (python scripts/dev_cluster.py).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://localhost:8000',
      '/health': 'http://localhost:8000',
      '/ws': { target: 'ws://localhost:8000', ws: true },
    },
  },
  test: { environment: 'node', include: ['src/**/*.test.{js,jsx}'] },
})
