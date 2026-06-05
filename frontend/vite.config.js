import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Dev server proxies /api to the FastAPI backend so the SPA talks to it without CORS.
export default defineConfig({
  plugins: [react()],
  // react-globe.gl pulls React transitively; dedupe so there is a single copy
  // (otherwise: "Invalid hook call / more than one copy of React").
  resolve: { dedupe: ['react', 'react-dom'] },
  optimizeDeps: { include: ['react-globe.gl', 'three'] },
  server: {
    port: 5173,
    proxy: {
      '/api': { target: process.env.PRAETOR_API || 'http://localhost:8000', changeOrigin: true },
    },
  },
})
