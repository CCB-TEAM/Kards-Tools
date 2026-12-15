import {useState} from 'react'
import {sides,zones,type Card,type TableView as View} from './record'
import {byZone,deckRows} from './layout'

const paths={
  undo:'M9 5 3 10l6 5M4 10h10a6 6 0 0 1 0 12',redo:'M15 5l6 5-6 5m5-5H10a6 6 0 0 0 0 12',down:'M5 9l7 7 7-7',
  return:'M10 6l-6 6 6 6M4 12h13q4 0 4-5V4',reset:'M3 12a9 9 0 1 0 2-6L3 9m0-6v6h6',
  library:'M4 5h16v15H4z M3 2h18M8 10h8M8 14h5',
  open:'M3 6h7l2 2h9v12H3z M12 10v7m-3-3 3 3 3-3',
  save:'M4 13v7h16v-7M12 16V3m-4 4 4-4 4 4',
  analysis:'M3 21h18 M5 17v-5m6 5V8m6 9V3',
  first:'M5 5v14 M18 5 9 12l9 7z',last:'M19 5v14 M6 5l9 7-9 7z',
  prev:'M15 5 8 12l7 7',next:'M9 5l7 7-7 7',play:'M6 4l13 8-13 8z',pause:'M8 4v16M16 4v16',
  shield:'M12 2 3 6v6q0 6 9 10 9-4 9-10V6z',close:'M5 5l14 14M5 19 19 5',
  branch:'M6 3v15M6 12q12 0 12-6 M4 20h4v-4H4zM16 6h4V2h-4z',
  time:'M12 7v5l4 2 M12 2a10 10 0 1 0 .01 0',
  hand:'M6 3h12v18H6zM2 6v12m20 0V6',deck:'m2 7 10-5 10 5-10 5z M2 12l10 5 10-5 M2 17l10 5 10-5',
  check:'M3 11l6 6L21 5', plus:'M12 4v16M4 12h16',arrow:'M3 12h18m-6-6 6 6-6 6',
  list:'M4 6h16M4 12h16M4 18h16'
}
export type IconName=keyof typeof paths
export function Icon({name}:{name:IconName}){
  return <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={paths[name]}/></svg>
}
const terms:Record<string,string>={guard:'警戒',blitz:'闪击',ambush:'伏击',pinned:'被压制',smokescreen:'烟幕',fury:'奋战',deployment:'部署',shock:'冲击',heavyarmor:'重甲',mobilize:'动员'}
const roles:Record<string,string>={unit:'单位',order:'指令',counter:'反制',ground:'步兵',infantry:'步兵',tank:'坦克',fighter:'战斗机',bomber:'轰炸机',artillery:'炮兵'}
export const describe=(c:Card)=>[c.armed?'已布置':roles[c.role||'']||roles[c.kind]||'未知',...c.tags.map(t=>terms[t.toLowerCase()]||t.replace(/^heavyarmor/i,'重甲 '))].join(' · ')
export function Art({c,large=false}:{c:Pick<Card,'key'|'catalogId'|'kind'>;large?:boolean}){
  const key=c.catalogId||c.key.replace(/^card_(unit|event|countermeasure)_/,'')
  const [failed,fail]=useState('')
  return <div className={'art'+(large?' large':'')}>
    {failed!==key&&/^[a-zA-Z0-9_-]+$/.test(key)&&!key.startsWith('demo_')?
      <img key={key} src={'/cards/'+key+'.avif'} onError={()=>fail(key)}
        onLoad={({currentTarget:i})=>{i.classList.toggle('illustration',i.naturalHeight<i.naturalWidth*1.2)}} alt=""/>:<Icon name={c.kind==='unit'?'shield':'deck'}/>}
  </div>
}
type PickCard=(c:Card)=>void
export function Strip({c,pick,detail,count,hidden=false}:{c:Card;pick:PickCard;detail?:string;count?:number;hidden?:boolean}){
  return <button className="strip" data-id={c.id} onClick={()=>pick(c)} title={c.name+' · '+describe(c)+(detail?' · '+detail:'')}>
    <b className="cost">{c.cost}</b>
    <span className="stripArt"><Art c={c}/><span>{c.name}</span></span>
    {count!==undefined&&<small>×{count}</small>}
    {detail&&<em>{detail}</em>}
    {!hidden&&!detail&&<em>{c.armed?'已布置':c.kind==='unit'?c.attack+' / '+c.defense:describe(c)}</em>}
  </button>
}
export function Top({v,pick,deck}:{v:View;pick:PickCard;deck:()=>void}){
  const p=v.state.counts.enemy
  return <div className="topline enemy">
    <b><Icon name="hand"/>对方手牌 <strong>{p.hand||0}</strong></b>
    <div className="opposing">
      {byZone(v.state,'enemy','hand').map(c=><Strip c={c} key={c.id} hidden pick={pick}/>)}
      {p.hidden_hand>0&&<small>{p.hidden_hand} 张未公开</small>}
      {!p.hand&&<small>空手</small>}
    </div>
    <button className="theirDeck" onClick={deck}><Icon name="deck"/>对方牌库 <strong>{p.deck||0}</strong><Icon name="down"/></button>
  </div>
}
function usePreference(key:string,initial:boolean){
  const [active,set]=useState(()=>{try{return (localStorage.getItem(key)??String(initial))==='true'}catch{return initial}})
  return [active,()=>{set(!active);try{localStorage.setItem(key,String(!active))}catch{/* local preferences optional */}}] as const
}
export function Tracker({v,pick,ledger,flip}:{v:View;pick:PickCard;ledger:()=>void;flip:()=>void}){
  const p=v.state, own=p.counts.my
  const sort=v.deckSort==='position'
  const [mini,toggle]=usePreference('tracker.mini',false)
  const full=v.mode==='full'
  const extras=p.cards.filter(c=>c.extra&&c.side==='my'&&['deck','hand','support','front'].includes(c.zone)).concat(p.deckExtras||[])
  const hand=byZone(p,'my','hand')
  const grouped=deckRows(p,sort)
  return <aside className={'tracker my'+(mini?' mini':'')}>
    <div className="sectionHead"><button title={mini?'展开记牌栏':'收起记牌栏'} onClick={toggle}><Icon name={mini?'prev':'next'}/></button>
      {!mini&&<><b>我方手牌 <strong>{own.hand||0}</strong></b><span>{v.kind==='watch'?'公开视角':'反制 '+(own.armed||0)}</span></>}</div>
    {mini?<span className="vertical">手牌 {own.hand||0}　牌库 {own.deck||0}</span>:<>
      <div className="ledgerBody">
        <div className="ledgerRows">{hand.map(c=><Strip key={c.id} c={c} pick={pick}/>)}{!own.hand&&<small>暂无手牌</small>}
          {own.hand>hand.length&&<small>{own.hand-hand.length} 张未提供牌面</small>}</div>
        <div className="sectionHead"><b>剩余牌库 <strong>{own.deck||0}</strong></b>
          {full?<button className="sort" onClick={flip} title="切换费用和抽取顺序">{sort?'牌序 ↑':'费用 ↑'} <Icon name="down"/></button>:<span>{p.untracked?'已知余量':'下张抽取概率'}</span>}</div>
        <div className="ledgerRows">
          {full?grouped.map(({card:c,positions:a})=><Strip c={c} key={c.id} pick={pick} count={a.length}
            detail={'第 '+a.join('、')+' 张'}/>):p.drawCards?.length?
            p.drawCards.map(({card,count})=><Strip key={card.key} c={card} pick={pick} count={count}
              detail={p.untracked||!own.deck?'待核对':(100*count/own.deck).toFixed(1)+'%'}/>):p.knownDeck?
            Object.entries(p.knownDeck).sort(([a],[b])=>(p.knownCosts?.[a]??99)-(p.knownCosts?.[b]??99)||a.localeCompare(b,'zh')).map(([name,count])=>
              <div className="odds" key={name}><b>{p.knownCosts?.[name]??'–'} 费</b>{name} × {count}<em>{(100*count/own.deck).toFixed(1)}%</em></div>):
            !!own.deck&&<small>未知 {own.deck} 张，无法确定概率</small>}
          {!own.deck&&<small>牌库为空</small>}
          {!full&&!!p.untracked&&<small>另有 {p.untracked} 张未知，暂不估算概率</small>}
          {!full&&p.knownDeck&&<small>按剩余张数等概率估算，不含定向抽牌</small>}
        </div>
      </div>
      <button className="summary" onClick={ledger}>{v.kind==='watch'?'最近行动 '+v.rows.length:'已用 '+v.played.filter(c=>c.side==='my').length}　弃牌 {own.discard||0}　双方明细 <Icon name="next"/></button>
      {!!extras.length&&<section className="extras"><div className="sectionHead"><b>构筑外卡牌 <strong>{extras.length}</strong></b></div>
        <div className="ledgerRows">{extras.map(c=><Strip key={c.id} c={c} pick={pick} detail={c.origin&&c.origin+' · '+zones[c.zone]}/>)}</div></section>}
    </>}
  </aside>
}
