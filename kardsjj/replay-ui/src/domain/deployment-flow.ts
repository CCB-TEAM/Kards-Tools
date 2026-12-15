import type { DeployFromHandSubAction, Side } from './types'
import type { RuntimeProbeCard } from './card-flow'

export interface DeploymentTruth {
  cardId: number
  name?: string
}

export interface DeploymentConfig {
  side: Side
  probeSide: number
  handLocation: number
  supportLocation: number
  frontlineLocation: number
  instanceNamespace: string
  truth: DeploymentTruth
}

function namedRuntimeById(cards: RuntimeProbeCard[]): Map<number, RuntimeProbeCard> {
  return new Map(cards.filter((card) => card.class && card.class !== 'BaseCardObject').map((card) => [card.card_id, card]))
}

export function inferDeployment(
  beforeRuntimeCards: RuntimeProbeCard[],
  afterRuntimeCards: RuntimeProbeCard[],
  config: DeploymentConfig,
): DeployFromHandSubAction {
  const before = namedRuntimeById(beforeRuntimeCards).get(config.truth.cardId)
  const after = namedRuntimeById(afterRuntimeCards).get(config.truth.cardId)
  if (!before || !after) throw new Error(`CardID ${config.truth.cardId} 缺少部署前或部署后的具名运行时对象。`)
  if (!before.instance_key || before.instance_key !== after.instance_key) throw new Error(`CardID ${config.truth.cardId} 的具名运行时对象地址发生变化，不能证明是同一实例。`)
  if (before.side !== config.probeSide || after.side !== config.probeSide) throw new Error(`CardID ${config.truth.cardId} 的玩家归属与人工真值冲突。`)
  if (before.location !== config.handLocation) throw new Error(`CardID ${config.truth.cardId} 的部署前区域不是手牌。`)

  const toZone = after.location === config.supportLocation
    ? `${config.side}.support` as const
    : after.location === config.frontlineLocation
      ? 'shared.frontline' as const
      : null
  if (!toZone) throw new Error(`CardID ${config.truth.cardId} 的部署后区域不是支援阵线或前线。`)

  const name = config.truth.name ?? after.class?.replace(/_C$/, '') ?? `CardID ${config.truth.cardId}`
  return {
    sequence: 0,
    type: 'DEPLOY_FROM_HAND',
    summary: `${name}：手牌 → ${toZone === 'shared.frontline' ? '前线' : '支援阵线'}位置 ${after.location_number}`,
    raw: {
      source: 'named-runtime-object-diff',
      cardId: config.truth.cardId,
      class: after.class,
      stableInstanceKey: after.instance_key,
      from: { location: before.location, locationNumber: before.location_number },
      to: { location: after.location, locationNumber: after.location_number },
    },
    payload: {
      side: config.side,
      cardInstanceId: `${config.instanceNamespace}:${config.truth.cardId}`,
      toZone,
      insertIndex: after.location_number,
    },
  }
}
