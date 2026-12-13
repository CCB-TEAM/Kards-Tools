import {TimeLimit,failure} from './Console'
import { useEffect, useState } from 'react'
import { Bot, X } from 'lucide-react'
import type { NationFaction, PublicAccount } from '../types'

interface StartAfkModalProps {
  account: PublicAccount | null
  onClose: () => void
  onConfirm: (accountId: string, faction: NationFaction, minutes:number,finishMatch:boolean) => Promise<void>
}

const NATIONS: Array<{
  id: NationFaction
  label: string
  sublabel: string
  dotClass: string
}> = [
  { id: 'germany', label: '德国', sublabel: 'Germany', dotClass: 'bg-slate-600' },
  { id: 'britain', label: '英国', sublabel: 'Britain', dotClass: 'bg-amber-600' },
  { id: 'japan', label: '日本', sublabel: 'Japan', dotClass: 'bg-rose-600' },
  { id: 'soviet', label: '苏联', sublabel: 'Soviet', dotClass: 'bg-red-600' },
  { id: 'usa', label: '美国', sublabel: 'USA', dotClass: 'bg-emerald-600' }
]

export function StartAfkModal({ account, onClose, onConfirm }: StartAfkModalProps) {
  const [selected, setSelected] = useState<NationFaction>('germany')
  const [minutes,setMinutes]=useState(0),[finish,setFinish]=useState(true)
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => {
    if (account) {
      setSelected('germany')
      setMinutes(0);setFinish(true)
      setSubmitting(false)
    }
  }, [account])

  if (!account) return null

  const handleSubmit = async () => {
    setSubmitting(true)
    try {
      await onConfirm(account.id, selected,minutes,finish)
      onClose()
    } catch(e){failure(e)} finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/25 p-4 backdrop-blur-[2px]">
      <div className="w-full max-w-md max-h-[92vh] overflow-y-auto rounded-2xl border border-[var(--border-default)] bg-[var(--bg-surface)] shadow-xl">
        <div className="flex items-center justify-between border-b border-[var(--border-default)] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] text-[var(--text-primary)]">
              <Bot className="h-4 w-4" />
            </div>
            <div>
              <h3 className="text-[15px] font-semibold text-[var(--text-primary)]">选择挂机国家</h3>
              <p className="text-[12px] text-[var(--text-muted)]">
                {account.alias} · 将自动随机选用该国家主阵营卡组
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

        <div className="space-y-2 p-5">
          {NATIONS.map((n) => {
            const lvl = account.profile?.nations?.[n.id] ?? 0
            const xp = account.profile?.nationsXp?.[n.id] ?? 0
            const isSelected = selected === n.id
            return (
              <button
                key={n.id}
                type="button"
                onClick={() => setSelected(n.id)}
                className={`flex w-full items-center justify-between rounded-xl border px-3.5 py-2.5 text-left transition-colors ${
                  isSelected
                    ? 'border-[var(--accent-primary)] bg-[var(--bg-subtle)]'
                    : 'border-[var(--border-default)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)]'
                }`}
              >
                <div className="flex items-center gap-3">
                  <span className={`h-2.5 w-2.5 rounded-full ${n.dotClass}`} />
                  <div>
                    <div className="text-[13.5px] font-medium text-[var(--text-primary)]">{n.label}</div>
                    <div className="text-[11.5px] text-[var(--text-muted)]">{n.sublabel}</div>
                  </div>
                </div>
                <div className="text-right tabular-nums">
                  <div className="text-[13px] font-semibold text-[var(--text-primary)]">Lv.{lvl}</div>
                  <div className="text-[11px] text-[var(--text-muted)]">{xp} XP</div>
                </div>
              </button>
            )
          })}
        </div>

        <TimeLimit minutes={minutes} finish={finish} onChange={(m,f)=>{setMinutes(m);setFinish(f)}}/>
        <div className="flex items-center justify-end gap-2 border-t border-[var(--border-default)] px-5 py-3.5">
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
            disabled={submitting}
            className="rounded-lg bg-[var(--accent-primary)] px-4 py-1.5 text-[13px] font-medium text-white hover:brightness-110 disabled:opacity-50"
          >
            {submitting ? '正在启动...' : '开始挂机'}
          </button>
        </div>
      </div>
    </div>
  )
}
