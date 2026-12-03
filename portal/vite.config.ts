import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react()],
  // strictPort: ALLOWED_ORIGINS names this exact port.
  server: { port: 5173, strictPort: true },
  build: {
    // Worklets must stay real files: addModule rejects data: URLs in some browsers.
    assetsInlineLimit: 0,
    rolldownOptions: { input: ['index.html', 'call.html'] },
  },
  test: { environment: 'jsdom', include: ['src/staff/**/*.test.{ts,tsx}'] },
})
