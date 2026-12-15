import { describe, expect, it } from 'vitest'
import sampleText from '../../public/samples/minimal-deploy.kardsreplay?raw'
import mulliganSampleText from '../../public/samples/controlled-mulligan.kardsreplay?raw'
import problemSampleText from '../../public/samples/multi-step-problem.kardsreplay?raw'
import flowSampleText from '../../public/samples/controlled-draw-burn.kardsreplay?raw'
import runtimeDeploySampleText from '../../public/samples/controlled-runtime-deploy-move.kardsreplay?raw'
import unitCombatSampleText from '../../public/samples/controlled-unit-combat.kardsreplay?raw'
import reorderSampleText from '../../public/samples/controlled-unit-reorder.kardsreplay?raw'
import { applySubAction, flattenReplaySteps, parseReplayPackage, replayToStep, serializeState } from './replay'

describe('minimal replay slice', () => {
  const sample = JSON.parse(sampleText) as unknown

  it('parses the V1 replay contract', () => {
    const replay = parseReplayPackage(sample)
    expect(replay.match.id).toBe('controlled-slice-001')
    expect(replay.actions).toHaveLength(1)
  })

  it('moves one card from hand to support and keeps invariants green', () => {
    const replay = parseReplayPackage(sample)
    const result = applySubAction(replay.frame0, replay.actions[0].zActions[0])
    expect(result.state.my.hand.map((card) => card.instanceId)).not.toContain('my-unit-001')
    expect(result.state.my.support.map((card) => card.instanceId)).toEqual(['my-hq', 'my-unit-001'])
    expect(result.changes[0]).toMatchObject({ from: 'my.hand', to: 'my.support' })
    expect(result.invariants.every((item) => item.status === 'pass')).toBe(true)
  })

  it('produces the same state for the same input and rule', () => {
    const replay = parseReplayPackage(sample)
    const action = replay.actions[0].zActions[0]
    expect(serializeState(applySubAction(replay.frame0, action).state)).toBe(serializeState(applySubAction(replay.frame0, action).state))
  })

  it('rejects a package without frame 0', () => {
    expect(() => parseReplayPackage({ formatVersion: '1.0', ruleVersion: '0.1.0', match: { id: 'bad' }, actions: [] })).toThrow('frame0')
  })

  it('loads the controlled mulligan timeline sample and exposes both moves', () => {
    const replay = parseReplayPackage(JSON.parse(mulliganSampleText) as unknown)
    const result = applySubAction(replay.frame0, replay.actions[0].zActions[0])
    expect(replay.actions[0].zActions[0].type).toBe('MULLIGAN_REPLACE')
    expect(result.state.my.hand[0].name).toBe('芬兰男孩步兵团')
    expect(result.state.my.deck.some((card) => card.name === '狼群战术')).toBe(true)
    expect(result.changes.map((change) => `${change.from}->${change.to}`)).toEqual(['my.hand->my.deck', 'my.deck->my.hand'])
  })

  it('plays multiple steps and freezes on an explicit problem frame', () => {
    const replay = parseReplayPackage(JSON.parse(problemSampleText) as unknown)
    expect(flattenReplaySteps(replay)).toHaveLength(2)
    const first = replayToStep(replay, 1)
    expect(first.problem).toBeNull()
    expect(first.state.my.hand[0].name).toBe('芬兰男孩步兵团')
    const second = replayToStep(replay, 2)
    expect(second.appliedSteps).toBe(1)
    expect(second.problem).toMatchObject({ format: 'kards-problem-frame/v1', failedStep: 2 })
    expect(second.problem?.message).toContain('missing-instance')
    expect(second.problem?.action.subAction.type).toBe('DEPLOY_FROM_HAND')
    expect(second.problem?.action.subAction.raw).toEqual({ fixture: 'intentional-failure' })
    expect(serializeState(second.state)).toBe(serializeState(first.state))
  })

  it('replays normal draw, effect draw, and overflow into discard', () => {
    const replay = parseReplayPackage(JSON.parse(flowSampleText) as unknown)
    const result = replayToStep(replay, 3)
    expect(result.problem).toBeNull()
    expect(result.state.my.hand.map((card) => card.name)).toEqual(['Ar 196', '前线与家乡'])
    expect(result.state.enemy.deck).toHaveLength(0)
    expect(result.state.enemy.discard?.map((card) => card.name)).toEqual(['前线与家乡'])
    expect(result.invariants.every((item) => item.status === 'pass')).toBe(true)
  })

  it('replays the real controlled Ar 196 deployment before the HQ', () => {
    const replay = parseReplayPackage(JSON.parse(runtimeDeploySampleText) as unknown)
    const result = replayToStep(replay, 1)
    expect(result.problem).toBeNull()
    expect(result.state.my.hand.map((card) => card.name)).toEqual(['芬兰男孩步兵团', '芬兰男孩步兵团（二）'])
    expect(result.state.my.support.map((card) => card.name)).toEqual(['Ar 196', '我方总部'])
    expect(result.changes).toEqual([expect.objectContaining({ from: 'my.hand', to: 'my.support' })])
    expect(result.invariants.every((item) => item.status === 'pass')).toBe(true)
  })

  it('replays Ar 196 from the left support slot into the centered first frontline slot', () => {
    const replay = parseReplayPackage(JSON.parse(runtimeDeploySampleText) as unknown)
    const result = replayToStep(replay, 2)
    expect(result.problem).toBeNull()
    expect(result.state.my.support.map((card) => card.name)).toEqual(['我方总部'])
    expect(result.state.frontline.map((card) => card.name)).toEqual(['Ar 196'])
    expect(result.changes).toEqual([expect.objectContaining({ from: 'my.support', to: 'shared.frontline' })])
    expect(result.invariants.every((item) => item.status === 'pass')).toBe(true)
  })

  it('replays Finnish Boys to the right of HQ while Ar 196 stays at the frontline', () => {
    const replay = parseReplayPackage(JSON.parse(runtimeDeploySampleText) as unknown)
    const result = replayToStep(replay, 3)
    expect(result.problem).toBeNull()
    expect(result.state.my.support.map((card) => card.name)).toEqual(['我方总部', '芬兰男孩步兵团'])
    expect(result.state.frontline.map((card) => card.name)).toEqual(['Ar 196'])
    expect(result.changes).toEqual([expect.objectContaining({ from: 'my.hand', to: 'my.support' })])
  })

  it('inserts Finnish Boys left of Ar 196 on the two-card frontline', () => {
    const replay = parseReplayPackage(JSON.parse(runtimeDeploySampleText) as unknown)
    const result = replayToStep(replay, 4)
    expect(result.problem).toBeNull()
    expect(result.state.my.support.map((card) => card.name)).toEqual(['我方总部'])
    expect(result.state.frontline.map((card) => card.name)).toEqual(['芬兰男孩步兵团', 'Ar 196'])
    expect(result.changes).toEqual([expect.objectContaining({ from: 'my.support', to: 'shared.frontline' })])
    expect(result.invariants.every((item) => item.status === 'pass')).toBe(true)
  })

  it('inserts the second Finnish Boys left of HQ without changing the frontline', () => {
    const replay = parseReplayPackage(JSON.parse(runtimeDeploySampleText) as unknown)
    const result = replayToStep(replay, 5)
    expect(result.problem).toBeNull()
    expect(result.state.my.support.map((card) => card.name)).toEqual(['芬兰男孩步兵团（二）', '我方总部'])
    expect(result.state.frontline.map((card) => card.name)).toEqual(['芬兰男孩步兵团', 'Ar 196'])
    expect(result.changes).toEqual([expect.objectContaining({ from: 'my.hand', to: 'my.support' })])
  })

  it('inserts the third unit into the middle of the frontline', () => {
    const replay = parseReplayPackage(JSON.parse(runtimeDeploySampleText) as unknown)
    const result = replayToStep(replay, 6)
    expect(result.problem).toBeNull()
    expect(result.state.my.support.map((card) => card.name)).toEqual(['我方总部'])
    expect(result.state.frontline.map((card) => card.name)).toEqual(['芬兰男孩步兵团', '芬兰男孩步兵团（二）', 'Ar 196'])
    expect(result.changes).toEqual([expect.objectContaining({ from: 'my.support', to: 'shared.frontline' })])
    expect(result.invariants.every((item) => item.status === 'pass')).toBe(true)
  })

  it('applies the authoritative HQ attack and shows 19 HP', () => {
    const replay = parseReplayPackage(JSON.parse(runtimeDeploySampleText) as unknown)
    const result = replayToStep(replay, 7)
    expect(result.problem).toBeNull()
    expect(result.state.frontline.find((card) => card.name === 'Ar 196')?.attackLeft).toBe(0)
    expect(result.state.enemy.support[0].defense).toBe(19)
    expect(result.changes).toEqual([expect.objectContaining({ cardName: '敌方总部', from: 'enemy.support', to: 'enemy.support' })])
  })

  it('replays the unit-vs-unit mutual destruction into both discard zones', () => {
    const replay = parseReplayPackage(JSON.parse(unitCombatSampleText) as unknown)
    const result = replayToStep(replay, 1)
    expect(result.problem).toBeNull()
    expect(result.state.frontline.map((card) => card.name)).toEqual([])
    expect(result.state.enemy.support.map((card) => card.name)).toEqual(['敌方总部'])
    expect(result.state.my.discard?.map((card) => card.name)).toEqual(['骑兵第15联队', '横镇第三特别陆战队'])
    expect(result.state.enemy.discard?.map((card) => card.name)).toEqual(['二号坦克'])
    expect(result.changes).toEqual([
      expect.objectContaining({ cardName: '横镇第三特别陆战队', from: 'shared.frontline', to: 'my.discard' }),
      expect.objectContaining({ cardName: '二号坦克', from: 'enemy.support', to: 'enemy.discard' }),
    ])
    expect(result.invariants.every((item) => item.status === 'pass')).toBe(true)
  })

  it('replays the destruction of a middle frontline unit and shifts the rest left', () => {
    const replay = parseReplayPackage(JSON.parse(reorderSampleText) as unknown)
    const result = replayToStep(replay, 1)
    expect(result.problem).toBeNull()
    expect(result.state.frontline.map((card) => card.name)).toEqual(['横镇第三特别陆战队', '马来银轮部队（二）'])
    expect(result.state.my.discard?.map((card) => card.name)).toEqual(['35(t)指挥车', '马来银轮部队'])
    expect(result.state.enemy.support.map((card) => card.name)).toEqual(['第95山地工兵', '敌方总部', '第957国民掷弹兵团'])
    expect(result.changes).toEqual([
      expect.objectContaining({ cardName: '马来银轮部队', from: 'shared.frontline', to: 'my.discard' }),
    ])
    expect(result.invariants.every((item) => item.status === 'pass')).toBe(true)
  })

  it('rejects an ATTACK_CARD whose defender is not on the battlefield', () => {
    const replay = parseReplayPackage(JSON.parse(unitCombatSampleText) as unknown)
    const polluted = structuredClone(replay)
    const sub = polluted.actions[0].zActions[0]
    if (sub.type === 'ATTACK_CARD') sub.payload.defenderInstanceId = 'private-v49:card:999'
    const result = replayToStep(polluted, 1)
    expect(result.problem).toMatchObject({ format: 'kards-problem-frame/v1', failedStep: 1 })
    expect(result.problem?.message).toContain('战场中找不到攻击实例')
  })
})
