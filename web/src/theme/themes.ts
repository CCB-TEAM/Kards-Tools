export type NavPosition = 'left' | 'right' | 'top' | 'bottom'
export type RadiusStyle = 'sharp' | 'standard' | 'rounded'
export type DensityMode = 'comfortable' | 'standard' | 'compact'

export interface ThemeColors {
  bgCanvas: string
  bgSidebar: string
  bgSurface: string
  bgElevated: string
  bgSubtle: string
  borderDefault: string
  borderSubtle: string
  textPrimary: string
  textSecondary: string
  textMuted: string
  accentPrimary: string
  accentPrimaryFg: string
  accentSoft: string
}

export interface ThemePreset {
  id: string
  name: string
  subtitle: string
  mode: 'light' | 'dark'
  colors: ThemeColors
  radiusStyle: RadiusStyle
  pattern?: 'none' | 'grid' | 'dots'
}

export interface ThemeConfig {
  presetId: string
  mode: 'light' | 'dark'
  colors: ThemeColors
  navPosition: NavPosition
  navCollapsed: boolean
  radiusStyle: RadiusStyle
  density: DensityMode
  surfaceOpacity: number
  backdropBlur: number
  bgImage: string
  bgBlur: number
  bgScrim: number
  reducedMotion: boolean
  pattern: 'none' | 'grid' | 'dots'
}

