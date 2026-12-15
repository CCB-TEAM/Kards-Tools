import type { BurnFromDeckSubAction, DrawFromDeckSubAction, Side } from './types'
import type { ProbeCardState } from './mulligan'

export interface RuntimeProbeCard extends ProbeCardState {
  class?: string
  instance_key?: string
  movement_left?: number
}

export interface CardFlowTruth {
  cardId: number
  drawKind: 'normal' | 'effect' | 'unknown'
  expectedType: 'draw' | 'burn'
  name?: string
}

export interface CardFlowConfig {
  side: Side
  probeSide: number
  deckLocation: number
  handLocation: number
  discardLocation: number
  instanceNamespace: string
  truths?: CardFlowTruth[]
}

export type InferredCardFlow = DrawFromDeckSubAction | BurnFromDeckSubAction

function runtimeMap(cards: RuntimeProbeCard[]): Map<number, RuntimeProbeCard> {
  return new Map(cards.filter((card) => card.class && card.class !== 'BaseCardObject').map((card) => [card.card_id, card]))
}

export function inferCardFlows(
  beforeRuntimeCards: RuntimeProbeCard[],
  afterRuntimeCards: RuntimeProbeCard[],
  config: CardFlowConfig,
): InferredCardFlow[] {
  const before = runtimeMap(beforeRuntimeCards)
  const after = runtimeMap(afterRuntimeCards)
  const truthById = new Map((config.truths ?? []).map((truth) => [truth.cardId, truth]))
  const results: InferredCardFlow[] = []
  for (const [cardId, beforeCard] of before) {
    const afterCard = after.get(cardId)
    if (!afterCard || beforeCard.side !== config.probeSide || afterCard.side !== config.probeSide) continue
    if (beforeCard.location !== config.deckLocation) continue
    const truth = truthById.get(cardId)
    const name = truth?.name ?? afterCard.class?.replace(/_C$/, '') ?? `CardID ${cardId}`
    if (afterCard.location === config.handLocation) {
      if (truth && truth.expectedType !== 'draw') throw new Error(`CardID ${cardId} 的人工真值与手牌迁移冲突。`)
      results.push({
        sequence: results.length,
        type: 'DRAW_FROM_DECK',
        summary: `${name}：牌库 → 手牌槽 ${afterCard.location_number}`,
        raw: { source: 'named-runtime-object-diff', cardId, class: afterCard.class, from: { location: beforeCard.location, locationNumber: beforeCard.location_number }, to: { location: afterCard.location, locationNumber: afterCard.location_number } },
        payload: { side: config.side, cardInstanceId: `${config.instanceNamespace}:${cardId}`, fromDeckIndex: beforeCard.location_number, toHandIndex: afterCard.location_number, drawKind: truth?.drawKind ?? 'unknown' },
      })
    } else if (afterCard.location === config.discardLocation) {
      if (truth && truth.expectedType !== 'burn') throw new Error(`CardID ${cardId} 的人工真值与爆牌迁移冲突。`)
      results.push({
        sequence: results.length,
        type: 'BURN_FROM_DECK',
        summary: `${name}：牌库 → 弃牌/溢出区 ${afterCard.location_number}`,
        raw: { source: 'named-runtime-object-diff', cardId, class: afterCard.class, from: { location: beforeCard.location, locationNumber: beforeCard.location_number }, to: { location: afterCard.location, locationNumber: afterCard.location_number } },
        payload: { side: config.side, cardInstanceId: `${config.instanceNamespace}:${cardId}`, fromDeckIndex: beforeCard.location_number, toDiscardIndex: afterCard.location_number, drawKind: truth?.drawKind ?? 'unknown' },
      })
    }
  }
  return results.sort((left, right) => left.payload.cardInstanceId.localeCompare(right.payload.cardInstanceId)).map((item, sequence) => ({ ...item, sequence }))
}
