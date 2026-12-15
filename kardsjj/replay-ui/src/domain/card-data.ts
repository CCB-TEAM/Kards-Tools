import { CARD_CATALOG } from './card-catalog'
import { OFFICIAL_CARDS } from './official-cards'
import type { CardOverride } from './state-package'

interface BlueprintCard { title?: string; description?: string; kredits?: number | null; range?: number | null; type_enum?: string }
// An optional local legacy cache. Official card data works without it.
const legacy = import.meta.glob<Record<string, BlueprintCard>>('../../../data/kards-blueprint-cache.json', { eager: true, import: 'default' })
const blueprints = Object.values(legacy)[0] ?? {}
const byId = new Map(OFFICIAL_CARDS.map(card => [card.cardId, card]))
const normalized = (name: string) => name.trim().toLowerCase().replace(/\s+/g, ' ')
const englishNames = new Map<string, typeof OFFICIAL_CARDS>()
for (const card of OFFICIAL_CARDS) {
  const key = normalized(card.nameEn)
  if (key) englishNames.set(key, [...(englishNames.get(key) ?? []), card])
}

export function resolveCardData(className: string, overrides?: Record<string, CardOverride>) {
  const slug = className.replace(/_C$/, '')
  const manual = overrides?.[slug]
  const mapped = CARD_CATALOG[slug]
  const blueprint = blueprints[`${slug}_C`]
  const directId = slug.replace(/^card_(unit|event|order|countermeasure)_/, '')
  const matches = englishNames.get(normalized(blueprint?.title ?? '')) ?? []
  const official = (manual?.cardId ? byId.get(manual.cardId) : undefined)
    ?? (mapped?.cardId ? byId.get(mapped.cardId) : undefined)
    ?? byId.get(directId) ?? (matches.length === 1 ? matches[0] : undefined)
  // A null manual image mapping is intentional. Never replace it silently.
  const imageId = manual ? manual.cardId : official?.cardId
  return {
    slug, official, blueprint,
    name: manual?.name ?? official?.name ?? mapped?.name ?? blueprint?.title ?? slug,
    image: imageId ? `/cards/${imageId}.avif?v=${encodeURIComponent(official?.imageUrl ?? imageId)}` : undefined,
    rulesText: official?.rulesText ?? blueprint?.description ?? '',
    catalogNote: official ? '资料：已更新的官方网站卡库；对局数值以快照为准。'
      : blueprint ? '资料：朋友提供的旧版蓝图缓存，更新后的效果尚未核对。' : '尚未匹配静态卡牌资料。',
  }
}
