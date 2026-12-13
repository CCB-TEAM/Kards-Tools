import {TimeLimit,failure} from './Console'
import { useEffect, useMemo, useState } from 'react'
import { Bot, Check, Search, X } from 'lucide-react'
import type { NationFaction, PublicAccount } from '../types'

interface BatchStartAfkModalProps {
  open: boolean
  idleAccounts: PublicAccount[]
  onClose: () => void
  onConfirm: (accountIds: string[], faction: NationFaction, minutes:number,finishMatch:boolean) => Promise<void>
}

const NATIONS: Array<{
  id: NationFaction
  label: string
  dotClass: string
}> = [
  { id: 'germany', label: '德国', dotClass: 'bg-slate-600' },
  { id: 'britain', label: '英国', dotClass: 'bg-amber-600' },
  { id: 'japan', label: '日本', dotClass: 'bg-rose-600' },
  { id: 'soviet', label: '苏联', dotClass: 'bg-red-600' },
  { id: 'usa', label: '美国', dotClass: 'bg-emerald-600' }
]

export function BatchStartAfkModal({
  open,
  idleAccounts,
  onClose,
  onConfirm
}: BatchStartAfkModalProps) {
  const [faction, setFaction] = useState<NationFaction>('germany')
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [page,changePage]=useState(0)
  const [query, setQuery] = useState('')
  const [selectedTag, setSelectedTag] = useState<string>('ALL')
  const [minutes,setMinutes]=useState(0),[finish,setFinish]=useState(true)
  const [submitting, setSubmitting] = useState(false)

  const allTags = useMemo(() => {
    const tags = new Set<string>()
    for (const acc of idleAccounts) {
      for (const t of acc.tags) {
        if (t.trim()) tags.add(t.trim())
      }
    }
    return Array.from(tags)
  }, [idleAccounts])

  const filteredAccounts = useMemo(() => {
    const q = query.trim().toLowerCase()
    return idleAccounts.filter((acc) => {
      if (selectedTag !== 'ALL' && !acc.tags.includes(selectedTag)) return false
      if (!q) return true
      const pname = acc.profile?.playerName ?? ''
      return (
        acc.alias.toLowerCase().includes(q) ||
        pname.toLowerCase().includes(q) ||
        acc.tags.some((t) => t.toLowerCase().includes(q))
      )
    })
  }, [idleAccounts, query, selectedTag])

  useEffect(() => {
    if (open) {
      setFaction('germany')
      setQuery('')
      setSelectedTag('ALL')
      setSelectedIds(new Set(idleAccounts.map((a) => a.id)))
      setMinutes(0);setFinish(true)
      setSubmitting(false)
    }
  }, [open])

  useEffect(()=>changePage(0),[query,selectedTag,open])
  const pages=Math.max(1,Math.ceil(filteredAccounts.length/50))
  const current=Math.min(page,pages-1)
  if (!open) return null

  const filteredAllSelected =
    filteredAccounts.length > 0 && filteredAccounts.every((a) => selectedIds.has(a.id))

  const toggleAllFiltered = () => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (filteredAllSelected) {
        for (const a of filteredAccounts) next.delete(a.id)
      } else {
        for (const a of filteredAccounts) next.add(a.id)
      }
      return next
    })
  }

  const toggleOne = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const handleSubmit = async () => {
    const ids = idleAccounts.filter(a=>selectedIds.has(a.id)).map(a=>a.id)
    if (ids.length === 0) return
    setSubmitting(true)
    try {
      await onConfirm(ids, faction,minutes,finish)
      onClose()
    } catch(e){failure(e)} finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/25 p-4 backdrop-blur-[2px]">
      <div className="flex max-h-[95dvh] overflow-y-auto w-full max-w-lg flex-col rounded-2xl border border-[var(--border-default)] bg-[var(--bg-surface)] shadow-xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-[var(--border-default)] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] text-[var(--text-primary)]">
              <Bot className="h-4 w-4" />
            </div>
            <div>
              <h3 className="text-[15px] font-semibold text-[var(--text-primary)]">批量启动挂机</h3>
              <p className="text-[12px] text-[var(--text-muted)]">
                最多同时挂机 24 个账号，排队不计入时长
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Nation selector */}
        <div className="border-b border-[var(--border-subtle)] px-5 py-3.5">
          <div className="mb-2 text-[12px] font-medium text-[var(--text-secondary)]">挂机国家</div>
          <div className="grid grid-cols-5 gap-1.5">
            {NATIONS.map((n) => {
              const active = faction === n.id
              return (
                <button
                  key={n.id}
                  type="button"
                  onClick={() => setFaction(n.id)}
                  className={`flex items-center justify-center gap-1.5 rounded-lg border px-2 py-2 text-[12.5px] font-medium transition-colors ${
                    active
                      ? 'border-[var(--accent-primary)] bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]'
                      : 'border-[var(--border-default)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]'
                  }`}
                >
                  <span className={`h-2 w-2 rounded-full ${active ? 'bg-[var(--bg-surface)]' : n.dotClass}`} />
                  {n.label}
                </button>
              )
            })}
          </div>
        </div>

        {/* Filter & select all */}
        <div className="space-y-2 border-b border-[var(--border-subtle)] px-5 py-3">
          <div className="flex items-center gap-2">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="搜索备注、呼号或标签..."
                className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] py-1.5 pl-8 pr-3 text-[12.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent-primary)]"
              />
            </div>
            <button
              type="button"
              onClick={toggleAllFiltered}
              className="shrink-0 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]"
            >
              {filteredAllSelected ? '取消全选' : '全选当前'}
            </button>
          </div>

          {allTags.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setSelectedTag('ALL')}
                className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${
                  selectedTag === 'ALL'
                    ? 'bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]'
                    : 'bg-[var(--bg-subtle)] text-[var(--text-secondary)] hover:bg-[#E5E7EB]'
                }`}
              >
                全部 ({idleAccounts.length})
              </button>
              {allTags.map((tag) => (
                <button
                  key={tag}
                  type="button"
                  onClick={() => setSelectedTag(tag)}
                  className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${
                    selectedTag === tag
                      ? 'bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]'
                      : 'bg-[var(--bg-subtle)] text-[var(--text-secondary)] hover:bg-[#E5E7EB]'
                  }`}
                >
                  {tag}
                </button>
              ))}
            </div>
          )}
        </div>

        {pages>1&&<div className="desk line px-5"><button disabled={!current} onClick={()=>changePage(current-1)}>上一页</button>{current+1} / {pages}<button disabled={current+1>=pages} onClick={()=>changePage(current+1)}>下一页</button><small>全选包含所有筛选页</small></div>}
        {/* Account list */}
        <div className="flex-1 min-h-24 space-y-1.5 overflow-y-auto px-5 py-3">
          {filteredAccounts.length === 0 ? (
            <div className="py-8 text-center text-[12.5px] text-[var(--text-muted)]">
              没有匹配的空闲账号
            </div>
          ) : (
            filteredAccounts.slice(current*50,current*50+50).map((acc) => {
              const checked = selectedIds.has(acc.id)
              const lvl = acc.profile?.nations?.[faction] ?? 0
              const xp = acc.profile?.nationsXp?.[faction] ?? 0
              const pname = acc.profile?.playerName
              return (
                <button
                  key={acc.id}
                  type="button"
                  onClick={() => toggleOne(acc.id)}
                  className={`flex w-full items-center justify-between rounded-xl border px-3 py-2 text-left transition-colors ${
                    checked
                      ? 'border-[var(--accent-primary)] bg-[var(--bg-subtle)]'
                      : 'border-[var(--border-default)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)]'
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <span
                      className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border ${
                        checked
                          ? 'border-[var(--accent-primary)] bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]'
                          : 'border-[var(--border-default)] bg-[var(--bg-surface)]'
                      }`}
                    >
                      {checked && <Check className="h-3 w-3" />}
                    </span>
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                          {acc.alias}
                        </span>
                        {pname && pname !== '<anon>' && (
                          <span className="truncate text-[11.5px] text-[var(--text-muted)]">({pname})</span>
                        )}
                      </div>
                      {acc.tags.length > 0 && (
                        <div className="mt-0.5 flex flex-wrap gap-1">
                          {acc.tags.map((t) => (
                            <span
                              key={t}
                              className="rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[10px] text-[var(--text-muted)]"
                            >
                              {t}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                  <div className="ml-2 shrink-0 text-right tabular-nums">
                    <div className="text-[12.5px] font-semibold text-[var(--text-primary)]">Lv.{lvl}</div>
                    <div className="text-[10.5px] text-[var(--text-muted)]">{xp} XP</div>
                  </div>
                </button>
              )
            })
          )}
        </div>

        {/* Footer */}
        <TimeLimit minutes={minutes} finish={finish} onChange={(m,f)=>{setMinutes(m);setFinish(f)}}/>
        <div className="flex items-center justify-between border-t border-[var(--border-default)] px-5 py-3.5">
          <span className="text-[12px] text-[var(--text-muted)]">
            已选 <strong className="tabular-nums text-[var(--text-primary)]">{selectedIds.size}</strong> /{' '}
            {idleAccounts.length} 个空闲账号
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]"
            >
              取消
            </button>
            <button
              type="button"
              onClick={() => void handleSubmit()}
              disabled={submitting || selectedIds.size === 0}
              className="rounded-lg bg-[var(--accent-primary)] px-4 py-1.5 text-[13px] font-medium text-white hover:brightness-110 disabled:opacity-50"
            >
              {submitting ? '正在批量启动...' : `批量启动 (${selectedIds.size})`}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
