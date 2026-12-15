import type { CardInstance, GameState, InvariantResult, ReplayPackage, ReplayProgress, ReplayStep, ReplaySubAction, Side, StateChange, StepResult, ZoneRef } from './types'

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function parseReplayPackage(value: unknown): ReplayPackage {
  if (!isRecord(value)) throw new Error('回放包根节点必须是 JSON 对象。')
  if (value.formatVersion !== '1.0') throw new Error('不支持的 formatVersion，V1 只接受 1.0。')
  if (typeof value.ruleVersion !== 'string') throw new Error('缺少 ruleVersion。')
  if (!isRecord(value.match) || typeof value.match.id !== 'string') throw new Error('缺少 match.id。')
  if (!isRecord(value.frame0)) throw new Error('缺少第 0 帧 frame0。')
  if (!Array.isArray(value.actions)) throw new Error('缺少原始动作 actions。')

  const frame0 = value.frame0 as unknown as GameState
  for (const side of ['my', 'enemy'] as const) {
    const player = frame0[side]
    if (!isRecord(player)) throw new Error(`frame0 缺少 ${side} 玩家状态。`)
    for (const zone of ['deck', 'hand', 'support'] as const) {
      if (!Array.isArray(player[zone])) throw new Error(`frame0.${side}.${zone} 必须是数组。`)
    }
    if (player.discard !== undefined && !Array.isArray(player.discard)) throw new Error(`frame0.${side}.discard 必须是数组。`)
    player.discard ??= []
  }
  if (!Array.isArray(frame0.frontline)) throw new Error('frame0.frontline 必须是数组。')
  return structuredClone(value) as unknown as ReplayPackage
}

function allCards(state: GameState): CardInstance[] {
  return [...state.my.deck, ...state.my.hand, ...state.my.support, ...(state.my.discard ?? []), ...state.enemy.deck, ...state.enemy.hand, ...state.enemy.support, ...(state.enemy.discard ?? []), ...state.frontline]
}

export function checkInvariants(state: GameState): InvariantResult[] {
  const cards = allCards(state)
  const ids = cards.map((card) => card.instanceId)
  const battlefield = [...state.enemy.support, ...state.frontline, ...state.my.support]
  const units = battlefield.filter((card) => card.kind === 'unit')
  const sideUnitCount = (side: Side) => units.filter((card) => card.owner === side).length
  const supportLegal = state.enemy.support.every((card) => card.owner === 'enemy') && state.my.support.every((card) => card.owner === 'my')

  return [
    { code: 'unique-instance', status: ids.length === new Set(ids).size ? 'pass' : 'fail', message: ids.length === new Set(ids).size ? `卡牌实例唯一（${ids.length}/${ids.length}）` : '同一卡牌实例出现在多个区域。' },
    { code: 'battlefield-capacity', status: battlefield.length <= 15 ? 'pass' : 'fail', message: `战场卡牌 ${battlefield.length}/15。` },
    { code: 'unit-capacity', status: units.length <= 13 ? 'pass' : 'fail', message: `已部署单位 ${units.length}/13。` },
    { code: 'side-unit-capacity', status: sideUnitCount('my') <= 9 && sideUnitCount('enemy') <= 9 ? 'pass' : 'fail', message: `我方单位 ${sideUnitCount('my')}/9；敌方单位 ${sideUnitCount('enemy')}/9。` },
    { code: 'support-ownership', status: supportLegal ? 'pass' : 'fail', message: supportLegal ? '双方支援阵线归属合法。' : '有单位进入不可达的敌方支援阵线。' },
  ]
}

function zoneForHand(side: Side): ZoneRef {
  return `${side}.hand`
}

