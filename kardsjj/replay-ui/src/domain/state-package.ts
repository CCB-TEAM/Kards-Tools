import { inferMulliganReplace, type ProbeCardState } from './mulligan'
import { checkInvariants } from './replay'
import type { CardInstance, GameState, ReplayPackage, Side } from './types'
import { CARD_CATALOG } from './card-catalog'

interface LogicCard extends ProbeCardState {
  class?: string
  attack?: number
  defense?: number
  kredits?: number
  operation_cost?: number
  attack_left?: number
  movement_left?: number
  attack_buff?: number
  max_attack?: number
  max_defense?: number
  has_guard?: boolean
  has_blitz?: boolean
  has_ambush?: boolean
  has_shock?: boolean
  has_fury?: boolean
}

export interface PrivateStatePackage {
  format: string
  probe_version: string
  process_started_at?: string
  match_identity?: string
  exported_at_utc: string
  match_ambiguous: boolean
  actions: Array<{ action_type?: string; player_id?: number; sub_actions?: unknown[]; [key: string]: unknown }>
  current_match_cards: LogicCard[]
  logic_cards?: LogicCard[]
  current_match_batch?: { valid_batch_count: number; selection_ambiguous: boolean }
}

export interface ConversionIssue {
  code: string
  message: string
}

export class StatePairConversionError extends Error {
  constructor(public readonly issues: ConversionIssue[]) {
    super(issues.map((issue) => `${issue.code}: ${issue.message}`).join('\n'))
    this.name = 'StatePairConversionError'
  }
}

const knownNames: Record<string, string> = {
  card_event_wolfpack: '狼群战术',
  card_unit_finnish_boys: '芬兰男孩步兵团',
}

function classSlug(value?: string): string | undefined {
  return value?.replace(/_C$/, '')
}

