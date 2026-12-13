import { useState, type ChangeEvent } from 'react'
import {
  Check,
  Copy,
  Image as ImageIcon,
  PanelBottom,
  PanelLeft,
  PanelRight,
  PanelTop,
  RotateCcw,
  Upload
} from 'lucide-react'
import { toast } from 'sonner'
import { useTheme } from '../theme/ThemeContext'
import {
  THEME_PRESETS,
  type DensityMode,
  type NavPosition,
  type RadiusStyle,
  type ThemeColors
} from '../theme/themes'

const COLOR_FIELDS: Array<{ key: keyof ThemeColors; label: string }> = [
  { key: 'bgCanvas', label: '画布底色' },
  { key: 'bgSidebar', label: '导航栏底色' },
  { key: 'bgSurface', label: '卡片背景' },
  { key: 'bgElevated', label: '弹窗背景' },
  { key: 'bgSubtle', label: '次级区块' },
  { key: 'borderDefault', label: '边框颜色' },
  { key: 'textPrimary', label: '主文字色' },
  { key: 'textSecondary', label: '次文字色' },
  { key: 'accentPrimary', label: '主强调色' },
  { key: 'accentPrimaryFg', label: '强调文字色' }
]

const NAV_POSITIONS: Array<{ id: NavPosition; label: string; icon: typeof PanelLeft }> = [
  { id: 'left', label: '左侧边栏', icon: PanelLeft },
  { id: 'right', label: '右侧边栏', icon: PanelRight },
  { id: 'top', label: '顶部导航', icon: PanelTop },
  { id: 'bottom', label: '底部导航', icon: PanelBottom }
]

