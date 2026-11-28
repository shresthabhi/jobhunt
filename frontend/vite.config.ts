import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Browser calls /api/*; Vite forwards to the FastAPI backend.
const backend = process.env.VITE_BACKEND_URL ?? `http://localhost:${process.env.BACKEND_PORT ?? 8010}`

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
