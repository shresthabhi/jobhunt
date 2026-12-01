import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Browser calls /api/*; Vite forwards to the FastAPI backend on UVICORN_PORT, the same variable
// uvicorn reads (shell environment first, then the repo-root .env; default 8427).
const rootEnv = loadEnv('development', '..', 'UVICORN_')
const port = process.env.UVICORN_PORT ?? rootEnv.UVICORN_PORT ?? '8427'
const backend = process.env.VITE_BACKEND_URL ?? `http://localhost:${port}`

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: true,
    // 5173/5174 are used by other local projects; override with FRONTEND_PORT
    port: Number(process.env.FRONTEND_PORT ?? 5180),
    strictPort: true,
    proxy: { '/api': { target: backend, changeOrigin: true, rewrite: (p) => p.replace(/^\/api/, '') } },
  },
})
