import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const backendPort = process.env.VITE_BACKEND_PORT || '18766'

export default defineConfig({
  base: './',
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        // Keep shared vendor libraries in stable chunks instead of fragmenting
        // dozens of tiny icon/radix micro-chunks across every lazy menu view.
        manualChunks(id) {
          if (!id.includes('node_modules')) return
          if (/[\\/]node_modules[\\/](?:react|react-dom|scheduler)[\\/]/.test(id)) return 'vendor-react'
          if (/[\\/]node_modules[\\/]lucide-react[\\/]/.test(id)) return 'vendor-icons'
          if (/[\\/]node_modules[\\/]@radix-ui[\\/]/.test(id)) return 'vendor-radix'
        },
      },
    },
  },
  server: {
    host: '127.0.0.1',
    strictPort: true,
    port: 5173,
    proxy: {
      // The desktop API verifies that the browser Origin matches Host, including Vite's port.
      '/api': { target: `http://127.0.0.1:${backendPort}`, changeOrigin: false, ws: true },
      '/media': `http://127.0.0.1:${backendPort}`,
      '/ws': {
        target: `ws://127.0.0.1:${backendPort}`,
        ws: true,
      },
    },
  },
})
