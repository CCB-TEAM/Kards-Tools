import { useState } from 'react'
import { Clock3, Play, Pause, Flag, Repeat, ListOrdered, CircleDot } from 'lucide-react'
import { toast } from 'sonner'
import type { NationFaction, PublicAccount } from './types'
import { changePolicy, demo, policies, queues } from './bridge'
import { api } from './api'

const choices={single:'单局',continuous:'连续',games:'限定局数',minutes:'限定时长'}
const icons={single:CircleDot,continuous:Repeat,games:ListOrdered,minutes:Clock3}
const endings={pause:'暂停托管',continue:'继续托管',end:'结束任务'}
const labels={queued:'排队中',running:'托管中',draining:'本局后停止',complete:'已达上限',paused:'已暂停',ended:'已结束',error:'异常停止',interrupted:'已中断'}
type Mode=keyof typeof choices
type After=keyof typeof endings
type Queue=Exclude<keyof typeof queues,'classic'>
type Row={mode:Mode;after:After;target:number;seconds:number;completed:number;status:keyof typeof labels;
          queue?:Queue;effectiveQueue?:keyof typeof queues;confirmedQueue?:keyof typeof queues
          deckName?:string;reserve?:number;skipped?:number;picks?:string[]
          faction:NationFaction;revision:string;lastMatch:number|null;manual:boolean|null}
export type Jobs=Record<string,Row>
export type Plan={mode?:Mode;limit?:number;after?:Record<string,After>;revisions:Record<string,string>;resume?:boolean;
                  queue?:Queue;picks?:Record<string,string[]>;battleCode?:string}
export const defaults=():Plan=>({mode:'single',limit:3,after:{},revisions:{},queue:'casual',picks:{}})

export function ready(plan:Plan,keys:string[]){
  return policies&&keys.length>0&&keys.every(k=>plan.picks?.[k]?.length)&&
    (plan.queue!=='code'||/^[a-zA-Z0-9]{4,}$/.test(plan.battleCode||''))
}

export function preparePlan(plan:Plan,keys:string[],jobs?:Jobs):Plan|undefined{
  if(!ready(plan,keys))throw new Error('请核对每个账号的卡组和对战模式')
  if(!jobs)throw new Error('未收到托管状态，请刷新后再试')
  if((plan.mode==='games'||plan.mode==='minutes')&&(!Number.isInteger(plan.limit)||!plan.limit||plan.limit<1||plan.limit>525600))
    throw new Error('局数或分钟数应为 1 至 525600 的整数')
  if(keys.some(id=>jobs[id]?.status==='paused'))throw new Error('请先在挂机中心继续或结束已暂停的任务')
  const revisions=Object.fromEntries(keys.map(id=>[id,jobs[id]?.revision||'']))
  const after=Object.fromEntries(keys.map(id=>[id,plan.after?.[id]||jobs[id]?.after||'pause']))
  const picks=Object.fromEntries(keys.map(id=>[id,plan.picks![id]]))
  return {...plan,after,revisions,picks}
}

function Ending({account,value,onChange,disabled}:{account:string;value:After;onChange:(a:After)=>void;disabled?:boolean}){
  return <select className="kt-input" aria-label={account+' 手动结算后'} value={value} disabled={disabled}
    onChange={e=>onChange(e.target.value as After)}>
    {Object.entries(endings).map(([key,name])=><option key={key} value={key}>{name}</option>)}
  </select>
}

export function Setup({jobs,plan,setPlan,accounts}:{jobs?:Jobs;plan:Plan;setPlan:(p:Plan)=>void;accounts:PublicAccount[]}){
  const timed=plan.mode==='minutes'
  return <section className="jj-plan">
    <div className="jj-heading"><b>托管方式</b><span>{demo?'隔离演练':'官服对战'}</span></div>
    <div className="jj-modes" role="group" aria-label="托管方式">
      {(Object.keys(choices) as Mode[]).map(m=>{
        const Icon=icons[m]
        return <button key={m} type="button" aria-pressed={m===plan.mode} onClick={()=>setPlan({...plan,mode:m,limit:m==='minutes'?30:3})}>
          <Icon size={14}/>{choices[m]}</button>
      })}
    </div>
    {(timed||plan.mode==='games')&&<label className="jj-limit">{timed?'托管时长':'完成局数'}
      <input type="number" aria-label={timed?'分钟数':'局数'} className="kt-input" min="1" max="525600" step="1"
        value={plan.limit||''} onChange={e=>setPlan({...plan,limit:Number(e.target.value)})}/>{timed?'分钟':'局'}</label>}
    <small>{timed?'排队和暂停不扣时，到点打完当前局。':plan.mode==='single'?'本局结算后任务结束。':plan.mode==='continuous'?'每次结算后自动续排，直到暂停或结束任务。':'按成功结算的对局计数，达到上限后结束。'}</small>
    <div className="jj-heading"><b>手动接管并结算后</b><span>按账号保存</span></div>
    <div className="jj-ends">
      {accounts.map(a=><div key={a.id}><span>{a.alias}</span>
        <Ending account={a.alias} value={plan.after?.[a.id]||jobs?.[a.id]?.after||'pause'}
          onChange={value=>setPlan({...plan,after:{...plan.after,[a.id]:value}})}/></div>)}
    </div>
    <small>已达上限时直接结束。结算前交还 AI，按原任务继续。</small>
  </section>
}

