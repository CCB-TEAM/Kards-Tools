import { afterEach, describe, expect, it, vi } from 'vitest'
import type { IncomingMessage, ServerResponse } from 'node:http'
import { matchApiMiddleware } from './match-api-bridge'

async function request(url: string, method = 'GET') {
  const result = { statusCode: 200, setHeader: vi.fn(), end: vi.fn() }
  const next = vi.fn()
  await matchApiMiddleware()({ url, method } as IncomingMessage, result as unknown as ServerResponse, next)
  return { result, next }
}
afterEach(() => vi.unstubAllGlobals())
describe('只读桥接允许列表', () => {
  it('只向固定本机端点读取 state，不转发用户命令', async () => {
    const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ match_active: false }) })
    vi.stubGlobal('fetch', fetcher)
    const { result } = await request('/api/match-api/state')
    expect(fetcher).toHaveBeenCalledWith('http://127.0.0.1:8765/api/state', { signal: expect.any(AbortSignal) })
    expect(JSON.parse(result.end.mock.calls[0][0])).toEqual({ source: 'http', snapshot: { match_active: false } })
  })
  it.each(['POST', 'PUT', 'DELETE'])('拒绝 %s，不访问上游', async method => {
    const fetcher = vi.fn(); vi.stubGlobal('fetch', fetcher)
    const { result } = await request('/api/match-api/state', method)
    expect(result.statusCode).toBe(405)
    expect(fetcher).not.toHaveBeenCalled()
  })
  it('拒绝非快照端点，不影响旧路由', async () => {
    const fetcher = vi.fn(); vi.stubGlobal('fetch', fetcher)
    expect((await request('/api/match-api/end_turn')).result.statusCode).toBe(404)
    expect((await request('/api/private-live/status')).next).toHaveBeenCalled()
    expect(fetcher).not.toHaveBeenCalled()
  })
  it('上游离线给出明确错误，不返回伪快照', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
    const { result } = await request('/api/match-api/state')
    expect(result.statusCode).toBe(503)
    expect(result.end.mock.calls[0][0]).toContain('8765')
  })
})
