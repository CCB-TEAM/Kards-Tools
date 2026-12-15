import { describe, expect, it } from 'vitest'
import turn3BeforeText from '../../../evidence/replay-private-draw-v41-20260814/turn3-before.json?raw'
import turn3AfterText from '../../../evidence/replay-private-draw-v41-20260814/turn3-after.json?raw'
import turn5Text from '../../../evidence/replay-private-draw-v41-20260814/turn5-start.json?raw'
import turn7Text from '../../../evidence/replay-private-draw-v41-20260814/turn7-start.json?raw'
import { inferCardFlows, type RuntimeProbeCard } from './card-flow'

interface Package { match_identity: string; logic_cards: RuntimeProbeCard[] }
const turn3Before = JSON.parse(turn3BeforeText) as Package
const turn3After = JSON.parse(turn3AfterText) as Package
const turn5 = JSON.parse(turn5Text) as Package
const turn7 = JSON.parse(turn7Text) as Package

describe('named runtime card flow inference', () => {
  it('separates the normal draw and Front and Homeland effect draw', () => {
    const flows = inferCardFlows(turn3Before.logic_cards, turn3After.logic_cards, {
      side: 'my', probeSide: 1, deckLocation: 1, handLocation: 3, discardLocation: 8, instanceNamespace: `${turn3Before.match_identity}:card`,
      truths: [
        { cardId: 18, expectedType: 'draw', drawKind: 'normal', name: 'Ar 196' },
        { cardId: 9, expectedType: 'draw', drawKind: 'effect', name: '前线与家乡' },
      ],
    })
    expect(flows.map((flow) => [flow.type, flow.payload.cardInstanceId, flow.payload.drawKind])).toEqual([
      ['DRAW_FROM_DECK', `${turn3Before.match_identity}:card:18`, 'normal'],
      ['DRAW_FROM_DECK', `${turn3Before.match_identity}:card:9`, 'effect'],
    ])
  })

  it('captures enemy Front and Homeland overflow as a burn', () => {
    const flows = inferCardFlows(turn3After.logic_cards, turn5.logic_cards, {
      side: 'enemy', probeSide: 2, deckLocation: 2, handLocation: 4, discardLocation: 8, instanceNamespace: `${turn3Before.match_identity}:card`,
      truths: [{ cardId: 49, expectedType: 'burn', drawKind: 'effect', name: '前线与家乡' }],
    })
    expect(flows).toContainEqual(expect.objectContaining({ type: 'BURN_FROM_DECK', payload: expect.objectContaining({ cardInstanceId: `${turn3Before.match_identity}:card:49`, drawKind: 'effect' }) }))
  })

  it('captures the second Molotov automatic discard as a distinct instance', () => {
    const flows = inferCardFlows(turn5.logic_cards, turn7.logic_cards, {
      side: 'my', probeSide: 1, deckLocation: 1, handLocation: 3, discardLocation: 8, instanceNamespace: `${turn3Before.match_identity}:card`,
      truths: [{ cardId: 35, expectedType: 'burn', drawKind: 'effect', name: '莫洛托夫鸡尾酒' }],
    })
    expect(flows).toContainEqual(expect.objectContaining({ type: 'BURN_FROM_DECK', payload: expect.objectContaining({ cardInstanceId: `${turn3Before.match_identity}:card:35` }) }))
  })
})
