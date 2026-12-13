import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { createPortal } from 'react-dom'
import { ChevronDown, Crosshair, Eye, Layers3, Radio, Search, X } from 'lucide-react'
import { request } from '../api'
import type { AfkWorkerState } from '../types'
import './battle.css'

type Side = 'left' | 'right'
type Card = {
  id:number; key?:string; title:string; side:Side; zone:'support'|'front'|'hand'; position:number
  hidden?:boolean; kind:string; nation:string; attack:number; defense:number; cost:number
  baseAttack:number; baseDefense:number; op:number; flags:string[]
}
type Player = { side:Side; kredits:number; max:number; deck:number; hand:number; discard:number }
type Move = {id:number;actor:Side;kind:string;turn:number;source?:number;target?:number;card?:string;victim?:string;order?:string}
type Board = {turn:number;active:Side;viewer:Side;players:Player[];cards:Card[];revision:number;events:Move[];outcome?:string}
type View = {phase:string;status:string;matchId:number|null;elapsed:number;snapshot:Board|null}
type Catalog = {cards:Record<string,[string,string,string]>;orders:Record<string,string>}
const kinds:Record<string,string> = {hq:'总部',tank:'坦克',fighter:'战斗机',artillery:'火炮',infantry:'步兵',order:'指令',bomber:'轰炸机'}
const factions:Record<string,string> = {Germany:'德国',Britain:'英国',Soviet:'苏联',USA:'美国',Japan:'日本',Poland:'波兰',Italy:'意大利',France:'法国',Finland:'芬兰',Neutral:'中立',Australia:'澳大利亚'}
const verbs:Record<string,string> = {AC:'攻击',PC:'打出',ML:'移动',CS:'完成选择',HT:'选择手牌',
  XActionAttackCard:'攻击',XActionPlayCardFromHand:'打出',XActionMoveCardToLine:'移动',XActionCardToDrawSelected:'完成选择',
  XActionStartOfTurn:'回合开始',XActionEndOfTurn:'结束回合',XActionHandTargetSelected:'选择手牌'}
const back = '/battle/back.webp'
const picture = (key?:string) => key ? '/battle/cards/'+key+'.webp' : back
const time = (n:number) => Math.floor(n/60)+':'+String(n%60).padStart(2,'0')

