import { readFileSync, existsSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { OFFICIAL_CARDS } from './src/domain/official-cards'

describe('发布卡库完整性（离线）', () => {
  it('主数据库与界面条目一一对应', () => {
    const database = JSON.parse(readFileSync(new URL('../data/kards-cards.json', import.meta.url), 'utf8'))
    expect(database.count).toBe(database.cards.length)
    expect(OFFICIAL_CARDS.map(c => c.cardId)).toEqual(database.cards.map((c: {cardId: string}) => c.cardId))
    expect(new Set(OFFICIAL_CARDS.map(c => c.cardId)).size).toBe(OFFICIAL_CARDS.length)
  })
  it('所有当前卡图存在，且下载版本与当前卡库一致', () => {
    const versions = JSON.parse(readFileSync(new URL('../data/card-image-versions.json', import.meta.url), 'utf8'))
    const missing = OFFICIAL_CARDS.filter(c => !existsSync(new URL(`./public/cards/${c.cardId}.avif`, import.meta.url)) || versions[c.cardId] !== c.imageUrl)
    expect(missing.map(c => c.cardId)).toEqual([])
  })
})
