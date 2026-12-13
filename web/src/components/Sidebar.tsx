import {Groups,useDesk} from './Console'
import { useState } from 'react'
import {
  Archive, Ticket, Clock,
  Bot,
  ClipboardList,
  PanelBottom,
  PanelLeft,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRight,
  PanelTop,
  Palette,
  Play,
  Settings,
  ShieldCheck,
  Square,
  Terminal,
  User,
  Users
} from 'lucide-react'
import { useTheme } from '../theme/ThemeContext'
import { THEME_PRESETS, type NavPosition } from '../theme/themes'
import type { MachineStatus, NavTab } from '../types'

interface SidebarProps {
  activeTab: NavTab
  onSelectTab: (tab: NavTab) => void
  status: MachineStatus | null
  apiOnline: boolean | null
  hasGameExe: boolean
  runningTasksCount: number
  afkRunningCount: number
  onLaunchGame: () => void
  onStopGame: () => void
}

const NAV_ITEMS: Array<{ key: NavTab; label: string; icon: typeof User }> = [
  { key: 'accounts', label: '账号管理', icon: Users },
  { key: 'afk', label: '挂机中心', icon: Bot },
  { key: 'history', label: '任务中心', icon: ClipboardList },
  { key: 'plans', label: '定时任务', icon: Clock },
  { key: 'scripts', label: '脚本', icon: Terminal },
  { key: 'codes', label: '兑换码', icon: Ticket },
  { key: 'current', label: '当前账号', icon: User },
  { key: 'backups', label: '备份与迁移', icon: Archive },
  { key: 'settings', label: '设置', icon: Settings }
]

const POSITIONS: Array<{ id: NavPosition; label: string; icon: typeof PanelLeft }> = [
  { id: 'left', label: '左侧', icon: PanelLeft },
  { id: 'right', label: '右侧', icon: PanelRight },
  { id: 'top', label: '顶部', icon: PanelTop },
  { id: 'bottom', label: '底部', icon: PanelBottom }
]