export function applySubAction(state: GameState, action: ReplaySubAction): StepResult {
  const next = structuredClone(state)
  const changes: StateChange[] = []
  if (action.type === 'DEPLOY_FROM_HAND') {
    const { side, cardInstanceId, insertIndex, toZone } = action.payload
    const sourceIndex = next[side].hand.findIndex((card) => card.instanceId === cardInstanceId)
    if (sourceIndex < 0) throw new Error(`手牌中找不到实例 ${cardInstanceId}。`)
    const [card] = next[side].hand.splice(sourceIndex, 1)
    const target = toZone === 'shared.frontline' ? next.frontline : next[side].support
    target.splice(Math.max(0, Math.min(insertIndex, target.length)), 0, card)
    changes.push({ cardInstanceId, cardName: card.name, from: zoneForHand(side), to: toZone })
  }
  if (action.type === 'MULLIGAN_REPLACE') {
    const { side, returnedCardInstanceId, replacementCardInstanceId, handIndex, returnedToDeckIndex } = action.payload
    const returnedIndex = next[side].hand.findIndex((card) => card.instanceId === returnedCardInstanceId)
    const replacementIndex = next[side].deck.findIndex((card) => card.instanceId === replacementCardInstanceId)
    if (returnedIndex < 0) throw new Error(`手牌中找不到换出实例 ${returnedCardInstanceId}。`)
    if (replacementIndex < 0) throw new Error(`牌库中找不到换入实例 ${replacementCardInstanceId}。`)
    if (returnedIndex !== handIndex) throw new Error(`换出实例 ${returnedCardInstanceId} 不在声明的手牌槽 ${handIndex}。`)
    const [returnedCard] = next[side].hand.splice(returnedIndex, 1)
    const [replacementCard] = next[side].deck.splice(replacementIndex, 1)
    next[side].hand.splice(handIndex, 0, replacementCard)
    next[side].deck.splice(Math.max(0, Math.min(returnedToDeckIndex, next[side].deck.length)), 0, returnedCard)
    changes.push(
      { cardInstanceId: returnedCardInstanceId, cardName: returnedCard.name, from: `${side}.hand`, to: `${side}.deck` },
      { cardInstanceId: replacementCardInstanceId, cardName: replacementCard.name, from: `${side}.deck`, to: `${side}.hand` },
    )
  }
  if (action.type === 'MOVE_BETWEEN_LINES') {
    const { side, cardInstanceId, fromZone, toZone, insertIndex } = action.payload
    const zone = (ref: typeof fromZone | typeof toZone) => ref === 'shared.frontline' ? next.frontline : next[side].support
    const source = zone(fromZone)
    const sourceIndex = source.findIndex((card) => card.instanceId === cardInstanceId)
    if (sourceIndex < 0) throw new Error(`${fromZone} 中找不到移动实例 ${cardInstanceId}。`)
    const [card] = source.splice(sourceIndex, 1)
    const target = zone(toZone)
    target.splice(Math.max(0, Math.min(insertIndex, target.length)), 0, card)
    changes.push({ cardInstanceId, cardName: card.name, from: fromZone, to: toZone })
  }
  if (action.type === 'ATTACK_CARD') {
    const { attackerInstanceId, defenderInstanceId, damageDefender, damageAttacker, attackerAttackLeft, attackerDestroyed, defenderDestroyed } = action.payload
    const locate = (instanceId: string) => {
      const zones: Array<{ ref: ZoneRef; cards: CardInstance[] }> = [
        { ref: 'my.support', cards: next.my.support }, { ref: 'enemy.support', cards: next.enemy.support }, { ref: 'shared.frontline', cards: next.frontline },
      ]
      for (const item of zones) {
        const index = item.cards.findIndex((card) => card.instanceId === instanceId)
        if (index >= 0) return { ...item, index, card: item.cards[index] }
      }
      throw new Error(`战场中找不到攻击实例 ${instanceId}。`)
    }
    const attacker = locate(attackerInstanceId)
    const defender = locate(defenderInstanceId)
    attacker.card.attackLeft = attackerAttackLeft
    if (typeof attacker.card.defense === 'number') attacker.card.defense = Math.max(0, attacker.card.defense - damageAttacker)
    if (typeof defender.card.defense === 'number') defender.card.defense = Math.max(0, defender.card.defense - damageDefender)
    const removeToDiscard = (target: { ref: ZoneRef; cards: CardInstance[]; index: number; card: CardInstance }) => {
      const owner = target.card.owner
      const [removed] = target.cards.splice(target.index, 1)
      const discard = next[owner].discard ?? (next[owner].discard = [])
      discard.push(removed)
      changes.push({ cardInstanceId: removed.instanceId, cardName: removed.name, from: target.ref, to: `${owner}.discard` })
    }
    if (attackerDestroyed) removeToDiscard(attacker)
    if (defenderDestroyed) removeToDiscard(defender)
    if (!attackerDestroyed && !defenderDestroyed) {
      changes.push({ cardInstanceId: defenderInstanceId, cardName: defender.card.name, from: defender.ref, to: defender.ref })
    }
  }
  if (action.type === 'DRAW_FROM_DECK') {
    const { side, cardInstanceId, toHandIndex } = action.payload
    const sourceIndex = next[side].deck.findIndex((card) => card.instanceId === cardInstanceId)
    if (sourceIndex < 0) throw new Error(`牌库中找不到抽牌实例 ${cardInstanceId}。`)
    const [card] = next[side].deck.splice(sourceIndex, 1)
    next[side].hand.splice(Math.max(0, Math.min(toHandIndex, next[side].hand.length)), 0, card)
    changes.push({ cardInstanceId, cardName: card.name, from: `${side}.deck`, to: `${side}.hand` })
  }
  if (action.type === 'BURN_FROM_DECK') {
    const { side, cardInstanceId, toDiscardIndex } = action.payload
    const sourceIndex = next[side].deck.findIndex((card) => card.instanceId === cardInstanceId)
    if (sourceIndex < 0) throw new Error(`牌库中找不到爆牌实例 ${cardInstanceId}。`)
    const [card] = next[side].deck.splice(sourceIndex, 1)
    const discard = next[side].discard ?? (next[side].discard = [])
    discard.splice(Math.max(0, Math.min(toDiscardIndex, discard.length)), 0, card)
    changes.push({ cardInstanceId, cardName: card.name, from: `${side}.deck`, to: `${side}.discard` })
  }
  return { state: next, changes, invariants: checkInvariants(next) }
}

