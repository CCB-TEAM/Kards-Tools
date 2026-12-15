import { readFile } from 'node:fs/promises'
import type { Connect } from 'vite'

// Explicit GET allowlist: this bridge never forwards commands or starts the game/mod.
export function matchApiMiddleware(): Connect.NextHandleFunction {
  return async (request, response, next) => {
    const path = request.url?.split('?')[0]
    if (!path?.startsWith('/api/match-api/')) return next()
    response.setHeader('Content-Type', 'application/json; charset=utf-8')
    response.setHeader('Cache-Control', 'no-store')
    if (request.method !== 'GET') {
      response.statusCode = 405
      response.end(JSON.stringify({ error: '此入口只允许读取快照。' }))
      return
    }
    if (path !== '/api/match-api/state' && path !== '/api/match-api/archive') {
      response.statusCode = 404
      response.end(JSON.stringify({ error: '没有这个只读接口。' }))
      return
    }
    try {
      let snapshot: unknown
      if (path.endsWith('/archive')) {
        snapshot = JSON.parse(await readFile(new URL('../LLL/Output/Output/state.json', import.meta.url), 'utf8'))
      } else {
        const upstream = await fetch('http://127.0.0.1:8765/api/state', { signal: AbortSignal.timeout(4000) })
        if (!upstream.ok) throw new Error(`对局 API 返回 ${upstream.status}`)
        snapshot = await upstream.json()
      }
      response.end(JSON.stringify({ source: path.endsWith('/archive') ? 'archive' : 'http', snapshot }))
    } catch {
      response.statusCode = 503
      response.end(JSON.stringify({ error: path.endsWith('/archive') ? '无法读取 LLL 中的快照文件。' : '无法连接本机对局 API（端口 8765）。请启动朋友的 API 服务后重试。' }))
    }
  }
}