export function Sidebar({
  activeTab,
  onSelectTab,
  status,
  apiOnline,
  hasGameExe,
  runningTasksCount,
  afkRunningCount,
  onLaunchGame,
  onStopGame
}: SidebarProps) {
  const { theme, setTheme, applyPreset } = useTheme()
  const desk=useDesk()
  const [machineOpen,setMachineOpen]=useState(false)
  const [quickOpen, setQuickOpen] = useState(false)

  const running = Boolean(status?.process.running)
  const matchedAlias = status?.registry.matchedAccountAlias
  const pos = theme.navPosition
  const isHorizontal = pos === 'top' || pos === 'bottom'
  const isCollapsed = !isHorizontal && theme.navCollapsed

  const positionClasses =
    pos === 'right'
      ? 'w-full md:order-last border-b md:border-b-0 md:border-l'
      : pos === 'top'
        ? 'w-full border-b'
        : pos === 'bottom'
          ? 'w-full order-last border-t'
          : 'w-full border-b md:border-b-0 md:border-r'

  const widthClass = isHorizontal ? '' : isCollapsed ? 'md:w-[68px]' : 'md:w-60'

  const renderQuickPopover = () => {
    if (!quickOpen) return null
    const popoverPos =
      pos === 'bottom'
        ? 'bottom-full mb-2 right-2'
        : pos === 'top'
          ? 'top-full mt-2 right-2'
          : pos === 'right'
            ? 'bottom-12 right-2'
            : 'bottom-12 left-2'
    return (
      <>
        <div className="fixed inset-0 z-30" onClick={() => setQuickOpen(false)} />
        <div
          className={`kt-elevated animate-modal absolute ${popoverPos} z-40 w-64 p-3 space-y-3`}
        >
          <div>
            <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
              导航栏位置
            </div>
            <div className="grid grid-cols-4 gap-1">
              {POSITIONS.map((p) => {
                const PIcon = p.icon
                const active = pos === p.id
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => setTheme((prev) => ({ ...prev, navPosition: p.id }))}
                    className={`btn-tactile flex flex-col items-center gap-1 rounded-[var(--radius-control)] border py-1.5 text-[11px] font-medium cursor-pointer ${
                      active
                        ? 'border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--text-primary)]'
                        : 'border-[var(--border-default)] text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]'
                    }`}
                  >
                    <PIcon className="h-3.5 w-3.5" />
                    {p.label}
                  </button>
                )
              })}
            </div>
          </div>

          <div>
            <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
              快速切换主题
            </div>
            <div className="grid grid-cols-2 gap-1.5">
              {THEME_PRESETS.map((preset) => {
                const active = theme.presetId === preset.id
                return (
                  <button
                    key={preset.id}
                    type="button"
                    onClick={() => applyPreset(preset.id)}
                    className={`btn-tactile flex items-center gap-2 rounded-[var(--radius-control)] border px-2 py-1.5 text-left text-[11.5px] font-medium cursor-pointer ${
                      active
                        ? 'border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--text-primary)]'
                        : 'border-[var(--border-default)] text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]'
                    }`}
                  >
                    <span
                      className="h-3 w-3 shrink-0 rounded-full border border-white/30"
                      style={{
                        background: `linear-gradient(135deg, ${preset.colors.bgCanvas} 50%, ${preset.colors.accentPrimary} 50%)`
                      }}
                    />
                    <span className="truncate">{preset.name}</span>
                  </button>
                )
              })}
            </div>
          </div>

          <button
            type="button"
            onClick={() => {
              setQuickOpen(false)
              onSelectTab('settings')
            }}
            className="kt-btn-secondary btn-tactile w-full py-1.5 text-[11.5px] font-medium cursor-pointer"
          >
            打开主题工坊 (壁纸/配色/圆角)...
          </button>
        </div>
      </>
    )
  }

  if (isHorizontal) {
    return (
      <aside className={`kt-sidebar relative shrink-0 ${positionClasses} px-3 py-2`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 shrink-0">
            <div className="h-7 w-7 rounded-[var(--radius-control)] bg-[var(--accent-primary)] text-[var(--accent-primary-fg)] flex items-center justify-center shrink-0">
              <ShieldCheck className="h-4 w-4" />
            </div>
            <span className="font-semibold text-[14.5px] tracking-tight text-[var(--text-primary)]">
              KARDS Tools <small className="text-[11px] text-[var(--accent-primary)]">v2.0</small>
            </span>
          </div>

          <nav className="flex items-center gap-1 overflow-x-auto py-0.5">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon
              const active = activeTab === item.key
              return (
                <button
                  key={item.key}
                  type="button"
                  onClick={() => onSelectTab(item.key)}
                  className={`btn-tactile flex items-center gap-1.5 px-2.5 py-1.5 rounded-[var(--radius-control)] text-[12.5px] font-medium whitespace-nowrap cursor-pointer border ${
                    active
                      ? 'bg-[var(--accent-primary)] text-[var(--accent-primary-fg)] border-transparent'
                      : 'text-[var(--text-secondary)] border-transparent hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5 shrink-0" />
                  <span>{item.label}</span>
                  {item.key === 'history' && runningTasksCount > 0 && (
                    <span className="rounded-full bg-blue-500 text-white px-1.5 py-0.5 text-[10px] font-semibold tabular-nums leading-none">
                      {runningTasksCount}
                    </span>
                  )}
                  {item.key === 'afk' && afkRunningCount > 0 && (
                    <span className="rounded-full bg-emerald-500 text-white px-1.5 py-0.5 text-[10px] font-semibold tabular-nums leading-none">
                      {afkRunningCount}
                    </span>
                  )}
                </button>
              )
            })}
          </nav>

          <div className="flex items-center gap-2 shrink-0">
            <span className="hidden lg:inline-flex items-center gap-1.5 rounded-full border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-1 text-[11.5px] text-[var(--text-secondary)]">
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  apiOnline === true
                    ? 'bg-emerald-500'
                    : apiOnline === false
                      ? 'bg-rose-500'
                      : 'bg-[var(--text-muted)] animate-pulse'
                }`}
              />
              <span className="max-w-[110px] truncate">
                {status?.registry.hasCredentials ? matchedAlias ?? '未入库' : '未激活'}
              </span>
            </span>

            {running ? (
              <button
                type="button"
                onClick={onStopGame}
                className="kt-badge-danger btn-tactile inline-flex items-center gap-1 rounded-[var(--radius-control)] px-2.5 py-1 text-[11.5px] font-medium cursor-pointer"
              >
                <Square className="h-3 w-3 fill-current" />
                关闭游戏
              </button>
            ) : (
              <button
                type="button"
                onClick={onLaunchGame}
                disabled={!hasGameExe}
                title={hasGameExe ? '启动 KARDS 客户端' : '请先在设置中配置游戏路径'}
                className="kt-btn-secondary btn-tactile inline-flex items-center gap-1 px-2.5 py-1 text-[11.5px] font-medium disabled:opacity-45 cursor-pointer"
              >
                <Play className="h-3 w-3 fill-current" />
                启动游戏
              </button>
            )}

            <button
              type="button"
              onClick={() => setQuickOpen((v) => !v)}
              title="切换主题与导航栏位置"
              className="kt-btn-secondary btn-tactile inline-flex items-center gap-1 px-2.5 py-1 text-[11.5px] font-medium cursor-pointer"
            >
              <Palette className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">外观</span>
            </button>
          </div>
        </div>
        {renderQuickPopover()}
      </aside>
    )
  }

  return (
    <aside
      className={`kt-sidebar relative shrink-0 ${positionClasses} ${widthClass} flex flex-col justify-between transition-[width] duration-200 ease-[var(--ease-out)]`}
    >
      <div>
        <div
          className={`h-14 px-3 flex items-center border-b border-[var(--border-default)] ${
            isCollapsed ? 'justify-center' : 'justify-between gap-2'
          }`}
        >
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="h-7 w-7 rounded-[var(--radius-control)] bg-[var(--accent-primary)] text-[var(--accent-primary-fg)] flex items-center justify-center shrink-0">
              <ShieldCheck className="h-4 w-4" />
            </div>
            {!isCollapsed && (
              <span className="font-semibold text-[15px] tracking-tight text-[var(--text-primary)] truncate">
                KARDS Tools <small className="text-[11px] text-[var(--accent-primary)]">v2.0</small>
              </span>
            )}
          </div>
          <button className="md:hidden text-xs" onClick={()=>setMachineOpen(!machineOpen)}>{machineOpen?'收起':'本机账号'}</button>
          {!isCollapsed && (
            <button
              type="button"
              onClick={() => setTheme((prev) => ({ ...prev, navCollapsed: true }))}
              title="折叠侧边栏"
              className="hidden md:inline-flex rounded-[var(--radius-control)] p-1 text-[var(--text-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <PanelLeftClose className="h-4 w-4" />
            </button>
          )}
        </div>

        {isCollapsed && (
          <div className="hidden md:flex justify-center py-2 border-b border-[var(--border-default)]">
            <button
              type="button"
              onClick={() => setTheme((prev) => ({ ...prev, navCollapsed: false }))}
              title="展开侧边栏"
              className="rounded-[var(--radius-control)] p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <PanelLeftOpen className="h-4 w-4" />
            </button>
          </div>
        )}

        {!isCollapsed && (
          <div className={(machineOpen?"":"hidden md:block ")+ "px-3 py-3 border-b border-[var(--border-default)]"}>
            <div className="kt-surface p-3 space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-[var(--text-muted)]">本机激活账号</span>
                <span
                  className={`inline-flex items-center gap-1 text-[11px] font-medium ${
                    running ? 'text-[var(--status-success-fg)]' : 'text-[var(--text-muted)]'
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      running ? 'bg-emerald-500' : 'bg-[var(--text-muted)] opacity-50'
                    }`}
                  />
                  {running ? '游戏中' : '未运行'}
                </span>
              </div>

              <div className="text-sm font-semibold text-[var(--text-primary)] truncate">
                {status?.registry.hasCredentials
                  ? matchedAlias ?? '未入库账号'
                  : '未检测到凭证'}
              </div>

              <div className="flex items-center gap-1.5 pt-0.5">
                {running ? (
                  <button
                    type="button"
                    onClick={onStopGame}
                    className="kt-badge-danger btn-tactile flex-1 inline-flex items-center justify-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1.5 text-xs font-medium cursor-pointer"
                  >
                    <Square className="h-3 w-3 fill-current" />
                    关闭游戏
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={onLaunchGame}
                    disabled={!hasGameExe}
                    title={hasGameExe ? '启动 KARDS 客户端' : '请先在设置中配置游戏路径'}
                    className="kt-btn-secondary btn-tactile flex-1 inline-flex items-center justify-center gap-1.5 disabled:opacity-45 px-2.5 py-1.5 text-xs font-medium cursor-pointer"
                  >
                    <Play className="h-3 w-3 fill-current" />
                    启动游戏
                  </button>
                )}
              </div>
            </div>
          </div>
        )}

        <nav className="p-2.5 flex md:flex-col gap-1 overflow-x-auto">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon
            const active = activeTab === item.key
            return (
              <button
                key={item.key}
                type="button"
                title={isCollapsed ? item.label : undefined}
                onClick={() => onSelectTab(item.key)}
                className={`btn-tactile relative flex items-center gap-2.5 px-3 py-2 rounded-[var(--radius-control)] text-sm font-medium whitespace-nowrap cursor-pointer border ${
                  isCollapsed ? 'md:justify-center md:px-0' : ''
                } ${
                  active
                    ? 'bg-[var(--accent-primary)] text-[var(--accent-primary-fg)] border-transparent shadow-2xs'
                    : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] border-transparent'
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" />
                {!isCollapsed && <span className="flex-1 text-left">{item.label}</span>}
                {item.key === 'history' && runningTasksCount > 0 && (
                  <span
                    className={`rounded-full bg-blue-500 text-white px-1.5 py-0.5 text-[10px] font-semibold tabular-nums leading-none ${
                      isCollapsed ? 'md:absolute md:top-1 md:right-1' : ''
                    }`}
                  >
                    {runningTasksCount}
                  </span>
                )}
                {item.key === 'afk' && afkRunningCount > 0 && (
                  <span
                    className={`rounded-full bg-emerald-500 text-white px-1.5 py-0.5 text-[10px] font-semibold tabular-nums leading-none ${
                      isCollapsed ? 'md:absolute md:top-1 md:right-1' : ''
                    }`}
                  >
                    {afkRunningCount}
                  </span>
                )}
              </button>
            )
          })}
        </nav>
        {!isCollapsed&&desk.groups.length>0&&<div className="desk sidegroups hidden md:block px-4 py-3"><small>筛选账号分组 · 可多选</small><Groups value={desk.folders} change={folders=>{desk.setFolders(folders);onSelectTab('accounts')}}/></div>}
      </div>

      <div className="hidden md:flex items-center justify-between gap-2 px-3 py-2.5 border-t border-[var(--border-default)] text-xs text-[var(--text-muted)]">
        {!isCollapsed && (
          <span className="inline-flex items-center gap-1.5 truncate">
            <span
              className={`h-2 w-2 shrink-0 rounded-full ${
                apiOnline === true
                  ? 'bg-emerald-500'
                  : apiOnline === false
                    ? 'bg-rose-500'
                    : 'bg-[var(--text-muted)] animate-pulse'
              }`}
            />
            <span className="truncate">
              {apiOnline === true ? 'API 在线' : apiOnline === false ? 'API 不可达' : '检测中'}
            </span>
            <span className="tabular-nums opacity-75">· {status?.accountCount ?? 0}</span>
          </span>
        )}
        <button
          type="button"
          onClick={() => setQuickOpen((v) => !v)}
          title="切换主题与导航栏位置"
          className={`kt-btn-secondary btn-tactile inline-flex items-center gap-1 px-2 py-1 text-[11.5px] font-medium cursor-pointer ${
            isCollapsed ? 'mx-auto' : ''
          }`}
        >
          <Palette className="h-3.5 w-3.5" />
          {!isCollapsed && <span>外观</span>}
        </button>
      </div>
      {renderQuickPopover()}
    </aside>
  )
}
