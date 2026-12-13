import { BattleViewer } from './BattleViewer'
import { Eye } from 'lucide-react'
import {remaining} from './Console'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Bot,
  Copy,
  FileText,
  Layers,
  LayoutGrid,
  LayoutList,
  Play,
  RefreshCw,
  Square,
  Trash2,
  X
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import type { AfkDashboard, PublicAccount } from '../types'

interface AfkDashboardViewProps {
  dashboard: AfkDashboard
  accounts: PublicAccount[]
  onStartAccount: (account: PublicAccount) => void
  onOpenBatchStart: () => void
  onStopAccount: (accountId: string) => void
  onStopAll: () => void
  onClearMatches: () => void
  onRefreshAccountResources: (accountId: string) => Promise<void>
}

function formatTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleTimeString('zh-CN', { hour12: false })
}

type LogEntry = Record<string, unknown>

function LogPayload({ label, value }: { label: string; value: unknown }) {
  if (value == null || (Array.isArray(value) && value.length === 0)) return null
  return (
    <details className="rounded border border-[var(--border-default)] bg-[var(--bg-surface-solid)]">
      <summary className="cursor-pointer px-3 py-2 text-[12px] font-medium text-[var(--text-primary)]">
        {label}{Array.isArray(value) ? ` (${value.length})` : ''}
      </summary>
      <pre className="max-h-72 overflow-auto border-t border-[var(--border-default)] p-3 text-[11px] text-[var(--text-secondary)]">
        {JSON.stringify(value, null, 2)}
      </pre>
    </details>
  )
}

function StatusBadge({ status }: { status: string }) {
  if (status === 'running') {
    return (
      <span className="kt-badge-success inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-medium">
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" />
        挂机中
      </span>
    )
  }
  if (status === 'stopping') {
    return (
      <span className="kt-badge-warning inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-medium">
        停止中
      </span>
    )
  }
  if (status === 'error') {
    return (
      <span className="kt-badge-danger inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-medium">
        异常停止
      </span>
    )
  }
  return (
    <span className="kt-subtle inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-medium text-[var(--text-muted)]">
      已停止
    </span>
  )
}

