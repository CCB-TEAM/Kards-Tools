import {ask} from './DeskDialogs'
import { useState } from 'react'
import { Download, History, RotateCcw, Save, Trash2, Upload } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import type { PublicBackup } from '../types'

interface BackupsMigrationViewProps {
  backups: PublicBackup[]
  onRefreshBackups: () => Promise<void>
  onRefreshAll: () => Promise<void>
}

export function BackupsMigrationView({
  backups,
  onRefreshBackups,
  onRefreshAll
}: BackupsMigrationViewProps) {
  const [busyId, setBusyId] = useState<string | null>(null)
  const [exportPass, setExportPass] = useState('')
  const [importPass, setImportPass] = useState('')
  const [importBundle, setImportBundle] = useState('')
  const [mergeMode, setMergeMode] = useState(true)
  const [migrating, setMigrating] = useState(false)

  const handleBackupNow = async () => {
    setBusyId('now')
    try {
      await api.createBackupNow('手动快照')
      await onRefreshBackups()
      toast.success('已创建当前注册表快照')
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '备份失败')
    } finally {
      setBusyId(null)
    }
  }

  const handleRestore = async (b: PublicBackup) => {
    if (!(await ask("还原本机注册表",`确定将本机注册表还原至「${b.reason}」吗？（当前状态会自动备份）`,"确认还原"))) return
    setBusyId(b.id)
    try {
      await api.restoreBackup(b.id)
      await Promise.all([onRefreshBackups(), onRefreshAll()])
      toast.success('已还原注册表快照，重启 KARDS 客户端生效')
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '还原失败')
    } finally {
      setBusyId(null)
    }
  }

  const handleDelete = async (b: PublicBackup) => {
    setBusyId(b.id)
    try {
      await api.deleteBackup(b.id)
      await onRefreshBackups()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '删除失败')
    } finally {
      setBusyId(null)
    }
  }

  const handleExport = async (e: React.FormEvent) => {
    e.preventDefault()
    if (exportPass.length < 4) {
      toast.error('请设置至少 4 位的迁移密码')
      return
    }
    setMigrating(true)
    try {
      const res = await api.exportVault(exportPass)
      const blob = new Blob([res.bundle], { type: 'application/json;charset=utf-8' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `kards-accounts-${new Date().toISOString().slice(0, 10)}.kards-vault`
      a.click()
      URL.revokeObjectURL(url)
      setExportPass('')
      toast.success(`已加密导出 ${res.accountCount} 个账号`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '导出失败')
    } finally {
      setMigrating(false)
    }
  }

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    const text = await file.text()
    setImportBundle(text)
    toast.info(`已读取文件: ${file.name}`)
  }

  const handleImport = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!importBundle.trim() || !importPass) {
      toast.error('请先选择迁移文件并输入解密密码')
      return
    }
    setMigrating(true)
    try {
      const res = await api.importVault(importPass, importBundle, mergeMode)
      setImportPass('')
      setImportBundle('')
      await onRefreshAll()
      toast.success(`导入成功：新增 ${res.added} 个，更新 ${res.updated} 个（当前共 ${res.total} 个账号）`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '导入失败')
    } finally {
      setMigrating(false)
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-[var(--text-primary)]">备份与跨机迁移</h1>
        <p className="mt-1 text-sm text-[var(--text-muted)]">
          管理本机注册表历史快照，或使用独立迁移密码加密导出/导入账号库（不依赖本机 DPAPI）。
        </p>
      </div>

      {/* Portable Vault Export / Import */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <form
          onSubmit={handleExport}
          className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] p-5 space-y-4"
        >
          <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
            <Download className="h-4 w-4 text-blue-600" />
            加密导出账号库 (.kards-vault)
          </div>
          <p className="text-xs text-[var(--text-muted)]">
            使用 PBKDF2-SHA256 + AES-256-GCM 独立加密，可在新电脑或重装系统后凭密码恢复。
          </p>
          <input
            type="password"
            value={exportPass}
            onChange={(e) => setExportPass(e.target.value)}
            placeholder="设置迁移密码（至少 4 位）"
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none"
          />
          <button
            type="submit"
            disabled={migrating}
            className="btn-tactile rounded-lg bg-[var(--accent-primary)] hover:brightness-110 disabled:opacity-50 text-white px-4 py-2 text-xs font-medium cursor-pointer"
          >
            导出加密文件
          </button>
        </form>

        <form
          onSubmit={handleImport}
          className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] p-5 space-y-4"
        >
          <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
            <Upload className="h-4 w-4 text-emerald-600" />
            导入加密账号库
          </div>
          <div className="flex items-center gap-3">
            <input
              type="file"
              accept=".kards-vault,.json"
              onChange={(e) => void handleFileChange(e)}
              className="text-xs text-[var(--text-secondary)] file:mr-3 file:rounded-lg file:border file:border-[var(--border-default)] file:bg-[var(--bg-subtle)] file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-[var(--text-primary)] hover:file:bg-[var(--bg-subtle)]"
            />
          </div>
          <input
            type="password"
            value={importPass}
            onChange={(e) => setImportPass(e.target.value)}
            placeholder="输入导出时设置的迁移密码"
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none"
          />
          <div className="flex items-center justify-between gap-2">
            <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={mergeMode}
                onChange={(e) => setMergeMode(e.target.checked)}
                className="accent-blue-600"
              />
              合并到现有账号库（取消勾选将覆盖现有账号）
            </label>
            <button
              type="submit"
              disabled={migrating || !importBundle}
              className="btn-tactile rounded-lg bg-[var(--accent-primary)] hover:brightness-110 disabled:opacity-50 text-white px-4 py-2 text-xs font-medium cursor-pointer"
            >
              确认导入
            </button>
          </div>
        </form>
      </div>

      {/* Registry Snapshots */}
      <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] overflow-hidden">
        <div className="px-4 py-3 border-b border-[var(--border-default)] flex items-center justify-between">
          <div className="flex items-center gap-2">
            <History className="h-4 w-4 text-[var(--text-secondary)]" />
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              本机注册表历史快照 ({backups.length}/50)
            </h2>
          </div>
          <button
            type="button"
            onClick={() => void handleBackupNow()}
            disabled={busyId !== null}
            className="btn-tactile inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-subtle)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] cursor-pointer"
          >
            <Save className="h-3.5 w-3.5 text-[var(--text-muted)]" />
            立即快照
          </button>
        </div>

        {backups.length === 0 ? (
          <div className="p-8 text-center text-sm text-[var(--text-muted)]">
            暂无历史快照。每次换号前系统会自动为您创建一份备份。
          </div>
        ) : (
          <div className="divide-y divide-[var(--border-default)]">
            {backups.map((b) => (
              <div
                key={b.id}
                className="px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
              >
                <div className="space-y-0.5">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium text-[var(--text-primary)]">{b.reason}</span>
                    {b.accountAlias && (
                      <span className="rounded bg-[var(--bg-subtle)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)]">
                        {b.accountAlias}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-3 text-xs text-[var(--text-muted)]">
                    <span className="font-mono">{b.deviceIdMasked}</span>
                    <span>{new Date(b.createdAt).toLocaleString('zh-CN')}</span>
                  </div>
                </div>

                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={() => void handleRestore(b)}
                    disabled={busyId !== null}
                    className="btn-tactile inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-subtle)] disabled:opacity-50 px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] cursor-pointer"
                  >
                    <RotateCcw className="h-3.5 w-3.5 text-blue-600" />
                    还原
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDelete(b)}
                    disabled={busyId !== null}
                    className="btn-tactile p-1.5 rounded-lg text-[var(--text-muted)] hover:text-rose-600 hover:bg-rose-50 cursor-pointer"
                    title="删除快照"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