export const THEME_PRESETS: ThemePreset[] = [
  {
    id: 'console', name:'管理控制台', subtitle:'靛蓝 · 清爽浅色', mode:'light',radiusStyle:'standard',pattern:'none',
    colors:{bgCanvas:'#ffffff',bgSidebar:'#f7f8fc',bgSurface:'#ffffff',bgElevated:'#ffffff',bgSubtle:'#f6f7fb',
      borderDefault:'#e5e8ef',borderSubtle:'#edf0f5',textPrimary:'#202939',textSecondary:'#526074',textMuted:'#69768c',
      accentPrimary:'#5145d9',accentPrimaryFg:'#ffffff',accentSoft:'#e9e8ff'}
  },
  {
    id: 'paper',
    name: '素笺工坊',
    subtitle: '清爽纸白 · 高可读性',
    mode: 'light',
    radiusStyle: 'standard',
    pattern: 'none',
    colors: {
      bgCanvas: '#F6F7F9',
      bgSidebar: '#FFFFFF',
      bgSurface: '#FFFFFF',
      bgElevated: '#FFFFFF',
      bgSubtle: '#F3F4F6',
      borderDefault: '#E5E7EB',
      borderSubtle: '#F0F1F3',
      textPrimary: '#111827',
      textSecondary: '#4B5563',
      textMuted: '#6B7280',
      accentPrimary: '#111827',
      accentPrimaryFg: '#FFFFFF',
      accentSoft: '#E5E7EB'
    }
  },
  {
    id: 'obsidian',
    name: '暗夜指挥所',
    subtitle: '深炭哑光 · 夜间护眼',
    mode: 'dark',
    radiusStyle: 'standard',
    pattern: 'none',
    colors: {
      bgCanvas: '#0D1017',
      bgSidebar: '#121620',
      bgSurface: '#171C28',
      bgElevated: '#1E2433',
      bgSubtle: '#202737',
      borderDefault: '#2A3245',
      borderSubtle: '#202736',
      textPrimary: '#F3F4F6',
      textSecondary: '#CBD5E1',
      textMuted: '#94A3B8',
      accentPrimary: '#F59E0B',
      accentPrimaryFg: '#111827',
      accentSoft: '#332813'
    }
  },
  {
    id: 'olive',
    name: '战术沙盘',
    subtitle: 'KARDS 军绿 · 黄铜金',
    mode: 'dark',
    radiusStyle: 'sharp',
    pattern: 'grid',
    colors: {
      bgCanvas: '#131712',
      bgSidebar: '#181E17',
      bgSurface: '#1D241B',
      bgElevated: '#242D22',
      bgSubtle: '#252E23',
      borderDefault: '#334030',
      borderSubtle: '#273125',
      textPrimary: '#EEF1EA',
      textSecondary: '#C6CEC0',
      textMuted: '#8F9B87',
      accentPrimary: '#D4A84F',
      accentPrimaryFg: '#141710',
      accentSoft: '#332D1B'
    }
  },
  {
    id: 'nordic',
    name: '北极护航',
    subtitle: '冷调钢蓝 · 冰川青',
    mode: 'dark',
    radiusStyle: 'standard',
    pattern: 'dots',
    colors: {
      bgCanvas: '#0C141D',
      bgSidebar: '#101A26',
      bgSurface: '#142231',
      bgElevated: '#1A2B3D',
      bgSubtle: '#1B2D40',
      borderDefault: '#273E57',
      borderSubtle: '#1D3045',
      textPrimary: '#ECF4FC',
      textSecondary: '#BDD1E6',
      textMuted: '#7FA0C2',
      accentPrimary: '#38BDF8',
      accentPrimaryFg: '#082032',
      accentSoft: '#13354C'
    }
  },
  {
    id: 'crimson',
    name: '红场铁幕',
    subtitle: '黑曜石底 · 朱红徽章',
    mode: 'dark',
    radiusStyle: 'sharp',
    pattern: 'none',
    colors: {
      bgCanvas: '#140E10',
      bgSidebar: '#1B1215',
      bgSurface: '#22171B',
      bgElevated: '#2B1D22',
      bgSubtle: '#2D1E23',
      borderDefault: '#432B32',
      borderSubtle: '#322026',
      textPrimary: '#F7ECEE',
      textSecondary: '#D8C0C5',
      textMuted: '#9E7D84',
      accentPrimary: '#EF4444',
      accentPrimaryFg: '#FFFFFF',
      accentSoft: '#3F1B1F'
    }
  },
  {
    id: 'terminal',
    name: '零号终端',
    subtitle: 'OLED 纯黑 · 终端翡翠',
    mode: 'dark',
    radiusStyle: 'sharp',
    pattern: 'grid',
    colors: {
      bgCanvas: '#050706',
      bgSidebar: '#090D0B',
      bgSurface: '#0D1310',
      bgElevated: '#121A16',
      bgSubtle: '#141E19',
      borderDefault: '#1F3329',
      borderSubtle: '#16241D',
      textPrimary: '#E6F7EE',
      textSecondary: '#A8D5BE',
      textMuted: '#689C81',
      accentPrimary: '#10B981',
      accentPrimaryFg: '#041A12',
      accentSoft: '#0D2F23'
    }
  }
]

export const DEFAULT_THEME_CONFIG: ThemeConfig = {
  presetId: 'console',
  mode: 'light',
  colors: { ...THEME_PRESETS[0].colors },
  navPosition: 'left',
  navCollapsed: false,
  radiusStyle: 'standard',
  density: 'standard',
  surfaceOpacity: 100,
  backdropBlur: 0,
  bgImage: '',
  bgBlur: 8,
  bgScrim: 45,
  reducedMotion: false,
  pattern: 'none'
}

function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.trim().replace('#', '')
  if (!/^[0-9a-fA-F]{6}$/.test(clean)) return hex
  const r = parseInt(clean.slice(0, 2), 16)
  const g = parseInt(clean.slice(2, 4), 16)
  const b = parseInt(clean.slice(4, 6), 16)
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

export function isDarkHex(hex: string): boolean {
  const clean = hex.trim().replace('#', '')
  if (!/^[0-9a-fA-F]{6}$/.test(clean)) return false
  const r = parseInt(clean.slice(0, 2), 16)
  const g = parseInt(clean.slice(2, 4), 16)
  const b = parseInt(clean.slice(4, 6), 16)
  const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255
  return luminance < 0.5
}

