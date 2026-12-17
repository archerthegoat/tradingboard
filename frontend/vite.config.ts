/// <reference types="vitest/config" />
import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          minSize: 20_000,
          groups: [
            {
              name: 'vendor',
              test: /node_modules\/(react|react-dom|scheduler|react-router|@tanstack|@base-ui|openapi-fetch|lucide-react)/,
              priority: 30,
            },
            {
              name: 'charts',
              test: /node_modules\/(lightweight-charts|fancy-canvas)|src\/components\/charts\//,
              priority: 25,
            },
            {
              name: 'market-views',
              test: /src\/pages\/(market|breadth|volatility|sectors)\//,
              priority: 18,
            },
            {
              name: 'shell-overlays',
              test: /src\/components\/(CommandPalette|QuickFactDrawer|AiSynthesisDrawer)/,
              priority: 15,
            },
            {
              name: 'shared',
              minShareCount: 2,
              priority: 10,
            },
          ],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/ai': 'http://127.0.0.1:4201',
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test-setup.ts'],
  },
})
