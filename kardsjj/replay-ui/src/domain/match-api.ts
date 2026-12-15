import { resolveCardData } from './card-data'
import { checkInvariants } from './replay'
import type { CardOverride } from './state-package'
import type { CardInstance, GameState, ReplayPackage, Side } from './types'

type RecordValue = Record<string, unknown>
const record = (value: unknown): value is RecordValue => typeof value === 'object' && value !== null && !Array.isArray(value)
const number = (value: unknown): number | undefined => typeof value === 'number' && Number.isFinite(value) ? value : undefined
const text = (value: unknown): string | undefined => typeof value === 'string' && value.length > 0 ? value : undefined
const bool = (value: unknown) => value === true || value === 1
const keywordFields: Record<string, string> = {
  hasBlitz: '闪击', hasGuard: '守护', hasAmbush: '伏击', hasFury: '奋战', hasShock: '震慑',
  hasSmokescreen: '烟幕', hasAlpine: '山地', hasMobilize: '动员', hasPincer: '钳击', hasSalvage: '回收',
  hasCovert: '隐蔽', hasDeployment: '部署', hasDestruction: '亡语',
}
const zoneForLocation: Record<number, 'deck' | 'hand' | 'support' | 'frontline' | 'discard'> = {
  1: 'deck', 2: 'deck', 3: 'hand', 4: 'hand', 5: 'support', 6: 'support', 7: 'frontline', 8: 'discard',
}
export interface MatchApiView {
  replay: ReplayPackage | null
  timestamp: string
  myTurn: boolean | null
  kredits: { my?: { current?: number; max?: number }; enemy?: { current?: number; max?: number } }
  warnings: string[]
  history: unknown[]
  raw: RecordValue
}

export function snapshotAge(timestamp: string, now = Date.now()): number {
  // The supplied API uses local wall time without a timezone.
  const ms = Date.parse(timestamp.replace(' ', 'T'))
  if (!Number.isFinite(ms)) throw new Error('快照缺少有效采集时间。')
  return (now - ms) / 1000
}

