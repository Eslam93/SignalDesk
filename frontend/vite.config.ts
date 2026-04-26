import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

// Sub-path deployment: set VITE_BASE_PATH=/projects/signaldesk/ at build
// time for the hosted portfolio build; default to '/' for local dev.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  return {
    plugins: [react()],
    base: env.VITE_BASE_PATH || '/',
  }
})
