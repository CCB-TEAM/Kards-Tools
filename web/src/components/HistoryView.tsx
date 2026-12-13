import { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, ClipboardList, Loader2, Trash2, XCircle } from 'lucide-react'
import type { OperationTask } from '../types'

interface HistoryViewProps {
  tasks: OperationTask[]
  selectedTaskId: string | null
  onSelectTask: (id: string) => void
  onClearHistory: () => Promise<void>
}

function StatusBadge({ status }: { status: OperationTask['status'] }) {
  if (status === 'running') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-blue-50 border border-blue-200 px-2 py-0.5 text-[11px] font-medium text-blue-700">
        <Loader2 className="h-3 w-3 animate-spin" />
        执行中
      </span>
    )
  }
  if (status === 'done') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
        <CheckCircle2 className="h-3 w-3" />
        全部成功
      </span>
    )
  }
  if (status === 'partial') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 border border-amber-200 px-2 py-0.5 text-[11px] font-medium text-amber-800">
        <AlertTriangle className="h-3 w-3" />
        部分成功
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-rose-50 border border-rose-200 px-2 py-0.5 text-[11px] font-medium text-rose-700">
      <XCircle className="h-3 w-3" />
      执行失败
    </span>
  )
}

export function HistoryView({
  tasks,
  selectedTaskId,
  onSelectTask,
  onClearHistory
}: HistoryViewProps) {
  const [clearing, setClearing] = useState(false)

  useEffect(() => {
    if (!selectedTaskId && tasks.length > 0) {
      onSelectTask(tasks[0].id)
    }
  }, [tasks, selectedTaskId, onSelectTask])

  const activeTask = tasks.find((t) => t.id === selectedTaskId) ?? tasks[0] ?? null

  const handleClear = async () => {
    setClearing(true)
    try {
      await onClearHistory()
    } finally {
      setClearing(false)
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-[var(--text-primary)]">任务中心</h1>
          <p className="mt-1 text-sm text-[var(--text-muted)]">
            查看所有后台多线程异步任务的实时进度与每个账号的详细执行结果。
          </p>
        </div>
        {tasks.some((t) => t.status !== 'running') && (
          <button
            type="button"
            onClick={() => void handleClear()}
            disabled={clearing}
            className="btn-tactile self-start inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)] disabled:opacity-50 px-3 py-1.5 text-xs sm:text-sm font-medium text-[var(--text-secondary)] cursor-pointer"
          >
            <Trash2 className="h-4 w-4 text-[var(--text-muted)]" />
            清空已完成
          </button>
        )}
      </div>

      {tasks.length === 0 ? (
        <div className="rounded-xl border border-dashed border-[var(--border-default)] bg-[var(--bg-surface)] p-12 text-center space-y-2">
          <ClipboardList className="h-8 w-8 text-[var(--text-muted)] mx-auto" />
          <p className="text-sm font-medium text-[var(--text-primary)]">暂无操作记录</p>
          <p className="text-xs text-[var(--text-muted)]">
            运行日常收菜、领取商店免费、批量兑换码或全部刷新后，结果会展示在这里。
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* Task list */}
          <div className="lg:col-span-5 rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] divide-y divide-[var(--border-default)] overflow-hidden">
            {tasks.map((t) => {
              const selected = activeTask?.id === t.id
              return (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => onSelectTask(t.id)}
                  className={`w-full text-left px-4 py-3.5 space-y-2 transition-colors cursor-pointer ${
                    selected ? 'bg-blue-50/50' : 'hover:bg-[var(--bg-subtle)]'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-[var(--text-primary)] truncate">{t.title}</span>
                    <StatusBadge status={t.status} />
                  </div>
                  <div className="flex items-center justify-between gap-2 text-xs text-[var(--text-muted)] tabular-nums">
                    <span>{new Date(t.createdAt).toLocaleString('zh-CN')}</span>
                    <span>
                      成功 {t.succeeded} / 失败 {t.failed}
                    </span>
                  </div>
                  {t.status === 'running' && (
                    <div className="h-1.5 w-full rounded-full bg-[var(--bg-subtle)] overflow-hidden">
                      <div
                        className="h-full rounded-full bg-blue-600"
                        style={{
                          width: `${t.percent}%`,
                          transition: 'width 250ms var(--ease-out)'
                        }}
                      />
                    </div>
                  )}
                </button>
              )
            })}
          </div>

          {/* Detail panel */}
          {activeTask && (
            <div className="lg:col-span-7 rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] overflow-hidden">
              <div className="px-4 py-3.5 border-b border-[var(--border-default)] space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="text-sm font-semibold text-[var(--text-primary)]">{activeTask.title}</h2>
                  <StatusBadge status={activeTask.status} />
                </div>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--text-muted)] tabular-nums">
                  <span>进度: {activeTask.completed}/{activeTask.total} ({activeTask.percent}%)</span>
                  <span>开始: {new Date(activeTask.createdAt).toLocaleTimeString('zh-CN')}</span>
                  {activeTask.finishedAt && (
                    <span>结束: {new Date(activeTask.finishedAt).toLocaleTimeString('zh-CN')}</span>
                  )}
                </div>
                {activeTask.status === 'running' && (
                  <div className="h-2 w-full rounded-full bg-[var(--bg-subtle)] overflow-hidden">
                    <div
                      className="h-full rounded-full bg-blue-600"
                      style={{
                        width: `${activeTask.percent}%`,
                        transition: 'width 250ms var(--ease-out)'
                      }}
                    />
                  </div>
                )}
              </div>

              <div className="divide-y divide-[var(--border-default)]">
                {activeTask.items.length === 0 ? (
                  <div className="p-6 text-center text-xs text-[var(--text-muted)]">
                    正在并发执行中，等待各账号返回结果...
                  </div>
                ) : (
                  activeTask.items.map((item, idx) => (
                    <div key={`${item.alias}-${idx}`} className="px-4 py-3.5 space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm font-semibold text-[var(--text-primary)]">{item.alias}</span>
                        {item.ok ? (
                          <span className="inline-flex items-center gap-1 text-xs font-medium text-emerald-700">
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            成功
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-xs font-medium text-rose-700">
                            <XCircle className="h-3.5 w-3.5" />
                            失败
                          </span>
                        )}
                      </div>

                      {item.summary && (
                        <div className="text-xs text-[var(--text-secondary)]">{item.summary}</div>
                      )}

                      {item.error && (
                        <div className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
                          {item.error}
                        </div>
                      )}

                      {item.details && item.details.length > 0 && (
                        <div className="flex flex-wrap gap-1.5 pt-0.5">
                          {item.details.map((d, dIdx) => (
                            <span
                              key={dIdx}
                              className="rounded-md bg-[var(--bg-subtle)] border border-[var(--border-default)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)]"
                            >
                              {d}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  ))
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
