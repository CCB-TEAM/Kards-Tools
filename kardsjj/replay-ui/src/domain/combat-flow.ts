import type { AttackCardSubAction } from './types'

interface RawSubAction { name?: string; [key: string]: unknown }
interface RawAction { idx: number; action_type?: string; sub_actions?: RawSubAction[]; [key: string]: unknown }

export function inferAttackAction(actions: RawAction[], instanceNamespace: string, names: Record<number, string> = {}): AttackCardSubAction {
  const action = [...actions].reverse().find((item) => item.action_type === 'XActionAttackCard')
  const sub = action?.sub_actions?.find((item) => item.name === 'ZActionAttackCard')
  if (!action || !sub) throw new Error('动作流中找不到 XActionAttackCard/ZActionAttackCard。')
  const number = (key: string) => {
    const value = sub[key]
    if (typeof value !== 'number') throw new Error(`攻击动作缺少数值字段 ${key}。`)
    return value
  }
  const attackerCardID = number('attackerCardID')
  const defenderCardID = number('defenderCardID')
  const bool = (key: string) => number(key) !== 0
  return {
    sequence: 0,
    type: 'ATTACK_CARD',
    summary: `${names[attackerCardID] ?? `CardID ${attackerCardID}`} 攻击 ${names[defenderCardID] ?? `CardID ${defenderCardID}`}`,
    raw: { source: 'all-match-actions', actionIdx: action.idx, actionType: action.action_type, subAction: structuredClone(sub) },
    payload: {
      attackerInstanceId: `${instanceNamespace}:${attackerCardID}`,
      defenderInstanceId: `${instanceNamespace}:${defenderCardID}`,
      damageDefender: number('damageDefender'), damageAttacker: number('damageAttacker'),
      attackerAttackLeft: number('attackerAttackLeft'), attackerDestroyed: bool('attackerDestroyed'), defenderDestroyed: bool('defenderDestroyed'),
    },
  }
}
