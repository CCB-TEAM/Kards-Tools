import { useEffect, useMemo, useRef, useState } from 'react'
import { flattenReplaySteps, parseReplayPackage, replayToStep, serializeState } from './domain/replay'
import { convertControlledMulliganPair, frameFromPackage, StatePairConversionError, type CardOverride, type PrivateStatePackage } from './domain/state-package'
import { extractCardEvents, extractTimeline, type HistoryEvent, type RawAction } from './domain/card-history'
import { CARD_CATALOG } from './domain/card-catalog'
import { OFFICIAL_CARDS } from './domain/official-cards'
import { CATALOG_UPDATED_AT } from './domain/official-cards'
import { CardCatalog } from './CardCatalog'
import { convertMatchApiSnapshot, snapshotAge, type MatchApiView } from './domain/match-api'
import type { CardInstance, GameState, InvariantResult, ProblemFrame, ReplayPackage, ReplayStep, StateChange } from './domain/types'

const deploySampleUrl = '/samples/controlled-runtime-deploy-move.kardsreplay'
const mulliganSampleUrl = '/samples/controlled-mulligan.kardsreplay'
const unitCombatSampleUrl = '/samples/controlled-unit-combat.kardsreplay'
const reorderSampleUrl = '/samples/controlled-unit-reorder.kardsreplay'

interface LiveStatus {
  phase: 'not_running' | 'connected_no_export' | 'waiting_for_match' | 'data_detected_snapshot_missing' | 'action_regression' | 'match_ambiguous' | 'state_package_partial' | 'error'
  connected: boolean
  message: string
  issue: string | null
  process?: { pid: number; path: string; startedAt: string } | null
  export?: {
    actions: { lines: number; updatedAt: string | null }
    actors: { lines: number; updatedAt: string | null }
    snapshot: { lines: number; updatedAt: string | null }
    statePackage: { lines: number; updatedAt: string | null }
    actorCount: number
    actorRecords: number
    lastAction: { idx: number; actionType: string } | null
    packageSummary: {
      probeVersion: string
      probeSession: string
      exportSequence: number
      requestId: string | null
      processStartedAt: string | null
      matchIdentity: string | null
      matchAmbiguous: boolean
      matchCandidates: number
      actionWatermark: { count: number; lastActionId?: number; lastActionType?: string }
      visualCards: number
      logicCards: number
      baseLogicCards: number
      currentMatchCards: number
      currentMatchBatch: { validBatchCount?: number; valid_batch_count?: number; selectionAmbiguous?: boolean; selection_ambiguous?: boolean } | null
      fieldCoverage: { withAttack: number }
    } | null
  }
}

function Card({ card, moved = false, concealed = false, inBattlefield = false, onSelect }: { card: CardInstance; moved?: boolean; concealed?: boolean; inBattlefield?: boolean; onSelect: (card: CardInstance) => void }) {
  const cornerValue = inBattlefield ? card.operationCost : card.cost
  return (
    <button className={`game-card ${card.kind === 'hq' ? 'hq-card' : ''}`} data-moved={moved || undefined} onClick={() => onSelect(card)} type="button">
      {card.image && !concealed ? <img src={card.image} alt="" /> : <div className="card-art-placeholder" aria-hidden="true">{card.kind === 'hq' ? '★' : concealed ? 'K' : '▧'}</div>}
      {!concealed && typeof cornerValue === 'number' && <span className="card-cost" title={inBattlefield ? '行动花费' : '部署费用'}>{cornerValue}</span>}
      <span className="card-name">{concealed ? '隐藏卡牌' : card.name}</span>
      {!concealed && (typeof card.attack === 'number' || typeof card.defense === 'number') && (
        <span className="card-stats"><b>{card.attack ?? '—'}</b><b>{card.defense ?? '—'}</b></span>
      )}
    </button>
  )
}

function CardRow({ label, cards, empty, movedId, onSelect }: { label: string; cards: CardInstance[]; empty: string; movedId?: string; onSelect: (card: CardInstance) => void }) {
  return (
    <section className="battle-row" aria-label={label}>
      <div className="row-caption"><span>{label}</span><span>{cards.length}</span></div>
      <div className="row-cards">
        {cards.length ? cards.map((card) => <Card key={card.instanceId} card={card} moved={card.instanceId === movedId} inBattlefield onSelect={onSelect} />) : <span className="empty-row">{empty}</span>}
      </div>
    </section>
  )
}

