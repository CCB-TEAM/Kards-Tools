import type { MulliganReplaceSubAction, Side } from './types'

export interface ProbeCardState {
  card_id: number
  side: number
  location: number
  location_number: number
}

export interface MulliganProbeConfig {
  side: Side
  probeSide: number
  deckLocation: number
  handLocation: number
  names?: Record<number, string>
  instanceNamespace?: string
}

function cardIds(cards: ProbeCardState[], side: number, location: number): number[] {
  return cards.filter((card) => card.side === side && card.location === location).map((card) => card.card_id)
}

function onlyDifference(left: number[], right: number[], label: string): number {
  const difference = left.filter((id) => !right.includes(id))
  if (difference.length !== 1) throw new Error(`${label}应当恰好有 1 张牌，实际为 ${difference.length} 张。`)
  return difference[0]
}

export function inferMulliganReplace(
  before: ProbeCardState[],
  after: ProbeCardState[],
  config: MulliganProbeConfig,
): MulliganReplaceSubAction {
  const beforeHand = cardIds(before, config.probeSide, config.handLocation)
  const afterHand = cardIds(after, config.probeSide, config.handLocation)
  if (beforeHand.length !== afterHand.length) throw new Error('换牌前后手牌数量不守恒。')

  const returnedId = onlyDifference(beforeHand, afterHand, '离开手牌的实例')
  const replacementId = onlyDifference(afterHand, beforeHand, '进入手牌的实例')
  const returnedBefore = before.find((card) => card.card_id === returnedId && card.side === config.probeSide && card.location === config.handLocation)
  const returnedAfter = after.find((card) => card.card_id === returnedId && card.side === config.probeSide && card.location === config.deckLocation)
  const replacementBefore = before.find((card) => card.card_id === replacementId && card.side === config.probeSide && card.location === config.deckLocation)
  const replacementAfter = after.find((card) => card.card_id === replacementId && card.side === config.probeSide && card.location === config.handLocation)
  if (!returnedBefore || !returnedAfter || !replacementBefore || !replacementAfter) {
    throw new Error('换出牌或换入牌没有形成 hand ↔ deck 的完整状态转换。')
  }
  if (returnedBefore.location_number !== replacementAfter.location_number) {
    throw new Error('换入牌没有进入换出牌原来的手牌槽。')
  }

  const returnedName = config.names?.[returnedId] ?? `CardID ${returnedId}`
  const replacementName = config.names?.[replacementId] ?? `CardID ${replacementId}`
  const instanceNamespace = config.instanceNamespace ?? 'probe'
  return {
    sequence: 0,
    type: 'MULLIGAN_REPLACE',
    summary: `${returnedName} → 牌库；${replacementName} → 手牌槽 ${returnedBefore.location_number}`,
    raw: {
      source: 'atomic-state-package-diff',
      returnedCardId: returnedId,
      replacementCardId: replacementId,
      returnedFrom: { location: returnedBefore.location, locationNumber: returnedBefore.location_number },
      returnedTo: { location: returnedAfter.location, locationNumber: returnedAfter.location_number },
      replacementFrom: { location: replacementBefore.location, locationNumber: replacementBefore.location_number },
      replacementTo: { location: replacementAfter.location, locationNumber: replacementAfter.location_number },
    },
    payload: {
      side: config.side,
      returnedCardInstanceId: `${instanceNamespace}:${returnedId}`,
      replacementCardInstanceId: `${instanceNamespace}:${replacementId}`,
      handIndex: returnedBefore.location_number,
      returnedToDeckIndex: returnedAfter.location_number,
      replacementFromDeckIndex: replacementBefore.location_number,
    },
  }
}
