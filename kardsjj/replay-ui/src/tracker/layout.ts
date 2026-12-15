import type {Card,Option,Position,Side,Zone} from './record'

export const byZone=(s:Position,side:Side,z:Zone)=>s.cards.filter(c=>c.side===side&&c.zone===z).sort((a,b)=>a.slot-b.slot)
export const headquarters=(side:Side)=>side==='my'?'own-hq':'hq'
export type Piece={id:string;side:Side;card?:Card;hq?:boolean;hidden?:boolean}
export function line(s:Position,side:Side,zone:'support'|'hand'|'front'):Piece[]{
  const visible=byZone(s,side,zone)
  const count=s.counts[side][zone]||0
  const pieces=Array.from({length:count},(_,i):Piece=>{
    const c=visible.find(c=>c.slot===i)
    return c?{id:c.id,side,card:c}:{id:'hidden-'+side+'-'+zone+'-'+i,side,hidden:true}
  })
  if(zone==='support'){
    const index=s[side].hqSlot??0
    pieces.splice(index,0,{id:headquarters(side),side,hq:true})
  }
  return pieces
}
export function gap(a:Option,hq:number){
  const slot=a.slot??0
  return slot+Number(a.type==='deploy'&&slot>=hq&&!a.beforeHq)
}
export function deckRows(s:Position,ordered:boolean){
  const groups=new Map<string,{card:Card;positions:number[]}>()
  for(const c of byZone(s,'my','deck')){
    const key=c.key+'|'+c.cost
    if(!groups.has(key))groups.set(key,{card:c,positions:[]})
    groups.get(key)!.positions.push(c.slot+1)
  }
  return [...groups.values()].sort((a,b)=>ordered?a.positions[0]-b.positions[0]:
    a.card.cost-b.card.cost||a.card.name.localeCompare(b.card.name,'zh'))
}
