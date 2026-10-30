import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import path from 'node:path'
import { defineConfig } from 'vite'

// `npm run dev` proxies the API to a running `jobs-filter ui` (default port 18780).
const backend = process.env.JF_BACKEND ?? 'http://127.0.0.1:18780'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(import.meta.dirname, './src') } },
  server: { proxy: { '/api': { target: backend, changeOrigin: true } } },
})
