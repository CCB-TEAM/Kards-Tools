import { describe, expect, it } from 'vitest'
import { extractCardEvents, extractTimeline, type RawAction } from './card-history'

const actions: RawAction[] = [
  {
    idx: 20,
    action_type: 'XActionAttackCard',
    sub_actions: [
      { name: 'ZActionAttackCard', attackerCardID: 4001, defenderCardID: 31, damageDefender: 1, damageAttacker: 2, attackerDestroyed: 0, defenderDestroyed: 1 },
    ],
  },
  {
    idx: 27,
    action_type: 'XActionAttackCard',
    sub_actions: [
      { name: 'ZActionAttackCard', attackerCardID: 24, defenderCardID: 4001, damageDefender: 1, damageAttacker: 1, attackerDestroyed: 1, defenderDestroyed: 1 },
    ],
  },
  {
    idx: 23,
    action_type: 'XActionPlayCardFromHand',
    sub_actions: [{ name: 'ZActionPlayCardFromHand', cardID: 76, location: 'Board_HQLeft' }],
  },
]

const names: Record<number, string> = { 4001: '二号坦克', 31: '骑兵第15联队', 24: '横镇第三特别陆战队', 76: '九三式装甲车' }

describe('card history extraction', () => {
  it('extracts the full timeline with readable summaries', () => {
    const timeline = extractTimeline(actions, names)
    expect(timeline.map((event) => event.summary)).toEqual([
      '二号坦克 攻击 骑兵第15联队；对目标造成 1 点伤害；自身受反击 2 点；目标被摧毁',
      '横镇第三特别陆战队 攻击 二号坦克；对目标造成 1 点伤害；自身受反击 1 点；攻击者被摧毁；目标被摧毁',
      '九三式装甲车 打出到 Board_HQLeft',
    ])
  })

  it('finds every event involving a given card', () => {
    const events = extractCardEvents(actions, 4001, names)
    expect(events).toHaveLength(2)
    expect(events[0].summary).toContain('二号坦克 攻击 骑兵第15联队')
    expect(events[1].summary).toContain('横镇第三特别陆战队 攻击 二号坦克')
  })

  it('returns empty for a card with no history', () => {
    expect(extractCardEvents(actions, 999, names)).toHaveLength(0)
  })
})
