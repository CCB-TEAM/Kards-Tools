import {GroupField} from './Console'
import { useState } from 'react'
import { Sparkles, X } from 'lucide-react'

interface BatchCreateModalProps {
  open: boolean
  onClose: () => void
  onStart: (payload: {
    group:string
    count: number
    aliasPrefix: string
    tags: string
    note: string
    randomSixDigitName: boolean
    skipTutorials: boolean
    claimLoginReward: boolean
    redeemPermanent: boolean
    completeMissions: boolean
  }) => Promise<void>
}

export function BatchCreateModal({ open, onClose, onStart }: BatchCreateModalProps) {
  const [count, setCount] = useState(3)
  const [aliasPrefix, setAliasPrefix] = useState('小号')
  const [tags, setTags] = useState('批量新建')
  const [note, setNote] = useState('')
  const [randomSixDigitName, setRandomSixDigitName] = useState(true)
  const [skipTutorials, setSkipTutorials] = useState(true)
  const [claimLoginReward, setClaimLoginReward] = useState(true)
  const [redeemPermanent, setRedeemPermanent] = useState(true)
  const [completeMissions, setCompleteMissions] = useState(true)
  const [group,chooseGroup]=useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (!open) return null

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      await onStart({group,
        count: Math.max(1, Math.min(50, count)),
        aliasPrefix,
        tags,
        note,
        randomSixDigitName,
        skipTutorials,
        claimLoginReward,
        redeemPermanent,
        completeMissions
      })
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : '启动失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/30 backdrop-blur-[2px] p-4">
      <div className="animate-modal w-full max-w-lg rounded-2xl border border-[var(--border-default)] bg-[var(--bg-surface)] shadow-xl overflow-hidden">
        <div className="flex items-center justify-between px-5 py-4 border-b border-[var(--border-default)]">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-blue-600" />
            <h2 className="text-base font-semibold text-[var(--text-primary)]">批量新建账号（独立并发）</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-5 space-y-4 max-h-[70vh] overflow-y-auto">
          {<GroupField value={group} change={chooseGroup}/>}
          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
              {error}
            </div>
          )}

          <p className="text-xs text-[var(--text-secondary)] leading-relaxed bg-[var(--bg-subtle)] border border-[var(--border-default)] rounded-lg p-3">
            每个账号将在独立并发线程中创建，不影响主界面与当前本机账号操作。每个账号自动生成随机设备凭证与硬件指纹。
          </p>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                新建数量（1–50）
              </label>
              <input
                type="number"
                min={1}
                max={50}
                required
                value={count}
                onChange={(e) => setCount(Number(e.target.value) || 1)}
                className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm tabular-nums text-[var(--text-primary)] focus:border-[var(--accent-primary)] focus:outline-none"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                别名前缀
              </label>
              <input
                type="text"
                value={aliasPrefix}
                onChange={(e) => setAliasPrefix(e.target.value)}
                placeholder="例如：小号"
                className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm text-[var(--text-primary)] focus:border-[var(--accent-primary)] focus:outline-none"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                标签（逗号分隔）
              </label>
              <input
                type="text"
                value={tags}
                onChange={(e) => setTags(e.target.value)}
                className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm text-[var(--text-primary)] focus:border-[var(--accent-primary)] focus:outline-none"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                统一备注（选填）
              </label>
              <input
                type="text"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm text-[var(--text-primary)] focus:border-[var(--accent-primary)] focus:outline-none"
              />
            </div>
          </div>

          <div className="space-y-2 pt-1">
            <div className="text-xs font-medium text-[var(--text-secondary)]">创建后自动执行流程：</div>
            <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={randomSixDigitName}
                onChange={(e) => setRandomSixDigitName(e.target.checked)}
                className="accent-blue-600"
              />
              使用随机 6 位数字设置玩家呼号
            </label>
            <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={skipTutorials}
                onChange={(e) => setSkipTutorials(e.target.checked)}
                className="accent-blue-600"
              />
              一键完成五国新手教程
            </label>
            <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={claimLoginReward}
                onChange={(e) => setClaimLoginReward(e.target.checked)}
                className="accent-blue-600"
              />
              自动领取新手 8 天登录奖励（检测到可领时）
            </label>
            <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={redeemPermanent}
                onChange={(e) => setRedeemPermanent(e.target.checked)}
                className="accent-blue-600"
              />
              一键领取全部 4 个永久兑换码
            </label>
            <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={completeMissions}
                onChange={(e) => setCompleteMissions(e.target.checked)}
                className="accent-blue-600"
              />
              循环完成全部批次新手/日常任务（直到任务列表为空）
            </label>
          </div>

          <div className="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="btn-tactile rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)] px-4 py-2 text-sm text-[var(--text-secondary)] cursor-pointer"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="btn-tactile rounded-lg bg-[var(--accent-primary)] hover:brightness-110 disabled:opacity-50 px-4 py-2 text-sm font-medium text-white cursor-pointer"
            >
              {submitting ? '启动中...' : `开始创建 (${count} 个)`}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
