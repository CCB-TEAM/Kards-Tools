import { describe, expect, it } from 'vitest'
import beforeText from '../../../evidence/replay-private-mulligan-v37-20260814/mulligan-before.json?raw'
import afterText from '../../../evidence/replay-private-mulligan-v37-20260814/mulligan-after-confirm.json?raw'
import { inferMulliganReplace, type ProbeCardState } from './mulligan'
import { applySubAction } from './replay'
import type { CardInstance, GameState } from './types'

interface ProbePackage {
  current_match_cards: ProbeCardState[]
}

const before = JSON.parse(beforeText) as ProbePackage
const after = JSON.parse(afterText) as ProbePackage
const names: Record<number, string> = { 16: '狼群战术', 28: '芬兰男孩步兵团' }

function toCard(card: ProbeCardState): CardInstance {
  return {
    instanceId: `probe:${card.card_id}`,
    definitionId: `probe:${card.card_id}`,
    name: names[card.card_id] ?? `CardID ${card.card_id}`,
    owner: card.side === 1 ? 'my' : 'enemy',
    kind: 'unit',
  }
}

function frame0(): GameState {
  const myCards = before.current_match_cards.filter((card) => card.side === 1)
  return {
    my: {
      label: '我方',
      deck: myCards.filter((card) => card.location === 1).sort((a, b) => a.location_number - b.location_number).map(toCard),
      hand: myCards.filter((card) => card.location === 3).sort((a, b) => a.location_number - b.location_number).map(toCard),
      support: myCards.filter((card) => card.location === 5).map(toCard),
      discard: [],
    },
    enemy: { label: '敌方', deck: [], hand: [], support: [], discard: [] },
    frontline: [],
    trust: 'trusted',
  }
}

describe('controlled mulligan state diff', () => {
  it('infers wolfpack out and Finnish Boys in from the two real packages', () => {
    const action = inferMulliganReplace(before.current_match_cards, after.current_match_cards, {
      side: 'my', probeSide: 1, deckLocation: 1, handLocation: 3, names,
    })
    expect(action).toMatchObject({
      type: 'MULLIGAN_REPLACE',
      payload: {
        returnedCardInstanceId: 'probe:16',
        replacementCardInstanceId: 'probe:28',
        handIndex: 0,
        returnedToDeckIndex: 18,
        replacementFromDeckIndex: 22,
      },
    })
  })

  it('replays the replacement while preserving card and zone counts', () => {
    const state = frame0()
    const action = inferMulliganReplace(before.current_match_cards, after.current_match_cards, {
      side: 'my', probeSide: 1, deckLocation: 1, handLocation: 3, names,
    })
    const result = applySubAction(state, action)
    const expectedDeckIds = after.current_match_cards
      .filter((card) => card.side === 1 && card.location === 1)
      .sort((a, b) => a.location_number - b.location_number)
      .map((card) => `probe:${card.card_id}`)
    expect(result.state.my.hand.map((card) => card.instanceId)).toEqual(['probe:28', 'probe:37', 'probe:22', 'probe:40'])
    expect(result.state.my.deck.map((card) => card.instanceId)).toEqual(expectedDeckIds)
    expect(result.state.my.deck).toHaveLength(state.my.deck.length)
    expect(result.state.my.hand).toHaveLength(state.my.hand.length)
    expect(result.changes).toEqual([
      expect.objectContaining({ cardInstanceId: 'probe:16', from: 'my.hand', to: 'my.deck' }),
      expect.objectContaining({ cardInstanceId: 'probe:28', from: 'my.deck', to: 'my.hand' }),
    ])
    expect(result.invariants.every((item) => item.status === 'pass')).toBe(true)
  })

  it('rejects a polluted diff with more than one replaced hand card', () => {
    const polluted = structuredClone(after.current_match_cards)
    const second = polluted.find((card) => card.card_id === 37 && card.side === 1 && card.location === 3)
    if (!second) throw new Error('fixture missing CardID 37')
    second.card_id = 999
    expect(() => inferMulliganReplace(before.current_match_cards, polluted, {
      side: 'my', probeSide: 1, deckLocation: 1, handLocation: 3,
    })).toThrow('离开手牌的实例')
  })
})
