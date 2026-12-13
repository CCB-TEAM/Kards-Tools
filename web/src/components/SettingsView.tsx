import { useEffect, useState } from 'react'
import { FolderSearch, Palette, Save, SlidersHorizontal } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import type { AppSettings } from '../types'
import { ThemeStudioPanel } from './ThemeStudioPanel'

interface SettingsViewProps {
  settings: AppSettings | null
  onSave: (payload: AppSettings) => Promise<void>
}

export function SettingsView({ settings, onSave }: SettingsViewProps) {
  const [tab, setTab] = useState<'theme' | 'general'>('theme')
  const [form, setForm] = useState<AppSettings>({
    build: 'Kards 1.62.28752.launcher',
    language: 'zh-Hans',
    apiKey: '',
    autoBackupOnSwitch: true,
    gameExePath: '',
    gameLaunchArgs: '',
    autoRestartOnSwitch: false,
    afkMatchIntervalSeconds: 5
  })
  const [candidates, setCandidates] = useState<string[]>([])
  const [saving, setSaving] = useState(false)
  const [detecting, setDetecting] = useState(false)

  useEffect(() => {
    if (settings) setForm(settings)
  }, [settings])

  const handleDetect = async () => {
    setDetecting(true)
    try {
      const res = await api.detectGameExe()
      setCandidates(res.candidates)
      if (res.candidates.length === 0) {
        toast.warning('未在常见目录探测到 KARDS 客户端，请手动填入路径')
      } else {
        setForm((prev) => ({ ...prev, gameExePath: res.candidates[0] }))
        toast.success(`探测到 ${res.candidates.length} 个候选路径，已自动填入第一个`)
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '探测失败')
    } finally {
      setDetecting(false)
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    try {
      await onSave(form)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="max-w-4xl space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-[var(--text-primary)]">设置与外观</h1>
          <p className="mt-1 text-sm text-[var(--text-muted)]">
            深度定制主题配色、壁纸与四边导航布局，或配置客户端与挂机参数。
          </p>
        </div>

        <div className="kt-surface inline-flex p-1 gap-1">
          <button
            type="button"
            onClick={() => setTab('theme')}
            className={`btn-tactile inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-3 py-1.5 text-xs font-medium cursor-pointer ${
              tab === 'theme'
                ? 'bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]'
                : 'text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]'
            }`}
          >
            <Palette className="h-3.5 w-3.5" />
            主题工坊与布局
          </button>
          <button
            type="button"
            onClick={() => setTab('general')}
            className={`btn-tactile inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-3 py-1.5 text-xs font-medium cursor-pointer ${
              tab === 'general'
                ? 'bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]'
                : 'text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]'
            }`}
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            常规与接口设置
          </button>
        </div>
      </div>

      {tab === 'theme' ? (
        <ThemeStudioPanel />
      ) : (
        <form onSubmit={handleSubmit} className="kt-surface kt-card-pad max-w-2xl space-y-5">
          <div className="space-y-3">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">KARDS 客户端启动配置</h2>
            <div>
              <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                游戏可执行文件路径 (`kards.exe` / `kards-Win64-Shipping.exe`)
              </label>
              <div className="flex gap-2">
                <input
                  type="text"
                  value={form.gameExePath}
                  onChange={(e) => setForm({ ...form, gameExePath: e.target.value })}
                  placeholder="例如：C:\Program Files (x86)\Steam\steamapps\common\KARDS\kards.exe"
                  className="kt-input flex-1 px-3.5 py-2 text-sm font-mono placeholder:text-[var(--text-muted)]"
                />
                <button
                  type="button"
                  onClick={() => void handleDetect()}
                  disabled={detecting}
                  className="kt-btn-secondary btn-tactile inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium cursor-pointer shrink-0"
                >
                  <FolderSearch className="h-4 w-4 text-[var(--text-muted)]" />
                  {detecting ? '探测中...' : '自动探测'}
                </button>
              </div>
              {candidates.length > 1 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {candidates.map((c) => (
                    <button
                      key={c}
                      type="button"
                      onClick={() => setForm({ ...form, gameExePath: c })}
                      className="kt-btn-secondary px-2 py-1 text-[11px] font-mono cursor-pointer"
                    >
                      {c}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div>
              <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                启动参数（选填）
              </label>
              <input
                type="text"
                value={form.gameLaunchArgs}
                onChange={(e) => setForm({ ...form, gameLaunchArgs: e.target.value })}
                placeholder="例如：-windowed"
                className="kt-input w-full px-3.5 py-2 text-sm font-mono placeholder:text-[var(--text-muted)]"
              />
            </div>
          </div>

          <div className="pt-4 border-t border-[var(--border-default)] space-y-2.5">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">换号行为</h2>
            <label className="flex items-center gap-2.5 text-sm text-[var(--text-secondary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={form.autoBackupOnSwitch}
                onChange={(e) => setForm({ ...form, autoBackupOnSwitch: e.target.checked })}
              />
              每次换号前自动备份当前本机注册表凭证
            </label>
            <label className="flex items-center gap-2.5 text-sm text-[var(--text-secondary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={form.autoRestartOnSwitch}
                onChange={(e) => setForm({ ...form, autoRestartOnSwitch: e.target.checked })}
              />
              默认在换号后自动关闭并重启 KARDS 客户端
            </label>
          </div>

          <div className="pt-4 border-t border-[var(--border-default)] space-y-4">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">人机挂机设置</h2>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                  局间等待间隔（秒，1–600）
                </label>
                <input
                  type="number"
                  min={1}
                  max={600}
                  required
                  value={form.afkMatchIntervalSeconds}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      afkMatchIntervalSeconds: Math.max(1, Number(e.target.value) || 5)
                    })
                  }
                  className="kt-input w-full px-3.5 py-2 text-sm tabular-nums"
                />
              </div>
            </div>
          </div>

          <div className="pt-4 border-t border-[var(--border-default)] space-y-4">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">KARDS API 参数</h2>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                  客户端版本 (`build`)
                </label>
                <input
                  type="text"
                  required
                  value={form.build}
                  onChange={(e) => setForm({ ...form, build: e.target.value })}
                  className="kt-input w-full px-3.5 py-2 text-sm font-mono"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                  接口语言 (`language`)
                </label>
                <select
                  value={form.language}
                  onChange={(e) => setForm({ ...form, language: e.target.value })}
                  className="kt-input w-full px-3.5 py-2 text-sm"
                >
                  <option value="zh-Hans">zh-Hans (简体中文)</option>
                  <option value="zh-Hant">zh-Hant (繁體中文)</option>
                  <option value="en">en (English)</option>
                </select>
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                X-Api-Key（选填）
              </label>
              <input
                type="password"
                autoComplete="off"
                value={form.apiKey}
                onChange={(e) => setForm({ ...form, apiKey: e.target.value })}
                placeholder="留空则不发送 X-Api-Key 请求头"
                className="kt-input w-full px-3.5 py-2 text-sm font-mono placeholder:text-[var(--text-muted)]"
              />
            </div>
          </div>

          <div className="pt-2 flex justify-end">
            <button
              type="submit"
              disabled={saving}
              className="kt-btn-primary btn-tactile inline-flex items-center gap-1.5 disabled:opacity-50 px-4 py-2 text-sm font-medium cursor-pointer"
            >
              <Save className="h-4 w-4" />
              {saving ? '保存中...' : '保存设置'}
            </button>
          </div>
        </form>
      )}
    </div>
  )
}