export function applyThemeToDom(config: ThemeConfig): void {
  const root = document.documentElement
  const dark = config.mode === 'dark' || isDarkHex(config.colors.bgCanvas)
  const opacity = Math.max(0.55, Math.min(1, config.surfaceOpacity / 100))

  root.dataset.themeMode = dark ? 'dark' : 'light'
  root.dataset.density = config.density
  root.dataset.pattern = config.pattern
  root.dataset.reducedMotion = config.reducedMotion ? 'true' : 'false'
  root.style.colorScheme = dark ? 'dark' : 'light'

  const radiusCard =
    config.radiusStyle === 'sharp' ? '6px' : config.radiusStyle === 'rounded' ? '20px' : '14px'
  const radiusControl =
    config.radiusStyle === 'sharp' ? '5px' : config.radiusStyle === 'rounded' ? '12px' : '8px'

  const vars: Record<string, string> = {
    '--bg-canvas': config.colors.bgCanvas,
    '--bg-sidebar': opacity < 1 ? hexToRgba(config.colors.bgSidebar, Math.min(0.98, opacity + 0.04)) : config.colors.bgSidebar,
    '--bg-surface': opacity < 1 ? hexToRgba(config.colors.bgSurface, opacity) : config.colors.bgSurface,
    '--bg-surface-solid': config.colors.bgSurface,
    '--bg-elevated': config.colors.bgElevated,
    '--bg-subtle': opacity < 1 ? hexToRgba(config.colors.bgSubtle, Math.min(0.95, opacity + 0.05)) : config.colors.bgSubtle,
    '--border-default': config.colors.borderDefault,
    '--border-subtle': config.colors.borderSubtle,
    '--text-primary': config.colors.textPrimary,
    '--text-secondary': config.colors.textSecondary,
    '--text-muted': config.colors.textMuted,
    '--accent-primary': config.colors.accentPrimary,
    '--accent-primary-fg': config.colors.accentPrimaryFg,
    '--accent-soft': config.colors.accentSoft,
    '--radius-card': radiusCard,
    '--radius-control': radiusControl,
    '--backdrop-blur': `${config.backdropBlur}px`,
    '--bg-blur': `${config.bgBlur}px`,
    '--bg-scrim': dark
      ? `rgba(6, 8, 12, ${config.bgScrim / 100})`
      : `rgba(246, 247, 249, ${config.bgScrim / 100})`,
    '--status-success-bg': dark ? 'rgba(16, 185, 129, 0.14)' : '#ECFDF5',
    '--status-success-border': dark ? 'rgba(16, 185, 129, 0.35)' : '#A7F3D0',
    '--status-success-fg': dark ? '#34D399' : '#047857',
    '--status-warning-bg': dark ? 'rgba(245, 158, 11, 0.14)' : '#FFFBEB',
    '--status-warning-border': dark ? 'rgba(245, 158, 11, 0.35)' : '#FDE68A',
    '--status-warning-fg': dark ? '#FBBF24' : '#B45309',
    '--status-danger-bg': dark ? 'rgba(244, 63, 94, 0.14)' : '#FFF1F2',
    '--status-danger-border': dark ? 'rgba(244, 63, 94, 0.35)' : '#FECDD3',
    '--status-danger-fg': dark ? '#FB7185' : '#BE123C',
    '--status-info-bg': dark ? 'rgba(56, 189, 248, 0.14)' : '#EFF6FF',
    '--status-info-border': dark ? 'rgba(56, 189, 248, 0.35)' : '#BFDBFE',
    '--status-info-fg': dark ? '#38BDF8' : '#1D4ED8',
    '--shadow-card': dark
      ? '0 2px 10px rgba(0, 0, 0, 0.28)'
      : '0 1px 3px rgba(15, 23, 42, 0.05)'
  }

  for (const [k, v] of Object.entries(vars)) {
    root.style.setProperty(k, v)
  }
}