function runtimeCardsById(pkg: PrivateStatePackage): Map<number, LogicCard> {
  const result = new Map<number, LogicCard>()
  for (const card of pkg.logic_cards ?? []) {
    if (card.class && card.class !== 'BaseCardObject') result.set(card.card_id, card)
  }
  return result
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function computedValuesById(pkg: PrivateStatePackage, runtime: Map<number, LogicCard>): Map<number, { attack?: number; defense?: number }> {
  const values = new Map<number, { attack?: number; defense?: number }>()
  for (const [id, card] of runtime) values.set(id, { attack: card.attack, defense: card.defense })
  for (const action of pkg.actions) {
    const subs = action.sub_actions
    if (!Array.isArray(subs)) continue
    for (const sub of subs) {
      if (!isObject(sub)) continue
      if (sub.name === 'ZActionGainAttack' && typeof sub.cardID === 'number' && typeof sub.newAttackValue === 'number') {
        const entry = values.get(sub.cardID) ?? {}
        entry.attack = sub.newAttackValue
        values.set(sub.cardID, entry)
      }
      if (sub.name === 'ZActionGainDefense' && typeof sub.cardID === 'number' && typeof sub.newDefenseValue === 'number') {
        const entry = values.get(sub.cardID) ?? {}
        entry.defense = sub.newDefenseValue
        values.set(sub.cardID, entry)
      }
      if (sub.name === 'ZActionDamageCard' && typeof sub.cardID === 'number' && typeof sub.oldDefense === 'number' && typeof sub.damage === 'number') {
        const entry = values.get(sub.cardID) ?? {}
        entry.defense = Math.max(0, sub.oldDefense - sub.damage)
        values.set(sub.cardID, entry)
      }
      if (sub.name === 'ZActionAttackCard' && typeof sub.defenderCardID === 'number' && typeof sub.defenderDefense === 'number' && typeof sub.damageDefender === 'number') {
        const entry = values.get(sub.defenderCardID) ?? {}
        entry.defense = Math.max(0, sub.defenderDefense - sub.damageDefender)
        values.set(sub.defenderCardID, entry)
      }
      if (sub.name === 'ZActionDamageMultipleCards') {
        const ids = String(sub.damageReceiverIDs ?? '').split(';').map(Number)
        const received = String(sub.damageReceived ?? '').split(';').map(Number)
        const oldDefense = String(sub.oldDefense ?? '').split(';').map(Number)
        ids.forEach((id, index) => {
          if (Number.isFinite(id) && Number.isFinite(oldDefense[index]) && Number.isFinite(received[index])) {
            const entry = values.get(id) ?? {}
            entry.defense = Math.max(0, oldDefense[index] - received[index])
            values.set(id, entry)
          }
        })
      }
    }
  }
  return values
}

export interface CardOverride { name: string; cardId: string | null }

function cardIdentity(card: LogicCard, runtime: Map<number, LogicCard>, buffs: Map<number, { attack?: number; defense?: number }>, matchIdentity: string, owner: Side, overrides?: Record<string, CardOverride>): CardInstance {
  const source = runtime.get(card.card_id) ?? card
  const buff = buffs.get(card.card_id)
  const slug = classSlug(source.class)
  const catalogEntry = slug ? CARD_CATALOG[slug] : undefined
  const override = slug ? overrides?.[slug] : undefined
  const cardId = override?.cardId ?? catalogEntry?.cardId ?? null
  const keywords = [source.has_guard && '守护', source.has_blitz && '闪击', source.has_ambush && '伏击', source.has_shock && '震慑', source.has_fury && '奋战'].filter(Boolean) as string[]
  return {
    instanceId: `${matchIdentity}:card:${card.card_id}`,
    definitionId: slug ?? `instance-${card.card_id}`,
    name: override?.name ?? catalogEntry?.name ?? (slug && knownNames[slug]) ?? slug ?? `CardID ${card.card_id}`,
    owner,
    kind: slug?.startsWith('card_location_') ? 'hq' : slug?.startsWith('card_event_') ? 'order' : 'unit',
    image: cardId ? `/cards/${cardId}.avif` : undefined,
    attack: buff?.attack ?? source.attack,
    defense: buff?.defense ?? source.defense,
    cost: source.kredits,
    operationCost: source.operation_cost,
    attackLeft: source.attack_left,
    movementLeft: source.movement_left,
    keywords: keywords.length ? keywords : undefined,
  }
}

function battlefieldCards(pkg: PrivateStatePackage): LogicCard[] {
  if (pkg.current_match_cards.length > 0) return pkg.current_match_cards
  // 长局中 current_match_cards 回收为 0，改用具名运行时对象作为战场快照（每个 card_id 一条当前真实位置）。
  return (pkg.logic_cards ?? []).filter((card) => card.class && card.class !== 'BaseCardObject')
}

export function frameFromPackage(pkg: PrivateStatePackage, overrides?: Record<string, CardOverride>): GameState {
  const matchIdentity = pkg.match_identity!
  const runtime = runtimeCardsById(pkg)
  const buffs = computedValuesById(pkg, runtime)
  const cards = battlefieldCards(pkg)
  const mySide = inferMySideNumber(pkg)
  const enemySide: SideNumber = mySide === 1 ? 2 : 1
  const myLoc = sideZoneLocations(mySide)
  const enemyLoc = sideZoneLocations(enemySide)
  const zone = (side: SideNumber, location: number, owner: Side) => cards
    .filter((card) => card.side === side && card.location === location)
    .sort((a, b) => a.location_number - b.location_number)
    .map((card) => cardIdentity(card, runtime, buffs, matchIdentity, owner, overrides))
  return {
    my: { label: '我方 · 私服状态包', deck: zone(mySide, myLoc.deck, 'my'), hand: zone(mySide, myLoc.hand, 'my'), support: zone(mySide, myLoc.support, 'my'), discard: zone(mySide, 8, 'my') },
    enemy: { label: '敌方 · 私服状态包', deck: zone(enemySide, enemyLoc.deck, 'enemy'), hand: zone(enemySide, enemyLoc.hand, 'enemy'), support: zone(enemySide, enemyLoc.support, 'enemy'), discard: zone(enemySide, 8, 'enemy') },
    frontline: [...zone(mySide, 7, 'my'), ...zone(enemySide, 7, 'enemy')],
    trust: 'trusted',
  }
}

type SideNumber = 1 | 2

function sideZoneLocations(side: SideNumber): { deck: number; hand: number; support: number } {
  return side === 1 ? { deck: 1, hand: 3, support: 5 } : { deck: 2, hand: 4, support: 6 }
}

export function inferMySideNumber(pkg: PrivateStatePackage): SideNumber {
  // 本机动作由本地结算，sub_actions 非空；读其 XActionStartOfTurn 的 data.side（left=1 / right=2）。
  const ownedTurn = pkg.actions.find(
    (action) => action.action_type === 'XActionStartOfTurn' && Array.isArray(action.sub_actions) && action.sub_actions.length > 0,
  )
  const side = ownedTurn?.['data.side']
  if (side === 'right') return 2
  if (side === 'left') return 1
  // 回退：无法推断时保持历史行为（side=1 为 my），不静默猜测对局座位。
  return 1
}

function zoneCounts(pkg: PrivateStatePackage): string {
  return [0, 1, 2].flatMap((side) => [0, 1, 2, 3, 4, 5, 6, 7].map((location) =>
    `${side}:${location}:${pkg.current_match_cards.filter((card) => card.side === side && card.location === location).length}`,
  )).join('|')
}

function validatePackage(pkg: PrivateStatePackage, label: string): ConversionIssue[] {
  const issues: ConversionIssue[] = []
  if (pkg.format !== 'kards-private-state-package/v1') issues.push({ code: `${label}.format`, message: '不是受支持的原子状态包格式。' })
  if (!pkg.match_identity) issues.push({ code: `${label}.match_identity`, message: '缺少对局身份。' })
  if (pkg.match_ambiguous) issues.push({ code: `${label}.match_ambiguous`, message: '对局候选不唯一。' })
  if (pkg.current_match_batch?.valid_batch_count !== 1 || pkg.current_match_batch.selection_ambiguous) issues.push({ code: `${label}.batch`, message: '开局对象批次不唯一。' })
  if (pkg.current_match_cards?.length !== 82) issues.push({ code: `${label}.card_count`, message: `应有 82 个开局实例，实际 ${pkg.current_match_cards?.length ?? 0}。` })
  return issues
}

export function convertControlledMulliganPair(before: PrivateStatePackage, after: PrivateStatePackage): ReplayPackage {
  const issues = [...validatePackage(before, 'before'), ...validatePackage(after, 'after')]
  if (before.process_started_at !== after.process_started_at) issues.push({ code: 'pair.process', message: '两帧不属于同一游戏进程。' })
  if (before.match_identity !== after.match_identity) issues.push({ code: 'pair.match', message: '两帧不属于同一对局。' })
  if (zoneCounts(before) !== zoneCounts(after)) issues.push({ code: 'pair.zone_counts', message: '换牌前后区域数量不守恒。' })
  if (before.actions.at(-1)?.action_type !== 'XStartOfGame') issues.push({ code: 'before.action', message: '前帧不是 XStartOfGame 锚点。' })
  if (after.actions.length < before.actions.length || after.actions.length > before.actions.length + 1) issues.push({ code: 'pair.actions', message: '动作水位不符合紧邻换牌帧。' })
  if (issues.length) throw new StatePairConversionError(issues)

  const runtime = new Map([...runtimeCardsById(before), ...runtimeCardsById(after)])
  const names = Object.fromEntries([...runtime].map(([id, card]) => {
    const slug = classSlug(card.class)
    return [id, (slug && knownNames[slug]) ?? slug ?? `CardID ${id}`]
  }))
  const matchIdentity = before.match_identity!
  let subAction
  try {
    subAction = inferMulliganReplace(before.current_match_cards, after.current_match_cards, {
      side: 'my', probeSide: 1, deckLocation: 1, handLocation: 3, names, instanceNamespace: `${matchIdentity}:card`,
    })
  } catch (error) {
    throw new StatePairConversionError([{ code: 'pair.mulligan_diff', message: error instanceof Error ? error.message : String(error) }])
  }
  const frame0 = frameFromPackage(before)
  const renderedCardCount = frame0.my.deck.length + frame0.my.hand.length + frame0.my.support.length
    + (frame0.my.discard?.length ?? 0) + frame0.enemy.deck.length + frame0.enemy.hand.length + frame0.enemy.support.length
    + (frame0.enemy.discard?.length ?? 0) + frame0.frontline.length
  const unrenderedCards = before.current_match_cards.filter((card) => card.side === 0).map((card) => ({
    instanceId: `${matchIdentity}:card:${card.card_id}`,
    cardId: card.card_id,
    side: card.side,
    location: card.location,
    class: card.class,
    reason: 'side-effect holder 尚无 V1 可渲染区域',
  }))
  const invariantFailures = checkInvariants(frame0).filter((item) => item.status === 'fail')
  if (invariantFailures.length) throw new StatePairConversionError(invariantFailures.map((item) => ({ code: `frame0.${item.code}`, message: item.message })))
  return {
    formatVersion: '1.0',
    ruleVersion: '0.2.0',
    match: { id: matchIdentity, label: '私服受控单卡换牌', capturedAt: before.exported_at_utc },
    frame0,
    actions: [{ idx: after.actions.length, type: 'CONTROLLED_MULLIGAN_DIFF', summary: subAction.summary, zActions: [subAction] }],
    capture: {
      source: 'controlled-private-state-package-pair',
      inputCardCount: before.current_match_cards.length,
      renderedCardCount,
      unrenderedCards,
    },
  }
}
