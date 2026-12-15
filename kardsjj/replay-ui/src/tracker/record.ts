import { parseReplayPackage, applySubAction, flattenReplaySteps } from '../domain/replay'
import type { GameState, CardInstance, Side } from '../domain/types'
export type { Side }
export const zones = {hand:'手牌',deck:'牌库',discard:'弃牌',played:'已用',support:'支援',front:'前线',removed:'移出'}
export const sides = {my:'我方',enemy:'对方'}
export type Zone = keyof typeof zones
export type Card = {
  id:string;name:string;side:Side;owner:Side;zone:Zone;slot:number;key:string;catalogId?:string;kind:string
  role?:string; attack:number;defense:number;cost:number;op:number;tags:string[];moves:number;attacks:number
  effectType?:number; armor?:number
  known:boolean;armed:boolean;step?:number;origin?:string;extra?:boolean
}
type Player = {name:string;nation:string;hq:number|null;hqName?:string;hqSlot?:number|null;credits:number|null;limit:number|null}
export type Position = {
  turn:number;active:Side;winner:Side|'draw'|null;cards:Card[];my:Player;enemy:Player
  counts:Record<Side,Record<string,number>>;front?:Side;incomplete?:boolean;analysisReady?:boolean
  knownDeck?:Record<string,number>
  drawCards?:Array<{card:Card;count:number}>
  deckExtras?:Card[]
  untracked?:number
  knownCosts?:Record<string,number>
}
export type EventFace = Pick<Card,'name'|'kind'|'key'|'catalogId'|'side'> & {
  amount?:number;destroyed?:boolean;hq?:number;hqName?:string;nation?:string
}
export type Row = {eventId?:number;actor?:EventFace|null;affected?:EventFace[];label:string;turn:number|null;side:Side|null;ids:string[];changes:string[];traces?:Record<string,string>;action?:string;card?:string;target?:string}
export type Option = {type:'move'|'deploy'|'order'|'attack'|'end'|'select'|'hand_target';card:string;target?:string;target2?:string;choice?:number;choiceCount?:number;slot?:number;beforeHq?:boolean;label:string;cost:number;outcome?:number}
export type Queue='ranked'|'casual'|'classic'|'training'
export type Estimate={index:number;label:string;type:string;cost:number;rate:number|null;completed:number;wins:number;losses:number;draws:number;failed:number;limited:number;reason:string;effect?:string}
export type Forecast={version:string;mode:'full'|'public';side:Side;target:number;samples:number;best:number|null;rows:Estimate[];verified:boolean;archived?:boolean}
export type Point={cursor:number;rate:number;samples:number}
type Match={queue:Queue;deck?:string;revision?:number;nation:string;enemy?:string;started?:string;ended?:string;result?:Side|'draw'|null;auto?:boolean}
export type Entry = {id:string;title:string;cursor:number;steps:number;kind:string;updated:string;match?:Match}
export type View = {
  forecast?:Forecast;canForecast?:boolean;trend?:Point[];recordedAction?:number
  theme?:import('./TableArt').Theme
  id:string;rev:number;title:string;source:string;build:string;kind:string;mode:'full'|'public'
  state:Position;cursor:number;rows:Row[];played:Card[];games:Entry[];message:string;issue?:{index:number;message:string}
  analysis:{status:'confirmed'|'conditional'|'unknown'|'none';damage:number;possibleDamage:number;complete:boolean;verified:boolean
    reasons:string[];conditions:string[];steps:{label:string;cost:number;before:number;after:number;damage:number;hq:number}[];nodes:number;elapsedMs:number}
  review?:{checked:number;unknown:number;missed:{cursor:number;turn:number;damage:number}[]}
  options?:Option[]
  deckSort:'cost'|'position'
  origin?:number
  live?:{warning:string}
  local?:{live:boolean;seed?:number;best?:number;strategy?:string}
}
export type TableView=Pick<View,'id'|'kind'|'mode'|'cursor'|'rows'|'state'|'options'|'deckSort'|'played'> & {analysis?:View['analysis']}
export type Params = Record<string,unknown>
const token=typeof document==='undefined'?'':document.querySelector('meta[name="tracker"]')?.getAttribute('content')||''
export async function request<T=View>(body:Params):Promise<T>{
  const r=await fetch('/record',{method:'POST',headers:{'Content-Type':'application/json','X-Tracker':token},body:JSON.stringify(body)})
  if(!r.headers.get('content-type')?.includes('application/json')) throw new Error('连接已失效，请刷新页面。')
  const data=await r.json()
  if(!r.ok) throw new Error(data.error)
  return data
}
function legacyFrame(s:GameState,active:Side){
  const cards:Card[]=[]
  function add(c:CardInstance,side:Side,zone:Zone){
    if(c.kind==='hq')return
    cards.push({id:c.instanceId,key:c.definitionId,name:c.name,side,owner:c.owner,zone,kind:c.kind==='countermeasure'?'counter':c.kind,
      slot:cards.filter(x=>x.side===side&&x.zone===zone).length,cost:c.cost??0,op:c.operationCost??0,attack:c.attack??0,
      defense:c.defense??0,moves:c.movementLeft??0,attacks:c.attackLeft??0,tags:c.keywords??[],armed:false,
      known:['support','front','discard'].includes(zone)})
  }
  function team(side:Side){
    const p=s[side]
    for(const z of ['hand','deck','support','discard'] as const) for(const c of p[z]??[])add(c,side,z)
    const hq=p.support.find(c=>c.kind==='hq')
    const location=hq?.definitionId.replace('card_location_','')
    const nations:Record<string,string>={berlin:'德国',london:'英国',moscow:'苏联',tokyo:'日本',washington:'美国'}
    return {name:p.label||sides[side],nation:nations[location||'']||'未记录',hq:hq?.defense??null,hqSlot:hq?p.support.indexOf(hq):null,credits:null,limit:null}
  }
  s.frontline.forEach(c=>add(c,c.owner,'front'))
  return {turn:0,active,my:team('my'),enemy:team('enemy'),winner:null,cards,incomplete:true}
}
export function convert(raw:any) {
  if(raw?.formatVersion!=='1.0')return raw
  const replay=parseReplayPackage(raw)
  let state=replay.frame0
  const initial=legacyFrame(state,'my')
  const events=[]
  let issue
  for(const step of flattenReplaySteps(replay)){
    const sub=step.subAction,p=sub.payload
    const card='cardInstanceId' in p?p.cardInstanceId:'attackerInstanceId' in p?p.attackerInstanceId:p.returnedCardInstanceId
    const side='side' in p?p.side:legacyFrame(state,'my').cards.find(c=>c.id===card)?.side??'my'
    const action=({DEPLOY_FROM_HAND:'deploy',ATTACK_CARD:'attack',MULLIGAN_REPLACE:'mulligan',MOVE_BETWEEN_LINES:'move',
      DRAW_FROM_DECK:'draw',BURN_FROM_DECK:'discard'})[sub.type]
    try{
      const next=applySubAction(state,sub)
      const bad=next.invariants.find(i=>i.status==='fail')
      if(bad)throw new Error(bad.message)
      state=next.state
      const defender='defenderInstanceId' in p?p.defenderInstanceId:undefined
      const target=defender&&[...state.my.support,...state.enemy.support].some(c=>c.kind==='hq'&&c.instanceId===defender)?'hq':defender
      events.push({id:step.actionIdx+'-'+sub.sequence,type:'frame',action,side,card,target,label:sub.summary||step.actionSummary,state:legacyFrame(state,side)})
    }catch(e){issue={index:events.length+1,message:(e instanceof Error?e.message:String(e)).replace(/。$/,'')};break}
  }
  return {version:1,title:replay.match.label,source:'replay-ui',build:replay.ruleVersion,initial,events,issue}
}
