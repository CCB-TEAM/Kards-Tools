import { useState } from 'react'
import { Link2, X } from 'lucide-react'
import type { PublicAccount } from '../types'

interface LinkEmailModalProps {
  account: PublicAccount | null
  onClose: () => void
  onSubmit: (
    accountId: string,
    payload: {
      action: 'link_two_accounts' | 'create_new_link'
      email: string
      password: string
      allowAutoCreate: boolean
    }
  ) => Promise<void>
}

export function LinkEmailModal({ account, onClose, onSubmit }: LinkEmailModalProps) {
  const [action, setAction] = useState<'link_two_accounts' | 'create_new_link'>('link_two_accounts')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [allowAutoCreate, setAllowAutoCreate] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (!account) return null

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      await onSubmit(account.id, { action, email, password, allowAutoCreate })
      setEmail('')
      setPassword('')
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : '操作失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/30 backdrop-blur-[2px] p-4">
      <div className="animate-modal w-full max-w-md rounded-2xl border border-[var(--border-default)] bg-[var(--bg-surface)] shadow-xl overflow-hidden">
        <div className="flex items-center justify-between px-5 py-4 border-b border-[var(--border-default)]">
          <div className="flex items-center gap-2">
            <Link2 className="h-4 w-4 text-blue-600" />
            <h2 className="text-base font-semibold text-[var(--text-primary)]">
              邮箱绑定 / 切换 · {account.alias}
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-5 space-y-4">
          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
              {error}
            </div>
          )}

          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={() => setAction('link_two_accounts')}
              className={`rounded-lg border px-3 py-2 text-xs text-left cursor-pointer ${
                action === 'link_two_accounts'
                  ? 'border-blue-500 bg-blue-50 text-blue-900'
                  : 'border-[var(--border-default)] bg-[var(--bg-subtle)] text-[var(--text-secondary)]'
              }`}
            >
              <div className="font-semibold">绑定已有邮箱账号</div>
              <div className="text-[11px] opacity-75 mt-0.5">link_two_accounts</div>
            </button>
            <button
              type="button"
              onClick={() => setAction('create_new_link')}
              className={`rounded-lg border px-3 py-2 text-xs text-left cursor-pointer ${
                action === 'create_new_link'
                  ? 'border-blue-500 bg-blue-50 text-blue-900'
                  : 'border-[var(--border-default)] bg-[var(--bg-subtle)] text-[var(--text-secondary)]'
              }`}
            >
              <div className="font-semibold">注册并绑定新邮箱</div>
              <div className="text-[11px] opacity-75 mt-0.5">create_new_link</div>
            </button>
          </div>

          <div>
            <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">KARDS 账号邮箱</label>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="player@example.com"
              className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">密码</label>
            <input
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="输入 KARDS 邮箱账号密码"
              className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none"
            />
          </div>

          <label className="flex items-start gap-2 text-xs text-[var(--text-secondary)] cursor-pointer select-none">
            <input
              type="checkbox"
              checked={allowAutoCreate}
              onChange={(e) => setAllowAutoCreate(e.target.checked)}
              className="mt-0.5 accent-blue-600"
            />
            <span>若该设备凭证尚未在服务端注册过，允许先初始化临时会话再执行绑定。</span>
          </label>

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
              {submitting ? '提交中...' : '确认执行'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