export function AfkDashboardView({
  dashboard,
  accounts,
  onStartAccount,
  onOpenBatchStart,
  onStopAccount,
  onStopAll,
  onClearMatches,
  onRefreshAccountResources
}: AfkDashboardViewProps) {
  const [selectedStartId, setSelectedStartId] = useState<string>('')
  const [refreshingIds, setRefreshingIds] = useState<Record<string, boolean>>({})
  const [watch, setWatch] = useState('')
  const [viewMode, setViewMode] = useState<'list' | 'grid'>('list')
  const [drawerLogFile, setDrawerLogFile] = useState<string | null>(null)
  const [log, setLog] = useState<{ file: string; entries: LogEntry[]; totalLines: number } | null>(null)
  const [logError, setLogError] = useState<{ file: string; message: string } | null>(null)
  const [logLoading, setLogLoading] = useState(false)
  const logRequest = useRef(0)
  const currentLog = log?.file === drawerLogFile ? log : null
  const logEntries = currentLog?.entries ?? []
  const latestFailure = [...logEntries].reverse().find((entry) => entry.event === 'error' || Boolean(entry.error))

  const handleRefreshResources = async (accountId: string) => {
    setRefreshingIds((prev) => ({ ...prev, [accountId]: true }))
    try {
      await onRefreshAccountResources(accountId)
    } finally {
      setRefreshingIds((prev) => ({ ...prev, [accountId]: false }))
    }
  }

  const loadLog = useCallback(async (fileName: string) => {
    const request = ++logRequest.current
    setLogLoading(true)
    setLogError(null)
    try {
      const res = await api.getAfkLog(fileName, 120)
      if (request === logRequest.current) setLog({ file: fileName, ...res })
    } catch (err) {
      if (request === logRequest.current) {
        setLogError({ file: fileName, message: err instanceof Error ? err.message : '读取日志失败' })
      }
    } finally {
      if (request === logRequest.current) setLogLoading(false)
    }
  }, [])

  useEffect(() => {
    if (drawerLogFile) {
      void loadLog(drawerLogFile)
      const onKeyDown = (event: KeyboardEvent) => {
        if (event.key === 'Escape') setDrawerLogFile(null)
      }
      window.addEventListener('keydown', onKeyDown)
      return () => {
        logRequest.current++
        window.removeEventListener('keydown', onKeyDown)
      }
    }
  }, [drawerLogFile, loadLog])

  const totalMatches = dashboard.matches.length
  const successMatches = dashboard.matches.filter((m) => m.ok).length
  const successRate = totalMatches > 0 ? Math.round((successMatches / totalMatches) * 100) : 0
  const [workerPage,setWorkerPage]=useState(0)
  const [search,setSearch]=useState('')
  const [mode,setMode]=useState('all')
  const filtered=dashboard.workers.filter(w=>(mode==='all'||(mode==='queue'?w.phase==='等待挂机名额':w.status===mode))&&
    [w.alias,w.currentMatchId,w.currentDeckName,w.lastError,w.factionName].join(' ').toLowerCase().includes(search.toLowerCase().trim()))
  const pages=Math.max(1,Math.ceil(filtered.length/24))
  const page=Math.min(pages-1,workerPage)
  const visible=filtered.slice(page*24,page*24+24)
  const totalXp = dashboard.workers.reduce((sum, w) => sum + (w.totalXpGained ?? 0), 0)

  const runningIds = new Set(
    dashboard.workers
      .filter((w) => w.status === 'running' || w.status === 'stopping')
      .map((w) => w.accountId)
  )
  const idleAccounts = accounts.filter((a) => !runningIds.has(a.id))
  const effectiveStartId =
    selectedStartId && idleAccounts.some((a) => a.id === selectedStartId)
      ? selectedStartId
      : (idleAccounts[0]?.id ?? '')

  return (
    <div className="space-y-6">
      {watch && <BattleViewer initial={watch} workers={dashboard.workers} close={() => setWatch('')} />}
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[20px] font-semibold tracking-tight text-[var(--text-primary)]">
            挂机仪表板
          </h1>
          <p className="mt-0.5 text-[13px] text-[var(--text-muted)]">
            多账号对局状态、随机卡组、国家等级 XP 进度与实时日志监控
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {idleAccounts.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={onOpenBatchStart}
                className="kt-btn-primary btn-tactile inline-flex items-center gap-1.5 px-3 py-1.5 text-[12.5px] font-medium cursor-pointer"
              >
                <Layers className="h-3.5 w-3.5" />
                批量启动 ({idleAccounts.length})
              </button>
              <select
                value={effectiveStartId}
                onChange={(e) => setSelectedStartId(e.target.value)}
                className="kt-input px-2.5 py-1.5 text-[12.5px]"
              >
                {idleAccounts.map((acc) => (
                  <option key={acc.id} value={acc.id}>
                    {acc.alias}
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={() => {
                  const target = idleAccounts.find((a) => a.id === effectiveStartId)
                  if (target) onStartAccount(target)
                }}
                className="kt-btn-secondary btn-tactile inline-flex items-center gap-1.5 px-3 py-1.5 text-[12.5px] font-medium cursor-pointer"
              >
                <Play className="h-3.5 w-3.5" />
                单个启动
              </button>
            </div>
          )}

          {dashboard.runningCount > 0 && (
            <button
              type="button"
              onClick={onStopAll}
              className="kt-badge-danger btn-tactile inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-3 py-1.5 text-[12.5px] font-medium cursor-pointer"
            >
              <Square className="h-3.5 w-3.5" />
              全部停止
            </button>
          )}

          {dashboard.matches.length > 0 && (
            <button
              type="button"
              onClick={onClearMatches}
              className="kt-btn-secondary btn-tactile inline-flex items-center gap-1.5 px-3 py-1.5 text-[12.5px] font-medium cursor-pointer"
            >
              <Trash2 className="h-3.5 w-3.5" />
              清空记录
            </button>
          )}
        </div>
      </div>

      {/* Summary Strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="kt-surface px-4 py-3">
          <div className="text-[11.5px] text-[var(--text-muted)]">运行中线程</div>
          <div className="mt-1 text-[20px] font-semibold tabular-nums text-[var(--text-primary)]">
            {dashboard.runningCount}
          </div>
        </div>
        <div className="kt-surface px-4 py-3">
          <div className="text-[11.5px] text-[var(--text-muted)]">累计对局 (成功/总计)</div>
          <div className="mt-1 text-[20px] font-semibold tabular-nums text-[var(--text-primary)]">
            {successMatches} / {totalMatches}
          </div>
        </div>
        <div className="kt-surface px-4 py-3">
          <div className="text-[11.5px] text-[var(--text-muted)]">完赛成功率</div>
          <div className="mt-1 text-[20px] font-semibold tabular-nums text-[var(--text-primary)]">
            {totalMatches > 0 ? `${successRate}%` : '—'}
          </div>
        </div>
        <div className="kt-surface px-4 py-3">
          <div className="text-[11.5px] text-[var(--text-muted)]">本轮累计 XP</div>
          <div className="mt-1 text-[20px] font-semibold tabular-nums text-[var(--text-primary)]">
            +{totalXp}
          </div>
        </div>
      </div>

      {/* Workers List */}
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <h2 className="text-[14px] font-semibold text-[var(--text-primary)]">账号挂机线程</h2>
            <span className="text-[12px] text-[var(--text-muted)]">每账号独立设备会话与线程</span>
          </div>

          <div className="kt-surface inline-flex p-0.5 gap-0.5">
            <button
              type="button"
              onClick={() => setViewMode('list')}
              className={`inline-flex items-center gap-1 rounded-[var(--radius-control)] px-2.5 py-1 text-[11.5px] font-medium cursor-pointer ${
                viewMode === 'list'
                  ? 'bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]'
                  : 'text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]'
              }`}
            >
              <LayoutList className="h-3.5 w-3.5" />
              详情列表
            </button>
            <button
              type="button"
              onClick={() => setViewMode('grid')}
              className={`inline-flex items-center gap-1 rounded-[var(--radius-control)] px-2.5 py-1 text-[11.5px] font-medium cursor-pointer ${
                viewMode === 'grid'
                  ? 'bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]'
                  : 'text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]'
              }`}
            >
              <LayoutGrid className="h-3.5 w-3.5" />
              紧凑网格
            </button>
          </div>
        </div>

        <div className="desk line">
          <input className="grow" type="search" value={search} onChange={e=>{setSearch(e.target.value);setWorkerPage(0)}} placeholder="搜索账号、对局编号、卡组、异常"/>
          <select value={mode} onChange={e=>{setMode(e.target.value);setWorkerPage(0)}}>
            <option value="all">全部状态</option><option value="running">运行中（含排队）</option>
            <option value="queue">等待挂机名额</option><option value="stopping">停止中</option>
            <option value="stopped">已停止</option><option value="error">异常停止</option>
          </select>
          <small>{filtered.length} 个账号</small>
          <button disabled={page===0} onClick={()=>setWorkerPage(page-1)}>上一页</button>{page+1} / {pages}
          <button disabled={page+1===pages} onClick={()=>setWorkerPage(page+1)}>下一页</button>
        </div>
        {filtered.length === 0 ? (
          <div className="kt-surface flex flex-col items-center justify-center border-dashed py-12 text-center">
            <Bot className="h-8 w-8 text-[var(--text-muted)]" />
            <div className="mt-2 text-[13.5px] font-medium text-[var(--text-primary)]">
              没有符合条件的挂机账号
            </div>
            <p className="mt-1 text-[12px] text-[var(--text-muted)]">
              点击右上角「批量启动」或「单个启动」选择国家并开始挂机
            </p>
          </div>
        ) : viewMode === 'grid' ? (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {visible.map((w) => {
              const np = w.nationProgress
              const isRunning = w.status === 'running' || w.status === 'stopping'
              const accountObj = accounts.find((a) => a.id === w.accountId)
              const prof = accountObj?.profile

              return (
                <div key={w.accountId} className="kt-surface kt-card-pad flex flex-col justify-between gap-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="text-[13.5px] font-semibold text-[var(--text-primary)] truncate">
                          {w.alias}
                        </span>
                        <StatusBadge status={w.status} />
                      </div>
                      <div className="mt-0.5 text-[11.5px] text-[var(--text-muted)] truncate">
                        {w.factionName ?? '—'}
                        {w.currentDeckName ? ` · ${w.currentDeckName}` : ''}
                        {w.currentMatchId ? ` · #${w.currentMatchId}` : ''}
                      </div>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      {isRunning && <button type="button" onClick={() => setWatch(w.accountId)}
                        className="kt-btn-secondary inline-flex items-center gap-1 px-2.5 py-1 text-[12px] cursor-pointer"
                        title="查看实时对局"><Eye size={15}/>观战</button>}
                      {w.currentLogFile && (
                        <button
                          type="button"
                          onClick={() => setDrawerLogFile(w.currentLogFile ?? null)}
                          title="查看当前对局日志"
                          className="kt-btn-secondary p-1.5 cursor-pointer"
                        >
                          <FileText className="h-3.5 w-3.5" />
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => void handleRefreshResources(w.accountId)}
                        disabled={Boolean(refreshingIds[w.accountId])}
                        title="刷新资源（不中断挂机）"
                        className="kt-btn-secondary p-1.5 disabled:opacity-50 cursor-pointer"
                      >
                        <RefreshCw
                          className={`h-3.5 w-3.5 ${refreshingIds[w.accountId] ? 'animate-spin' : ''}`}
                        />
                      </button>
                      {isRunning ? (
                        <button
                          type="button"
                          onClick={() => onStopAccount(w.accountId)}
                          disabled={w.status === 'stopping'}
                          title="停止"
                          className="kt-badge-danger rounded-[var(--radius-control)] p-1.5 disabled:opacity-50 cursor-pointer"
                        >
                          <Square className="h-3.5 w-3.5" />
                        </button>
                      ) : (
                        accountObj && (
                          <button
                            type="button"
                            onClick={() => onStartAccount(accountObj)}
                            title="重选国家启动"
                            className="kt-btn-primary p-1.5 cursor-pointer"
                          >
                            <Play className="h-3.5 w-3.5" />
                          </button>
                        )
                      )}
                    </div>
                  </div>

                  <div className="kt-subtle px-2.5 py-2 text-[11.5px]">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium text-[var(--text-secondary)]">
                        {w.phase}{remaining(w)}
                      </span>
                      <span className="shrink-0 tabular-nums text-[var(--text-muted)]">
                        {w.currentMatchId ? `${w.elapsedSeconds}s` : `${w.matchesCompleted}局`}
                      </span>
                    </div>
                  </div>

                  {np && (
                    <div className="space-y-1">
                      <div className="flex items-center justify-between text-[11.5px]">
                        <span className="font-medium text-[var(--text-primary)]">
                          {np.factionName} Lv.{np.level}
                          {np.unclaimedCount > 0 && (
                            <span className="kt-badge-warning ml-1.5 rounded px-1 py-0.5 text-[10px]">
                              待领×{np.unclaimedCount}
                            </span>
                          )}
                        </span>
                        <span className="tabular-nums text-[var(--text-muted)]">
                          {np.xpRequired > 0 ? `${np.currentXp}/${np.xpRequired}` : '满级'}
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]">
                        <div
                          className="h-full rounded-full bg-emerald-500 transition-[width] duration-300"
                          style={{ width: `${Math.min(100, np.xpPercent)}%` }}
                        />
                      </div>
                    </div>
                  )}

                  {prof && (
                    <div className="flex items-center justify-between text-[11px] tabular-nums text-[var(--text-muted)] border-t border-[var(--border-subtle)] pt-2">
                      <span>
                        金 <strong className="text-[var(--text-primary)]">{prof.gold}</strong> · 钻{' '}
                        <strong className="text-[var(--text-primary)]">{prof.diamonds}</strong> · 尘{' '}
                        <strong className="text-[var(--text-primary)]">{prof.dust}</strong>
                      </span>
                      <span>
                        完成 {w.matchesCompleted} 局 · +{w.totalXpGained ?? 0} XP
                      </span>
                    </div>
                  )}

                  {w.lastError && (
                    <div className="kt-badge-danger rounded-[var(--radius-control)] px-2.5 py-1.5 text-[11px] truncate" title={w.lastError}>
                      {w.lastError}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        ) : (
          <div className="space-y-3">
            {visible.map((w) => {
              const np = w.nationProgress
              const isRunning = w.status === 'running' || w.status === 'stopping'
              const accountObj = accounts.find((a) => a.id === w.accountId)

              return (
                <div key={w.accountId} className="kt-surface kt-card-pad">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[14.5px] font-semibold text-[var(--text-primary)]">
                        {w.alias}
                      </span>
                      <StatusBadge status={w.status} />
                      {w.factionName && (
                        <span className="kt-subtle px-2 py-0.5 text-[11.5px] font-medium text-[var(--text-secondary)]">
                          {w.factionName}
                        </span>
                      )}
                      {w.currentDeckName && (
                        <span className="rounded-md border border-[var(--border-default)] bg-[var(--bg-surface-solid)] px-2 py-0.5 text-[11.5px] text-[var(--text-muted)]">
                          卡组: {w.currentDeckName}
                        </span>
                      )}
                      {w.currentMatchId && (
                        <span className="font-mono text-[11.5px] text-[var(--text-muted)]">
                          #{w.currentMatchId}
                        </span>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[12px] tabular-nums text-[var(--text-muted)]">
                        已完成 {w.matchesCompleted} 局 · +{w.totalXpGained ?? 0} XP
                      </span>
                      {isRunning && <button type="button" onClick={() => setWatch(w.accountId)}
                        className="kt-btn-secondary inline-flex items-center gap-1 px-2.5 py-1 text-[12px] cursor-pointer"
                        title="查看实时对局"><Eye size={15}/>观战</button>}
                      {w.currentLogFile && (
                        <button
                          type="button"
                          onClick={() => setDrawerLogFile(w.currentLogFile ?? null)}
                          className="kt-btn-secondary btn-tactile inline-flex items-center gap-1 px-2.5 py-1 text-[12px] font-medium cursor-pointer"
                        >
                          <FileText className="h-3 w-3" />
                          日志
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => void handleRefreshResources(w.accountId)}
                        disabled={Boolean(refreshingIds[w.accountId])}
                        title="复用当前会话刷新金币/钻石等资源，不中断挂机"
                        className="kt-btn-secondary btn-tactile inline-flex items-center gap-1 px-2.5 py-1 text-[12px] font-medium disabled:opacity-50 cursor-pointer"
                      >
                        <RefreshCw
                          className={`h-3 w-3 ${refreshingIds[w.accountId] ? 'animate-spin' : ''}`}
                        />
                        刷新资源
                      </button>
                      {isRunning ? (
                        <button
                          type="button"
                          onClick={() => onStopAccount(w.accountId)}
                          disabled={w.status === 'stopping'}
                          className="kt-badge-danger btn-tactile inline-flex items-center gap-1 rounded-[var(--radius-control)] px-2.5 py-1 text-[12px] font-medium disabled:opacity-50 cursor-pointer"
                        >
                          <Square className="h-3 w-3" />
                          停止
                        </button>
                      ) : (
                        accountObj && (
                          <button
                            type="button"
                            onClick={() => onStartAccount(accountObj)}
                            className="kt-btn-secondary btn-tactile inline-flex items-center gap-1 px-2.5 py-1 text-[12px] font-medium cursor-pointer"
                          >
                            <Play className="h-3 w-3" />
                            重选国家启动
                          </button>
                        )
                      )}
                    </div>
                  </div>

                  <div className="mt-3.5 grid gap-4 md:grid-cols-2">
                    <div className="kt-subtle p-3">
                      <div className="flex items-center justify-between text-[12px]">
                        <span className="truncate font-medium text-[var(--text-secondary)]">
                          {w.phase}{remaining(w)}
                        </span>
                        <span className="ml-2 shrink-0 tabular-nums text-[var(--text-muted)]">
                          {w.currentMatchId ? `已进行 ${w.elapsedSeconds}s` : null}
                        </span>
                      </div>
                    </div>

                    {/* Nation Level & XP */}
                    <div className="kt-subtle p-3">
                      {np ? (
                        <>
                          <div className="flex items-center justify-between text-[12px]">
                            <div className="flex items-center gap-1.5">
                              <span className="font-semibold tabular-nums text-[var(--text-primary)]">
                                {np.factionName} Lv.{np.level}
                              </span>
                              {np.unclaimedCount > 0 && (
                                <span className="kt-badge-warning rounded px-1.5 py-0.5 text-[10.5px] font-medium">
                                  待领 ×{np.unclaimedCount}
                                </span>
                              )}
                            </div>
                            <span className="tabular-nums text-[var(--text-muted)]">
                              {np.xpRequired > 0
                                ? `${np.currentXp} / ${np.xpRequired} XP (${np.xpPercent}%)`
                                : `${np.currentXp} XP (已满级)`}
                            </span>
                          </div>
                          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-[var(--border-default)]">
                            <div
                              className="h-full rounded-full bg-emerald-500 transition-[width] duration-300 ease-[var(--ease-out)]"
                              style={{ width: `${Math.min(100, np.xpPercent)}%` }}
                            />
                          </div>
                          <div className="mt-1.5 flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                            <span>下一级 Lv.{np.nextLevel} 奖励</span>
                            <span className="font-medium text-[var(--text-secondary)]">
                              {np.nextReward}
                            </span>
                          </div>
                        </>
                      ) : (
                        <div className="flex h-full items-center text-[12px] text-[var(--text-muted)]">
                          等待同步国家等级与 XP 数据...
                        </div>
                      )}
                    </div>
                  </div>

                  {accountObj?.profile && (
                    <div className="kt-subtle mt-3 flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-[12px]">
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[var(--text-secondary)]">
                        <span>
                          金币 <strong className="tabular-nums text-[var(--text-primary)]">{accountObj.profile.gold}</strong>
                        </span>
                        <span>
                          钻石 <strong className="tabular-nums text-[var(--text-primary)]">{accountObj.profile.diamonds}</strong>
                        </span>
                        <span>
                          尘 <strong className="tabular-nums text-[var(--text-primary)]">{accountObj.profile.dust}</strong>
                        </span>
                        <span>
                          门票 <strong className="tabular-nums text-[var(--text-primary)]">{accountObj.profile.draftAdmissions}</strong>
                        </span>
                        <span>
                          军需箱 <strong className="tabular-nums text-[var(--text-primary)]">Lv.{accountObj.profile.claimableCrateLevel}</strong>
                        </span>
                        {accountObj.profile.unopenedPacksCount !== null &&
                          accountObj.profile.unopenedPacksCount !== undefined && (
                            <span>
                              卡包 <strong className="tabular-nums text-[var(--text-primary)]">{accountObj.profile.unopenedPacksCount}</strong>
                            </span>
                          )}
                      </div>
                      <span className="text-[11px] tabular-nums text-[var(--text-muted)]">
                        资源更新 {formatTime(accountObj.profile.refreshedAt)}
                      </span>
                    </div>
                  )}

                  {w.lastError && (
                    <div className="kt-badge-danger mt-2.5 rounded-[var(--radius-control)] px-3 py-2 text-[12px]">
                      {w.lastError}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </section>

      {/* Match History */}
      <section className="space-y-3">
        <h2 className="text-[14px] font-semibold text-[var(--text-primary)]">已完成对局记录</h2>
        {dashboard.matches.length === 0 ? (
          <div className="kt-surface px-4 py-8 text-center text-[13px] text-[var(--text-muted)]">
            暂无已完成的人机对局记录
          </div>
        ) : (
          <div className="kt-surface overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-[12.5px]">
                <thead className="border-b border-[var(--border-default)] bg-[var(--bg-subtle)] text-[var(--text-muted)]">
                  <tr>
                    <th className="px-4 py-2.5 font-medium">账号</th>
                    <th className="px-4 py-2.5 font-medium">国家</th>
                    <th className="px-4 py-2.5 font-medium">卡组</th>
                    <th className="px-4 py-2.5 font-medium">对局 ID</th>
                    <th className="px-4 py-2.5 font-medium">时长</th>
                    <th className="px-4 py-2.5 font-medium">结果 / XP</th>
                    <th className="px-4 py-2.5 font-medium">完成时间</th>
                    <th className="px-4 py-2.5 font-medium text-right">日志</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {dashboard.matches.slice(0, 50).map((m) => (
                    <tr key={m.id} className="hover:bg-[var(--bg-subtle)]">
                      <td className="px-4 py-2.5 font-medium text-[var(--text-primary)]">{m.alias}</td>
                      <td className="px-4 py-2.5 text-[var(--text-secondary)]">{m.factionName ?? '—'}</td>
                      <td className="px-4 py-2.5 text-[var(--text-muted)]">
                        {m.deckName ?? (m.deckId ? `#${m.deckId}` : '—')}
                      </td>
                      <td className="px-4 py-2.5 font-mono text-[var(--text-muted)]">
                        {m.matchId ? `#${m.matchId}` : '—'}
                      </td>
                      <td className="px-4 py-2.5 tabular-nums text-[var(--text-muted)]">
                        {m.durationSeconds}s
                      </td>
                      <td className="px-4 py-2.5">
                        {m.ok ? (
                          <span className="text-[var(--status-success-fg)]">{m.result}</span>
                        ) : (
                          <span className="block min-w-32 max-w-sm break-words text-[var(--status-danger-fg)]" title={m.error ?? undefined}>
                            {m.error || m.result}
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-2.5 tabular-nums text-[var(--text-muted)]">
                        {formatTime(m.finishedAt)}
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        {m.logFile ? (
                          <button
                            type="button"
                            onClick={() => setDrawerLogFile(m.logFile ?? null)}
                            className="kt-btn-secondary inline-flex items-center gap-1 px-2 py-0.5 text-[11px] cursor-pointer"
                          >
                            <FileText className="h-3 w-3" />
                            查看
                          </button>
                        ) : (
                          <span className="text-[var(--text-muted)]">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </section>

      {/* In-UI Log Drawer */}
      {drawerLogFile && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/35 backdrop-blur-[2px]">
          <div role="dialog" aria-labelledby="afk-log-heading" className="kt-elevated flex h-full w-full max-w-2xl flex-col rounded-none border-l border-[var(--border-default)]">
            <div className="flex items-center justify-between border-b border-[var(--border-default)] px-5 py-3.5">
              <div className="min-w-0">
                <h3 id="afk-log-heading" className="text-[14.5px] font-semibold text-[var(--text-primary)]">
                  对局动作日志
                </h3>
                <p className="break-all font-mono text-[11.5px] text-[var(--text-muted)]">
                  {drawerLogFile}
                </p>
              </div>
              <div className="ml-2 flex shrink-0 items-center gap-2">
                <button
                  type="button"
                  onClick={() => void loadLog(drawerLogFile)}
                  disabled={logLoading}
                  className="kt-btn-secondary inline-flex items-center gap-1 px-2.5 py-1 text-[12px] cursor-pointer"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${logLoading ? 'animate-spin' : ''}`} />
                  刷新
                </button>
                <button
                  type="button"
                  onClick={() => setDrawerLogFile(null)}
                  aria-label="关闭日志"
                  className="rounded-[var(--radius-control)] p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-subtle)] cursor-pointer"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>

            <div className="flex-1 space-y-3 overflow-y-auto p-4">
              {logError?.file === drawerLogFile && (
                <p role="alert" className="kt-badge-danger rounded-[var(--radius-control)] p-3 text-[12px]">{logError.message}</p>
              )}
              {latestFailure && (
                <section className="space-y-3 rounded-[var(--radius-control)] border border-[var(--border-default)] bg-[var(--bg-subtle)] p-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h4 className="font-semibold text-[var(--text-primary)]">失败详情</h4>
                    <button
                      type="button"
                      className="kt-btn-secondary inline-flex items-center gap-1.5 px-2.5 py-1 text-[12px]"
                      onClick={async () => {
                        try {
                          const { accountId, ...details } = latestFailure
                          await navigator.clipboard.writeText(JSON.stringify(details, null, 2))
                          toast.success('已复制失败详情')
                        } catch {
                          toast.error('复制失败')
                        }
                      }}
                    >
                      <Copy className="h-3.5 w-3.5" /> 复制详情
                    </button>
                  </div>
                  <p className="break-words font-mono text-[12px] text-[var(--text-muted)]">
                    {[latestFailure.matchId != null && `对局 #${String(latestFailure.matchId)}`,
                      latestFailure.action_id != null && `动作 #${String(latestFailure.action_id)}`,
                      latestFailure.turn != null && `T${String(latestFailure.turn)}`,
                      latestFailure.action_type, latestFailure.phase].filter(Boolean).join(' · ')}
                  </p>
                  <p className="break-words text-[13px] font-medium text-[var(--status-danger-fg)]">{String(latestFailure.error ?? '对局异常')}</p>
                  <LogPayload label="失败动作" value={latestFailure.failed_action_data} />
                  <LogPayload label="服务端结算" value={latestFailure.failed_sub_actions} />
                  <LogPayload label="失败前的已接受动作" value={latestFailure.recent_engine_actions} />
                </section>
              )}
              {currentLog && (
                <p className="text-[11.5px] text-[var(--text-muted)]">共 {currentLog.totalLines} 行，读取最近 {logEntries.length} 条</p>
              )}
              {logEntries.length === 0 && logError?.file !== drawerLogFile ? (
                <div className="py-12 text-center text-[var(--text-muted)]">
                  {logLoading ? '加载日志中...' : '暂无日志条目'}
                </div>
              ) : (
                logEntries.map((entry, idx) => {
                  if (entry === latestFailure) return null
                  const isErr = entry.event === 'error' || Boolean(entry.error)
                  const phase = String(entry.phase ?? entry.event ?? '')
                  return (
                    <div
                      key={idx}
                      className={`rounded-[var(--radius-control)] border p-2.5 font-mono text-[11.5px] ${
                        isErr
                          ? 'kt-badge-danger'
                          : 'border-[var(--border-subtle)] bg-[var(--bg-subtle)] text-[var(--text-secondary)]'
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-[var(--text-primary)]">
                          {phase}
                          {entry.action_id !== undefined ? ` · #${String(entry.action_id)}` : ''}
                          {entry.action_type ? ` (${String(entry.action_type)})` : ''}
                          {entry.turn !== undefined ? ` · T${String(entry.turn)}` : ''}
                        </span>
                        <span className="text-[10.5px] opacity-75">
                          {formatTime(typeof entry.time === 'string' ? entry.time : null)}
                        </span>
                      </div>
                      {Boolean(entry.error) && (
                        <div className="mt-1 font-sans text-[12px] font-medium">
                          {String(entry.error)}
                        </div>
                      )}
                      {Boolean(entry.failed_action_data) && (
                        <pre className="mt-1.5 overflow-x-auto rounded bg-black/15 p-2 text-[11px]">
                          {JSON.stringify(entry.failed_action_data, null, 2)}
                        </pre>
                      )}
                    </div>
                  )
                })
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
