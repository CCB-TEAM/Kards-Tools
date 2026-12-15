import { describe, expect, it } from 'vitest'
import beforeText from '../../../evidence/replay-private-deploy-v42-20260814/deploy-after-turn12.json?raw'
import afterText from '../../../evidence/replay-private-move-v43-20260814/move-after.json?raw'
import secondDeployText from '../../../evidence/replay-private-second-unit-v44-20260814/second-unit-deploy-after.json?raw'
import secondFrontlineText from '../../../evidence/replay-private-second-frontline-v45-20260814/second-frontline-after.json?raw'
import supportLeftText from '../../../evidence/replay-private-support-left-v46-20260814/support-left-after.json?raw'
import thirdFrontlineText from '../../../evidence/replay-private-third-frontline-v47-20260814/third-frontline-middle-after.json?raw'
import type { RuntimeProbeCard } from './card-flow'
import { inferMovement } from './movement-flow'

interface Package { match_identity: string; logic_cards: RuntimeProbeCard[] }
const before = JSON.parse(beforeText) as Package
const after = JSON.parse(afterText) as Package
const secondDeploy = JSON.parse(secondDeployText) as Package
const secondFrontline = JSON.parse(secondFrontlineText) as Package
const supportLeft = JSON.parse(supportLeftText) as Package
const thirdFrontline = JSON.parse(thirdFrontlineText) as Package

describe('named runtime battlefield movement inference', () => {
  it('captures Ar 196 moving from support into the first frontline slot', () => {
    const action = inferMovement(before.logic_cards, after.logic_cards, {
      side: 'my', probeSide: 1, supportLocation: 5, frontlineLocation: 7,
      instanceNamespace: `${before.match_identity}:card`, truth: { cardId: 18, name: 'Ar 196' },
    })
    expect(action).toMatchObject({
      type: 'MOVE_BETWEEN_LINES',
      payload: { fromZone: 'my.support', toZone: 'shared.frontline', insertIndex: 0 },
      raw: { from: { location: 5, locationNumber: 0, movementLeft: 1 }, to: { location: 7, locationNumber: 0, movementLeft: 0 } },
    })
  })

  it('rejects a frame pair without an actual line change', () => {
    expect(() => inferMovement(before.logic_cards, before.logic_cards, {
      side: 'my', probeSide: 1, supportLocation: 5, frontlineLocation: 7,
      instanceNamespace: `${before.match_identity}:card`, truth: { cardId: 18 },
    })).toThrow('合法阵线迁移')
  })

  it('inserts Finnish Boys left of Ar 196 and shifts the existing unit right', () => {
    const action = inferMovement(secondDeploy.logic_cards, secondFrontline.logic_cards, {
      side: 'my', probeSide: 1, supportLocation: 5, frontlineLocation: 7,
      instanceNamespace: `${secondDeploy.match_identity}:card`, truth: { cardId: 28, name: '芬兰男孩步兵团' },
    })
    expect(action).toMatchObject({
      payload: { fromZone: 'my.support', toZone: 'shared.frontline', insertIndex: 0 },
      raw: { from: { location: 5, locationNumber: 1 }, to: { location: 7, locationNumber: 0 } },
    })
    const arBefore = secondDeploy.logic_cards.find((card) => card.card_id === 18 && card.class !== 'BaseCardObject')!
    const arAfter = secondFrontline.logic_cards.find((card) => card.card_id === 18 && card.class !== 'BaseCardObject')!
    expect([arBefore.location_number, arAfter.location_number]).toEqual([0, 1])
    expect(arAfter.instance_key).toBe(arBefore.instance_key)
  })

  it('inserts the third unit in the middle and produces contiguous 0/1/2 slots', () => {
    const action = inferMovement(supportLeft.logic_cards, thirdFrontline.logic_cards, {
      side: 'my', probeSide: 1, supportLocation: 5, frontlineLocation: 7,
      instanceNamespace: `${supportLeft.match_identity}:card`, truth: { cardId: 29, name: '芬兰男孩步兵团（二）' },
    })
    expect(action).toMatchObject({
      payload: { fromZone: 'my.support', toZone: 'shared.frontline', insertIndex: 1 },
      raw: { from: { location: 5, locationNumber: 0 }, to: { location: 7, locationNumber: 1 } },
    })
    const order = thirdFrontline.logic_cards
      .filter((card) => card.side === 1 && card.location === 7 && card.class !== 'BaseCardObject')
      .sort((left, right) => left.location_number - right.location_number)
    expect(order.map((card) => card.card_id)).toEqual([28, 29, 18])
    expect(order.map((card) => card.location_number)).toEqual([0, 1, 2])
  })
})
