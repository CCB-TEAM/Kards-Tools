import { describe, expect, it } from 'vitest'
import beforeText from '../../../evidence/replay-private-mulligan-v37-20260814/mulligan-before.json?raw'
import afterText from '../../../evidence/replay-private-mulligan-v37-20260814/mulligan-after-confirm.json?raw'
import reorderStateText from '../../../evidence/replay-private-unit-combat-v49-20260814/state-after-reorder-165152.json?raw'
import { applySubAction } from './replay'
import { convertControlledMulliganPair, frameFromPackage, inferMySideNumber, StatePairConversionError, type PrivateStatePackage } from './state-package'

const before = JSON.parse(beforeText) as PrivateStatePackage
const after = JSON.parse(afterText) as PrivateStatePackage

describe('strict private state package converter', () => {
  it('converts the controlled pair into a namespaced replay', () => {
    const replay = convertControlledMulliganPair(before, after)
    const action = replay.actions[0].zActions[0]
    expect(replay.match.id).toBe(before.match_identity)
    expect(action.type).toBe('MULLIGAN_REPLACE')
    if (action.type !== 'MULLIGAN_REPLACE') throw new Error('expected mulligan action')
    expect(action.payload.returnedCardInstanceId).toBe(`${before.match_identity}:card:16`)
    const result = applySubAction(replay.frame0, action)
    expect(result.state.my.hand[0].name).toBe('芬兰男孩步兵团')
    expect(result.state.my.deck).toHaveLength(replay.frame0.my.deck.length)
    expect(replay.capture).toMatchObject({ inputCardCount: 82, renderedCardCount: 80 })
    expect(replay.capture?.unrenderedCards).toHaveLength(2)
    expect((replay.capture?.renderedCardCount ?? 0) + (replay.capture?.unrenderedCards.length ?? 0)).toBe(82)
  })

  it('rejects a pair from different matches with a problem code', () => {
    const polluted = structuredClone(after)
    polluted.match_identity = 'different-match'
    expect(() => convertControlledMulliganPair(before, polluted)).toThrow(StatePairConversionError)
    try { convertControlledMulliganPair(before, polluted) } catch (error) {
      expect((error as StatePairConversionError).issues.map((issue) => issue.code)).toContain('pair.match')
    }
  })

  it('rejects a non-unique batch', () => {
    const polluted = structuredClone(after)
    polluted.current_match_batch!.valid_batch_count = 2
    expect(() => convertControlledMulliganPair(before, polluted)).toThrow('after.batch')
  })

  it('infers the local side=2 (right) from the owned StartOfTurn', () => {
    const pkg = JSON.parse(reorderStateText) as PrivateStatePackage
    expect(inferMySideNumber(pkg)).toBe(2)
  })

  it('falls back to side=1 when no owned StartOfTurn carries a side', () => {
    const pkg = { ...before, actions: [] } as PrivateStatePackage
    expect(inferMySideNumber(pkg)).toBe(1)
  })

  it('builds a full frame0 from named logic_cards when the opening batch is recycled', () => {
    const pkg = JSON.parse(reorderStateText) as PrivateStatePackage
    expect(pkg.current_match_cards).toHaveLength(0)
    const frame0 = frameFromPackage(pkg)
    expect(frame0.my.support.map((card) => card.name)).toEqual(['长春总部'])
    expect(frame0.my.support[0].kind).toBe('hq')
    expect(frame0.frontline.map((card) => card.name)).toEqual(['横镇第三特别陆战队', '马来银轮部队'])
    expect(frame0.my.discard?.map((card) => card.name)).toEqual(['马来银轮部队', '35(t)指挥车'])
    expect(frame0.enemy.support.map((card) => card.name)).toEqual(['第 95 山地工兵营', '柏林总部', '第 957 国民掷弹兵团'])
    expect(frame0.enemy.support[1].kind).toBe('hq')
    expect(frame0.enemy.support[0].kind).toBe('unit')
    expect(frame0.enemy.discard?.map((card) => card.name)).toEqual(['黄鼠狼 III H 型'])
  })

  it('applies ZActionGainAttack to unit attack values', () => {
    const pkg = {
      format: 'kards-private-state-package/v1',
      match_identity: 'test-gain',
      exported_at_utc: '2026-08-14T00:00:00Z',
      match_ambiguous: false,
      current_match_cards: [],
      logic_cards: [
        { card_id: 55, side: 2, location: 7, location_number: 0, class: 'card_unit_22_infantry_C', attack: 2, defense: 1 },
        { card_id: 62, side: 2, location: 7, location_number: 1, class: 'card_unit_panzer_35t_commander_C', attack: 2, defense: 2 },
      ],
      actions: [
        { action_type: 'XActionPlayCardFromHand', sub_actions: [{ name: 'ZActionGainAttack', cardID: 55, newAttackValue: 3, gained: 1, instigatorID: 76 }] },
        { action_type: 'XActionPlayCardFromHand', sub_actions: [{ name: 'ZActionGainAttack', cardID: 62, newAttackValue: 3, gained: 1, instigatorID: 76 }] },
      ],
    } as unknown as PrivateStatePackage
    const frame0 = frameFromPackage(pkg)
    expect(frame0.frontline.map((card) => card.attack)).toEqual([3, 3])
  })

  it('applies ZActionGainDefense and maps operation cost / action points', () => {
    const pkg = {
      format: 'kards-private-state-package/v1',
      match_identity: 'test-gain-defense',
      exported_at_utc: '2026-08-14T00:00:00Z',
      match_ambiguous: false,
      current_match_cards: [],
      logic_cards: [
        { card_id: 55, side: 2, location: 7, location_number: 0, class: 'card_unit_22_infantry_C', attack: 2, defense: 1, operation_cost: 1, attack_left: 0, movement_left: 1 },
      ],
      actions: [
        { action_type: 'XActionPlayCardFromHand', sub_actions: [{ name: 'ZActionGainDefense', cardID: 55, newDefenseValue: 2, gained: 1, instigatorID: 56 }] },
      ],
    } as unknown as PrivateStatePackage
    const frame0 = frameFromPackage(pkg)
    const card = frame0.frontline[0]
    expect(card.defense).toBe(2)
    expect(card.operationCost).toBe(1)
    expect(card.attackLeft).toBe(0)
    expect(card.movementLeft).toBe(1)
  })

  it('applies area damage (ZActionDamageMultipleCards) to defense values', () => {
    const pkg = {
      format: 'kards-private-state-package/v1',
      match_identity: 'test-damage',
      exported_at_utc: '2026-08-14T00:00:00Z',
      match_ambiguous: false,
      current_match_cards: [],
      logic_cards: [
        { card_id: 1, side: 2, location: 6, location_number: 1, class: 'card_location_berlin_C', attack: 0, defense: 20 },
        { card_id: 2, side: 2, location: 6, location_number: 2, class: 'card_unit_158_nachschub_C', attack: 0, defense: 4 },
      ],
      actions: [
        { action_type: 'XActionStartOfTurn', sub_actions: [{ name: 'ZActionChangeKredits' }], 'data.side': 'left' },
        { action_type: 'XActionPlayCardFromHand', sub_actions: [{ name: 'ZActionDamageMultipleCards', damageReceived: '2;2', damageReceiverIDs: '1;2', oldDefense: '20;4', destroyed: '0;0', attackerID: 44 }] },
      ],
    } as unknown as PrivateStatePackage
    const frame0 = frameFromPackage(pkg)
    const berlin = frame0.enemy.support.find((card) => card.name === '柏林总部')
    const nachschub = frame0.enemy.support.find((card) => card.name === '第 158 补给营')
    expect(berlin?.defense).toBe(18)
    expect(nachschub?.defense).toBe(2)
  })

  it('applies ZActionAttackCard damage to an HQ across multiple attacks', () => {
    const pkg = {
      format: 'kards-private-state-package/v1',
      match_identity: 'test-hq-attacks',
      exported_at_utc: '2026-08-14T00:00:00Z',
      match_ambiguous: false,
      current_match_cards: [],
      logic_cards: [
        { card_id: 1, side: 2, location: 6, location_number: 1, class: 'card_location_berlin_C', attack: 0, defense: 20 },
      ],
      actions: [
        { action_type: 'XActionStartOfTurn', sub_actions: [{ name: 'ZActionChangeKredits' }], 'data.side': 'left' },
        { action_type: 'XActionAttackCard', sub_actions: [{ name: 'ZActionAttackCard', defenderCardID: 1, damageDefender: 2, defenderDefense: 20, defenderDestroyed: 0 }] },
        { action_type: 'XActionAttackCard', sub_actions: [{ name: 'ZActionAttackCard', defenderCardID: 1, damageDefender: 2, defenderDefense: 18, defenderDestroyed: 0 }] },
        { action_type: 'XActionAttackCard', sub_actions: [{ name: 'ZActionAttackCard', defenderCardID: 1, damageDefender: 2, defenderDefense: 16, defenderDestroyed: 0 }] },
      ],
    } as unknown as PrivateStatePackage
    const frame0 = frameFromPackage(pkg)
    const hq = frame0.enemy.support.find((card) => card.name === '柏林总部')
    expect(hq?.defense).toBe(14)
  })

  it('maps has_fury to the 奋战 keyword', () => {
    const pkg = {
      format: 'kards-private-state-package/v1',
      match_identity: 'test-fury',
      exported_at_utc: '2026-08-14T00:00:00Z',
      match_ambiguous: false,
      current_match_cards: [],
      logic_cards: [
        { card_id: 58, side: 2, location: 7, location_number: 0, class: 'card_unit_41st_bicycle_regiment_C', attack: 1, defense: 1, has_fury: true, has_blitz: true },
      ],
      actions: [],
    } as unknown as PrivateStatePackage
    const frame0 = frameFromPackage(pkg)
    expect(frame0.frontline[0].keywords).toEqual(expect.arrayContaining(['奋战', '闪击']))
  })
})
