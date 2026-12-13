import { ask } from './components/DeskDialogs'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Toaster, toast } from 'sonner'
import { Workspace, useWorkspace, Plans, Codes } from './components/Console'
import { api } from './api'
import { AccountsView } from './components/AccountsView'
import { AddAccountModal } from './components/AddAccountModal'
import { AfkDashboardView } from './components/AfkDashboardView'
import { BackupsMigrationView } from './components/BackupsMigrationView'
import { BatchCreateModal } from './components/BatchCreateModal'
import { CurrentAccountView } from './components/CurrentAccountView'
import { EditAccountModal } from './components/EditAccountModal'
import { HistoryView } from './components/HistoryView'
import { LinkEmailModal } from './components/LinkEmailModal'
import { ScriptsView } from './components/ScriptsView'
import { SettingsView } from './components/SettingsView'
import { Sidebar } from './components/Sidebar'
import { StartAfkModal } from './components/StartAfkModal'
import { BatchStartAfkModal } from './components/BatchStartAfkModal'
import { useTheme } from './theme/ThemeContext'
import type {
  AfkDashboard,
  AppSettings,
  BatchCreateItem,
  CurrentOverview,
  MachineStatus,
  NationFaction,
  NavTab,
  OperationTask,
  PublicAccount,
  PublicBackup,
} from './types'

