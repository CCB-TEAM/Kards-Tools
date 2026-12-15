import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { privateLiveMiddleware } from './live-bridge.ts'
import { matchApiMiddleware } from './match-api-bridge.ts'

export default defineConfig({
  plugins: [
    react(),
    {
      name: 'kards-private-live-bridge',
      configureServer(server) {
        server.middlewares.use(matchApiMiddleware())
        server.middlewares.use(privateLiveMiddleware())
      },
    },
  ],
  server: { host: '127.0.0.1' },
})
