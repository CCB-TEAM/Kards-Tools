import { useState } from 'react'
import {
  Check,
  Copy,
  Download,
  Gift,
  Layers,
  ListChecks,
  PackageOpen,
  RefreshCw,
  RotateCw,
  ShoppingBag,
  Sparkles
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import { PERMANENT_REDEEM_CODES } from '../constants'
import type { CurrentOverview, NationLevels, OperationTask } from '../types'

interface CurrentAccountViewProps {
  overview: CurrentOverview | null
  loading: boolean
  onRefresh: (force?: boolean) => Promise<void>
  onSaveCurrentToVault: () => Promise<void>
  onRestartGame: () => Promise<void>
  onOpenSwitcher: () => void
  onTaskStarted: (task: OperationTask) => void
}

type SubTab = 'overview' | 'missions' | 'store' | 'packs'

const NATIONS: Array<{ key: keyof NationLevels; label: string; apiName: string }> = [
  { key: 'britain', label: '英国', apiName: 'Britain' },
  { key: 'germany', label: '德国', apiName: 'Germany' },
  { key: 'japan', label: '日本', apiName: 'Japan' },
  { key: 'soviet', label: '苏联', apiName: 'Soviet' },
  { key: 'usa', label: '美国', apiName: 'USA' }
]

const STAT_LABELS: Record<string, string> = {
  total_wins: '累计胜场',
  total_lost: '累计败场',
  top_oc_pos: 'OC 最高排名',
  highest_rank: '历史最高段位',
  top_streak: '历史最高连胜',
  current_winning_streak_battle: '当前连胜'
}

export function CurrentAccountView({
  overview,
  loading,
  onRefresh,
  onSaveCurrentToVault,
  onRestartGame,
  onOpenSwitcher,
  onTaskStarted
}: CurrentAccountViewProps) {
  const [subTab, setSubTab] = useState<SubTab>('overview')
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [redeemCodeInput, setRedeemCodeInput] = useState('')
  const [redeemResult, setRedeemResult] = useState<unknown>(null)
  const [openedCards, setOpenedCards] = useState<
    Array<{ card_name: string; is_gold_card: boolean; new_card: boolean }>
  >([])
  const [copiedDeckId, setCopiedDeckId] = useState<number | null>(null)

  if (loading && !overview) {
    return (
      <div className="space-y-6 animate-pulse">
        <div className="h-14 bg-[var(--bg-surface)] border border-[var(--border-default)] rounded-xl" />
        <div className="h-24 bg-[var(--bg-surface)] border border-[var(--border-default)] rounded-xl" />
        <div className="h-64 bg-[var(--bg-surface)] border border-[var(--border-default)] rounded-xl" />
      </div>
    )
  }

  if (!overview || !overview.hasCredentials || !overview.profile) {
    return (
      <div className="rounded-2xl border border-[var(--border-default)] bg-[var(--bg-surface)] p-10 text-center space-y-3">
        <h2 className="text-lg font-semibold text-[var(--text-primary)]">本机未检测到激活的 KARDS 账号</h2>
        <p className="text-sm text-[var(--text-muted)] max-w-md mx-auto">
          注册表 <code className="font-mono text-xs bg-[var(--bg-subtle)] px-1.5 py-0.5 rounded">HKCU\SOFTWARE\Kards</code>{' '}
          暂无有效凭证。你可以先启动一次 KARDS 客户端，或在「多账号与换号」中切换一个已保存的账号。
        </p>
        <div className="pt-2">
          <button
            type="button"
            onClick={onOpenSwitcher}
            className="btn-tactile rounded-lg bg-[var(--accent-primary)] hover:brightness-110 text-white px-4 py-2 text-sm font-medium cursor-pointer"
          >
            前往多账号管理
          </button>
        </div>
      </div>
    )
  }

  const { profile, stats, missions, packs, decks, freeOffers, claimableNations } = overview
  const callsign =
    profile.playerName === '<anon>'
      ? '匿名新号 (<anon>)'
      : profile.playerTag > 0
        ? `${profile.playerName}#${profile.playerTag}`
        : profile.playerName
  const boundEmail = profile.linkerAccount || profile.email
  const claimableFreeOffers = freeOffers.filter((o) => o.claimable)
  const pendingMissions = missions.filter((m) => !m.completed_date && !m.canceled)

  const runAction = async (key: string, fn: () => Promise<void>) => {
    setBusyKey(key)
    try {
      await fn()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '操作失败')
    } finally {
      setBusyKey(null)
    }
  }

  const handleClaimCrate = () =>
    runAction('crate', async () => {
      await api.claimCrate()
      toast.success('军需箱奖励已领取')
      await onRefresh(true)
    })

  const handleClaimNation = (faction: string, level: number) =>
    runAction(`nation-${faction}-${level}`, async () => {
      await api.claimNationReward(faction, level)
      toast.success(`已领取 ${faction} Lv.${level} 奖励`)
      await onRefresh(true)
    })

  const handleFinishMission = (missionId: number, counter: number) =>
    runAction(`mission-${missionId}`, async () => {
      await api.finishMission(missionId, counter)
      toast.success('任务奖励已领取')
      await onRefresh(true)
    })

  const handleClaimAllStoreFree = () =>
    runAction('store-all', async () => {
      const res = await api.claimStoreFree()
      toast.success(res.claimed > 0 ? `已领取 ${res.claimed} 项商店免费内容` : '暂无可领免费内容')
      await onRefresh(true)
    })

  const handleClaimSingleStoreFree = (offerId: number, groupId: number | null, group: number | null) =>
    runAction(`store-${offerId}`, async () => {
      await api.claimStoreFree({ offerId, groupId, group })
      toast.success('已领取该免费商品')
      await onRefresh(true)
    })

  const handleOpenPack = (packId: number) =>
    runAction(`pack-${packId}`, async () => {
      const res = await api.openPack(packId)
      setOpenedCards(res.cards ?? [])
      toast.success(`开包完成${res.total_dust ? `，分解获得 ${res.total_dust} 粉尘` : ''}`)
      await onRefresh(true)
    })

  const handleOpenAllPacks = () =>
    runAction('pack-all', async () => {
      const res = await api.openAllPacks()
      toast.success(`已开启 ${res.openedCount} 个卡包，累计分解 ${res.totalDust} 粉尘`)
      await onRefresh(true)
    })

  const handleRedeem = (e: React.FormEvent) => {
    e.preventDefault()
    if (!redeemCodeInput.trim()) return
    void runAction('redeem', async () => {
      const res = await api.redeemCurrent(redeemCodeInput.trim())
      setRedeemResult(res)
      if (res.status === 'redeemCodeClaimed') {
        toast.success('兑换码领取成功')
        await onRefresh(true)
      } else if (res.status === 'redeemCodeAlreadyClaimed') {
        toast.warning('该兑换码已被领取过')
      } else {
        toast.error(`兑换结果: ${res.status}`)
      }
    })
  }

  const handleRedeemPermanent = () =>
    runAction('redeem-permanent', async () => {
      const res = await api.runBuiltinRedeemBatch([...PERMANENT_REDEEM_CODES])
      onTaskStarted(res.task)
    })

  const handleCopyDeck = async (id: number, code: string) => {
    await navigator.clipboard.writeText(code)
    setCopiedDeckId(id)
    toast.success('卡组代码已复制')
    setTimeout(() => setCopiedDeckId(null), 1500)
  }

  const handleSkipTutorials = () =>
    runAction('skip-tutorials', async () => {
      const res = await api.skipAllTutorialsCurrent()
      if (res.failedFactions.length > 0) {
        toast.warning(
          `已跳过 ${res.skippedFactions.length} 个国家教程，失败 ${res.failedFactions.length} 个`
        )
      } else {
        toast.success(`已完成全部 ${res.skippedFactions.length} 国新手教程`)
      }
      await onRefresh(true)
    })

  const pendingTutorialNations = NATIONS.filter((n) => profile.nations[n.key] < 7)
  const completedTutorialCount = NATIONS.length - pendingTutorialNations.length
  const loginReward = profile.newPlayerLoginReward

  const handleClaimLoginReward = () =>
    runAction('login-reward', async () => {
      const res = await api.claimLoginRewardCurrent()
      toast.success(`已领取新手 8 天登录奖励（第 ${res.day ?? (loginReward?.day ?? 0) + 1} 天）`)
      await onRefresh(true)
    })

  const hasTodos =
    claimableFreeOffers.length > 0 ||
    profile.claimableCrateLevel > 0 ||
    claimableNations.length > 0 ||
    packs.length > 0 ||
    pendingTutorialNations.length > 0 ||
    Boolean(loginReward?.claimable)

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-2xl font-semibold tracking-tight text-[var(--text-primary)]">
              {overview.matchedAccountAlias ? `${overview.matchedAccountAlias} · ${callsign}` : callsign}
            </h1>
            {profile.isOfficer && (
              <span className="rounded-full bg-amber-50 border border-amber-200 px-2.5 py-0.5 text-xs font-medium text-amber-800">
                军官俱乐部
              </span>
            )}
            {!overview.matchedAccountId && (
              <button
                type="button"
                onClick={() => void onSaveCurrentToVault()}
                className="btn-tactile inline-flex items-center gap-1 rounded-full bg-blue-50 border border-blue-200 hover:bg-blue-100 px-2.5 py-0.5 text-xs font-medium text-blue-700 cursor-pointer"
              >
                <Download className="h-3 w-3" />
                保存到账号库
              </button>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--text-muted)]">
            <span>PID: {profile.playerId}</span>
            <span>{boundEmail ? `绑定邮箱: ${boundEmail}` : '未绑定邮箱'}</span>
            <span>第 {profile.seasonId} 赛季 · {profile.seasonWins} 胜</span>
            <span>新手教程: {completedTutorialCount}/5 国已通关 (Lv.≥7)</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void onRefresh(true)}
            disabled={loading}
            className="btn-tactile inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)] disabled:opacity-50 px-3 py-1.5 text-sm font-medium text-[var(--text-primary)] cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 text-[var(--text-muted)] ${loading ? 'animate-spin' : ''}`} />
            刷新数据
          </button>
          <button
            type="button"
            onClick={() => void onRestartGame()}
            className="btn-tactile inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)] px-3 py-1.5 text-sm font-medium text-[var(--text-primary)] cursor-pointer"
          >
            <RotateCw className="h-3.5 w-3.5 text-[var(--text-muted)]" />
            重启游戏
          </button>
          <button
            type="button"
            onClick={onOpenSwitcher}
            className="btn-tactile inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent-primary)] hover:brightness-110 text-white px-3.5 py-1.5 text-sm font-medium cursor-pointer"
          >
            切换账号
          </button>
        </div>
      </div>

      {/* Horizontal Metric Strip */}
      <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 divide-y sm:divide-y-0 sm:divide-x divide-[var(--border-default)]">
        {[
          { label: '金币', value: profile.gold.toLocaleString() },
          { label: '钻石', value: profile.diamonds.toLocaleString() },
          { label: '万能牌粉尘', value: profile.dust.toLocaleString() },
          { label: '竞技场门票', value: profile.draftAdmissions.toLocaleString() },
          { label: '天梯星星', value: profile.stars.toLocaleString() },
          { label: '未开卡包', value: packs.length.toLocaleString() }
        ].map((item) => (
          <div key={item.label} className="px-4 py-3.5">
            <div className="text-xs text-[var(--text-muted)]">{item.label}</div>
            <div className="mt-1 text-xl font-semibold text-[var(--text-primary)] tabular-nums">
              {item.value}
            </div>
          </div>
        ))}
      </div>

      {/* Actionable Todo Strip */}
      {hasTodos && (
        <div className="rounded-xl border border-blue-200 bg-blue-50/60 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-sm text-blue-950 font-medium">
            <Sparkles className="h-4 w-4 text-blue-600 shrink-0" />
            <span>检测到可领取或待处理内容：</span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {claimableFreeOffers.length > 0 && (
              <button
                type="button"
                onClick={handleClaimAllStoreFree}
                disabled={busyKey !== null}
                className="btn-tactile rounded-lg bg-[var(--bg-surface)] border border-blue-200 hover:bg-blue-50 px-3 py-1.5 text-xs font-medium text-blue-800 cursor-pointer disabled:opacity-50"
              >
                {busyKey === 'store-all'
                  ? '领取中...'
                  : `领商店免费 (${claimableFreeOffers.length})`}
              </button>
            )}
            {profile.claimableCrateLevel > 0 && (
              <button
                type="button"
                onClick={handleClaimCrate}
                disabled={busyKey !== null}
                className="btn-tactile rounded-lg bg-[var(--bg-surface)] border border-blue-200 hover:bg-blue-50 px-3 py-1.5 text-xs font-medium text-blue-800 cursor-pointer disabled:opacity-50"
              >
                {busyKey === 'crate'
                  ? '领取中...'
                  : `领军需箱 (Lv.${profile.claimableCrateLevel})`}
              </button>
            )}
            {claimableNations.map((n) => (
              <button
                key={n.key}
                type="button"
                onClick={() => handleClaimNation(n.faction, n.nextLevel)}
                disabled={busyKey !== null}
                className="btn-tactile rounded-lg bg-[var(--bg-surface)] border border-blue-200 hover:bg-blue-50 px-3 py-1.5 text-xs font-medium text-blue-800 cursor-pointer disabled:opacity-50"
              >
                领 {n.faction} Lv.{n.nextLevel}
              </button>
            ))}
            {packs.length > 0 && (
              <button
                type="button"
                onClick={() => setSubTab('packs')}
                className="btn-tactile rounded-lg bg-[var(--bg-surface)] border border-blue-200 hover:bg-blue-50 px-3 py-1.5 text-xs font-medium text-blue-800 cursor-pointer"
              >
                开启 {packs.length} 个卡包
              </button>
            )}
            {pendingTutorialNations.length > 0 && (
              <button
                type="button"
                onClick={handleSkipTutorials}
                disabled={busyKey !== null}
                className="btn-tactile rounded-lg bg-[var(--bg-surface)] border border-blue-200 hover:bg-blue-50 px-3 py-1.5 text-xs font-medium text-blue-800 cursor-pointer disabled:opacity-50"
              >
                {busyKey === 'skip-tutorials'
                  ? '处理中...'
                  : `一键跳过新手教程 (剩 ${pendingTutorialNations.length} 国)`}
              </button>
            )}
            {loginReward?.claimable && (
              <button
                type="button"
                onClick={handleClaimLoginReward}
                disabled={busyKey !== null}
                className="btn-tactile rounded-lg bg-[var(--bg-surface)] border border-blue-200 hover:bg-blue-50 px-3 py-1.5 text-xs font-medium text-blue-800 cursor-pointer disabled:opacity-50"
              >
                {busyKey === 'login-reward'
                  ? '领取中...'
                  : `领新手 8 日登录奖励 (第 ${loginReward.day + 1} 天)`}
              </button>
            )}
          </div>
        </div>
      )}

      {/* Sub-navigation */}
      <div className="border-b border-[var(--border-default)] flex items-center gap-6 overflow-x-auto">
        {[
          { key: 'overview' as const, label: '国家进度与生涯', icon: Layers },
          { key: 'missions' as const, label: `每日任务 (${pendingMissions.length})`, icon: ListChecks },
          { key: 'store' as const, label: `商店免费 (${claimableFreeOffers.length}) & 兑换码`, icon: ShoppingBag },
          { key: 'packs' as const, label: `卡包 (${packs.length}) & 卡组 (${decks.length})`, icon: PackageOpen }
        ].map((tab) => {
          const Icon = tab.icon
          const active = subTab === tab.key
          return (
            <button
              key={tab.key}
              type="button"
              onClick={() => setSubTab(tab.key)}
              className={`inline-flex items-center gap-1.5 pb-3 text-sm font-medium border-b-2 whitespace-nowrap transition-colors cursor-pointer ${
                active
                  ? 'border-[var(--accent-primary)] text-[var(--text-primary)]'
                  : 'border-transparent text-[var(--text-muted)] hover:text-[var(--text-primary)]'
              }`}
            >
              <Icon className="h-4 w-4" />
              {tab.label}
            </button>
          )
        })}
      </div>

      {/* Tab Content */}
      {subTab === 'overview' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] overflow-hidden">
            <div className="px-4 py-3 border-b border-[var(--border-default)] flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">主战国等级与奖励</h2>
              <button
                type="button"
                onClick={handleSkipTutorials}
                disabled={busyKey !== null}
                className="btn-tactile rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-subtle)] disabled:opacity-50 px-2.5 py-1 text-xs font-medium text-[var(--text-secondary)] cursor-pointer"
              >
                {busyKey === 'skip-tutorials' ? '处理中...' : '一键完成五国新手教程'}
              </button>
            </div>
            <div className="divide-y divide-[var(--border-default)]">
              {NATIONS.map((n) => {
                const lv = profile.nations[n.key]
                const claimed = profile.nationsClaimed[n.key]
                const xp = profile.nationsXp[n.key]
                const canClaim = lv > claimed
                return (
                  <div key={n.key} className="px-4 py-3 flex items-center justify-between gap-4">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-medium text-[var(--text-primary)]">{n.label}</span>
                        {lv < 7 && (
                          <span className="rounded bg-amber-50 border border-amber-200 px-1.5 py-0.5 text-[10px] font-medium text-amber-800">
                            新手期
                          </span>
                        )}
                      </div>
                      <div className="text-xs text-[var(--text-muted)] tabular-nums">
                        当前 Lv.{lv} · 已领 Lv.{claimed} · XP {xp.toLocaleString()}
                      </div>
                    </div>
                    {canClaim ? (
                      <button
                        type="button"
                        onClick={() => handleClaimNation(n.apiName, claimed + 1)}
                        disabled={busyKey !== null}
                        className="btn-tactile rounded-lg bg-[#2563EB] hover:bg-[#1D4ED8] text-white px-3 py-1.5 text-xs font-medium cursor-pointer disabled:opacity-50"
                      >
                        领取 Lv.{claimed + 1}
                      </button>
                    ) : (
                      <span className="text-xs text-[var(--text-muted)]">已领齐</span>
                    )}
                  </div>
                )
              })}
            </div>
          </div>

          <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] overflow-hidden">
            <div className="px-4 py-3 border-b border-[var(--border-default)]">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">生涯统计</h2>
            </div>
            {stats.length === 0 ? (
              <div className="p-6 text-sm text-[var(--text-muted)]">暂无生涯统计数据</div>
            ) : (
              <div className="divide-y divide-[var(--border-default)]">
                {stats.map((s) => (
                  <div key={s.stat_name} className="px-4 py-3 flex items-center justify-between">
                    <span className="text-sm text-[var(--text-secondary)]">
                      {STAT_LABELS[s.stat_name] ?? s.stat_name}
                    </span>
                    <span className="text-sm font-semibold text-[var(--text-primary)] tabular-nums">
                      {s.stat_int < 0 ? '未上榜' : s.stat_int.toLocaleString()}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {subTab === 'missions' && (
        <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] overflow-hidden">
          <div className="px-4 py-3 border-b border-[var(--border-default)] flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">每日任务列表</h2>
            <span className="text-xs text-[var(--text-muted)]">共 {missions.length} 项</span>
          </div>
          {missions.length === 0 ? (
            <div className="p-8 text-center text-sm text-[var(--text-muted)]">当前没有每日任务</div>
          ) : (
            <div className="divide-y divide-[var(--border-default)]">
              {missions.map((m) => {
                const done = Boolean(m.completed_date)
                return (
                  <div key={m.id} className="px-4 py-3.5 flex items-center justify-between gap-4">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-medium text-[var(--text-muted)]">槽位 {m.slot}</span>
                        <span className="text-sm font-medium text-[var(--text-primary)] font-mono">
                          {m.mission_id}
                        </span>
                      </div>
                      <div className="text-xs text-[var(--text-muted)] mt-0.5 tabular-nums">
                        进度计数: {m.counter} · ID: {m.id}
                      </div>
                    </div>

                    {done ? (
                      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 border border-emerald-200 px-2.5 py-0.5 text-xs font-medium text-emerald-700">
                        <Check className="h-3 w-3" />
                        已完成
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => handleFinishMission(m.id, m.counter)}
                        disabled={busyKey !== null}
                        className="btn-tactile rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-subtle)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                      >
                        {busyKey === `mission-${m.id}` ? '提交中...' : '完成并领奖'}
                      </button>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </div>
      )}

      {subTab === 'store' && (
        <div className="space-y-6">
          <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">单账号兑换码</h2>
              <button
                type="button"
                onClick={handleRedeemPermanent}
                disabled={busyKey !== null}
                className="btn-tactile inline-flex items-center gap-1.5 rounded-lg border border-blue-200 bg-blue-50 hover:bg-blue-100 disabled:opacity-50 px-3 py-1.5 text-xs font-medium text-blue-800 cursor-pointer"
              >
                <Sparkles className="h-3.5 w-3.5" />
                {busyKey === 'redeem-permanent' ? '兑换中...' : '一键兑换 4 个永久码'}
              </button>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {PERMANENT_REDEEM_CODES.map((code) => (
                <span
                  key={code}
                  className="rounded-md bg-[var(--bg-subtle)] border border-[var(--border-default)] px-2 py-0.5 text-[11px] font-mono text-[var(--text-secondary)]"
                >
                  {code}
                </span>
              ))}
            </div>
            <form onSubmit={handleRedeem} className="flex flex-col sm:flex-row gap-2.5">
              <input
                type="text"
                value={redeemCodeInput}
                onChange={(e) => setRedeemCodeInput(e.target.value)}
                placeholder="输入 KARDS 兑换码（如 KARDS-XXXX-XXXX）"
                className="flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm font-mono text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none"
              />
              <button
                type="submit"
                disabled={busyKey !== null || !redeemCodeInput.trim()}
                className="btn-tactile inline-flex items-center justify-center gap-1.5 rounded-lg bg-[var(--accent-primary)] hover:brightness-110 disabled:opacity-50 text-white px-4 py-2 text-sm font-medium cursor-pointer"
              >
                <Gift className="h-4 w-4" />
                {busyKey === 'redeem' ? '兑换中...' : '立即兑换'}
              </button>
            </form>
            {redeemResult !== null && (
              <pre className="rounded-lg bg-[var(--bg-subtle)] border border-[var(--border-default)] p-3 text-xs font-mono text-[var(--text-secondary)] overflow-x-auto">
                {JSON.stringify(redeemResult, null, 2)}
              </pre>
            )}
          </div>

          <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] overflow-hidden">
            <div className="px-4 py-3 border-b border-[var(--border-default)] flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">商店免费 / 赠送商品</h2>
              {claimableFreeOffers.length > 0 && (
                <button
                  type="button"
                  onClick={handleClaimAllStoreFree}
                  disabled={busyKey !== null}
                  className="btn-tactile rounded-lg bg-[#2563EB] hover:bg-[#1D4ED8] text-white px-3 py-1.5 text-xs font-medium cursor-pointer disabled:opacity-50"
                >
                  全部领取 ({claimableFreeOffers.length})
                </button>
              )}
            </div>
            {freeOffers.length === 0 ? (
              <div className="p-8 text-center text-sm text-[var(--text-muted)]">商店暂无免费槽位</div>
            ) : (
              <div className="divide-y divide-[var(--border-default)]">
                {freeOffers.map((offer) => (
                  <div
                    key={offer.offerId}
                    className="px-4 py-3.5 flex items-center justify-between gap-4"
                  >
                    <div>
                      <div className="text-sm font-medium text-[var(--text-primary)]">{offer.title}</div>
                      <div className="text-xs text-[var(--text-muted)]">
                        offerId: {offer.offerId} · 已领 {offer.purchased}
                        {offer.limit !== null ? ` / ${offer.limit}` : ''}
                      </div>
                    </div>
                    {offer.claimable ? (
                      <button
                        type="button"
                        onClick={() =>
                          handleClaimSingleStoreFree(offer.offerId, offer.groupId, offer.group)
                        }
                        disabled={busyKey !== null}
                        className="btn-tactile rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-subtle)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                      >
                        领取
                      </button>
                    ) : (
                      <span className="text-xs text-[var(--text-muted)]">已领取</span>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {subTab === 'packs' && (
        <div className="space-y-6">
          <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] overflow-hidden">
            <div className="px-4 py-3 border-b border-[var(--border-default)] flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">未开启卡包 ({packs.length})</h2>
              {packs.length > 0 && (
                <button
                  type="button"
                  onClick={handleOpenAllPacks}
                  disabled={busyKey !== null}
                  className="btn-tactile rounded-lg bg-[var(--accent-primary)] hover:brightness-110 text-white px-3 py-1.5 text-xs font-medium cursor-pointer disabled:opacity-50"
                >
                  {busyKey === 'pack-all' ? '开启中...' : '一键全开'}
                </button>
              )}
            </div>
            {packs.length === 0 ? (
              <div className="p-6 text-center text-sm text-[var(--text-muted)]">暂无未开启卡包</div>
            ) : (
              <div className="divide-y divide-[var(--border-default)]">
                {packs.map((pack) => (
                  <div key={pack.id} className="px-4 py-3 flex items-center justify-between gap-4">
                    <div>
                      <div className="text-sm font-medium text-[var(--text-primary)]">{pack.card_set}</div>
                      <div className="text-xs text-[var(--text-muted)] font-mono">ID: {pack.id}</div>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleOpenPack(pack.id)}
                      disabled={busyKey !== null}
                      className="btn-tactile rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-subtle)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                    >
                      开启
                    </button>
                  </div>
                ))}
              </div>
            )}
            {openedCards.length > 0 && (
              <div className="p-4 border-t border-[var(--border-default)] bg-[var(--bg-subtle)]">
                <div className="text-xs font-semibold text-[var(--text-secondary)] mb-2">最近开包结果：</div>
                <div className="flex flex-wrap gap-1.5">
                  {openedCards.map((c, idx) => (
                    <span
                      key={`${c.card_name}-${idx}`}
                      className={`rounded-md border px-2 py-0.5 text-xs font-mono ${
                        c.is_gold_card
                          ? 'border-amber-300 bg-amber-50 text-amber-800'
                          : 'border-[var(--border-default)] bg-[var(--bg-surface)] text-[var(--text-secondary)]'
                      }`}
                    >
                      {c.card_name}
                      {c.new_card ? ' (新)' : ''}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>

          <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] overflow-hidden">
            <div className="px-4 py-3 border-b border-[var(--border-default)]">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">卡组列表 ({decks.length})</h2>
            </div>
            {decks.length === 0 ? (
              <div className="p-6 text-center text-sm text-[var(--text-muted)]">暂无卡组</div>
            ) : (
              <div className="divide-y divide-[var(--border-default)]">
                {decks.map((d) => (
                  <div key={d.id} className="px-4 py-3 flex items-center justify-between gap-4">
                    <div className="min-w-0">
                      <div className="text-sm font-medium text-[var(--text-primary)] truncate">{d.name}</div>
                      <div className="text-xs text-[var(--text-muted)]">
                        {d.main_faction} + {d.ally_faction}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => void handleCopyDeck(d.id, d.deck_code)}
                      className="btn-tactile inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-subtle)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)] cursor-pointer shrink-0"
                    >
                      {copiedDeckId === d.id ? (
                        <Check className="h-3.5 w-3.5 text-emerald-600" />
                      ) : (
                        <Copy className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                      )}
                      复制卡组码
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
