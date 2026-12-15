// 从 AllMatchActions 提取人类可读事件：用于时间轴与卡牌战斗记录。

interface RawSubAction { name?: string; [key: string]: unknown }
export interface RawAction { idx?: number; action_type?: string; sub_actions?: RawSubAction[]; [key: string]: unknown }

export interface HistoryEvent {
  idx: number
  actionType: string
  kind: string
  summary: string
  cardIds: number[]
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function nameOf(names: Record<number, string> | undefined, cardId: number): string {
  return names?.[cardId] ?? `CardID ${cardId}`
}

function num(sub: Record<string, unknown>, key: string): number | undefined {
  const value = sub[key]
  return typeof value === 'number' ? value : undefined
}

function str(sub: Record<string, unknown>, key: string): string | undefined {
  const value = sub[key]
  return typeof value === 'string' ? value : undefined
}

function summarizeSub(sub: Record<string, unknown>, names?: Record<number, string>): string {
  switch (sub.name) {
    case 'ZActionAttackCard': {
      const attacker = num(sub, 'attackerCardID')
      const defender = num(sub, 'defenderCardID')
      const damageDefender = num(sub, 'damageDefender')
      const damageAttacker = num(sub, 'damageAttacker')
      const parts = []
      if (attacker !== undefined && defender !== undefined) parts.push(`${nameOf(names, attacker)} 攻击 ${nameOf(names, defender)}`)
      if (damageDefender !== undefined) parts.push(`对目标造成 ${damageDefender} 点伤害`)
      if (damageAttacker !== undefined && damageAttacker > 0) parts.push(`自身受反击 ${damageAttacker} 点`)
      if (sub.attackerDestroyed === 1) parts.push('攻击者被摧毁')
      if (sub.defenderDestroyed === 1) parts.push('目标被摧毁')
      return parts.join('；')
    }
    case 'ZActionPlayCardFromHand': {
      const cardId = num(sub, 'cardID')
      const location = str(sub, 'location')
      return cardId === undefined ? '打出卡牌' : `${nameOf(names, cardId)} 打出到 ${location ?? '未知位置'}`
    }
    case 'ZActionMoveCardToNewLocation': {
      const cardId = num(sub, 'cardID')
      const from = str(sub, 'oldLocation')
      const to = str(sub, 'newLocation')
      const reason = str(sub, 'moveReason')
      if (cardId === undefined) return '卡牌移动'
      const route = from && to ? `${from} → ${to}` : ''
      return `${nameOf(names, cardId)} ${route}${reason ? `（${reason}）` : ''}`
    }
    case 'ZActionDrawCardFromDeck': {
      const cardId = num(sub, 'cardID')
      const side = str(sub, 'side')
      return cardId === undefined ? '抽牌' : `${nameOf(names, cardId)} 抽入${side === 'left' ? '左' : side === 'right' ? '右' : ''}方手牌`
    }
    case 'ZActionChangeKredits': {
      const side = str(sub, 'side')
      const oldKredits = num(sub, 'oldKredits')
      const newKredits = num(sub, 'newKredits')
      const sideLabel = side === 'left' ? '左方' : side === 'right' ? '右方' : '一方'
      return `${sideLabel}资源 ${oldKredits ?? '?'} → ${newKredits ?? '?'}`
    }
    case 'ZActionGainAttack': {
      const cardId = num(sub, 'cardID')
      const value = num(sub, 'newAttackValue')
      const changeType = str(sub, 'changeType')
      return cardId === undefined ? '攻击力增益' : `${nameOf(names, cardId)} 攻击力→${value ?? '?'}（${changeType ?? '增益'}）`
    }
    case 'ZActionGainDefense': {
      const cardId = num(sub, 'cardID')
      const value = num(sub, 'newDefenseValue')
      const changeType = str(sub, 'changeType')
      return cardId === undefined ? '防御力增益' : `${nameOf(names, cardId)} 防御力→${value ?? '?'}（${changeType ?? '增益'}）`
    }
    case 'ZActionDamageCard': {
      const cardId = num(sub, 'cardID')
      const damage = num(sub, 'damage')
      const oldDefense = num(sub, 'oldDefense')
      if (cardId === undefined) return '单体伤害'
      const newDefense = oldDefense !== undefined && damage !== undefined ? Math.max(0, oldDefense - damage) : undefined
      return `${nameOf(names, cardId)} 受到 ${damage ?? '?'} 点伤害${newDefense !== undefined ? `（防御 ${oldDefense} → ${newDefense}）` : ''}${sub.destroyed === 1 ? '，被摧毁' : ''}`
    }
    case 'ZActionDamageMultipleCards': {
      const ids = String(sub.damageReceiverIDs ?? '').split(';').map(Number).filter(Number.isFinite)
      const damages = String(sub.damageReceived ?? '').split(';')
      const targets = ids.map((id, index) => `${nameOf(names, id)}-${damages[index] ?? '?'}`).join('，')
      return `范围伤害：${targets}`
    }
    case 'ZActionChangeOperationCost': {
      const cardId = num(sub, 'cardID')
      const value = num(sub, 'operationCost')
      return cardId === undefined ? '行动花费变化' : `${nameOf(names, cardId)} 行动花费→${value ?? '?'}`
    }
    default:
      return String(sub.name ?? '未知事件')
  }
}

function extractCardIds(sub: Record<string, unknown>): number[] {
  const result: number[] = []
  for (const key of ['cardID', 'attackerCardID', 'defenderCardID', 'instigatorID']) {
    const value = num(sub, key)
    if (value !== undefined && value !== 0) result.push(value)
  }
  if (sub.name === 'ZActionDamageMultipleCards' && typeof sub.damageReceiverIDs === 'string') {
    for (const part of sub.damageReceiverIDs.split(';')) {
      const value = Number(part)
      if (Number.isFinite(value) && value !== 0) result.push(value)
    }
  }
  return [...new Set(result)]
}

export function collectEvents(actions: RawAction[], names?: Record<number, string>): HistoryEvent[] {
  const events: HistoryEvent[] = []
  for (const action of actions) {
    const idx = typeof action.idx === 'number' ? action.idx : -1
    const actionType = action.action_type ?? 'UNKNOWN'
    for (const sub of action.sub_actions ?? []) {
      if (!isRecord(sub)) continue
      events.push({
        idx,
        actionType,
        kind: sub.name ?? 'unknown',
        summary: summarizeSub(sub, names),
        cardIds: extractCardIds(sub),
      })
    }
  }
  return events
}

export function extractTimeline(actions: RawAction[], names?: Record<number, string>): HistoryEvent[] {
  return collectEvents(actions, names)
}

export function extractCardEvents(actions: RawAction[], cardId: number, names?: Record<number, string>): HistoryEvent[] {
  return collectEvents(actions, names).filter((event) => event.cardIds.includes(cardId))
}