function Hand({ side, cards, movedId, onSelect }: { side: 'my' | 'enemy'; cards: CardInstance[]; movedId?: string; onSelect: (card: CardInstance) => void }) {
  return (
    <section className={`hand hand-${side}`} aria-label={side === 'my' ? '我方手牌' : '敌方手牌'}>
      <span className="hand-label">{side === 'my' ? '我方手牌' : '敌方手牌'} · {cards.length}</span>
      <div className="hand-cards">{cards.map((card) => <Card key={card.instanceId} card={card} moved={card.instanceId === movedId} onSelect={onSelect} />)}</div>
    </section>
  )
}

function DeckPanel({ side, state, onSelect, onViewDeck, onViewDiscard }: { side: 'my' | 'enemy'; state: GameState; onSelect: (card: CardInstance) => void; onViewDeck: (side: 'my' | 'enemy') => void; onViewDiscard: (side: 'my' | 'enemy') => void }) {
  const cards = state[side].deck
  const discarded = state[side].discard ?? []
  return (
    <section className={`deck-panel deck-${side}`}>
      <div><span className="eyebrow">{side === 'my' ? '我方牌库' : '敌方牌库'}</span><strong>{state[side].label}</strong></div>
      <div className="deck-zone-counts"><button className="deck-stack" type="button" onClick={() => onViewDeck(side)} aria-label={`查看${side === 'my' ? '我方' : '敌方'}牌库排列`}><span>{cards.length}</span><small>剩余卡牌</small></button><button className="discard-stack" type="button" onClick={() => onViewDiscard(side)} aria-label={`查看${side === 'my' ? '我方' : '敌方'}弃牌与溢出`}><span>{discarded.length}</span><small>弃牌/溢出</small></button></div>
    </section>
  )
}

function Diagnostics({ open, onClose, replay, currentStep, changes, invariants, before, after, problem }: { open: boolean; onClose: () => void; replay: ReplayPackage; currentStep: ReplayStep | null; changes: StateChange[]; invariants: InvariantResult[]; before: GameState; after: GameState; problem: ProblemFrame | null }) {
  return (
    <>
      <button className="drawer-scrim" data-open={open || undefined} onClick={onClose} aria-label="收起诊断面板" tabIndex={open ? 0 : -1} />
      <aside className="diagnostic-drawer" data-open={open || undefined} aria-hidden={!open}>
        <div className="drawer-head">
          <div><span className="eyebrow">证据视图</span><h2>日志诊断</h2></div>
          <button className="icon-button" type="button" onClick={onClose} aria-label="收起诊断面板">→</button>
        </div>
        <div className="drawer-scroll">
          <section className="diagnostic-section"><h3>当前定位</h3><dl><div><dt>Action</dt><dd>{currentStep ? `idx ${currentStep.actionIdx}` : '第 0 帧'}</dd></div><div><dt>ZAction</dt><dd>{currentStep ? `#${currentStep.subAction.sequence}` : '—'}</dd></div><div><dt>规则版本</dt><dd>{replay.ruleVersion}</dd></div></dl></section>
          {problem && <section className="diagnostic-section problem-section"><h3>问题帧</h3><p>{problem.message}</p><a className="primary-button small problem-download" download={`${problem.matchId.replace(/[^a-zA-Z0-9_-]/g, '_')}-step-${problem.failedStep}.problem.json`} href={`data:application/json;charset=utf-8,${encodeURIComponent(JSON.stringify(problem, null, 2))}`}>导出问题帧 JSON</a></section>}
          <section className="diagnostic-section"><h3>状态变化</h3>{changes.length ? changes.map((change) => <p className="change-line" key={change.cardInstanceId}><strong>{change.cardName}</strong><span>{change.from} → {change.to}</span></p>) : <p className="muted">第 0 帧尚未执行动作。</p>}</section>
          <section className="diagnostic-section"><h3>不变量</h3><ul className="check-list">{invariants.map((item) => <li key={item.code} data-status={item.status}><span>{item.status === 'pass' ? '✓' : '!'}</span>{item.message}</li>)}</ul></section>
          <section className="diagnostic-section"><h3>原始子动作</h3><pre>{JSON.stringify(currentStep?.subAction.raw ?? {}, null, 2)}</pre></section>
          <section className="diagnostic-section"><h3>确定性指纹</h3><p className="fingerprint">前：{serializeState(before).length} 字符<br />后：{serializeState(after).length} 字符</p></section>
        </div>
      </aside>
    </>
  )
}

