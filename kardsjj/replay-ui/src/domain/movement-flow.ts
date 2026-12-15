import type { RuntimeProbeCard } from './card-flow'
import type { MoveBetweenLinesSubAction, Side } from './types'

export interface MovementConfig {
  side: Side
  probeSide: number
  supportLocation: number
  frontlineLocation: number
  instanceNamespace: string
  truth: { cardId: number; name?: string }
}

function namedCard(cards: RuntimeProbeCard[], cardId: number): RuntimeProbeCard | undefined {
  return cards.find((card) => card.card_id === cardId && card.class && card.class !== 'BaseCardObject')
}

export function inferMovement(beforeCards: RuntimeProbeCard[], afterCards: RuntimeProbeCard[], config: MovementConfig): MoveBetweenLinesSubAction {
  const before = namedCard(beforeCards, config.truth.cardId)
  const after = namedCard(afterCards, config.truth.cardId)
  if (!before || !after) throw new Error(`CardID ${config.truth.cardId} 缺少移动前或移动后的具名运行时对象。`)
  if (!before.instance_key || before.instance_key !== after.instance_key) throw new Error(`CardID ${config.truth.cardId} 的实例地址不稳定，不能推断移动。`)
  if (before.side !== config.probeSide || after.side !== config.probeSide) throw new Error(`CardID ${config.truth.cardId} 的玩家归属发生变化。`)

  const zone = (location: number) => location === config.supportLocation
    ? `${config.side}.support` as const
    : location === config.frontlineLocation ? 'shared.frontline' as const : null
  const fromZone = zone(before.location)
  const toZone = zone(after.location)
  if (!fromZone || !toZone || fromZone === toZone) throw new Error(`CardID ${config.truth.cardId} 没有发生合法阵线迁移。`)

  const name = config.truth.name ?? after.class?.replace(/_C$/, '') ?? `CardID ${config.truth.cardId}`
  return {
    sequence: 0,
    type: 'MOVE_BETWEEN_LINES',
    summary: `${name}：${fromZone} → ${toZone} 位置 ${after.location_number}`,
    raw: {
      source: 'named-runtime-object-diff', cardId: config.truth.cardId, class: after.class,
      stableInstanceKey: after.instance_key,
      from: { location: before.location, locationNumber: before.location_number, movementLeft: before.movement_left },
      to: { location: after.location, locationNumber: after.location_number, movementLeft: after.movement_left },
    },
    payload: { side: config.side, cardInstanceId: `${config.instanceNamespace}:${config.truth.cardId}`, fromZone, toZone, insertIndex: after.location_number },
  }
}
