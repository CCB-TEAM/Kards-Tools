export type Side = 'my' | 'enemy'
export type ZoneName = 'deck' | 'hand' | 'support' | 'discard' | 'frontline'
export type PlayerZoneName = Exclude<ZoneName, 'frontline'>
export type ZoneRef = `${Side}.${PlayerZoneName}` | 'shared.frontline'

export interface CardInstance {
  instanceId: string
  definitionId: string
  name: string
  owner: Side
  kind: 'hq' | 'unit' | 'order' | 'countermeasure'
  attack?: number
  defense?: number
  cost?: number
  operationCost?: number
  image?: string
  rulesText?: string
  catalogNote?: string
  keywords?: string[]
  effects?: string[]
  attackLeft?: number
  movementLeft?: number
}

export interface PlayerState {
  label: string
  deck: CardInstance[]
  hand: CardInstance[]
  support: CardInstance[]
  discard?: CardInstance[]
}

export interface GameState {
  my: PlayerState
  enemy: PlayerState
  frontline: CardInstance[]
  trust: 'trusted' | 'polluted'
}

export interface DeployFromHandSubAction {
  sequence: number
  type: 'DEPLOY_FROM_HAND'
  summary: string
  raw: Record<string, unknown>
  payload: {
    cardInstanceId: string
    side: Side
    toZone: `${Side}.support` | 'shared.frontline'
    insertIndex: number
  }
}

export interface MulliganReplaceSubAction {
  sequence: number
  type: 'MULLIGAN_REPLACE'
  summary: string
  raw: Record<string, unknown>
  payload: {
    side: Side
    returnedCardInstanceId: string
    replacementCardInstanceId: string
    handIndex: number
    returnedToDeckIndex: number
    replacementFromDeckIndex: number
  }
}

export interface MoveBetweenLinesSubAction {
  sequence: number
  type: 'MOVE_BETWEEN_LINES'
  summary: string
  raw: Record<string, unknown>
  payload: {
    cardInstanceId: string
    side: Side
    fromZone: `${Side}.support` | 'shared.frontline'
    toZone: `${Side}.support` | 'shared.frontline'
    insertIndex: number
  }
}

export interface AttackCardSubAction {
  sequence: number
  type: 'ATTACK_CARD'
  summary: string
  raw: Record<string, unknown>
  payload: {
    attackerInstanceId: string
    defenderInstanceId: string
    damageDefender: number
    damageAttacker: number
    attackerAttackLeft: number
    attackerDestroyed: boolean
    defenderDestroyed: boolean
  }
}

export interface DrawFromDeckSubAction {
  sequence: number
  type: 'DRAW_FROM_DECK'
  summary: string
  raw: Record<string, unknown>
  payload: {
    side: Side
    cardInstanceId: string
    fromDeckIndex: number
    toHandIndex: number
    drawKind: 'normal' | 'effect' | 'unknown'
  }
}

export interface BurnFromDeckSubAction {
  sequence: number
  type: 'BURN_FROM_DECK'
  summary: string
  raw: Record<string, unknown>
  payload: {
    side: Side
    cardInstanceId: string
    fromDeckIndex: number
    toDiscardIndex: number
    drawKind: 'normal' | 'effect' | 'unknown'
  }
}

export type CardFlowSubAction = DrawFromDeckSubAction | BurnFromDeckSubAction
export type ReplaySubAction = DeployFromHandSubAction | MoveBetweenLinesSubAction | AttackCardSubAction | MulliganReplaceSubAction | CardFlowSubAction

export interface ReplayAction {
  idx: number
  type: string
  summary: string
  zActions: ReplaySubAction[]
}

export interface ReplayPackage {
  formatVersion: '1.0'
  ruleVersion: string
  match: { id: string; label: string; capturedAt: string }
  frame0: GameState
  actions: ReplayAction[]
  capture?: {
    source: string
    inputCardCount: number
    renderedCardCount: number
    unrenderedCards: Array<{
      instanceId: string
      cardId: number
      side: number
      location: number
      class?: string
      reason: string
    }>
  }
}

export interface InvariantResult {
  code: string
  status: 'pass' | 'fail'
  message: string
}

export interface StateChange {
  cardInstanceId: string
  cardName: string
  from: ZoneRef
  to: ZoneRef
}

export interface StepResult {
  state: GameState
  changes: StateChange[]
  invariants: InvariantResult[]
}

export interface ReplayStep {
  actionIndex: number
  actionIdx: number
  actionSummary: string
  subAction: ReplaySubAction
}

export interface ProblemFrame {
  format: 'kards-problem-frame/v1'
  matchId: string
  failedStep: number
  message: string
  action: ReplayStep
  lastValidState: GameState
  invariants: InvariantResult[]
}

export interface ReplayProgress extends StepResult {
  appliedSteps: number
  problem: ProblemFrame | null
}
