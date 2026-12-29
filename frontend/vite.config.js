import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  // Read VITE_* keys from the repo root .env locally; Cloudflare Pages injects VITE_* at build time.
  // Keep envPrefix strictly 'VITE_' so backend secrets (ALPACA_*, JWT_SECRET_KEY, DATABASE_URL) are never exposed.
  envDir: '..',
  envPrefix: 'VITE_',
  plugins: [react()],
  server: {
    proxy: {
      // In development, forward every /api/... request to FastAPI and drop the /api prefix:
      //   /api/portfolio  ->  http://127.0.0.1:8000/portfolio
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})