export default function App() {
  const { theme } = useTheme()
  const [activeTab, setActiveTab] = useState<NavTab>('accounts')
  const [status, setStatus] = useState<MachineStatus | null>(null)
  const [overview, setOverview] = useState<CurrentOverview | null>(null)
  const [overviewLoading, setOverviewLoading] = useState(true)
  const [accounts, setAccounts] = useState<PublicAccount[]>([])
  const desk = useWorkspace(accounts, setActiveTab)
  const [backups, setBackups] = useState<PublicBackup[]>([])
  const [settings, setSettings] = useState<AppSettings | null>(null)
  const [apiOnline, setApiOnline] = useState<boolean | null>(null)

  const [refreshingAll, setRefreshingAll] = useState(false)
  const [busyAccountMap, setBusyAccountMap] = useState<Record<string, string>>({})

  const [addOpen, setAddOpen] = useState(false)
  const [batchCreateOpen, setBatchCreateOpen] = useState(false)
  const [batchItems, setBatchItems] = useState<BatchCreateItem[]>([])
  const [tasks, setTasks] = useState<OperationTask[]>([])
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null)
  const [afkDashboard, setAfkDashboard] = useState<AfkDashboard>({
    runningCount: 0,
    workers: [],
    matches: [],
  })
  const [editingAccount, setEditingAccount] = useState<PublicAccount | null>(null)
  const [linkingAccount, setLinkingAccount] = useState<PublicAccount | null>(null)
  const [afkPickingAccount, setAfkPickingAccount] = useState<PublicAccount | null>(null)
  const [batchScope, scope] = useState<string[] | null>(null)
  const [batchAfkOpen, setBatchAfkOpen] = useState(false)
  const prevTaskStatusesRef = useRef<Record<string, OperationTask['status']>>({})

  const loadCore = useCallback(async () => {
    try {
      const [statusRes, accountsRes, backupsRes, settingsRes] = await Promise.all([
        api.getStatus(),
        api.listAccounts(),
        api.listBackups(),
        api.getSettings(),
      ])
      setStatus(statusRes)
      setAccounts(accountsRes.accounts)
      setBackups(backupsRes.backups)
      setSettings(settingsRes.settings)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '加载本地状态失败')
    }
  }, [])

  const loadOverview = useCallback(async (forceRefresh = false) => {
    setOverviewLoading(true)
    try {
      const res = await api.getCurrentOverview(forceRefresh)
      setOverview(res)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '加载当前账号工作台失败')
    } finally {
      setOverviewLoading(false)
    }
  }, [])

  useEffect(() => {
    if (activeTab === 'current') void loadOverview(false)
  }, [activeTab, loadOverview])
  useEffect(() => {
    if (activeTab !== 'history') return
    const update = () =>
      void api
        .listTasks()
        .then((r) => setTasks(r.tasks))
        .catch(() => {})
    update()
    const t = setInterval(update, 5000)
    return () => clearInterval(t)
  }, [activeTab])
  const showTaskToast = useCallback((task: OperationTask) => {
    const isRunning = task.status === 'running'
    const barColor =
      task.status === 'error'
        ? 'bg-rose-500'
        : task.status === 'done'
          ? 'bg-emerald-500'
          : task.status === 'partial'
            ? 'bg-amber-500'
            : 'bg-blue-600'

    toast.custom(
      (t) => (
        <div className="w-80 rounded-xl border border-[#E5E7EB] bg-white p-3.5 shadow-lg space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-semibold text-[#111827] truncate">{task.title}</span>
            <span className="text-xs font-mono tabular-nums text-[#4B5563] shrink-0">{task.percent}%</span>
          </div>
          <div className="h-1.5 w-full rounded-full bg-[#F3F4F6] overflow-hidden">
            <div
              className={`h-full rounded-full ${barColor}`}
              style={{
                width: `${task.percent}%`,
                transition: 'width 220ms var(--ease-out)',
              }}
            />
          </div>
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] text-[#6B7280] truncate">{task.currentText}</span>
            {!isRunning && (
              <button
                type="button"
                onClick={() => {
                  setSelectedTaskId(task.id)
                  setActiveTab('history')
                  toast.dismiss(t)
                }}
                className="text-[11px] font-medium text-blue-600 hover:underline shrink-0 cursor-pointer"
              >
                查看结果
              </button>
            )}
          </div>
        </div>
      ),
      {
        id: `op-task-${task.id}`,
        duration: isRunning ? Infinity : 6000,
      },
    )
  }, [])

  const handleTaskStarted = useCallback(
    (task: OperationTask) => {
      prevTaskStatusesRef.current[task.id] = task.status
      setTasks((prev) => [task, ...prev.filter((t) => t.id !== task.id)])
      setSelectedTaskId(task.id)
      showTaskToast(task)
    },
    [showTaskToast],
  )

  useEffect(() => {
    void loadCore()
    api
      .getBatchCreateStatus()
      .then((res) => setBatchItems(res.items))
      .catch(() => {})
    api
      .listTasks()
      .then((res) => {
        setTasks(res.tasks)
        for (const t of res.tasks) {
          prevTaskStatusesRef.current[t.id] = t.status
        }
      })
      .catch(() => {})
    api
      .getAfkDashboard()
      .then((res) => setAfkDashboard(res))
      .catch(() => {})
    api
      .getServerConfig()
      .then(() => setApiOnline(true))
      .catch(() => setApiOnline(false))
  }, [loadCore, loadOverview])

  useEffect(() => {
    if (afkDashboard.runningCount === 0) return
    const timer = setInterval(() => {
      api
        .getAfkDashboard()
        .then((res) => setAfkDashboard(res))
        .catch(() => {})
    }, 1000)
    return () => clearInterval(timer)
  }, [afkDashboard.runningCount])

  const runningTasksCount = tasks.filter((t) => t.status === 'running').length

  useEffect(() => {
    if (runningTasksCount === 0) return
    const timer = setInterval(() => {
      api
        .listTasks()
        .then((res) => {
          setTasks(res.tasks)
          let anyJustFinished = false
          for (const task of res.tasks) {
            const prevStatus = prevTaskStatusesRef.current[task.id]
            if (task.status === 'running' || prevStatus === 'running') {
              showTaskToast(task)
            }
            if (prevStatus === 'running' && task.status !== 'running') {
              anyJustFinished = true
            }
            prevTaskStatusesRef.current[task.id] = task.status
          }
          if (anyJustFinished) {
            void loadCore()
            if (activeTab === 'current') void loadOverview(true)
          }
        })
        .catch(() => {})
    }, 700)
    return () => clearInterval(timer)
  }, [runningTasksCount, showTaskToast, loadCore, loadOverview, activeTab])

  const hasActiveBatch = batchItems.some((i) => i.status === 'queued' || i.status === 'running')
  const doneBatchCount = batchItems.filter((i) => i.status === 'done').length

  useEffect(() => {
    if (!hasActiveBatch) return
    const timer = setInterval(() => {
      api
        .getBatchCreateStatus()
        .then((res) => setBatchItems(res.items))
        .catch(() => {})
    }, 850)
    return () => clearInterval(timer)
  }, [hasActiveBatch])

  useEffect(() => {
    if (doneBatchCount > 0) {
      void desk.reload()
      void loadCore()
    }
  }, [doneBatchCount, loadCore, desk.reload])

  const handleLaunchGame = async () => {
    try {
      const res = await api.launchProcess()
      toast.success(`已启动 KARDS 客户端 (PID: ${res.pid})`)
      setTimeout(() => void loadCore(), 1200)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '启动游戏失败')
    }
  }

  const handleStopGame = async () => {
    try {
      const res = await api.stopProcess()
      await loadCore()
      toast.info(res.stopped > 0 ? `已关闭 ${res.stopped} 个 KARDS 进程` : '未检测到运行中的游戏进程')
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '关闭游戏失败')
    }
  }

  const handleRestartGame = async () => {
    try {
      await api.stopProcess()
      await new Promise((r) => setTimeout(r, 500))
      const res = await api.launchProcess()
      toast.success(`已重启 KARDS 客户端 (PID: ${res.pid})`)
      setTimeout(() => void loadCore(), 1200)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '重启游戏失败，请检查设置中的游戏路径')
    }
  }

  const handleImportCurrent = async () => {
    try {
      const res = await api.importCurrent({ verify: true })
      await Promise.all([loadCore(), loadOverview(false)])
      if (res.warning) {
        toast.warning(`已导入「${res.account.alias}」(${res.warning})`)
      } else {
        toast.success(
          res.updated ? `已同步「${res.account.alias}」` : `已保存「${res.account.alias}」到账号库`,
        )
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '导入失败')
    }
  }

  const handleSwitchAccount = async (account: PublicAccount, restartGame: boolean) => {
    if (!restartGame && status?.process.running) {
      const ok = await ask(
        '切换本机账号',
        `KARDS 正在运行中！仅写入注册表建议先关闭游戏。\n仍要继续切换至「${account.alias}」吗？`,
        '继续切换',
      )
      if (!ok) return
    }

    setBusyAccountMap((prev) => ({ ...prev, [account.id]: 'switch' }))
    try {
      const res = await api.switchAccount(account.id, restartGame)
      await Promise.all([loadCore(), loadOverview(true)])
      if (res.warning) {
        toast.warning(`已换号为「${account.alias}」，但重启游戏提示：${res.warning}`)
      } else if (res.launchedPid) {
        toast.success(`已切换至「${account.alias}」并启动 KARDS (PID: ${res.launchedPid})`)
      } else {
        toast.success(`已切换至「${account.alias}」，重启游戏客户端生效`)
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '切换失败')
    } finally {
      setBusyAccountMap((prev) => {
        const next = { ...prev }
        delete next[account.id]
        return next
      })
    }
  }

  const handleRefreshAccount = async (account: PublicAccount) => {
    setBusyAccountMap((prev) => ({ ...prev, [account.id]: 'refresh' }))
    try {
      await api.refreshAccount(account.id)
      await loadCore()
      toast.success(`已刷新「${account.alias}」`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '刷新失败')
    } finally {
      setBusyAccountMap((prev) => {
        const next = { ...prev }
        delete next[account.id]
        return next
      })
    }
  }

  const handleRefreshAll = async () => {
    setRefreshingAll(true)
    try {
      const res = await api.refreshAll()
      handleTaskStarted(res.task)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '启动全部刷新失败')
    } finally {
      setRefreshingAll(false)
    }
  }

  const handleDeleteAccount = async (account: PublicAccount) => {
    if (!(await ask('移除账号', `确定从账号库移除「${account.alias}」吗？`, '确认移除'))) return
    try {
      await api.deleteAccount(account.id)
      await loadCore()
      toast.info(`已移除「${account.alias}」`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '删除失败')
    }
  }

  const activeIds = new Set(
    afkDashboard.workers
      .filter((w) => w.status === 'running' || w.status === 'stopping')
      .map((w) => w.accountId),
  )
  const scopeIds = batchScope ? new Set(batchScope) : null
  const isHorizontalNav = theme.navPosition === 'top' || theme.navPosition === 'bottom'

  return (
    <Workspace.Provider value={desk}>
      <div
        className={`relative min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)] flex ${
          isHorizontalNav ? 'flex-col' : 'flex-col md:flex-row'
        }`}
      >
        {theme.bgImage && (
          <div className="pointer-events-none fixed inset-0 z-0 overflow-hidden">
            <div
              className="absolute -inset-6 bg-cover bg-center"
              style={{
                backgroundImage: `url("${theme.bgImage}")`,
                filter: `blur(var(--bg-blur))`,
              }}
            />
            <div className="absolute inset-0" style={{ backgroundColor: 'var(--bg-scrim)' }} />
          </div>
        )}

        <Sidebar
          activeTab={activeTab}
          onSelectTab={setActiveTab}
          status={status}
          apiOnline={apiOnline}
          hasGameExe={Boolean(settings?.gameExePath)}
          runningTasksCount={runningTasksCount}
          afkRunningCount={afkDashboard.runningCount}
          onLaunchGame={() => void handleLaunchGame()}
          onStopGame={() => void handleStopGame()}
        />

        <main className="kt-canvas-bg kt-main-pad relative z-10 flex-1 min-w-0 max-w-7xl w-full mx-auto">
          {desk.error && <p role="alert">控制台连接失败，请重启新版服务。{desk.error}</p>}
          {activeTab === 'plans' && <Plans workers={afkDashboard.workers} />}
          {activeTab === 'codes' && <Codes />}
          {activeTab === 'current' && (
            <CurrentAccountView
              overview={overview}
              loading={overviewLoading}
              onRefresh={async (force = false) => {
                await Promise.all([loadCore(), loadOverview(force)])
              }}
              onSaveCurrentToVault={handleImportCurrent}
              onRestartGame={handleRestartGame}
              onOpenSwitcher={() => setActiveTab('accounts')}
              onTaskStarted={handleTaskStarted}
            />
          )}

          {activeTab === 'scripts' && <ScriptsView accounts={accounts} onTaskStarted={handleTaskStarted} />}

          <div hidden={activeTab !== 'accounts'}>
            <AccountsView
              task={handleTaskStarted}
              start={() => {
                scope(desk.selected)
                setBatchAfkOpen(true)
              }}
              reload={async () => {
                await Promise.all([loadCore(), desk.reload()])
                setAfkDashboard(await api.getAfkDashboard())
              }}
              accounts={accounts}
              hasCurrentRegistry={Boolean(status?.registry.hasCredentials)}
              refreshingAll={refreshingAll}
              busyAccountMap={busyAccountMap}
              batchItems={batchItems}
              afkWorkers={afkDashboard.workers}
              onOpenAdd={() => setAddOpen(true)}
              onOpenBatchCreate={() => setBatchCreateOpen(true)}
              onClearBatchItems={() => {
                void api
                  .clearBatchCreate()
                  .then(() =>
                    setBatchItems((prev) =>
                      prev.filter((i) => i.status === 'queued' || i.status === 'running'),
                    ),
                  )
              }}
              onImportCurrent={() => void handleImportCurrent()}
              onRefreshAll={() => void handleRefreshAll()}
              onSwitch={(acc, restart) => void handleSwitchAccount(acc, restart)}
              onToggleAfk={(acc, isRunning) => {
                if (!isRunning) {
                  setAfkPickingAccount(acc)
                  return
                }
                void api
                  .stopAfk(acc.id)
                  .then(async () => {
                    const dash = await api.getAfkDashboard()
                    setAfkDashboard(dash)
                    toast.success(`已请求停止「${acc.alias}」挂机`)
                  })
                  .catch((err) => {
                    toast.error(err instanceof Error ? err.message : '操作失败')
                  })
              }}
              onRefresh={(acc) => void handleRefreshAccount(acc)}
              onLinkEmail={(acc) => setLinkingAccount(acc)}
              onEdit={(acc) => setEditingAccount(acc)}
              onDelete={(acc) => void handleDeleteAccount(acc)}
            />
          </div>

          {activeTab === 'afk' && (
            <AfkDashboardView
              dashboard={afkDashboard}
              accounts={accounts}
              onStartAccount={(acc) => setAfkPickingAccount(acc)}
              onOpenBatchStart={() => {
                scope(null)
                setBatchAfkOpen(true)
              }}
              onStopAccount={(accountId) => {
                void api.stopAfk(accountId).then(async () => {
                  setAfkDashboard(await api.getAfkDashboard())
                  toast.info('已请求停止挂机')
                })
              }}
              onStopAll={() => {
                void api.stopAllAfk().then(async (res) => {
                  setAfkDashboard(await api.getAfkDashboard())
                  toast.info(`已请求停止 ${res.stopped} 个挂机线程`)
                })
              }}
              onClearMatches={() => {
                void api.clearAfkMatches().then(async () => {
                  setAfkDashboard(await api.getAfkDashboard())
                  toast.info('已清空对局记录')
                })
              }}
              onRefreshAccountResources={async (accountId) => {
                try {
                  const res = await api.refreshAfkAccountResources(accountId)
                  setAccounts((prev) => prev.map((a) => (a.id === res.account.id ? res.account : a)))
                  toast.success(`${res.account.alias} 资源已刷新`)
                } catch (err) {
                  toast.error(err instanceof Error ? err.message : '刷新资源失败')
                }
              }}
            />
          )}

          {activeTab === 'history' && (
            <HistoryView
              tasks={tasks}
              selectedTaskId={selectedTaskId}
              onSelectTask={setSelectedTaskId}
              onClearHistory={async () => {
                await api.clearTasks()
                setTasks((prev) => prev.filter((t) => t.status === 'running'))
                toast.info('已清空历史记录')
              }}
            />
          )}

          {activeTab === 'backups' && (
            <BackupsMigrationView
              backups={backups}
              onRefreshBackups={async () => {
                const res = await api.listBackups()
                setBackups(res.backups)
              }}
              onRefreshAll={async () => {
                await Promise.all([loadCore(), loadOverview(true)])
              }}
            />
          )}

          {activeTab === 'settings' && (
            <SettingsView
              settings={settings}
              onSave={async (payload) => {
                const res = await api.updateSettings(payload)
                setSettings(res.settings)
                toast.success('设置已保存')
              }}
            />
          )}
        </main>

        <AddAccountModal
          open={addOpen}
          hasCurrentRegistry={Boolean(status?.registry.hasCredentials)}
          onClose={() => setAddOpen(false)}
          onImportCurrent={async (payload) => {
            const res = await api.importCurrent(payload)
            await Promise.all([loadCore(), loadOverview(false)])
            toast.success(`已导入「${res.account.alias}」`)
          }}
          onCreateManual={async (payload) => {
            const res = await api.createAccount(payload)
            await loadCore()
            toast.success(`已添加「${res.account.alias}」`)
          }}
          onGenerateNew={async (payload) => {
            const res = await api.generateAccount(payload)
            await loadCore()
            desk.setFolders([])
            await desk.reload()
            if (res.warning) toast.warning(res.warning)
            toast.success(`已生成「${res.account.alias}」`)
          }}
        />

        <EditAccountModal
          account={editingAccount}
          onClose={() => setEditingAccount(null)}
          onSave={async (id, payload) => {
            const res = await api.updateAccount(id, payload)
            await loadCore()
            toast.success(`已更新「${res.account.alias}」`)
          }}
        />

        <LinkEmailModal
          account={linkingAccount}
          onClose={() => setLinkingAccount(null)}
          onSubmit={async (id, payload) => {
            const res = await api.linkEmail(id, payload)
            await Promise.all([loadCore(), loadOverview(true)])
            toast.success(`邮箱操作成功 (${res.resultText})`)
          }}
        />

        <BatchCreateModal
          open={batchCreateOpen}
          onClose={() => setBatchCreateOpen(false)}
          onStart={async (payload) => {
            const res = await api.startBatchCreate(payload)
            setBatchItems((prev) => [...res.items, ...prev])
            toast.success(`已启动 ${res.items.length} 个并发线程创建账号`)
          }}
        />

        <StartAfkModal
          account={afkPickingAccount}
          onClose={() => setAfkPickingAccount(null)}
          onConfirm={async (
            accountId: string,
            faction: NationFaction,
            minutes: number,
            finishMatch: boolean,
          ) => {
            await api.startAfk(accountId, faction, minutes, finishMatch)
            const dash = await api.getAfkDashboard()
            setAfkDashboard(dash)
            toast.success(`已启动人机挂机`)
          }}
        />

        <BatchStartAfkModal
          open={batchAfkOpen}
          idleAccounts={
            batchAfkOpen
              ? accounts.filter((a) => (!scopeIds || scopeIds.has(a.id)) && !activeIds.has(a.id))
              : []
          }
          onClose={() => setBatchAfkOpen(false)}
          onConfirm={async (
            accountIds: string[],
            faction: NationFaction,
            minutes: number,
            finishMatch: boolean,
          ) => {
            const res = await api.batchStartAfk(accountIds, faction, minutes, finishMatch)
            const dash = await api.getAfkDashboard()
            setAfkDashboard(dash)
            if (res.errors.length)
              toast.warning(`跳过 ${res.errors.length} 个账号 · ${res.errors[0].error}`)
            toast.success(`已批量启动 ${res.count} 个账号挂机`)
          }}
        />

        <Toaster position="bottom-right" richColors theme={theme.mode} />
      </div>
    </Workspace.Provider>
  )
}