export function convertMatchApiSnapshot(value: unknown, overrides?: Record<string, CardOverride>): MatchApiView {
  if (!record(value)) throw new Error('快照必须是 JSON 对象。')
  if (value.error || value.ok === false) throw new Error(`API 快照错误：${String(value.error ?? '读取失败')}`)
  if (typeof value.match_active !== 'boolean' || !Array.isArray(value.card_actors)) throw new Error('不是支持的对局 API 快照：缺少 match_active/card_actors。')
  const timestamp = text(value.timestamp) ?? ''
  snapshotAge(timestamp)
  const result: MatchApiView = {
    replay: null, timestamp, myTurn: typeof value.my_turn === 'boolean' ? value.my_turn : null,
    kredits: {}, warnings: [], history: Array.isArray(value.history) ? value.history : [], raw: value,
  }
  if (!value.match_active) return result
  const k = record(value.kredits) ? value.kredits : {}
  const mySide = number(k.mine_side) ?? number(value.local_side)
  if (mySide !== 1 && mySide !== 2) throw new Error('快照未确认本机座位，无法区分敌我。')
  if (value.match_id === undefined || value.match_id === null) throw new Error('快照缺少 match_id。')
  const matchId = `match-api:${String(value.match_id)}`
  for (const [side, key] of [['my', 'mine'], ['enemy', 'enemy']] as const) {
    const resource = k[key]
    if (record(resource)) result.kredits[side] = { current: number(resource.kredits), max: number(resource.max) }
  }
  const state: GameState = {
    my: { label: '我方 · API 快照', deck: [], hand: [], support: [], discard: [] },
    enemy: { label: '敌方 · API 快照', deck: [], hand: [], support: [], discard: [] },
    frontline: [], trust: 'trusted',
  }
  const ids = new Set<number>()
  const slots = new Set<string>()
  const rows: Array<{ card: CardInstance; zone: typeof zoneForLocation[number]; slot?: number }> = []
  for (const source of value.card_actors) {
    if (!record(source)) throw new Error('卡牌列表包含非对象记录。')
    if (source.side === 0) { result.warnings.push('保留了未参与战场显示的副效对象。'); continue }
    if (source.side !== 1 && source.side !== 2) throw new Error('卡牌归属字段无效。')
    const id = number(source.CardID)
    if (id === undefined || ids.has(id)) throw new Error(`CardID 缺失或重复：${String(source.CardID)}。需重新采样确认实例。`)
    ids.add(id)
    const location = number(source.Location)
    const zone = location === undefined ? undefined : zoneForLocation[location]
    if (!zone) throw new Error(`CardID ${id} 的区域尚不支持：${String(source.Location)}。`)
    if (location! <= 6 && (location! % 2 === 1 ? 1 : 2) !== source.side) throw new Error(`CardID ${id} 的区域和归属冲突。`)
    const sourceZone = source.zone === 'dead' ? 'discard' : source.zone
    if (sourceZone && sourceZone !== zone) result.warnings.push(`CardID ${id} 的 zone 与 Location 不一致；按 Location 显示。`)
    const slot = number(source.locationNumber)
    if (slot === undefined && zone !== 'discard') throw new Error(`CardID ${id} 缺少排列位置 locationNumber。`)
    const className = text(source.class) ?? text(source.Name) ?? `unknown-${id}`
    const data = resolveCardData(className, overrides)
    const owner: Side = source.side === mySide ? 'my' : 'enemy'
    if (zone !== 'discard') {
      const key = `${zone === 'frontline' ? 'shared' : owner}:${zone}:${slot}`
      if (slots.has(key)) throw new Error(`CardID ${id} 的排列位置重复；需重新采样。`)
      slots.add(key)
    }
    const kind = source.Type === 1 || data.slug.startsWith('card_location_') ? 'hq'
      : data.official?.type === 'countermeasure' ? 'countermeasure'
      : source.Type === 2 || data.slug.startsWith('card_event_') ? 'order' : 'unit'
    const keywords = Object.entries(keywordFields).filter(([key]) => bool(source[key])).map(([, label]) => label)
    if ((number(source.heavyArmor) ?? 0) > 0) keywords.push(`重甲 ${source.heavyArmor}`)
    const effects = [bool(source.isSuppressed) && '已压制', bool(source.isImmune) && '免疫', bool(source.isReserved) && '预备'].filter(Boolean) as string[]
    const card: CardInstance = {
      instanceId: `${matchId}:card:${id}`, definitionId: data.slug, owner, kind,
      name: data.name, image: data.image,
      attack: number(source.attack), defense: kind === 'hq' ? number(source.location_defense) ?? number(source.defense) : number(source.defense),
      // Missing live values remain unknown; static numbers never overwrite runtime stats.
      cost: number(source.playCost) ?? number(source.kredits), operationCost: number(source.operationCost),
      attackLeft: number(source.attackLeft), movementLeft: number(source.movementLeft),
      rulesText: data.official ? data.rulesText : data.rulesText || text(source.description), catalogNote: data.catalogNote,
      keywords, effects,
    }
    rows.push({ card, zone, slot })
  }
  rows.sort((a, b) => (a.slot ?? 0) - (b.slot ?? 0))
  for (const row of rows) {
    const target = row.zone === 'frontline' ? state.frontline : state[row.card.owner][row.zone]!
    target.push(row.card)
  }
  for (const side of ['my', 'enemy'] as const) {
    if (state[side].support.filter(card => card.kind === 'hq').length !== 1) throw new Error(`${side === 'my' ? '我方' : '敌方'}总部缺失或重复，快照不完整。`)
  }
  const failures = checkInvariants(state).filter(item => item.status === 'fail')
  if (failures.length) throw new Error(failures.map(item => item.message).join('；'))
  result.warnings.push('牌库按位置排列；未来抽牌方向尚未验证。', 'history 是有限快照差分记录，未用作完整回放事件。', '只显示本次快照明确提供的动态数值与效果；未提供不代表没有，深层字段可能间歇缺失。')
  result.replay = {
    formatVersion: '1.0', ruleVersion: 'snapshot-api-1',
    match: { id: matchId, label: value.test_only ? '合成测试 · 只读快照' : '只读对局快照', capturedAt: timestamp }, frame0: state, actions: [],
  }
  return result
}
