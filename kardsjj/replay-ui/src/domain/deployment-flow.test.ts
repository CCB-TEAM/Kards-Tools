import { describe, expect, it } from 'vitest'
import beforeText from '../../../evidence/replay-private-draw-v41-20260814/turn7-start.json?raw'
import afterText from '../../../evidence/replay-private-deploy-v42-20260814/deploy-after-turn12.json?raw'
import moveAfterText from '../../../evidence/replay-private-move-v43-20260814/move-after.json?raw'
import secondDeployAfterText from '../../../evidence/replay-private-second-unit-v44-20260814/second-unit-deploy-after.json?raw'
import secondFrontlineAfterText from '../../../evidence/replay-private-second-frontline-v45-20260814/second-frontline-after.json?raw'
import supportLeftAfterText from '../../../evidence/replay-private-support-left-v46-20260814/support-left-after.json?raw'
import type { RuntimeProbeCard } from './card-flow'
import { inferDeployment } from './deployment-flow'

interface Package { match_identity: string; logic_cards: RuntimeProbeCard[] }
const before = JSON.parse(beforeText) as Package
const after = JSON.parse(afterText) as Package
const moveAfter = JSON.parse(moveAfterText) as Package
const secondDeployAfter = JSON.parse(secondDeployAfterText) as Package
const secondFrontlineAfter = JSON.parse(secondFrontlineAfterText) as Package
const supportLeftAfter = JSON.parse(supportLeftAfterText) as Package

describe('named runtime deployment inference', () => {
  it('captures the controlled Ar 196 deployment into the left support slot', () => {
    const action = inferDeployment(before.logic_cards, after.logic_cards, {
      side: 'my', probeSide: 1, handLocation: 3, supportLocation: 5, frontlineLocation: 7,
      instanceNamespace: `${before.match_identity}:card`, truth: { cardId: 18, name: 'Ar 196' },
    })
    expect(action).toMatchObject({
      type: 'DEPLOY_FROM_HAND',
      payload: { cardInstanceId: `${before.match_identity}:card:18`, toZone: 'my.support', insertIndex: 0 },
      raw: { from: { location: 3, locationNumber: 5 }, to: { location: 5, locationNumber: 0 } },
    })
  })

  it('rejects a different runtime address instead of guessing identity', () => {
    const changed = structuredClone(after.logic_cards)
    const card = changed.find((item) => item.card_id === 18 && item.class !== 'BaseCardObject')!
    card.instance_key = 'uobject:changed'
    expect(() => inferDeployment(before.logic_cards, changed, {
      side: 'my', probeSide: 1, handLocation: 3, supportLocation: 5, frontlineLocation: 7,
      instanceNamespace: `${before.match_identity}:card`, truth: { cardId: 18 },
    })).toThrow('同一实例')
  })

  it('captures Finnish Boys deployed to the right of HQ', () => {
    const action = inferDeployment(moveAfter.logic_cards, secondDeployAfter.logic_cards, {
      side: 'my', probeSide: 1, handLocation: 3, supportLocation: 5, frontlineLocation: 7,
      instanceNamespace: `${moveAfter.match_identity}:card`, truth: { cardId: 28, name: '芬兰男孩步兵团' },
    })
    expect(action).toMatchObject({
      payload: { cardInstanceId: `${moveAfter.match_identity}:card:28`, toZone: 'my.support', insertIndex: 1 },
      raw: { from: { location: 3, locationNumber: 2 }, to: { location: 5, locationNumber: 1 } },
    })
  })

  it('inserts the second Finnish Boys left of HQ and shifts HQ right', () => {
    const action = inferDeployment(secondFrontlineAfter.logic_cards, supportLeftAfter.logic_cards, {
      side: 'my', probeSide: 1, handLocation: 3, supportLocation: 5, frontlineLocation: 7,
      instanceNamespace: `${secondFrontlineAfter.match_identity}:card`, truth: { cardId: 29, name: '芬兰男孩步兵团' },
    })
    expect(action).toMatchObject({
      payload: { cardInstanceId: `${secondFrontlineAfter.match_identity}:card:29`, toZone: 'my.support', insertIndex: 0 },
      raw: { from: { location: 3, locationNumber: 6 }, to: { location: 5, locationNumber: 0 } },
    })
    const hqBefore = secondFrontlineAfter.logic_cards.find((card) => card.card_id === 1 && card.class !== 'BaseCardObject')!
    const hqAfter = supportLeftAfter.logic_cards.find((card) => card.card_id === 1 && card.class !== 'BaseCardObject')!
    expect([hqBefore.location_number, hqAfter.location_number]).toEqual([0, 1])
    expect(hqAfter.instance_key).toBe(hqBefore.instance_key)
  })
})
