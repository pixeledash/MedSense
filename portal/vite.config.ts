import { defineConfig } from 'vite'

export default defineConfig({
  // strictPort: ALLOWED_ORIGINS names this exact port.
  server: { port: 5173, strictPort: true },
  build: {
    // Worklets must stay real files: addModule rejects data: URLs in some browsers.
    assetsInlineLimit: 0,
    rolldownOptions: { input: 'call.html' },
  },
})
