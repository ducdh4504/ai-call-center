import { defineConfig } from 'vite'
import { svelte } from '@sveltejs/vite-plugin-svelte'

export default defineConfig({
  plugins: [svelte()],
  server: { host: '127.0.0.1', proxy: { '/api': { target: 'http://127.0.0.1:8080', changeOrigin: true, configure: (proxy) => {
    // Keep browser-origin writes same-origin from the backend's point of view in dev.
    proxy.on('proxyReq', (request, incoming) => {
      if (incoming.headers.origin === 'http://' + incoming.headers.host) request.setHeader('origin', 'http://127.0.0.1:8080')
    })
  } } } }
})
