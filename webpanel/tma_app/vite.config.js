import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  base: '/tma/',
  publicDir: 'static',
  plugins: [react(), tailwindcss()],
  build: {
    outDir: '../static/tma',
    emptyOutDir: true,
    rollupOptions: { output: { entryFileNames: 'static/tma.js', chunkFileNames: 'static/[name]-[hash].js', assetFileNames: 'static/[name][extname]' } },
  },
})
