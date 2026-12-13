import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react'
import {
  applyThemeToDom,
  DEFAULT_THEME_CONFIG,
  isDarkHex,
  THEME_PRESETS,
  type ThemeColors,
  type ThemeConfig
} from './themes'

const STORAGE_KEY = 'kards-tools:theme-v1'

interface ThemeContextValue {
  theme: ThemeConfig
  setTheme: (updater: ThemeConfig | ((prev: ThemeConfig) => ThemeConfig)) => void
  applyPreset: (presetId: string) => void
  updateColors: (patch: Partial<ThemeColors>) => void
  resetTheme: () => void
  exportThemeJson: () => string
  importThemeJson: (raw: string) => void
}

const ThemeContext = createContext<ThemeContextValue | null>(null)

function loadStoredTheme(): ThemeConfig {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return DEFAULT_THEME_CONFIG
    const parsed = JSON.parse(raw) as Partial<ThemeConfig>
    return {
      ...DEFAULT_THEME_CONFIG,
      ...parsed,
      colors: {
        ...DEFAULT_THEME_CONFIG.colors,
        ...(parsed.colors ?? {})
      }
    }
  } catch {
    return DEFAULT_THEME_CONFIG
  }
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<ThemeConfig>(loadStoredTheme)

  useEffect(() => {
    applyThemeToDom(theme)
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(theme))
    } catch {
      // Ignore storage quota errors (e.g., oversized wallpaper)
    }
  }, [theme])

  const setTheme = useCallback(
    (updater: ThemeConfig | ((prev: ThemeConfig) => ThemeConfig)) => {
      setThemeState((prev) => (typeof updater === 'function' ? updater(prev) : updater))
    },
    []
  )

  const applyPreset = useCallback((presetId: string) => {
    const preset = THEME_PRESETS.find((p) => p.id === presetId)
    if (!preset) return
    setThemeState((prev) => ({
      ...prev,
      presetId: preset.id,
      mode: preset.mode,
      radiusStyle: preset.radiusStyle,
      pattern: preset.pattern ?? 'none',
      colors: { ...preset.colors }
    }))
  }, [])

  const updateColors = useCallback((patch: Partial<ThemeColors>) => {
    setThemeState((prev) => {
      const nextColors = { ...prev.colors, ...patch }
      return {
        ...prev,
        presetId: 'custom',
        mode: isDarkHex(nextColors.bgCanvas) ? 'dark' : 'light',
        colors: nextColors
      }
    })
  }, [])

  const resetTheme = useCallback(() => {
    setThemeState((prev) => ({
      ...DEFAULT_THEME_CONFIG,
      navPosition: prev.navPosition
    }))
  }, [])

  const exportThemeJson = useCallback(() => {
    return JSON.stringify(theme, null, 2)
  }, [theme])

  const importThemeJson = useCallback((raw: string) => {
    const parsed = JSON.parse(raw) as Partial<ThemeConfig>
    if (!parsed || typeof parsed !== 'object' || !parsed.colors) {
      throw new Error('无效的主题配置 JSON')
    }
    setThemeState((prev) => ({
      ...DEFAULT_THEME_CONFIG,
      ...prev,
      ...parsed,
      colors: {
        ...DEFAULT_THEME_CONFIG.colors,
        ...parsed.colors
      }
    }))
  }, [])

  return (
    <ThemeContext.Provider
      value={{
        theme,
        setTheme,
        applyPreset,
        updateColors,
        resetTheme,
        exportThemeJson,
        importThemeJson
      }}
    >
      {children}
    </ThemeContext.Provider>
  )
}

export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext)
  if (!ctx) throw new Error('useTheme must be used within ThemeProvider')
  return ctx
}