export function flattenReplaySteps(replay: ReplayPackage): ReplayStep[] {
  return replay.actions.flatMap((action, actionIndex) => action.zActions.map((subAction) => ({
    actionIndex,
    actionIdx: action.idx,
    actionSummary: action.summary,
    subAction,
  })))
}

export function replayToStep(replay: ReplayPackage, requestedStep: number): ReplayProgress {
  const steps = flattenReplaySteps(replay)
  const target = Math.max(0, Math.min(requestedStep, steps.length))
  let state = structuredClone(replay.frame0)
  let changes: StateChange[] = []
  for (let index = 0; index < target; index += 1) {
    try {
      const result = applySubAction(state, steps[index].subAction)
      state = result.state
      changes = result.changes
    } catch (error) {
      const invariants = checkInvariants(state)
      return {
        state,
        changes: [],
        invariants,
        appliedSteps: index,
        problem: {
          format: 'kards-problem-frame/v1',
          matchId: replay.match.id,
          failedStep: index + 1,
          message: error instanceof Error ? error.message : String(error),
          action: steps[index],
          lastValidState: state,
          invariants,
        },
      }
    }
  }
  return { state, changes, invariants: checkInvariants(state), appliedSteps: target, problem: null }
}

function sortKeys(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sortKeys)
  if (!isRecord(value)) return value
  return Object.fromEntries(Object.keys(value).sort().map((key) => [key, sortKeys(value[key])]))
}

export function serializeState(state: GameState): string {
  return JSON.stringify(sortKeys(state))
}