export function ThemeStudioPanel() {
  const { theme, setTheme, applyPreset, updateColors, resetTheme, exportThemeJson, importThemeJson } =
    useTheme()
  const [importText, setImportText] = useState('')
  const [showImport, setShowImport] = useState(false)

  const handleUploadImage = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    if (file.size > 3 * 1024 * 1024) {
      toast.error('图片大小请控制在 3MB 以内')
      return
    }
    const reader = new FileReader()
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        setTheme((prev) => ({
          ...prev,
          bgImage: reader.result as string,
          surfaceOpacity: prev.surfaceOpacity === 100 ? 86 : prev.surfaceOpacity,
          backdropBlur: prev.backdropBlur === 0 ? 12 : prev.backdropBlur
        }))
        toast.success('已应用自定义背景壁纸')
      }
    }
    reader.readAsDataURL(file)
  }

  const handleCopyJson = async () => {
    try {
      await navigator.clipboard.writeText(exportThemeJson())
      toast.success('主题配置 JSON 已复制到剪贴板')
    } catch {
      toast.error('复制失败，请手动复制')
    }
  }

  const handleImport = () => {
    try {
      importThemeJson(importText)
      setShowImport(false)
      setImportText('')
      toast.success('主题配置已导入')
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'JSON 解析失败')
    }
  }

  return (
    <div className="space-y-5">
      {/* Presets */}
      <section className="kt-surface kt-card-pad space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-[14.5px] font-semibold text-[var(--text-primary)]">内置精选主题</h2>
            <p className="text-[12px] text-[var(--text-muted)]">
              一键切换浅色/深色与战术风格，切换后可在下方继续微调
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void handleCopyJson()}
              className="kt-btn-secondary btn-tactile inline-flex items-center gap-1.5 px-2.5 py-1.5 text-[12px] font-medium cursor-pointer"
            >
              <Copy className="h-3.5 w-3.5" />
              导出 JSON
            </button>
            <button
              type="button"
              onClick={() => setShowImport((v) => !v)}
              className="kt-btn-secondary btn-tactile inline-flex items-center gap-1.5 px-2.5 py-1.5 text-[12px] font-medium cursor-pointer"
            >
              <Upload className="h-3.5 w-3.5" />
              导入 JSON
            </button>
            <button
              type="button"
              onClick={() => {
                resetTheme()
                toast.info('已恢复默认主题')
              }}
              className="kt-btn-secondary btn-tactile inline-flex items-center gap-1.5 px-2.5 py-1.5 text-[12px] font-medium cursor-pointer"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              重置
            </button>
          </div>
        </div>

        {showImport && (
          <div className="kt-subtle p-3 space-y-2">
            <textarea
              rows={4}
              value={importText}
              onChange={(e) => setImportText(e.target.value)}
              placeholder="粘贴主题 JSON 配置..."
              className="kt-input w-full px-3 py-2 font-mono text-[12px]"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowImport(false)}
                className="kt-btn-secondary px-3 py-1 text-[12px]"
              >
                取消
              </button>
              <button
                type="button"
                onClick={handleImport}
                className="kt-btn-primary px-3 py-1 text-[12px] font-medium"
              >
                确认导入
              </button>
            </div>
          </div>
        )}

        <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
          {THEME_PRESETS.map((preset) => {
            const active = theme.presetId === preset.id
            return (
              <button
                key={preset.id}
                type="button"
                onClick={() => applyPreset(preset.id)}
                className={`btn-tactile flex items-center justify-between rounded-[var(--radius-control)] border p-3 text-left cursor-pointer ${
                  active
                    ? 'border-[var(--accent-primary)] bg-[var(--accent-soft)]'
                    : 'border-[var(--border-default)] bg-[var(--bg-surface-solid)] hover:bg-[var(--bg-subtle)]'
                }`}
              >
                <div className="flex items-center gap-3 min-w-0">
                  <div
                    className="h-9 w-9 shrink-0 rounded-lg border border-black/10 p-1 flex flex-col justify-between"
                    style={{ backgroundColor: preset.colors.bgCanvas }}
                  >
                    <div
                      className="h-2 w-full rounded-xs"
                      style={{ backgroundColor: preset.colors.bgSurface }}
                    />
                    <div
                      className="h-2 w-2/3 rounded-xs"
                      style={{ backgroundColor: preset.colors.accentPrimary }}
                    />
                  </div>
                  <div className="min-w-0">
                    <div className="text-[13px] font-semibold text-[var(--text-primary)] truncate">
                      {preset.name}
                    </div>
                    <div className="text-[11px] text-[var(--text-muted)] truncate">
                      {preset.subtitle}
                    </div>
                  </div>
                </div>
                {active && <Check className="h-4 w-4 shrink-0 text-[var(--accent-primary)]" />}
              </button>
            )
          })}
        </div>
      </section>

      {/* Layout & Navigation Position */}
      <section className="kt-surface kt-card-pad space-y-4">
        <div>
          <h2 className="text-[14.5px] font-semibold text-[var(--text-primary)]">导航栏位置与布局</h2>
          <p className="text-[12px] text-[var(--text-muted)]">
            自由将导航栏停靠在界面左、右、上、下任意四边，并调节密度与圆角风格
          </p>
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          <div className="space-y-2">
            <div className="text-[12px] font-medium text-[var(--text-secondary)]">导航栏位置</div>
            <div className="grid grid-cols-4 gap-2">
              {NAV_POSITIONS.map((p) => {
                const Icon = p.icon
                const active = theme.navPosition === p.id
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => setTheme((prev) => ({ ...prev, navPosition: p.id }))}
                    className={`btn-tactile flex flex-col items-center gap-1.5 rounded-[var(--radius-control)] border py-2.5 text-[12px] font-medium cursor-pointer ${
                      active
                        ? 'border-[var(--accent-primary)] bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]'
                        : 'border-[var(--border-default)] bg-[var(--bg-surface-solid)] text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]'
                    }`}
                  >
                    <Icon className="h-4 w-4" />
                    {p.label}
                  </button>
                )
              })}
            </div>
          </div>

          <div className="space-y-2">
            <div className="text-[12px] font-medium text-[var(--text-secondary)]">界面密度与圆角</div>
            <div className="grid grid-cols-3 gap-2">
              {(
                [
                  ['compact', '紧凑'],
                  ['standard', '标准'],
                  ['comfortable', '舒适']
                ] as Array<[DensityMode, string]>
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => setTheme((prev) => ({ ...prev, density: id }))}
                  className={`btn-tactile rounded-[var(--radius-control)] border py-1.5 text-[12px] font-medium cursor-pointer ${
                    theme.density === id
                      ? 'border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--text-primary)]'
                      : 'border-[var(--border-default)] text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]'
                  }`}
                >
                  密度: {label}
                </button>
              ))}
              {(
                [
                  ['sharp', '锐利'],
                  ['standard', '现代'],
                  ['rounded', '圆润']
                ] as Array<[RadiusStyle, string]>
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => setTheme((prev) => ({ ...prev, radiusStyle: id }))}
                  className={`btn-tactile rounded-[var(--radius-control)] border py-1.5 text-[12px] font-medium cursor-pointer ${
                    theme.radiusStyle === id
                      ? 'border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--text-primary)]'
                      : 'border-[var(--border-default)] text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]'
                  }`}
                >
                  圆角: {label}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-4 pt-1 text-[12.5px] text-[var(--text-secondary)]">
          <div className="flex items-center gap-2">
            <span>底纹:</span>
            {(['none', 'grid', 'dots'] as const).map((pt) => (
              <button
                key={pt}
                type="button"
                onClick={() => setTheme((prev) => ({ ...prev, pattern: pt }))}
                className={`rounded-[var(--radius-control)] border px-2.5 py-1 text-[11.5px] cursor-pointer ${
                  theme.pattern === pt
                    ? 'border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--text-primary)]'
                    : 'border-[var(--border-default)] text-[var(--text-muted)]'
                }`}
              >
                {pt === 'none' ? '无' : pt === 'grid' ? '战术网格' : '点阵'}
              </button>
            ))}
          </div>

          <label className="inline-flex items-center gap-2 cursor-pointer">
            <input
              type="checkbox"
              checked={theme.reducedMotion}
              onChange={(e) => setTheme((prev) => ({ ...prev, reducedMotion: e.target.checked }))}
            />
            <span>减弱动画效果</span>
          </label>
        </div>
      </section>

      {/* Custom Colors */}
      <section className="kt-surface kt-card-pad space-y-3">
        <div>
          <h2 className="text-[14.5px] font-semibold text-[var(--text-primary)]">深度自定义配色</h2>
          <p className="text-[12px] text-[var(--text-muted)]">
            调整任意颜色变量，修改即时生效
          </p>
        </div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
          {COLOR_FIELDS.map(({ key, label }) => (
            <label
              key={key}
              className="kt-subtle flex items-center justify-between gap-2 px-2.5 py-2 cursor-pointer"
            >
              <div className="min-w-0">
                <div className="text-[11.5px] font-medium text-[var(--text-primary)] truncate">
                  {label}
                </div>
                <div className="font-mono text-[10.5px] text-[var(--text-muted)] uppercase">
                  {theme.colors[key]}
                </div>
              </div>
              <input
                type="color"
                value={theme.colors[key]}
                onChange={(e) => updateColors({ [key]: e.target.value })}
                className="h-7 w-7 shrink-0 cursor-pointer rounded border-0 bg-transparent p-0"
              />
            </label>
          ))}
        </div>
      </section>

      {/* Wallpaper & Glassmorphism */}
      <section className="kt-surface kt-card-pad space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-[14.5px] font-semibold text-[var(--text-primary)]">
              背景壁纸与毛玻璃材质
            </h2>
            <p className="text-[12px] text-[var(--text-muted)]">
              支持本地上传壁纸或图片链接，配合遮罩浓度与卡片半透明模糊保证文字清晰
            </p>
          </div>
          <div className="flex items-center gap-2">
            <label className="kt-btn-secondary btn-tactile inline-flex items-center gap-1.5 px-3 py-1.5 text-[12px] font-medium cursor-pointer">
              <ImageIcon className="h-3.5 w-3.5" />
              上传本地图片
              <input
                type="file"
                accept="image/*"
                className="hidden"
                onChange={handleUploadImage}
              />
            </label>
            {theme.bgImage && (
              <button
                type="button"
                onClick={() =>
                  setTheme((prev) => ({
                    ...prev,
                    bgImage: '',
                    surfaceOpacity: 100,
                    backdropBlur: 0
                  }))
                }
                className="kt-btn-secondary px-2.5 py-1.5 text-[12px] cursor-pointer"
              >
                清除壁纸
              </button>
            )}
          </div>
        </div>

        <input
          type="text"
          value={theme.bgImage.startsWith('data:') ? '(已加载本地图片)' : theme.bgImage}
          onChange={(e) => setTheme((prev) => ({ ...prev, bgImage: e.target.value }))}
          placeholder="输入壁纸图片 URL（https://...）或点击右上角上传本地图片"
          className="kt-input w-full px-3 py-2 text-[12.5px]"
        />

        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <label className="space-y-1 text-[12px]">
            <div className="flex justify-between text-[var(--text-secondary)]">
              <span>卡片不透明度</span>
              <span className="tabular-nums font-mono">{theme.surfaceOpacity}%</span>
            </div>
            <input
              type="range"
              min={60}
              max={100}
              value={theme.surfaceOpacity}
              onChange={(e) =>
                setTheme((prev) => ({ ...prev, surfaceOpacity: Number(e.target.value) }))
              }
              className="w-full"
            />
          </label>

          <label className="space-y-1 text-[12px]">
            <div className="flex justify-between text-[var(--text-secondary)]">
              <span>卡片毛玻璃</span>
              <span className="tabular-nums font-mono">{theme.backdropBlur}px</span>
            </div>
            <input
              type="range"
              min={0}
              max={24}
              value={theme.backdropBlur}
              onChange={(e) =>
                setTheme((prev) => ({ ...prev, backdropBlur: Number(e.target.value) }))
              }
              className="w-full"
            />
          </label>

          <label className="space-y-1 text-[12px]">
            <div className="flex justify-between text-[var(--text-secondary)]">
              <span>壁纸模糊度</span>
              <span className="tabular-nums font-mono">{theme.bgBlur}px</span>
            </div>
            <input
              type="range"
              min={0}
              max={24}
              value={theme.bgBlur}
              onChange={(e) => setTheme((prev) => ({ ...prev, bgBlur: Number(e.target.value) }))}
              className="w-full"
            />
          </label>

          <label className="space-y-1 text-[12px]">
            <div className="flex justify-between text-[var(--text-secondary)]">
              <span>壁纸遮罩浓度</span>
              <span className="tabular-nums font-mono">{theme.bgScrim}%</span>
            </div>
            <input
              type="range"
              min={0}
              max={90}
              value={theme.bgScrim}
              onChange={(e) => setTheme((prev) => ({ ...prev, bgScrim: Number(e.target.value) }))}
              className="w-full"
            />
          </label>
        </div>
      </section>
    </div>
  )
}
