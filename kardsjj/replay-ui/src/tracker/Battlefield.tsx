import {useContext,useEffect,useRef,useState,type CSSProperties,type PointerEvent} from 'react'
import {sides,type TableView as View,type Card,type Side,type Option} from './record'
import {gap,line,type Piece} from './layout'
import {Art,describe} from './Panels'
import {useTravel} from './motion'
import {StatusTabs} from './StatusTabs'
import {Appearance,CardBack,SlotImage,nationId} from './TableArt'

type Args={v:View;pick:(c:Card)=>void;play:(indexes:number[])=>void;freeze:()=>void;
    turn?:{label:string;hint:string;run?:()=>void};
    pile:(s:Side,z:'deck'|'discard')=>void;message:(text:string)=>void}
type Drag={card:Card;x:number;y:number;startX:number;startY:number;aim?:string;zone?:string;place?:number;indexes:number[]}
const capital:Record<string,string>={'英国':'伦敦','德国':'柏林','美国':'华盛顿','日本':'东京','苏联':'莫斯科','法国':'巴黎'}
const pos=(e:PointerEvent,root:HTMLElement)=>{
  const box=root.getBoundingClientRect()
  return {x:e.clientX-box.left,y:e.clientY-box.top}
}
function Skyline({nation}:{nation:string}){
  return <svg viewBox="0 0 120 100" xmlns="http://www.w3.org/2000/svg" aria-hidden>
    <circle cx="76" cy="36" r="25" opacity=".65" fill="#f3eac7"/>
    <path fill="#353b36" opacity=".48" d="M0 80V48h8v-8h6v23h6V51h9v8h6V32h7v24h12v-8h13v11h5V40h8v7h6v8h11V31h4v15h7v-5h12v40z"/>
    {nation==='英国'?<path d="M0 91V61h14V30l4-6 4-19 5 19 4 6v35h4v-6h5V47l3 4 4-4v13h4v-5h7v4h7v-4h6v5h6V48h7v13h9V51l5-8 5 8v11h8v-6h9v35zM17 37a5 5 0 1 0 10 0 5 5 0 1 0-10 0" fillRule="evenodd"/>:
    nation==='德国'?<path d="M5 81h110v10H5zm11-38h88v9H16l-5-7zm2-4L57 26l44 13zm8 11h7v32h-7zm12 0h7v32h-7zm12 0h7v32h-7zm13 0h7v32h-7zm12 0h7v32h-7zm12 0h7v32h-7zM47 24v-6l7 2 6-11 6 11 7-2v7z"/>:
    <path d="M10 90V52h14v24h6V43h9v30h7V47a14 14 0 0 1 10-15l4-18 4 18a14 14 0 0 1 10 15v26h9V43h8v32h6V57h13v33z"/>}
    <path d="M0 85h120v15H0z"/>
  </svg>
}

export function HeadquartersFace({nation,hq,hqName}:{nation:string;hq:number|null;hqName?:string}){
  const code=nationId(nation)
  const {hq:skin}=useContext(Appearance)
  return <>
    <SlotImage slots={['hq-'+skin+'-'+code,'hq-'+code]} cls="hqTexture" fallback={<>
      <span className="hqPaper"><SlotImage slots={['hq-paper']} cls="mapTexture"/></span>
      <SlotImage slots={['emblem-'+code]} cls="hqCrest" fallback={<Skyline nation={nation}/>}/>
      <b style={hqName&&hqName.length>4?{letterSpacing:0,fontSize:'calc(var(--unit)*.15)'}:undefined}>{hqName||capital[nation]||'总部'}</b>
    </>}/>
    <strong>{hq??'?'}</strong>
  </>
}

function Command({v,side}:{v:View;side:Side}){
  const p=v.state[side]
  return <div className={'command '+side}>
    <strong><b>{p.credits??'–'}</b><i>K</i><small>{p.limit??'–'}</small></strong>
    <span>{sides[side]} · {p.nation}</span>
  </div>
}

