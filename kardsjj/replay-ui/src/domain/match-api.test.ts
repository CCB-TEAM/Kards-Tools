import { describe, expect, it } from 'vitest'
import fixture from '../../public/samples/match-api-synthetic.json'
import { convertMatchApiSnapshot, snapshotAge } from './match-api'
import { resolveCardData } from './card-data'
import { OFFICIAL_CARDS } from './official-cards'

const sample = () => structuredClone(fixture) as Record<string, any>
const frame = (value = sample()) => convertMatchApiSnapshot(value).replay!.frame0

describe('只读 API 快照（合成契约，不是实战验收）', () => {
  it('按 locationNumber 排列，总部不固定居中，同名实例独立', () => {
    const state = frame()
    expect(state.my.support.map(c => c.kind)).toEqual(['unit', 'hq'])
    expect(state.frontline.map(c => c.definitionId)).toEqual(['card_unit_finnish_boys', 'card_unit_arado_ar_196'])
    expect(state.my.support[0].instanceId).not.toBe(state.frontline[0].instanceId)
    expect(state.enemy.deck).toHaveLength(1)
    expect(state.my.discard).toHaveLength(1)
  })
  it('座位 2 仍可正确区分敌我', () => {
    const input = sample(); input.kredits.mine_side = 2
    const state = frame(input)
    expect(state.my.support[0].kind).toBe('hq')
    expect(state.frontline.every(c => c.owner === 'enemy')).toBe(true)
  })
  it('保留实时零值、增益后的攻击；不把基础数值伪装成实时值', () => {
    const input = sample(); input.card_actors[0].location_defense = 0
    const view = convertMatchApiSnapshot(input), state = view.replay!.frame0
    expect(state.frontline[1]).toMatchObject({ attack: 7, operationCost: 0, attackLeft: 0, keywords: ['守护'], effects: ['已压制'] })
    expect(state.my.support[1].defense).toBe(0)
    expect(state.my.hand[0].cost).toBe(0)
    expect(state.my.deck[0].attack).toBeUndefined()
    expect(view.kredits.my?.current).toBe(0)
  })
  it('使用当前官方规则说明，旧蓝图不能覆盖', () => {
    expect(frame().frontline[1].rulesText).toBe(OFFICIAL_CARDS.find(c => c.cardId === 'arado_ar_196')!.rulesText)
    expect(frame().frontline[1].catalogNote).toContain('已更新')
  })
  it('官方已无卡面说明时，不回填旧效果', () => {
    const input = sample()
    input.card_actors[2].class = 'card_unit_554th_rifle_regiment_C'
    input.card_actors[2].description = '不应出现的旧效果'
    expect(frame(input).frontline[1].rulesText).toBe('')
  })
  it('保留原始字段和有限历史，但不生成伪事件', () => {
    const view = convertMatchApiSnapshot(sample())
    expect(view.raw).toHaveProperty('test_only')
    expect(view.history).toHaveLength(1)
    expect(view.replay!.actions).toEqual([])
    expect(view.warnings.join()).toContain('未用作完整回放')
  })
  it('连续快照可显示爆牌/洗入/复制后的区域变化，不宣称识别原因', () => {
    const input = sample()
    const deckCard = input.card_actors.find((c: any) => c.CardID === 16)
    deckCard.Location = 8; deckCard.zone = 'dead'
    input.card_actors.push({ ...deckCard, CardID: 91, Location: 1, zone: 'deck', locationNumber: 0 })
    input.card_actors.push({ ...deckCard, CardID: 92, Location: 1, zone: 'deck', locationNumber: 1 })
    expect(frame(input).my.deck).toHaveLength(2)
    expect(frame(input).my.discard).toHaveLength(2)
    expect(frame(input).my.deck.map(c => c.instanceId)).toEqual(['match-api:synthetic-contract-only:card:91', 'match-api:synthetic-contract-only:card:92'])
  })
  it('无活动对局返回空状态；不会造一个战场', () => {
    const input = sample(); input.match_active = false; input.card_actors = []
    expect(convertMatchApiSnapshot(input).replay).toBeNull()
  })
  it.each(['seat', 'slot', 'id', 'hq', 'location', 'duplicate-slot'])('拒绝不完整/冲突字段：%s', problem => {
    const input = sample()
    if (problem === 'seat') { delete input.kredits.mine_side; delete input.local_side }
    if (problem === 'slot') delete input.card_actors[0].locationNumber
    if (problem === 'id') input.card_actors[1].CardID = 1
    if (problem === 'hq') input.card_actors.shift()
    if (problem === 'location') input.card_actors[0].Location = 6
    if (problem === 'duplicate-slot') input.card_actors[0].locationNumber = 0
    expect(() => convertMatchApiSnapshot(input)).toThrow()
  })
  it('zone 与数字区域冲突时告警并采用 Location', () => {
    const input = sample(); input.card_actors[2].zone = 'support'
    const view = convertMatchApiSnapshot(input)
    expect(view.replay!.frame0.frontline).toHaveLength(2)
    expect(view.warnings.join()).toContain('不一致')
  })
  it('时间检查能识别旧样本，坏时间戳不通过', () => {
    expect(snapshotAge('2026-09-12T12:00:00Z', Date.parse('2026-09-12T12:00:31Z'))).toBe(31)
    expect(() => snapshotAge('bad')).toThrow()
    expect(() => convertMatchApiSnapshot({ ok: false, error: 'failure' })).toThrow('failure')
  })
})

describe('静态卡库合并', () => {
  it('新卡可直接按蓝图前缀匹配；保留人工命名及不显示卡图的选择', () => {
    expect(resolveCardData('card_event_ski_troops_C').name).toBe('滑雪部队')
    const custom = resolveCardData('card_unit_arado_ar_196_C', { card_unit_arado_ar_196: { name: '人工名称', cardId: null } })
    expect(custom.name).toBe('人工名称')
    expect(custom.image).toBeUndefined()
    expect(custom.rulesText).not.toBe('')
  })
  it('未知卡不编造官方卡名、数值或规则', () => {
    const unknown = resolveCardData('card_unit_unverified_example_C')
    expect(unknown.official).toBeUndefined()
    expect(unknown.image).toBeUndefined()
    expect(unknown.rulesText).toBe('')
  })
})