function Field({board:b,catalog,alias}:{board:Board;catalog:Catalog;alias:string}) {
  const [pin,setPin]=useState<number>()
  const [hover,setHover]=useState<number>()
  const selected=b.cards.find(c=>c.id===(hover??pin))
  const info=(key?:string)=>catalog.cards[key?.toLowerCase()??'']
  const last=b.events[0]
  const pos=(c:Card)=>c.side===b.viewer?'mine':'theirs'
  const name=(c:Card)=>c.hidden?'隐蔽单位':info(c.key)?.[0]||c.title
  const player=(mine:boolean)=>{
    const p=b.players.find(p=>(p.side===b.viewer)===mine)!
    return <div className={'bv-player '+(mine?'mine':'theirs')+(b.active===p.side?' playing':'')}>
      <b>{mine?alias:'对手'}</b>
      <strong><i>K</i>{p.kredits}<small> / {p.max}</small></strong>
      <div className="bv-meter">{Array.from({length:Math.min(24,p.max)},(_,i)=><span key={i} className={i<p.kredits?'lit':''}/>)}</div>
      <small>手牌 {p.hand}　弃牌 {p.discard}</small>
    </div>
  }
  const pile=(mine:boolean)=>{
    const p=b.players.find(p=>(p.side===b.viewer)===mine)!
    return <div className={'bv-pile '+(mine?'mine':'theirs')} title={'牌库剩余 '+p.deck+' 张'}>
      <img alt="" src={back}/><span><Layers3 size={13}/>{p.deck}</span>
    </div>
  }
  const row=(zone:Card['zone'],mine?:boolean)=>{
    const cards=b.cards.filter(c=>c.zone===zone&&(mine===undefined||(c.side===b.viewer)===mine))
      .sort((a,d)=>(a.position-d.position)*(b.viewer==='left'?1:-1))
    return <div className={'bv-row '+zone+(mine===undefined?'':mine?' mine':' theirs')} style={{'--n':cards.length} as CSSProperties}>
      {cards.map((c,i)=>{
        const meta=info(c.key)
        const angle=i-(cards.length-1)/2
        return <button key={c.id} type="button" aria-label={name(c)} aria-pressed={pin===c.id}
          onMouseEnter={()=>setHover(c.id)} onMouseLeave={()=>setHover(undefined)}
          onFocus={()=>setHover(c.id)} onBlur={()=>setHover(undefined)}
          onClick={()=>setPin(pin===c.id?undefined:c.id)}
          className={'bv-card '+pos(c)+' '+c.kind+(pin===c.id?' pinned':'')+(last?.source===c.id?' recent':'')+(last?.target===c.id?' hit':'')}
          style={{'--slope':angle+'deg','--offset':Math.abs(angle)*2+'px'} as CSSProperties}>
          <img src={picture(meta?.[2])} alt=""/>
          <span className="bv-name">{name(c)}</span>
          {!c.hidden&&<>
            {zone==='hand'?<em>{c.cost}</em>:c.kind!=='hq'&&<em>{c.op}</em>}
            {c.kind!=='hq'&&c.kind!=='order'&&<strong className={'atk'+(c.attack>c.baseAttack?' plus':'')}>{c.attack}</strong>}
            {c.kind!=='order'&&<strong className={'hp'+(c.defense<c.baseDefense?' hurt':'')}>{c.defense}</strong>}
            {!!c.flags.length&&<span className="bv-tag">{c.flags.join(' · ')}</span>}
          </>}
        </button>
      })}
    </div>
  }
  const opponent=b.players.find(p=>p.side!==b.viewer)!
  return <div className="bv-content">
    <div className="bv-table">
      <div className="bv-backs">{Array.from({length:opponent.hand},(_,i)=><img key={i} src={back} alt=""/>)}</div>
      {player(false)}{pile(false)}{row('support',false)}
      <div className="bv-line"><span>前 线</span></div>
      {row('front')}
      {player(true)}{pile(true)}{row('support',true)}
      {row('hand',true)}
      <div className="bv-turn"><small>第 {b.turn} 回合</small><b>{b.outcome?'已结束':b.active===b.viewer?'我方行动':'对手行动'}</b></div>
    </div>
    <aside className="bv-rail">
      {selected?<div className="bv-detail">
        <div className="bv-caption">{selected.side===b.viewer?'我方':'对方'} · {selected.zone==='hand'?'手牌':selected.zone==='front'?'前线':'支援线'}
          <button aria-label="关闭卡牌详情" onClick={()=>{setPin(undefined);setHover(undefined)}}><X size={17}/></button>
        </div>
        <img src={picture(info(selected.key)?.[2])} alt=""/>
        <h3>{name(selected)}</h3>
        {!selected.hidden&&<>
          <small>{factions[selected.nation]||selected.nation} · {kinds[selected.kind]||selected.kind}</small>
          <div className="bv-figures">{selected.kind!=='hq'&&<span>花费 <b>{selected.cost}</b></span>}
            {!['order','hq'].includes(selected.kind)&&<><span>行动 <b>{selected.op}</b></span><span>攻击 <b>{selected.attack}</b></span></>}
            {selected.kind!=='order'&&<span>防御 <b>{selected.defense}</b></span>}</div>
          <p>{info(selected.key)?.[1]||''}</p>
          <b>{selected.flags.join(' · ')}</b>
        </>}
      </div>:<>
        <div className="bv-caption"><Crosshair size={17}/>战场动态 <small>#{b.revision}</small></div>
        <div className="bv-feed">{b.events.map(e=>{
          const k=e.card||(e.order?.startsWith('card_event_')?e.order:catalog.orders[e.order??''])
          const meta=info(k)
          return <div className="bv-event" key={e.id}>
            {meta?.[2]?<img src={picture(meta[2])} alt=""/>:<span>#{e.id}</span>}
            <div><small className={e.actor===b.viewer?'mine':'theirs'}>T{e.turn} · {e.actor===b.viewer?'我方':'对方'} {verbs[e.kind]||'行动'}</small>
              {meta?.[0]&&<p>{meta[0]}{e.target?' → '+(info(e.victim)?.[0]||'隐蔽单位'):''}</p>}</div>
          </div>
        })}</div>
        <footer>悬停查看卡牌，点击固定详情</footer>
      </>}
    </aside>
  </div>
}

export function BattleViewer({initial,workers,close}:{initial:string;workers:AfkWorkerState[];close:()=>void}) {
  const [id,setId]=useState(initial)
  const [data,setData]=useState<View>()
  const [catalog,setCatalog]=useState<Catalog>({cards:{},orders:{}})
  const [error,setError]=useState('')
  const [open,setOpen]=useState(false)
  const [query,setQuery]=useState('')
  const dialog=useRef<HTMLDialogElement>(null)
  const worker=workers.find(w=>w.accountId===id)
  useEffect(()=>{
    const el=dialog.current!
    el.showModal()
    const controller=new AbortController()
    request<Catalog>('/battle/catalog.json',{signal:controller.signal}).then(setCatalog).catch(()=>{})
    return ()=>{controller.abort();el.close()}
  },[])
  useEffect(()=>{
    const controller=new AbortController()
    let timer=0
    async function poll(){
      try {
        const view=await request<View>('/api/afk/accounts/'+encodeURIComponent(id)+'/battle',{signal:controller.signal})
        if(controller.signal.aborted)return
        setError('');setData(view)
      } catch(e) {
        if(controller.signal.aborted)return
        setError(e instanceof Error?e.message:'连接中断')
      }
      if(!controller.signal.aborted)timer=window.setTimeout(poll,document.hidden?4000:850)
    }
    void poll()
    return ()=>{controller.abort();clearTimeout(timer)}
  },[id])
  const choices=workers.filter(w=>[w.alias,w.currentDeckName,w.currentMatchId].join(' ').toLowerCase().includes(query.toLowerCase()))
  return createPortal(<dialog ref={dialog} className="bv" aria-label="对局详情" onCancel={close}>
    <header>
      <span className="bv-title"><Eye size={19}/>观战</span>
      <div className="bv-select">
        <button onClick={()=>setOpen(!open)} aria-expanded={open}>{worker?.alias||'选择账号'} <ChevronDown size={15}/></button>
        {open&&<div className="bv-choices">
          <label><Search size={15}/><input autoFocus value={query} onChange={e=>setQuery(e.target.value)} placeholder="搜索账号、卡组或对局编号"/></label>
          {choices.map(w=><button key={w.accountId} onClick={()=>{
            if(id!==w.accountId){setData(undefined);setError('');setId(w.accountId)}
            setQuery('');setOpen(false)
          }}>{w.alias}<small>{w.currentMatchId?'#'+w.currentMatchId:w.status==='running'?'等待对局':'已停止'}</small></button>)}
          {!choices.length&&<p>没有匹配的账号</p>}
        </div>}
      </div>
      <span className="bv-deck">{worker?.currentDeckName}</span>
      <small>{data?.matchId?'#'+data.matchId:''}</small>
      <span className="bv-live"><Radio size={15}/>{error?'重连中':data?.snapshot?'实时 '+time(data.elapsed):'等待中'}</span>
      <button className="bv-close" aria-label="关闭观战" onClick={close}><X size={20}/></button>
    </header>
    <div className="bv-stage" onClick={()=>setOpen(false)}>
      {data?.snapshot&&!error?<Field key={id+':'+data.matchId} board={data.snapshot} catalog={catalog} alias={worker?.alias||'我方'}/>:
        <div className="bv-empty"><Radio size={32}/><h2>{error||data?.phase||'连接对局中…'}</h2>
          <p>{error?'正在重试连接':data?.status==='stopped'||data?.status==='error'?'可在顶部切换其他账号':'首个动作确认后自动显示战场'}</p></div>}
    </div>
  </dialog>,document.body)
}
