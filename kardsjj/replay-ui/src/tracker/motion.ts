import {useLayoutEffect,useRef,type RefObject} from 'react'
import type {TableView as View} from './record'

type Tile={x:number;y:number;w:number;h:number;el:HTMLElement}
function measure(el:HTMLElement,stage:HTMLElement):Tile{
  const r=el.getBoundingClientRect(),parent=stage.getBoundingClientRect()
  return {x:r.left+r.width/2-parent.left,y:r.top+r.height/2-parent.top,w:el.offsetWidth,h:el.offsetHeight,el}
}
const travel={duration:365,easing:'cubic-bezier(.2,.7,.25,1)'}
function travelFrom(now:Tile,old:Tile){
  return 'translate('+(old.x-now.x)+'px,'+(old.y-now.y)+'px) scale('+Math.min(old.w/now.w,old.h/now.h)+')'
}
function leave(stage:HTMLElement,t:Tile,dest:Tile|undefined,attack:boolean){
  const el=t.el.cloneNode(true) as HTMLElement
  el.removeAttribute('data-piece')
  el.setAttribute('aria-hidden','true')
  el.inert=true
  el.classList.add('ghost')
  Object.assign(el.style,{position:'absolute',left:t.x-t.w/2+'px',top:t.y-t.h/2+'px',width:t.w+'px',height:t.h+'px',pointerEvents:'none',zIndex:'13'})
  stage.append(el)
  const animation=el.animate([{opacity:1,transform:'scale(1)'},{opacity:.85,transform:'scale(1.07) rotate(-5deg)',offset:.3},
    {opacity:0,transform:dest?travelFrom(t,dest)+' rotate(12deg)':'scale(.35) rotate(12deg)'}],
    {...travel,delay:attack?200:0,fill:'both'})
  animation.onfinish=animation.oncancel=()=>el.remove()
}
export function useTravel(root:RefObject<HTMLElement|null>,v:View,preview:string){
  const prev=useRef<{v:View;tiles:Map<string,Tile>;preview:string;width:number}|undefined>(undefined)
  useLayoutEffect(()=>{
    const stage=root.current
    if(!stage)return
    const prior=prev.current
    const tiles=new Map<string,Tile>()
    const old=prior?.tiles
    const next=prior&&v.cursor===prior.v.cursor+1
    const step=next?(v.kind==='watch'?v.rows.find(r=>r.eventId===v.cursor):v.rows[v.cursor-1]):undefined
    const attack=step?.action==='attack'
    const canAnimate=!!prior&&prior.width===stage.clientWidth&&v.mode===prior.v.mode&&
      (v.id===prior.v.id||v.kind==='branch'&&next)&&Math.abs(prior.v.cursor-v.cursor)<=1&&
      !matchMedia('(prefers-reduced-motion: reduce)').matches
    for(const ghost of stage.querySelectorAll('.ghost'))ghost.remove()
    const nodes=stage.querySelectorAll<HTMLElement>('[data-piece]')
    for(const el of nodes)for(const anim of el.getAnimations())anim.cancel()
    for(const el of nodes)tiles.set(el.dataset.piece!,measure(el,stage))
    const dest=(side:string,z:string)=>tiles.get(side+'-'+z)
    if(canAnimate&&old){
      const same=v.cursor===prior.v.cursor
      for(const [id,t] of tiles){
        const el=t.el
        let from=old.get(id)
        if(!from&&el.dataset.side&&!same){
          const side=el.dataset.side
          const oldCard=prior.v.state.cards.find(c=>c.id===id)
          from=old.get(side+'-'+(oldCard?.zone==='discard'?'discard':'deck'))
          if(!oldCard&&side==='enemy'&&el.dataset.zone==='support'){
            const hidden=[...old.keys()].filter(k=>k.startsWith('hidden-enemy-hand-')).at(-1)
            if(hidden)from=old.get(hidden)
          }
        }
        const targetKey=step?.target==='hq'&&step.side==='enemy'?'own-hq':step?.target
        const target=targetKey&&old.get(targetKey)
        if(attack&&step.card===id&&target){
          const dx=(target.x-t.x)*.72,dy=(target.y-t.y)*.72
          el.animate([{transform:travelFrom(t,from||t),zIndex:18},{transform:'translate('+dx+'px,'+dy+'px) scale(1.06)',offset:.42,zIndex:18},
            {transform:'none',zIndex:18}],{duration:470,easing:'ease-in-out'})
        }else if(from&&Math.abs(from.x-t.x)+Math.abs(from.y-t.y)>1){
          el.animate([{transform:travelFrom(t,from),zIndex:14},{transform:'none',zIndex:14}],
            {...travel,duration:same?125:385,delay:attack?165:0,fill:'backwards'})
        }
        if(attack&&targetKey===id){
          el.animate([{filter:'brightness(1)'},{filter:'brightness(2) saturate(.3)'},{filter:'none'}],{duration:300,delay:150})
        }
      }
      if(!same)for(const [id,t] of old){
        if(tiles.has(id)||!t.el.dataset.side)continue
        const after=v.state.cards.find(c=>c.id===id)
        const to=after?.zone==='deck'||step?.action==='mulligan'?'deck':'discard'
        if(id.startsWith('hidden-')&&step?.action==='deploy')continue
        leave(stage,t,dest(t.el.dataset.side,to),attack===true)
      }
    }
    prev.current={v,tiles,preview,width:stage.clientWidth}
  },[v,preview,root])
}
