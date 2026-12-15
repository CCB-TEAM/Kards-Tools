import { describe, expect, it } from 'vitest'
import attackAfterText from '../../../evidence/replay-private-hq-attack-v48-20260814/hq-attack-after.json?raw'
import { inferAttackAction } from './combat-flow'

interface Package { match_identity: string; actions: Parameters<typeof inferAttackAction>[0] }
const after = JSON.parse(attackAfterText) as Package

describe('authoritative combat action inference', () => {
  it('reads the Ar 196 attack from AllMatchActions instead of stale named objects', () => {
    const action = inferAttackAction(after.actions, `${after.match_identity}:card`, { 18: 'Ar 196', 41: '敌方总部' })
    expect(action).toMatchObject({
      type: 'ATTACK_CARD', summary: 'Ar 196 攻击 敌方总部',
      raw: { source: 'all-match-actions', actionIdx: 121 },
      payload: { damageDefender: 1, damageAttacker: 0, attackerAttackLeft: 0, attackerDestroyed: false, defenderDestroyed: false },
    })
  })

  it('rejects a package without an explicit combat subaction', () => {
    expect(() => inferAttackAction([], 'missing')).toThrow('ZActionAttackCard')
  })
})
