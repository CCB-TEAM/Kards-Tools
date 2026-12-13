import {GroupField} from './Console'
import { useState } from 'react'
import { Download, KeyRound, Sparkles, X } from 'lucide-react'

interface AddAccountModalProps {
  open: boolean
  hasCurrentRegistry: boolean
  onClose: () => void
  onImportCurrent: (payload: {
    alias: string
    note: string
    tags: string
    verify: boolean
  }) => Promise<void>
  onCreateManual: (payload: {
    alias: string
    deviceId: string
    devicePassword: string
    note: string
    tags: string
    verify: boolean
  }) => Promise<void>
  onGenerateNew: (payload: {
    group:string
    playerName:string
    alias: string
    note: string
    tags: string
    createOnServer: boolean
  }) => Promise<void>
}

type TabKey = 'import' | 'manual' | 'generate'

export function AddAccountModal({
  open,
  hasCurrentRegistry,
  onClose,
  onImportCurrent,
  onCreateManual,
  onGenerateNew
}: AddAccountModalProps) {
  const [tab, setTab] = useState<TabKey>('generate')
  const [playerName,setPlayerName]=useState('')
  const [alias, setAlias] = useState('')
  const [deviceId, setDeviceId] = useState('')
  const [devicePassword, setDevicePassword] = useState('')
  const [note, setNote] = useState('')
  const [tags, setTags] = useState('')
  const [verify, setVerify] = useState(true)
  const [createOnServer, setCreateOnServer] = useState(false)
  const [group,chooseGroup]=useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (!open) return null

  const resetAndClose = () => {
    setError(null)
    onClose()
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      if (tab === 'import') {
        await onImportCurrent({ alias, note, tags, verify })
      } else if (tab === 'manual') {
        await onCreateManual({ alias, deviceId, devicePassword, note, tags, verify })
      } else {
        await onGenerateNew({playerName:createOnServer?playerName:'',group, alias, note, tags, createOnServer })
      }
      setPlayerName('')
      setAlias('')
      setDeviceId('')
      setDevicePassword('')
      setNote('')
      setTags('')
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : '操作失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/30 backdrop-blur-[2px] p-4">
      <div className="animate-modal w-full max-w-lg rounded-2xl border border-[var(--border-default)] bg-[var(--bg-surface)] shadow-xl overflow-hidden">
        <div className="flex items-center justify-between px-5 py-4 border-b border-[var(--border-default)]">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">添加 KARDS 账号</h2>
          <button
            type="button"
            onClick={resetAndClose}
            className="text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="grid grid-cols-3 border-b border-[var(--border-default)] bg-[var(--bg-subtle)]">
          <button
            type="button"
            onClick={() => {
              setTab('import')
              setError(null)
            }}
            className={`py-2.5 text-xs sm:text-sm font-medium flex items-center justify-center gap-1.5 border-b-2 cursor-pointer ${
              tab === 'import'
                ? 'border-[var(--accent-primary)] text-[var(--text-primary)] bg-[var(--bg-surface)]'
                : 'border-transparent text-[var(--text-muted)] hover:text-[var(--text-primary)]'
            }`}
          >
            <Download className="h-4 w-4" />
            从本机导入
          </button>
          <button
            type="button"
            onClick={() => {
              setTab('manual')
              setError(null)
            }}
            className={`py-2.5 text-xs sm:text-sm font-medium flex items-center justify-center gap-1.5 border-b-2 cursor-pointer ${
              tab === 'manual'
                ? 'border-[var(--accent-primary)] text-[var(--text-primary)] bg-[var(--bg-surface)]'
                : 'border-transparent text-[var(--text-muted)] hover:text-[var(--text-primary)]'
            }`}
          >
            <KeyRound className="h-4 w-4" />
            手动录入
          </button>
          <button
            type="button"
            onClick={() => {
              setTab('generate')
              setError(null)
            }}
            className={`py-2.5 text-xs sm:text-sm font-medium flex items-center justify-center gap-1.5 border-b-2 cursor-pointer ${
              tab === 'generate'
                ? 'border-[var(--accent-primary)] text-[var(--text-primary)] bg-[var(--bg-surface)]'
                : 'border-transparent text-[var(--text-muted)] hover:text-[var(--text-primary)]'
            }`}
          >
            <Sparkles className="h-4 w-4" />
            生成新设备
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-5 space-y-4 max-h-[70vh] overflow-y-auto">
          {tab==='generate'&&<GroupField value={group} change={chooseGroup}/>}
          {tab==='generate'&&createOnServer&&<label className="desk line">游戏呼号<input className="grow" maxLength={128} placeholder="选填，注册成功后通过 set-name 设置" value={playerName} onChange={e=>setPlayerName(e.target.value)}/></label>}
          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
              {error}
            </div>
          )}

          {tab === 'import' && (
            <p className="text-xs text-[var(--text-secondary)] leading-relaxed bg-[var(--bg-subtle)] border border-[var(--border-default)] rounded-lg p-3">
              读取当前 Windows 注册表 <code className="font-mono text-[var(--text-primary)]">HKCU\SOFTWARE\Kards</code>{' '}
              中的设备凭证并加密存入本地账号库。
            </p>
          )}

          {tab === 'generate' && (
            <p className="text-xs text-[var(--text-secondary)] leading-relaxed bg-[var(--bg-subtle)] border border-[var(--border-default)] rounded-lg p-3">
              生成一组全新的随机 <code className="font-mono text-[var(--text-primary)]">device_id</code> 与强密码。适合开新号或绑定已有邮箱账号。
            </p>
          )}

          <div>
            <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
              账号别名（选填）
            </label>
            <input
              type="text"
              value={alias}
              onChange={(e) => setAlias(e.target.value)}
              placeholder="例如：主号 / 竞技场小号"
              className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none"
            />
          </div>

          {tab === 'manual' && (
            <>
              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">device_id *</label>
                <input
                  type="text"
                  required
                  value={deviceId}
                  onChange={(e) => setDeviceId(e.target.value)}
                  placeholder="device:Windows-... 或 Windows-..."
                  className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm font-mono text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                  device_password *
                </label>
                <input
                  type="password"
                  required
                  value={devicePassword}
                  onChange={(e) => setDevicePassword(e.target.value)}
                  placeholder="输入 device_password"
                  className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm font-mono text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none"
                />
              </div>
            </>
          )}

          <div>
            <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
              标签（选填，逗号分隔）
            </label>
            <input
              type="text"
              value={tags}
              onChange={(e) => setTags(e.target.value)}
              placeholder="例如：主号, 德苏"
              className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">备注（选填）</label>
            <textarea
              rows={2}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm text-[var(--text-primary)] focus:border-[var(--accent-primary)] focus:outline-none resize-none"
            />
          </div>

          {tab !== 'generate' ? (
            <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={verify}
                onChange={(e) => setVerify(e.target.checked)}
                className="accent-blue-600"
              />
              导入时立即联网拉取玩家呼号与资产信息
            </label>
          ) : (
            <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={createOnServer}
                onChange={(e) => setCreateOnServer(e.target.checked)}
                className="accent-blue-600"
              />
              同时在 KARDS 服务端注册一个新的匿名账号
            </label>
          )}

          <div className="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={resetAndClose}
              className="btn-tactile rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)] px-4 py-2 text-sm text-[var(--text-secondary)] cursor-pointer"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={submitting || (tab === 'import' && !hasCurrentRegistry)}
              className="btn-tactile rounded-lg bg-[var(--accent-primary)] hover:brightness-110 disabled:opacity-50 px-4 py-2 text-sm font-medium text-white cursor-pointer"
            >
              {submitting ? '处理中...' : '确认添加'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
