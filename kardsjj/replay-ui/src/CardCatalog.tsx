import { useEffect, useRef, useState } from 'react'
import { CATALOG_UPDATED_AT, OFFICIAL_CARDS } from './domain/official-cards'

export function CardCatalog({ onClose }: { onClose: () => void }) {
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<(typeof OFFICIAL_CARDS)[number] | null>(null)
  const dialog = useRef<HTMLElement>(null)
  const closeRef = useRef(onClose)
  closeRef.current = onClose
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    const keydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') closeRef.current()
      if (event.key === 'Tab') {
        const items = dialog.current?.querySelectorAll<HTMLElement>('button, input')
        const first = items?.[0], last = items?.[items.length - 1]
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
      }
    }
    document.addEventListener('keydown', keydown)
    return () => { document.removeEventListener('keydown', keydown); previous?.focus() }
  }, [])
  const q = query.trim().toLowerCase()
  const results = OFFICIAL_CARDS.filter(card => !q || [card.name, card.nameEn, card.cardId, card.rulesText].some(value => value.toLowerCase().includes(q))).slice(0, 40)
  return <div className="card-detail-backdrop" onMouseDown={onClose}>
    <section ref={dialog} className="discard-detail catalog-dialog" role="dialog" aria-modal="true" aria-label="官方卡牌数据库" onMouseDown={event => event.stopPropagation()}>
      <h2>卡牌数据库 · {OFFICIAL_CARDS.length} 张</h2>
      <p className="muted">官方网站数据 · 更新于 {new Date(CATALOG_UPDATED_AT).toLocaleString()} · 数值为基础卡面数据</p>
      <input className="annotate-search" aria-label="搜索卡牌数据库" placeholder="搜索新卡、卡名或效果" value={query} onChange={event => { setQuery(event.target.value); setSelected(null) }} autoFocus />
      {selected ? <div className="catalog-preview"><img src={`/cards/${selected.cardId}.avif?v=${encodeURIComponent(selected.imageUrl)}`} alt={`${selected.name}卡图`} /><div><h3>{selected.name}</h3><p>{selected.cost ?? '—'}K · 攻 {selected.attack ?? '—'} / 防 {selected.defense ?? '—'} · 行动费 {selected.operationCost ?? '—'}</p><p>{selected.rulesText || '无卡面效果说明'}</p><p className="muted">{selected.attributes.join(' · ')}</p><button className="secondary-button small" onClick={() => setSelected(null)}>返回搜索结果</button></div></div>
        : <div className="annotate-results">{results.map(card => <button key={card.cardId} onClick={() => setSelected(card)}><img src={`/cards/${card.cardId}.avif?v=${encodeURIComponent(card.imageUrl)}`} alt="" /><span>{card.name}</span><small>{card.cost ?? '—'}K</small></button>)}{!results.length && <p>没有匹配的卡牌。</p>}</div>}
      <button className="secondary-button small" onClick={onClose}>关闭卡库</button>
    </section>
  </div>
}