function progress(r:Row){
  if(r.target)return '已完成 '+r.completed+' / '+r.target+' 局'+(r.status==='ended'?'':' · 剩余 '+(r.target-r.completed)+' 局')
  if(r.mode!=='minutes')return '已完成 '+r.completed+' 局'
  const time=Math.floor(r.seconds/60)+':'+String(r.seconds%60).padStart(2,'0')
  return '已完成 '+r.completed+' 局 · '+(!r.seconds&&r.status==='running'?'到时，等待结算':'剩余 '+time)
}

export function Assignments({accounts,jobs,refresh}:{accounts:PublicAccount[];jobs?:Jobs;refresh:()=>Promise<void>}){
  const [pending,setPending]=useState('')
  const [codes,setCodes]=useState<Record<string,string>>({})
  if(!policies||!jobs)return null
  const rows=accounts.filter(a=>jobs[a.id])
  if(!rows.length)return null
  async function act(id:string,row:Row,action:string,after?:After){
    setPending(id)
    try{
      if(action==='resume'){
        if(!row.queue||!row.picks?.length)throw new Error('旧任务未指定卡组，请结束后重新选择')
        const battleCode=row.queue==='code'?codes[id]:undefined
        if(row.queue==='code'&&!battleCode)return
        if(battleCode&&!/^[A-Za-z0-9]{4,}$/.test(battleCode))throw new Error('战斗代码至少 4 位英文字母或数字')
        await api.startAfk(id,row.faction,0,true,{resume:true,queue:row.queue,battleCode,revisions:{[id]:row.revision}})
      }
      else await changePolicy(id,row.revision,action,after)
    }catch(err){toast.error(err instanceof Error?err.message:'操作未完成')}
    finally{
      setCodes(old=>({...old,[id]:''}))
      try{await refresh()}catch{toast.error('请刷新核对任务状态')}
      setPending('')
    }
  }
  return <section className="jj-progress">
    <div className="jj-heading"><b>托管进度</b><span>{demo?'模拟结算仅用于策略演练':'官服对战'} · 本局后停止不会中断对局</span></div>
    <div className="jj-rows">
    {rows.map(a=>{
      const r=jobs[a.id], paused=r.status==='paused', active=r.status==='running'
      const click=(action:string)=>void act(a.id,r,action)
      return <div key={a.id} className="jj-row" aria-label={a.alias+' 托管进度'}>
        <div><strong>{a.alias}</strong><span className={'jj-status '+r.status}>{labels[r.status]}</span>
          <p>{choices[r.mode]} · {progress(r)}</p>
          {r.queue&&<p>{r.deckName||'待抽取'} · {r.picks?.length===1?'固定卡组':r.picks?.length+' 套随机'}
            {r.skipped?' · 已跳过 '+r.skipped+' 套失效卡组':''} · {demo?'模拟':'请求'}{queues[r.effectiveQueue||r.queue]}
            {r.reserve?'（预备 '+r.reserve+' 张）':''}
            {!demo&&r.effectiveQueue&&(r.confirmedQueue?' · 已确认'+queues[r.confirmedQueue]:' · 未确认模式')}</p>}
          {r.lastMatch&&<small>上局 #{r.lastMatch} · {r.manual?'手动':'AI'} 结算</small>}</div>
        <label>手动结算后 <Ending account={a.alias} value={r.after}
          disabled={!!pending||!(active||paused||r.status==='queued')} onChange={v=>void act(a.id,r,'after',v)}/></label>
        <div className="jj-actions">
          {demo&&(active||r.status==='draining')&&<>
            <button disabled={!!pending} onClick={()=>click('ai')}>模拟 AI 结算</button>
            <button disabled={!!pending} onClick={()=>click('manual')}>模拟手动结算</button></>}
          {paused&&r.queue==='code'&&<input className="kt-input" type="password" autoComplete="off" placeholder="重新输入战斗代码"
            aria-label={a.alias+' 战斗代码'} value={codes[a.id]||''} disabled={!!pending}
            onChange={e=>setCodes({...codes,[a.id]:e.target.value.trim()})}/>}
          {paused&&<button disabled={!!pending||(r.queue==='code'&&!/^[a-zA-Z0-9]{4,}$/.test(codes[a.id]||''))}
            onClick={()=>click('resume')}><Play size={13}/>继续托管</button>}
          {(paused||active)&&<button disabled={!!pending} onClick={()=>click('end')}>
            {paused?<Flag size={13}/>:<Pause size={13}/>}{paused?'结束任务':'本局后停止'}</button>}
        </div>
      </div>
    })}
    </div>
  </section>
}