const glyphs:Record<string,string>={tank:'装',artillery:'炮',fighter:'飞',bomber:'轰'}
function Face({c,hand=false}:{c:Card;hand?:boolean}){
  return <>
    <Art c={c} large={hand}/>
    <span className="unitName">{c.name}</span>
    <span className="cardHead">{!hand&&<Art c={c}/>}<b>{hand?c.cost:c.op}</b></span>
    {c.kind==='unit'&&<span className="power"><b>{c.attack}</b><i>
      {c.role==='ground'||c.role==='infantry'?<SlotImage slots={['infantry']} cls="infantryMark" fallback={<span>步</span>}/>:<span>{glyphs[c.role||'']||'◆'}</span>}
      {!hand&&<Art c={c}/>}</i><b>{c.defense}</b></span>}
    {!hand&&<StatusTabs tags={c.tags} effectType={c.effectType} armor={c.armor}/>}
    {c.armed&&<span className="keyword">反制</span>}
  </>
}
export function Battlefield({v,pick,play,freeze,pile,message,turn}:Args){
  const s=v.state
  const theme=useContext(Appearance)
  const root=useRef<HTMLElement>(null)
  const [hover,look]=useState<{card:Card;x:number;y:number}>()
  const [drag,update]=useState<Drag>()
  const press=useRef<Drag|null>(null)
  const moved=useRef(false)
  const opts=v.options||[]
  const own=opts.map((a,i)=>({a,i})).filter(({a})=>a.card===drag?.card.id)
  const preview=drag?.zone+'-'+drag?.place
  useTravel(root,v,preview)
  function cancel(){press.current=null;update(undefined);look(undefined)}
  useEffect(()=>{
    cancel()
    const escape=(e:KeyboardEvent)=>{if(e.key==='Escape')cancel()}
    window.addEventListener('keydown',escape)
    window.addEventListener('blur',cancel)
    return ()=>{window.removeEventListener('keydown',escape);window.removeEventListener('blur',cancel)}
  },[v])
  function start(e:PointerEvent<HTMLButtonElement>,card?:Card){
    moved.current=false
    if(!card||e.button!==0||card.side!=='my'||(v.kind==='watch'&&!opts.length))return
    freeze()
    e.currentTarget.setPointerCapture(e.pointerId)
    const r=root.current!.getBoundingClientRect(),b=e.currentTarget.getBoundingClientRect()
    press.current={card,...pos(e,root.current!),startX:b.x+b.width/2-r.x,startY:b.y+b.height/2-r.y,indexes:[]}
  }
  function move(e:PointerEvent<HTMLButtonElement>){
    const orig=press.current
    if(!orig||!root.current||orig.card.id!==e.currentTarget.dataset.piece)return
    const point=pos(e,root.current)
    if(!moved.current&&Math.hypot(point.x-orig.x,point.y-orig.y)<5)return
    moved.current=true
    look(undefined)
    const d:Drag={...orig,...point}
    const targets=document.elementsFromPoint(e.clientX,e.clientY)
    const hit=targets.find(el=>el.hasAttribute('data-piece'))?.getAttribute('data-piece')||undefined
    const rank=targets.find(el=>el.hasAttribute('data-line')) as HTMLElement|undefined
    const available=opts.map((a,i)=>({a,i})).filter(({a})=>a.card===orig.card.id)
    const row=rank?.dataset.line
    const gapType=row==='my-support'?'deploy':row==='front'?'move':null
    if(rank&&gapType&&available.some(({a})=>a.type===gapType)){
      const rect=rank.getBoundingClientRect()
      const n=gapType==='deploy'?(s.counts.my.support||0)+1:s.counts.my.front||0
      const step=rank.querySelector<HTMLElement>('.piece,.dropSlot')?.offsetWidth||rect.height*.84
      const spacing=step+parseFloat(getComputedStyle(rank).columnGap)
      d.place=Math.max(0,Math.min(n,Math.round((e.clientX-rect.x-rect.width/2)/spacing+n/2)))
      d.zone=row
      d.indexes=available.filter(({a})=>a.type===gapType&&gap(a,s.my.hqSlot??0)===d.place).map(o=>o.i)
    }else if(targets.includes(root.current)&&!row?.endsWith('-hand')){
      d.indexes=available.filter(({a})=>a.type==='order'&&(!a.target||a.target===hit)||a.type==='attack'&&a.target===hit).map(o=>o.i)
      if(d.indexes.length)d.aim=hit
    }
    update(d)
    gesture.current=d
  }
  const gesture=useRef<Drag|null>(null)
  function finish(e:PointerEvent<HTMLButtonElement>){
    if(!press.current)return
    if(moved.current){
      move(e)
      const choices=gesture.current?.indexes
      if(choices?.length)play(choices)
      else message(!v.options?.length?(v.mode==='public'?'当前没有可操作的行动。':v.analysis?.reasons[0]||'此处没有可推演动作。'):'未落在合法位置或目标上，未改动记录。')
    }
    cancel()
    gesture.current=null
  }
  function renderPiece(p:Piece,zone:string,i:number,count:number){
    const {card:c,id,side}=p,hq=s[side]
    const hand=zone==='hand'
    const available=opts.some(a=>a.card===id)
    const target=own.some(({a})=>a.target===id&&a.type!=='deploy')
    const noun=p.hq?sides[side]+'总部':c?.name||'未知卡牌'
    const fan=i-(count-1)/2
    const style=hand?{rotate:(side==='my'?1:-1)*fan*Math.min(8,36/count)+'deg',
        top:(side==='my'?1:-1)*fan*fan*Math.min(1.05,23/(count*count))+'cqh',zIndex:i+2} as CSSProperties:undefined
    return <button key={id} data-piece={id} data-side={side} data-zone={zone} data-place={i}
      aria-label={noun} style={style} className={['piece',side,p.hq?'fort':hand?'held':'troop',p.hidden||hand&&side==='enemy'?'back':'',available?'movable':'',target?'targetable':'',drag?.aim===id?'aimed':'',drag?.card.id===id?'dragged':''].join(' ')}
      onClick={e=>{if(moved.current&&e.detail)return;if(c)pick(c);else if(p.hq)message(sides[side]+'总部 · 防御 '+(hq.hq??'未知')+' · '+(hq.hqSlot==null&&count>1?'原记录未提供位置':'支援线第 '+(i+1)+' 位'))}}
      onPointerDown={e=>start(e,c)} onPointerMove={move} onPointerUp={finish} onPointerCancel={cancel}
      onPointerEnter={e=>{if(!drag&&c&&e.pointerType!=='touch'){const b=e.currentTarget.getBoundingClientRect();look({card:c,x:b.x+b.width/2,y:b.y+b.height/2})}}}
      onPointerLeave={()=>look(undefined)}>
      {p.hq?<HeadquartersFace nation={hq.nation} hqName={hq.hqName} hq={hq.hq}/>:hand&&(side==='enemy'||p.hidden)?<CardBack side={side} nation={hq.nation}/>:c?<Face c={c} hand={hand}/>:<span>?</span>}
    </button>
  }
  function rank(side:Side,zone:'support'|'front'|'hand'){
    const key=zone==='front'?zone:side+'-'+zone
    const list=line(s,side,zone)
    const nodes=list.map((p,i)=>renderPiece(p,zone,i,list.length))
    if(drag?.zone===key&&drag.place!==undefined)nodes.splice(drag.place,0,<div key="slot" className="dropSlot">落位</div>)
    const receiving=own.some(({a})=>a.type===(zone==='front'?'move':key==='my-support'?'deploy':'-'))
    return <div data-line={key} className={'rank '+key+(receiving?' receiving':'')} style={{'--n':list.length} as CSSProperties}>
      {nodes}
      {zone==='support'&&list.length>1&&s[side].hqSlot==null&&<span className="uncertain">总部位置未记录</span>}
    </div>
  }
  const aiming=drag&&drag.zone==null&&own.some(({a})=>a.target&&a.type!=='deploy')
  return <section className="mat" ref={root} aria-label="复盘战场">
    <div className="mapgrid"><SlotImage slots={[theme.board,'board']} cls="tableTexture"/></div>
    <div className={'midline '+(s.front||'neutral')}><span>{s.front?sides[s.front]+'前线':'共享前线'}</span></div>
    {(['enemy','my'] as Side[]).map(side=><div key={side} className="tableSide">
      <Command v={v} side={side}/>
      <div className={'stacks '+side}>{(['deck','discard'] as const).map(z=>
        <button key={z} className={'stack '+z} data-piece={side+'-'+z} onClick={()=>pile(side,z)}
          aria-label={sides[side]+(z==='deck'?'牌库':'弃牌')+' '+(s.counts[side][z]||0)}
          title={sides[side]+(z==='deck'?'牌库':'弃牌')+' · '+(s.counts[side][z]||0)+' 张'}>
          {z==='deck'?<CardBack side={side} nation={s[side].nation} stack/>:<><span>弃牌</span><b>{s.counts[side][z]||0}</b></>}</button>)}</div></div>)}
    {turn?<div className="battleTurn">
      <button disabled={!turn.run} onClick={turn.run} title={turn.hint} aria-label={turn.label}>{turn.label}</button>
      <span>第 {s.turn} 回合</span>
    </div>:<div className="turnTag"><b>{s.turn?'第 '+s.turn+' 回合':'局部记录'}</b><span className={s.active}>{s.winner?s.winner==='draw'?'平局':sides[s.winner]+'胜利':s.incomplete?'回放':sides[s.active]+'行动'}</span></div>}
    {rank('enemy','hand')}{rank('enemy','support')}{rank(s.front||'my','front')}{rank('my','support')}{rank('my','hand')}
    {drag&&aiming&&<svg className="aim" width="100%" height="100%" aria-hidden>
      <line x1={drag.startX} y1={drag.startY} x2={drag.x} y2={drag.y} stroke={drag.indexes.length?'#ffe19a':'#f39168'} strokeWidth="4" strokeDasharray="9 5"/>
      <circle cx={drag.x} cy={drag.y} r="13" stroke="#ffe09c" strokeWidth="2" fill="none"/>
      <circle cx={drag.x} cy={drag.y} r="5" fill="#ffe09c"/></svg>}
    {drag&&!aiming&&<div className="proxy piece troop" style={{left:drag.x,top:drag.y}}><Face c={drag.card}/></div>}
    {hover&&!drag&&<div key={hover.card.id} className="peek" style={{left:hover.x>innerWidth/2?hover.x-290:hover.x+82,top:Math.max(8,Math.min(innerHeight-380,hover.y-173))}}>
      <Art large c={hover.card}/><b>{hover.card.name}</b>
      <small>{describe(hover.card)} · {hover.card.cost} 费{hover.card.kind==='unit'?' · 攻防 '+hover.card.attack+' / '+hover.card.defense:''}</small>
    </div>}
  </section>
}
