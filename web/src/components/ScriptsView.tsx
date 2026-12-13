import {Selection,useDesk} from './Console'
import { useEffect, useState } from 'react'
import { FileCode2, Gift, Play, RefreshCw, ShoppingBag, Sparkles } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import { PERMANENT_REDEEM_CODES } from '../constants'
import type { CustomScriptMeta, OperationTask, PublicAccount } from '../types'

interface ScriptsViewProps {
  accounts: PublicAccount[]
  onTaskStarted: (task: OperationTask) => void
}

export function ScriptsView({ accounts, onTaskStarted }: ScriptsViewProps) {
  const {selected:selectedIds}=useDesk()
  const [targetMode, setTargetMode] = useState<'current' | 'selected'>(selectedIds.length?'selected':'current')

  const [codesText, setCodesText] = useState('')
  const [customScripts, setCustomScripts] = useState<CustomScriptMeta[]>([])
  const [busy, setBusy] = useState<string | null>(null)

  const loadScripts = async () => {
    try {
      const res = await api.listCustomScripts()
      setCustomScripts(res.scripts)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '加载脚本目录失败')
    }
  }

  useEffect(() => {
    void loadScripts()
  }, [])

  const getTargetIds = (): string[] | undefined => {
    if (targetMode === 'current') return undefined
    if (selectedIds.length === 0) {
      throw new Error('请至少勾选一个目标账号')
    }
    return selectedIds
  }

  const runTask = async (key: string, fn: () => Promise<{ taskId: string; task: OperationTask }>) => {
    setBusy(key)
    try {
      const res = await fn()
      onTaskStarted(res.task)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '启动任务失败')
    } finally {
      setBusy(null)
    }
  }

  const handleRunFreeStore = () =>
    runTask('free-store', () => api.runBuiltinClaimFreeStore(getTargetIds()))

  const handleRunDailyRoutine = () =>
    runTask('daily-routine', () => api.runBuiltinDailyRoutine(getTargetIds()))

  const handleRunRedeemBatch = () =>
    runTask('redeem-batch', async () => {
      const codes = codesText
        .split(/\r?\n/)
        .map((c) => c.trim())
        .filter(Boolean)
      if (codes.length === 0) {
        throw new Error('请输入至少一个兑换码（每行一个）')
      }
      return api.runBuiltinRedeemBatch(codes, getTargetIds())
    })

  const handleRunPermanentRedeemBatch = () =>
    runTask('redeem-permanent-batch', () =>
      api.runBuiltinRedeemBatch([...PERMANENT_REDEEM_CODES], getTargetIds())
    )

  const handleRunSkipTutorials = () =>
    runTask('skip-tutorials', () => api.runBuiltinSkipTutorials(getTargetIds()))

  const handleRunCustom = (scriptName: string) =>
    runTask(`custom-${scriptName}`, () =>
      api.runCustomScript(scriptName, targetMode, getTargetIds())
    )

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-[var(--text-primary)]">脚本与批量自动化</h1>
        <p className="mt-1 text-sm text-[var(--text-muted)]">
          支持对当前本机账号或勾选的多个账号批量执行日常领取、兑换码与 <code className="font-mono text-xs bg-[#EFEFEF] px-1.5 py-0.5 rounded">scripts/*.py</code> 自定义脚本。
        </p>
      </div>

      {/* Target Selector */}
      <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span className="text-sm font-semibold text-[var(--text-primary)]">执行目标</span>
          <div className="inline-flex rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] p-0.5">
            <button
              type="button"
              onClick={() => setTargetMode('current')}
              className={`px-3 py-1 rounded-md text-xs font-medium cursor-pointer ${
                targetMode === 'current' ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-2xs' : 'text-[var(--text-muted)]'
              }`}
            >
              仅当前本机账号
            </button>
            <button
              type="button"
              onClick={() => setTargetMode('selected')}
              className={`px-3 py-1 rounded-md text-xs font-medium cursor-pointer ${
                targetMode === 'selected' ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-2xs' : 'text-[var(--text-muted)]'
              }`}
            >
              多账号批量 ({selectedIds.length}/{accounts.length})
            </button>
          </div>
        </div>

        {targetMode === 'selected' && <Selection/>}

      </div>

      {/* Built-in Automations */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] p-4 flex flex-col justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
              <ShoppingBag className="h-4 w-4 text-blue-600" />
              一键领取商店免费内容
            </div>
            <p className="text-xs text-[var(--text-muted)]">
              扫描目标账号的商店列表，自动领取所有可领免费/赠送商品（transactionType=4）。
            </p>
          </div>
          <button
            type="button"
            onClick={handleRunFreeStore}
            disabled={busy !== null}
            className="btn-tactile self-start inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent-primary)] hover:brightness-110 disabled:opacity-50 text-white px-3.5 py-2 text-xs font-medium cursor-pointer"
          >
            <Play className="h-3.5 w-3.5" />
            {busy === 'free-store' ? '执行中...' : '运行脚本'}
          </button>
        </div>

        <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] p-4 flex flex-col justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
              <Sparkles className="h-4 w-4 text-emerald-600" />
              一键日常收菜
            </div>
            <p className="text-xs text-[var(--text-muted)]">
              依次执行：商店免费领取 → 提交每日任务完成 → 领取军需箱（跳过国家等级奖励）。
            </p>
          </div>
          <button
            type="button"
            onClick={handleRunDailyRoutine}
            disabled={busy !== null}
            className="btn-tactile self-start inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent-primary)] hover:brightness-110 disabled:opacity-50 text-white px-3.5 py-2 text-xs font-medium cursor-pointer"
          >
            <Play className="h-3.5 w-3.5" />
            {busy === 'daily-routine' ? '执行中...' : '运行日常收菜'}
          </button>
        </div>

        <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] p-4 flex flex-col justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
              <Sparkles className="h-4 w-4 text-amber-600" />
              一键完成新手教程
            </div>
            <p className="text-xs text-[var(--text-muted)]">
              自动同意 EULA（如需）并跳过等级低于 Lv.7 的国家新手教程（Lv.≥7 自动跳过请求）。
            </p>
          </div>
          <button
            type="button"
            onClick={handleRunSkipTutorials}
            disabled={busy !== null}
            className="btn-tactile self-start inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent-primary)] hover:brightness-110 disabled:opacity-50 text-white px-3.5 py-2 text-xs font-medium cursor-pointer"
          >
            <Play className="h-3.5 w-3.5" />
            {busy === 'skip-tutorials' ? '执行中...' : '跳过五国教程'}
          </button>
        </div>
      </div>

      {/* Batch Redeem */}
      <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] p-4 space-y-3">
        <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
          <Gift className="h-4 w-4 text-amber-600" />
          批量兑换码
        </div>
        <textarea
          rows={3}
          value={codesText}
          onChange={(e) => setCodesText(e.target.value)}
          placeholder="每行输入一个兑换码，将对上方选中的目标账号依次兑换..."
          className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm font-mono text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none resize-y"
        />
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={handleRunRedeemBatch}
            disabled={busy !== null}
            className="btn-tactile inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent-primary)] hover:brightness-110 disabled:opacity-50 text-white px-4 py-2 text-xs font-medium cursor-pointer"
          >
            <Play className="h-3.5 w-3.5" />
            {busy === 'redeem-batch' ? '兑换中...' : '批量执行兑换'}
          </button>
          <button
            type="button"
            onClick={handleRunPermanentRedeemBatch}
            disabled={busy !== null}
            className="btn-tactile inline-flex items-center gap-1.5 rounded-lg border border-blue-200 bg-blue-50 hover:bg-blue-100 disabled:opacity-50 text-blue-800 px-3.5 py-2 text-xs font-medium cursor-pointer"
          >
            <Sparkles className="h-3.5 w-3.5" />
            {busy === 'redeem-permanent-batch' ? '兑换中...' : '一键兑换 4 个永久码'}
          </button>
          <button
            type="button"
            onClick={() => setCodesText(PERMANENT_REDEEM_CODES.join('\n'))}
            disabled={busy !== null}
            className="btn-tactile rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-subtle)] disabled:opacity-50 text-[var(--text-secondary)] px-3 py-2 text-xs font-medium cursor-pointer"
          >
            填入 4 个永久码
          </button>
        </div>
      </div>

      {/* Custom scripts/ directory */}
      <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] overflow-hidden">
        <div className="px-4 py-3 border-b border-[var(--border-default)] flex items-center justify-between">
          <div className="flex items-center gap-2">
            <FileCode2 className="h-4 w-4 text-[var(--text-secondary)]" />
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              自定义 Python 脚本 (scripts/)
            </h2>
          </div>
          <button
            type="button"
            onClick={() => void loadScripts()}
            className="btn-tactile inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-subtle)] px-2.5 py-1 text-xs font-medium text-[var(--text-secondary)] cursor-pointer"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            重新扫描
          </button>
        </div>
        {customScripts.length === 0 ? (
          <div className="p-6 text-center text-sm text-[var(--text-muted)]">
            未在 <code className="font-mono text-xs">D:\kards-tools\scripts\</code> 找到脚本。放入定义{' '}
            <code className="font-mono text-xs">async def run(ctx):</code> 的 <code className="font-mono text-xs">.py</code> 文件即可识别。
          </div>
        ) : (
          <div className="divide-y divide-[var(--border-default)]">
            {customScripts.map((s) => (
              <div key={s.fileName} className="px-4 py-3.5 flex items-center justify-between gap-4">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium text-[var(--text-primary)]">{s.name}</span>
                    <code className="text-xs font-mono text-[var(--text-muted)] bg-[var(--bg-subtle)] px-1.5 py-0.5 rounded">
                      {s.fileName}
                    </code>
                  </div>
                  <p className="text-xs text-[var(--text-muted)] mt-0.5">{s.description}</p>
                </div>
                <button
                  type="button"
                  onClick={() => void handleRunCustom(s.fileName)}
                  disabled={busy !== null}
                  className="btn-tactile inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-subtle)] disabled:opacity-50 px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] cursor-pointer shrink-0"
                >
                  <Play className="h-3.5 w-3.5" />
                  {busy === `custom-${s.fileName}` ? '运行中...' : '运行'}
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