export function App() {
  const fileInput = useRef<HTMLInputElement>(null)
  const statePairInput = useRef<HTMLInputElement>(null)
  const [replay, setReplay] = useState<ReplayPackage | null>(null)
  const [step, setStep] = useState(0)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [selectedCard, setSelectedCard] = useState<CardInstance | null>(null)
  const [discardView, setDiscardView] = useState<'my' | 'enemy' | null>(null)
  const [deckView, setDeckView] = useState<'my' | 'enemy' | null>(null)
  const [loadError, setLoadError] = useState('')
  const [liveStatus, setLiveStatus] = useState<LiveStatus | null>(null)
  const [liveBusy, setLiveBusy] = useState(false)
  const [autoSync, setAutoSync] = useState(false)
  const [autoSyncError, setAutoSyncError] = useState('')
  const [liveActions, setLiveActions] = useState<RawAction[]>([])
  const [liveNames, setLiveNames] = useState<Record<number, string>>({})
  const [liveSelectedIdx, setLiveSelectedIdx] = useState<number | null>(null)
  const [overrides, setOverrides] = useState<Record<string, CardOverride>>(() => { try { return JSON.parse(localStorage.getItem('kards-card-overrides') ?? '{}') } catch { return {} } })
  const [annotateSlug, setAnnotateSlug] = useState<string | null>(null)
  const [annotateQuery, setAnnotateQuery] = useState('')
  const [catalogOpen, setCatalogOpen] = useState(false)
  const [apiSync, setApiSync] = useState(false)
  const [apiView, setApiView] = useState<MatchApiView | null>(null)
  const [apiMessage, setApiMessage] = useState('读取朋友提供的本机对局 API，或导入 state.json。')
  const apiFileInput = useRef<HTMLInputElement>(null)
  const apiEpoch = useRef(0)
  const overridesRef = useRef(overrides)
  overridesRef.current = overrides

  function saveOverrides(next: Record<string, CardOverride>) {
    setOverrides(next)
    localStorage.setItem('kards-card-overrides', JSON.stringify(next))
  }

  const annotateResults = useMemo(() => {
    const query = annotateQuery.trim().toLowerCase()
    if (!query) return []
    return OFFICIAL_CARDS.filter((card) =>
      card.name.toLowerCase().includes(query) || card.nameEn.toLowerCase().includes(query) || card.cardId.toLowerCase().includes(query),
    ).slice(0, 30)
  }, [annotateQuery])

  const liveTimeline = useMemo(() => extractTimeline(liveActions, liveNames), [liveActions, liveNames])

  function stopSources() {
    apiEpoch.current += 1
    setApiSync(false)
    setAutoSync(false)
    setLiveActions([])
    setLiveNames({})
  }

  function applyApiView(view: MatchApiView) {
    setApiView(view)
    setReplay(view.replay)
    setStep(0)
    setLiveActions([])
    setSelectedCard(current => {
      const state = view.replay?.frame0
      if (!current || !state) return null
      return [...state.frontline, ...state.my.hand, ...state.my.support, ...state.my.deck, ...(state.my.discard ?? []), ...state.enemy.hand, ...state.enemy.support, ...state.enemy.deck, ...(state.enemy.discard ?? [])].find(card => card.instanceId === current.instanceId) ?? null
    })
    setLoadError('')
  }

  useEffect(() => {
    if (!apiSync) return
    let cancelled = false
    const generation = apiEpoch.current
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function tick() {
      try {
        const response = await fetch('/api/match-api/state', { cache: 'no-store', signal: controller.signal })
        const body = await response.json()
        if (cancelled || generation !== apiEpoch.current) return
        if (!response.ok) throw new Error(body.error ?? '只读快照读取失败。')
        const view = convertMatchApiSnapshot(body.snapshot, overridesRef.current)
        const age = snapshotAge(view.timestamp)
        if (age > 30 || age < -5) throw new Error('API 快照已过期或时钟不一致；未覆盖最后有效画面。')
        applyApiView(view)
        setApiMessage(view.replay ? `只读同步中 · 采集于 ${view.timestamp}` : 'API 已连接，当前没有活动对局。')
      } catch (error) {
        if (!cancelled && generation === apiEpoch.current) setApiMessage(error instanceof Error ? error.message : 'API 读取失败。')
      } finally {
        if (!cancelled && generation === apiEpoch.current) timer = setTimeout(() => { void tick() }, 1000)
      }
    }
    void tick()
    return () => { cancelled = true; controller.abort(); clearTimeout(timer) }
  }, [apiSync])

  async function importApiSnapshot(value: unknown, label: string) {
    stopSources()
    try {
      const view = convertMatchApiSnapshot(value, overridesRef.current)
      applyApiView(view)
      setApiMessage(view.replay ? `${label} · 离线快照 · ${view.timestamp}` : `${label}没有活动对局（${view.timestamp}）。`)
    } catch (error) {
      setApiMessage(error instanceof Error ? error.message : '快照格式错误。')
    }
  }

  const apiControls = <section className="api-connect" aria-label="只读 API 与卡库">
    <div><strong>只读对局 API</strong><p role="status">{apiMessage}</p></div>
    <div className="live-actions">
      <button className="primary-button small" type="button" onClick={() => {
        if (apiSync) { stopSources(); setApiMessage('同步已停止；画面保留最后读取的快照。') }
        else { stopSources(); setApiMessage('正在连接本机 API…'); setApiSync(true) }
      }}>{apiSync ? '停止只读同步' : '连接只读 API'}</button>
      <button className="secondary-button small" onClick={() => apiFileInput.current?.click()}>导入 API 快照</button>
      <button className="secondary-button small" onClick={async () => {
        stopSources()
        const generation = apiEpoch.current
        try {
          const response = await fetch('/api/match-api/archive', { cache: 'no-store' })
          const data = await response.json()
          if (generation !== apiEpoch.current) return
          if (!response.ok) throw new Error(data.error)
          await importApiSnapshot(data.snapshot, 'LLL 随附文件')
        } catch (error) { if (generation === apiEpoch.current) setApiMessage(String(error)) }
      }}>读取 LLL 随附文件</button>
      <button className="secondary-button small" onClick={() => setCatalogOpen(true)}>浏览卡库 · {OFFICIAL_CARDS.length}</button>
    </div>
    <small>卡库更新：{new Date(CATALOG_UPDATED_AT).toLocaleDateString()}。快照展示当前场面，有限历史不作为完整录像。</small>
    {apiView?.replay && <p className="muted">画面采集于 {apiView.timestamp}</p>}
    <input className="visually-hidden" ref={apiFileInput} type="file" accept=".json" aria-label="导入 API state.json" onChange={async event => {
      const file = event.target.files?.[0]; event.target.value = ''
      if (file) { stopSources(); const generation = apiEpoch.current; try { const value = JSON.parse(await file.text()); if (generation === apiEpoch.current) await importApiSnapshot(value, file.name) } catch (error) { setApiMessage(String(error)) } }
    }} />
    {apiView?.replay && <p className="api-resources">{apiView.myTurn === null ? '回合未知' : apiView.myTurn ? '我方回合' : '敌方回合'} · 我方指挥点 {apiView.kredits.my?.current ?? '—'}/{apiView.kredits.my?.max ?? '—'} · 敌方指挥点 {apiView.kredits.enemy?.current ?? '—'}/{apiView.kredits.enemy?.max ?? '—'}</p>}
    {apiView?.replay && <details><summary>快照诊断 · {apiView.warnings.length} 项说明</summary><ul>{apiView.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul><pre>{JSON.stringify({ history: apiView.history, changes: apiView.raw.changes }, null, 2)}</pre></details>}
    {catalogOpen && <CardCatalog onClose={() => setCatalogOpen(false)} />}
  </section>

  useEffect(() => {
    if (!autoSync) return
    let cancelled = false
    let running = false
    async function tick() {
      if (running || cancelled) return
      running = true
      try {
        await fetch('/api/private-live/refresh', { method: 'POST' })
        const response = await fetch('/api/private-live/snapshot', { cache: 'no-store' })
        const snapshot = await response.json() as { statePackage?: Record<string, unknown> | null; actions?: unknown[] }
        if (cancelled) return
        const statePackage = snapshot.statePackage
        if (statePackage?.match_identity) {
          const pkg = { ...statePackage, actions: snapshot.actions ?? [], current_match_cards: statePackage.current_match_cards ?? [] } as unknown as PrivateStatePackage
          const frame0 = frameFromPackage(pkg, overridesRef.current)
          setLiveActions((snapshot.actions ?? []) as RawAction[])
          const names: Record<number, string> = {}
          for (const card of (statePackage.logic_cards ?? []) as Array<Record<string, unknown>>) {
            if (typeof card.class === 'string' && card.class !== 'BaseCardObject' && typeof card.card_id === 'number') {
              const slug = card.class.replace(/_C$/, '')
              names[card.card_id] = CARD_CATALOG[slug]?.name ?? slug
            }
          }
          setLiveNames(names)
          setReplay({
            formatVersion: '1.0',
            ruleVersion: '0.11.0',
            match: { id: pkg.match_identity!, label: '实时同步 · 私服战场', capturedAt: pkg.exported_at_utc },
            frame0,
            actions: [],
          })
          setStep(0)
          setSelectedCard(null)
          setAutoSyncError('')
        }
      } catch (error) {
        setAutoSyncError(error instanceof Error ? error.message : '自动同步失败。')
      } finally {
        running = false
      }
    }
    void tick()
    const interval = setInterval(() => { void tick() }, 4000)
    return () => { cancelled = true; clearInterval(interval) }
  }, [autoSync])

  const replaySteps = useMemo(() => replay ? flattenReplaySteps(replay) : [], [replay])
  const stepResult = useMemo(() => replay ? replayToStep(replay, step) : null, [replay, step])

  async function loadReplayText(text: string) {
    stopSources()
    setApiView(null)
    try {
      const parsed = parseReplayPackage(JSON.parse(text))
      setReplay(parsed)
      setStep(0)
      setLoadError('')
      setSelectedCard(null)
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : '无法读取回放包。')
    }
  }

  async function loadBuiltInSample(sampleUrl: string) {
    const response = await fetch(sampleUrl)
    await loadReplayText(await response.text())
  }

  async function onFileChange(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    if (file) await loadReplayText(await file.text())
    event.target.value = ''
  }

  async function onStatePairChange(event: React.ChangeEvent<HTMLInputElement>) {
    stopSources()
    setApiView(null)
    const files = Array.from(event.target.files ?? [])
    event.target.value = ''
    if (files.length !== 2) {
      setLoadError(`状态包转换需要一次选择 2 个文件，当前选择了 ${files.length} 个。`)
      return
    }
    try {
      const packages = await Promise.all(files.map(async (file) => JSON.parse(await file.text()) as PrivateStatePackage))
      packages.sort((left, right) => Date.parse(left.exported_at_utc) - Date.parse(right.exported_at_utc))
      const converted = convertControlledMulliganPair(packages[0], packages[1])
      setReplay(converted)
      setStep(0)
      setLoadError('')
      setSelectedCard(null)
    } catch (error) {
      setLoadError(error instanceof StatePairConversionError
        ? `未生成回放：${error.issues.map((issue) => `[${issue.code}] ${issue.message}`).join('；')}`
        : error instanceof Error ? error.message : '无法转换状态包。')
    }
  }

  async function readLiveStatus() {
    setLiveBusy(true)
    try {
      const response = await fetch('/api/private-live/status', { cache: 'no-store' })
      const value = await response.json() as LiveStatus
      setLiveStatus(value)
    } catch (error) {
      setLiveStatus({ phase: 'error', connected: false, message: '无法连接本地状态桥接。', issue: error instanceof Error ? error.message : String(error) })
    } finally {
      setLiveBusy(false)
    }
  }

  async function syncPrivateGameOnce() {
    setLiveBusy(true)
    try {
      const response = await fetch('/api/private-live/refresh', { method: 'POST' })
      const value = await response.json() as { ok?: boolean; message?: string; status?: LiveStatus }
      if (!response.ok || !value.status) throw new Error(value.message || '同步请求失败。')
      setLiveStatus(value.status)
    } catch (error) {
      setLiveStatus((current) => ({
        phase: 'error',
        connected: current?.connected ?? false,
        message: '本次同步没有完成。',
        issue: error instanceof Error ? error.message : String(error),
        process: current?.process,
        export: current?.export,
      }))
    } finally {
      setLiveBusy(false)
    }
  }

  if (!replay || !stepResult) {
    return (
      <main className="welcome-shell">
        <section className="welcome-card">
          <span className="product-mark">K</span>
          <p className="eyebrow">本地 · 离线 · 审计视角</p>
          <h1>KARDS 战场回放验证台</h1>
          <p>载入一个 <code>.kardsreplay</code>，从第 0 帧开始核对战场状态。</p>
          {apiControls}
          <div className="welcome-actions"><button className="primary-button" onClick={() => statePairInput.current?.click()} type="button">转换两个状态包</button><button className="secondary-button" onClick={() => loadBuiltInSample(mulliganSampleUrl)} type="button">载入换牌样本</button><button className="secondary-button" onClick={() => loadBuiltInSample(deploySampleUrl)} type="button">载入部署样本</button><button className="secondary-button" onClick={() => loadBuiltInSample(unitCombatSampleUrl)} type="button">载入双向摧毁样本</button><button className="secondary-button" onClick={() => loadBuiltInSample(reorderSampleUrl)} type="button">载入重排样本</button><button className="secondary-button" onClick={() => fileInput.current?.click()} type="button">选择本地回放</button></div>
          <div className="live-connect-card" data-phase={liveStatus?.phase || 'idle'}>
            <div className="live-connect-head">
              <div><span className="eyebrow">私服连接测试</span><strong>{liveStatus?.message || '尚未检查 KLink 私服客户端。'}</strong></div>
              <span className="connection-dot" aria-hidden="true" />
            </div>
            {liveStatus?.issue && <p className="live-issue">{liveStatus.issue}</p>}
            {liveStatus?.process && <p className="live-meta">PID {liveStatus.process.pid} · {liveStatus.export?.actions.lines ?? 0} 条动作 · 检测 {liveStatus.export?.actorCount ?? 0} / 导出 {liveStatus.export?.actorRecords ?? 0} 个对象</p>}
            {liveStatus?.export?.packageSummary && <p className="live-meta">状态包 #{liveStatus.export.packageSummary.exportSequence} · {liveStatus.export.packageSummary.matchIdentity ? '已有对局身份' : '等待对局身份'} · 本局候选 {liveStatus.export.packageSummary.currentMatchCards} / 基础逻辑卡 {liveStatus.export.packageSummary.baseLogicCards}</p>}
            <div className="live-actions">
              <button className="secondary-button small" type="button" disabled={liveBusy} onClick={readLiveStatus}>{liveBusy ? '检查中…' : liveStatus ? '重新检查' : '连接私服'}</button>
              {liveStatus?.connected && <button className="primary-button small" type="button" disabled={liveBusy} onClick={syncPrivateGameOnce}>{liveBusy ? '同步中…' : '同步一次'}</button>}
              {liveStatus?.connected && <button className={autoSync ? 'secondary-button small' : 'primary-button small'} type="button" onClick={() => { const start = !autoSync; stopSources(); setApiView(null); setAutoSync(start) }}>{autoSync ? '停止自动同步' : '开始自动同步'}</button>}
            </div>
            {autoSyncError && <p className="live-issue">{autoSyncError}</p>}
          </div>
          <input ref={fileInput} className="visually-hidden" type="file" accept=".kardsreplay,application/json" onChange={onFileChange} />
          <input ref={statePairInput} className="visually-hidden" type="file" accept=".json,application/json" multiple onChange={onStatePairChange} aria-label="选择换牌前后两个状态包" />
          {loadError && <p className="load-error" role="alert">{loadError}</p>}
          <small>状态包转换完全在本地完成；任一严格门槛失败都会显示问题代码，不会生成回放或上传文件。</small>
        </section>
      </main>
    )
  }

  const state = stepResult.state
  const effectiveStep = stepResult.appliedSteps
  const currentStep = stepResult.problem?.action ?? (effectiveStep > 0 ? replaySteps[effectiveStep - 1] : null)
  const movedId = effectiveStep > 0 ? stepResult.changes.at(-1)?.cardInstanceId : undefined
  return (
    <main className="app-shell">
      <header className="topbar">
        <div><span className="eyebrow">{replay.match.id}</span><h1>{replay.match.label}</h1></div>
        <div className="topbar-meta"><span className="trust-badge">{apiView ? '快照 · 待实战核对' : '可信区段'}</span><span>格式 {replay.formatVersion}</span><span>规则 {replay.ruleVersion}</span><a className="text-button replay-download" download={apiView ? 'match-api-state.json' : `${replay.match.id.replace(/[^a-zA-Z0-9_-]/g, '_')}.kardsreplay`} href={`data:application/json;charset=utf-8,${encodeURIComponent(JSON.stringify(apiView?.raw ?? replay, null, 2))}`}>{apiView ? '导出原始快照' : '导出回放'}</a><button className="text-button" onClick={() => { stopSources(); setApiView(null); setReplay(null) }} type="button">更换回放</button></div>
      </header>
      <div className="api-toolbar">{apiControls}</div>

      {replay.capture?.unrenderedCards.length ? <div className="capture-warning" role="status">已保留 {replay.capture.unrenderedCards.length} 个未渲染采集对象；可渲染 {replay.capture.renderedCardCount}/{replay.capture.inputCardCount}，详见导出回放。</div> : null}

      <DeckPanel side="enemy" state={state} onSelect={setSelectedCard} onViewDeck={setDeckView} onViewDiscard={setDiscardView} />
      <DeckPanel side="my" state={state} onSelect={setSelectedCard} onViewDeck={setDeckView} onViewDiscard={setDiscardView} />

      <section className="battlefield" aria-label="战场">
        <Hand side="enemy" cards={state.enemy.hand} movedId={movedId} onSelect={setSelectedCard} />
        <CardRow label="敌方支援阵线" cards={state.enemy.support} empty="敌方支援阵线为空" onSelect={setSelectedCard} />
        <CardRow label="共享前线" cards={state.frontline} empty="前线尚未被占领" onSelect={setSelectedCard} />
        <CardRow label="我方支援阵线" cards={state.my.support} empty="我方支援阵线为空" movedId={movedId} onSelect={setSelectedCard} />
        <Hand side="my" cards={state.my.hand} movedId={movedId} onSelect={setSelectedCard} />
      </section>

      <button className="drawer-handle" data-hidden={drawerOpen || undefined} onClick={() => setDrawerOpen(true)} type="button"><span>{stepResult.problem ? '问题帧' : '诊断'}</span><b>{stepResult.problem ? 1 : stepResult.invariants.filter((item) => item.status === 'fail').length}</b></button>

      <footer className="timeline">
        <div className="playback-controls"><button className="secondary-button small" type="button" onClick={() => setStep(0)} disabled={step === 0 || liveTimeline.length > 0}>回到第 0 帧</button><button className="primary-button small" type="button" onClick={() => setStep((value) => Math.min(value + 1, replaySteps.length))} disabled={step >= replaySteps.length || Boolean(stepResult.problem) || liveTimeline.length > 0}>下一步</button></div>
        <div className="timeline-track">{liveTimeline.length > 0 ? liveTimeline.map((event) => <button key={`${event.idx}-${event.kind}-${event.summary}`} className="timeline-action" data-active={liveSelectedIdx === event.idx || undefined} type="button" onClick={() => setLiveSelectedIdx(event.idx)}><span>{event.kind} · idx {event.idx}</span><strong>{event.summary}</strong></button>) : replaySteps.map((item, index) => <button key={`${item.actionIndex}-${item.subAction.sequence}`} className="timeline-action" data-active={effectiveStep === index + 1 || undefined} data-problem={stepResult.problem?.failedStep === index + 1 || undefined} type="button" onClick={() => setStep(index + 1)}><span>{item.subAction.type} · idx {item.actionIdx}</span><strong>{item.actionSummary}</strong><small>ZAction #{item.subAction.sequence} · {item.subAction.summary}</small></button>)}</div>
        <div className="step-counter">{apiView ? <><strong>快照</strong><span>无完整事件时间轴</span></> : liveTimeline.length > 0 ? <><strong>{liveTimeline.length}</strong><span>个动作事件 · 实时</span></> : <><strong>{effectiveStep}/{replaySteps.length}</strong><span>{stepResult.problem ? `第 ${stepResult.problem.failedStep} 步失败` : effectiveStep === 0 ? '第 0 帧' : '动作已执行'}</span></>}</div>
      </footer>

      <Diagnostics open={drawerOpen} onClose={() => setDrawerOpen(false)} replay={replay} currentStep={currentStep} changes={stepResult.changes} invariants={stepResult.invariants} before={replay.frame0} after={state} problem={stepResult.problem} />

      {selectedCard && <div className="card-detail-backdrop" role="presentation" onMouseDown={() => setSelectedCard(null)}><section className="card-detail" role="dialog" aria-modal="true" aria-label={`${selectedCard.name}详情`} onMouseDown={(event) => event.stopPropagation()}>{selectedCard.image && <img src={selectedCard.image} alt={`${selectedCard.name}卡图`} />}<div><span className="eyebrow">{selectedCard.definitionId}</span><h2>{selectedCard.name}</h2><p>{selectedCard.rulesText || '当前样本没有记录卡面说明。'}</p><p className="muted">{selectedCard.catalogNote}</p>{apiView && <p>快照数值：攻 {selectedCard.attack ?? '—'} / 防 {selectedCard.defense ?? '—'} · 费用 {selectedCard.cost ?? '—'}K · 行动费 {selectedCard.operationCost ?? '—'}<br />剩余攻击 {selectedCard.attackLeft ?? '—'} · 剩余移动 {selectedCard.movementLeft ?? '—'}<br />已读取效果：{selectedCard.effects?.join(' · ') || '未提供或未激活'}</p>}<p className="keyword-line">{selectedCard.keywords?.join(' · ') || selectedCard.kind}</p><div className="card-history"><h3>战斗记录</h3>{(() => { const cardId = Number(selectedCard.instanceId.split(':').pop()); const events = extractCardEvents(liveActions, cardId, liveNames); return events.length ? <ul>{events.map((event, index) => <li key={`${event.idx}-${index}`}><small>idx {event.idx} · {event.kind}</small><p>{event.summary}</p></li>)}</ul> : <p className="muted">{apiView ? '只读快照模式不生成完整战斗事件记录。' : '暂无记录（自动同步开启后可见）。'}</p> })()}</div><button className="secondary-button small" type="button" onClick={() => { setAnnotateSlug(selectedCard.definitionId); setAnnotateQuery(''); setSelectedCard(null) }}>标注此卡</button><button className="secondary-button small" type="button" onClick={() => setSelectedCard(null)}>关闭</button></div></section></div>}

      {discardView && <div className="card-detail-backdrop" role="presentation" onMouseDown={() => setDiscardView(null)}><section className="discard-detail" role="dialog" aria-modal="true" aria-label={`${discardView === 'my' ? '我方' : '敌方'}弃牌与溢出`} onMouseDown={(event) => event.stopPropagation()}><div><span className="eyebrow">{discardView === 'my' ? '我方' : '敌方'} · 弃牌与溢出</span><h2>{(state[discardView].discard ?? []).length} 张</h2></div><div className="discard-grid">{(state[discardView].discard ?? []).map((card) => <Card key={card.instanceId} card={card} onSelect={(value) => { setSelectedCard(value); setDiscardView(null) }} />)}</div>{!(state[discardView].discard?.length) && <p className="muted">暂无弃牌或溢出。</p>}<button className="secondary-button small" type="button" onClick={() => setDiscardView(null)}>关闭</button></section></div>}

      {deckView && <div className="card-detail-backdrop" role="presentation" onMouseDown={() => setDeckView(null)}><section className="discard-detail" role="dialog" aria-modal="true" aria-label={`${deckView === 'my' ? '我方' : '敌方'}牌库排列`} onMouseDown={(event) => event.stopPropagation()}><div><span className="eyebrow">{deckView === 'my' ? '我方' : '敌方'} · 牌库（抽牌堆）</span><h2>{(state[deckView].deck ?? []).length} 张</h2></div><div className="discard-grid">{(state[deckView].deck ?? []).map((card) => <Card key={card.instanceId} card={card} onSelect={(value) => { setSelectedCard(value); setDeckView(null) }} />)}</div>{!(state[deckView].deck?.length) && <p className="muted">牌库为空。</p>}<button className="secondary-button small" type="button" onClick={() => setDeckView(null)}>关闭</button></section></div>}

      {annotateSlug && <div className="card-detail-backdrop" role="presentation" onMouseDown={() => setAnnotateSlug(null)}><section className="discard-detail" role="dialog" aria-modal="true" aria-label="卡牌标注" onMouseDown={(event) => event.stopPropagation()}><div><span className="eyebrow">卡牌标注 · 人工识别</span><h2>{annotateSlug}</h2></div><p className="muted">当前映射：{(() => { const current = overrides[annotateSlug] ?? CARD_CATALOG[annotateSlug]; return current ? `${current.name}${current.cardId ? `（${current.cardId}）` : ''}` : '未映射（显示占位）' })()}</p><input className="annotate-search" type="search" value={annotateQuery} onChange={(event) => setAnnotateQuery(event.target.value)} placeholder="搜索卡名 / 英文名 / cardId" autoFocus /><div className="annotate-results">{annotateResults.map((card) => <button key={card.cardId} type="button" onClick={() => { saveOverrides({ ...overrides, [annotateSlug]: { name: card.name, cardId: card.cardId } }); setAnnotateSlug(null) }}><img src={`/cards/${card.cardId}.avif`} alt="" onError={(event) => { (event.target as HTMLImageElement).style.visibility = 'hidden' }} /><span>{card.name}</span><small>{card.cardId}</small></button>)}</div>{annotateQuery && !annotateResults.length && <p className="muted">没有匹配的官方卡。</p>}<div className="annotate-actions">{overrides[annotateSlug] && <button className="secondary-button small" type="button" onClick={() => { const next = { ...overrides }; delete next[annotateSlug]; saveOverrides(next); setAnnotateSlug(null) }}>移除映射</button>}<button className="secondary-button small" type="button" onClick={() => setAnnotateSlug(null)}>关闭</button></div></section></div>}
    </main>
  )
}
