import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
// CARACAL_API set (e.g. http://localhost:8010) puts the backend behind a same-origin /api path, so
// this copy of the app can run on any port without the backend having to allow that origin. Used to
// stand an older build of the frontend beside the current one for comparison.
export default defineConfig({
  plugins: [react()],
  server: process.env.CARACAL_API
    ? {
        proxy: {
          '/api': {
            target: process.env.CARACAL_API,
            changeOrigin: true,
            rewrite: (path: string) => path.replace(/^\/api/, ''),
          },
        },
      }
    : undefined,
})
