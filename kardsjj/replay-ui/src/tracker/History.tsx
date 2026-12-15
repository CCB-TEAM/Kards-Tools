import {useState,useRef,useEffect,type CSSProperties} from 'react'
import {Art,Icon} from './Panels'
import {SlotImage} from './TableArt'
import {HeadquartersFace} from './Battlefield'
import {sides,type TableView as View,type Row,type EventFace} from './record'

export function historySteps(rows:Row[]){
  let turn:number|null=null,side:Row['side']=null
  return rows.flatMap((r,index)=>{
    // Turn markers become dividers. Preserve the actual replay index for seeking.
    if(!r.action||r.action==='turn'||r.action==='end')return []
    const newTurn=turn!==r.turn
    const newSide=newTurn||side!==r.side
    turn=r.turn
    side=r.side
    return [{r,step:r.eventId??index+1,newTurn,newSide}]
  })
}
function ActionMark({action}:{action?:string}){
  const d=action==='move'?'M10 1L18 11H13V19H7V11H2Z'
    :action==='attack'?'M2 14L9 7 5 3H17V15L13 11 6 18Z'
    :action==='return'?'M18 17V9H9V5L1 12 9 19V15H14V17Z'
    :'M4 2L18 10 4 18Z'
  return <svg className="eventMark" viewBox="0 0 20 20" aria-hidden><path d={d} fill="currentColor"/></svg>
}
function Portrait({face}:{face:EventFace}){
  const n=face.amount||0
  return <figure className="eventCard">
    {face.kind==='hq'?<div className="eventHq fort"><HeadquartersFace nation={face.nation||''} hqName={face.hqName} hq={face.hq??null}/></div>
      :<Art c={face} large/>}
    {face.destroyed?<span className="casualty" role="img" aria-label="被摧毁">
      <SlotImage slots={['destroyed','destruction']} cls="effectTexture" fallback={<svg viewBox="0 0 40 48" aria-hidden>
      <path d="M2 2H38V33Q36 41 20 46Q4 41 2 33Z" fill="#302f29" stroke="#e2dbc7" strokeWidth="2"/>
      <path d="M12 17A8 8 0 1 1 28 17L25 21V24H15V21Z" fill="#e3ddca"/>
      <circle cx="16" cy="16" r="2"/><circle cx="24" cy="16" r="2"/>
      <path d="M10 27L30 35M10 35L30 27" stroke="#e3ddca" strokeWidth="3" strokeLinecap="round"/>
    </svg>}/></span>:n!==0&&<b className={'eventAmount'+(n>0?' gain':'')}>{n>0?'+':''}{n}</b>}
    <figcaption>{face.name}</figcaption>
  </figure>
}
function Preview({r,step}:{r:Row;step:number}){
  const targets=r.affected||[]
  const actor=r.actor
  const count=targets.length
  const cols=count<4?count:count===4?2:count<7?3:4
  return <div className="eventPreview" role="tooltip" style={{'--cols':cols} as CSSProperties}>
    <div className="eventSpread">
      {actor&&<Portrait face={actor}/>}
      {actor&&count>0&&<ActionMark/>}
      {count>0&&<div className={'eventTargets'+(count>3?' many':'')}>
        {targets.slice(0,8).map((c,i)=><Portrait face={c} key={i}/>)}
      </div>}
    </div>
    <div className="eventCaption"><b>{step}　{r.side&&sides[r.side]+' · '}{r.label}</b>
      <small>{r.changes.join('　/　')}</small>
      {count>8&&<small>另有 {count-8} 张受影响，可在全部行动中查看</small>}
    </div>
  </div>
}
export function History({v,seek}:{v:View;seek:(n:number)=>void}){
  const [open,show]=useState(false)
  const [peek,look]=useState<number|null>(null)
  const root=useRef<HTMLElement>(null)
  const touch=useRef(false)
  const events=historySteps(v.rows)
  const active=events.filter(e=>e.step<=v.cursor).at(-1)?.step
  const viewed=events.find(e=>e.step===peek)
  function close(){look(null);show(false)}
  useEffect(()=>{
    if(!open)return
    function escape(e:KeyboardEvent){if(e.key==='Escape')close()}
    function outside(e:PointerEvent){if(!root.current?.contains(e.target as Node))close()}
    document.addEventListener('keydown',escape)
    document.addEventListener('pointerdown',outside)
    return ()=>{
      document.removeEventListener('keydown',escape)
      document.removeEventListener('pointerdown',outside)
    }
  },[open])
  useEffect(()=>{
    look(null)
    if(open)root.current?.querySelector('[aria-current=true]')?.scrollIntoView({block:'nearest'})
  },[v.cursor,open])
  return <aside className={'history'+(open?' expanded':'')} ref={root} aria-label="对局记录">
    <button type="button" className="historyToggle" aria-expanded={open}
      title={open?'收起行动记录':'展开行动记录'} onClick={()=>open?close():show(true)}>
      <Icon name={open?'prev':'list'}/>
    </button>
    {open&&<>
      <div className="events" onScroll={()=>look(null)}>
        {events.map(({r,step,newTurn,newSide})=><div key={step} className={r.side||''}>
          {newTurn&&!!r.turn&&<div className="roundNumber" aria-label={'第 '+r.turn+' 回合'}>{r.turn}</div>}
          {newSide&&r.side&&<div className="historySide">{sides[r.side]}</div>}
          <button className={'evt'+(step>v.cursor?' future':'')} aria-label={'第 '+step+' 步 '+r.label}
            aria-current={active===step} data-step={step}
            onPointerEnter={e=>{if(e.pointerType!=='touch')look(step)}}
            onPointerLeave={e=>{if(e.pointerType!=='touch')look(null)}}
            onFocus={e=>{if(e.currentTarget.matches(':focus-visible'))look(step)}}
            onBlur={()=>look(null)} onPointerDown={e=>{touch.current=e.pointerType==='touch'}}
            onClick={e=>{
              if(e.detail&&touch.current&&peek!==step){look(step);return}
              look(null);seek(step)
            }}>
            {r.actor?<Art c={r.actor}/>:<span className="unknownEvent"><Icon name={r.action==='draw'?'deck':'time'}/></span>}
            <ActionMark action={r.action}/>
          </button>
        </div>)}
        {!events.length&&<small>暂无行动</small>}
      </div>
      {viewed&&<Preview key={viewed.step} {...viewed}/>}
    </>}
  </aside>
}
