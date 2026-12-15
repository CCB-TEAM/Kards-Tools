import { useEffect, useState } from 'react'
import { Layers, RefreshCw } from 'lucide-react'
import { changeSource, demo, external, hasPaired, policies, queues, readDecks, source, type DeckChoice } from './bridge'
import type { Plan } from './Policy'
import type { NationFaction, PublicAccount } from './types'

type Props={accounts:PublicAccount[];faction:NationFaction;plan:Plan;setPlan:(p:Plan)=>void;batch:boolean}
type Result={decks?:DeckChoice[];error?:string}

export function MatchSetup({accounts,faction,plan,setPlan,batch}:Props){
  const [rows,setRows]=useState<Record<string,Result>>({})
  const [request,load]=useState(()=>batch?null:accounts.map(a=>a.id))
  const [busy,setBusy]=useState(false)
  useEffect(()=>{
    if(!policies||!request)return
    const controller=new AbortController()
    const waiting=[...request]
    const run=async()=>{
      while(waiting.length&&!controller.signal.aborted){
        const id=waiting.shift()!
        let result:Result
        try{result={decks:await readDecks(id,faction,controller.signal)}}
        catch(error){result={error:error instanceof Error?error.message:'读取失败'}}
        if(!controller.signal.aborted)setRows(old=>({...old,[id]:result}))
      }
    }
    setBusy(true)
    void Promise.all([run(),run(),run()]).then(()=>{if(!controller.signal.aborted)setBusy(false)})
    return ()=>controller.abort()
  },[faction,request])

  if(!policies)return <section className="jj-plan jj-legacy">
    <b>此后台无法指定卡组和对战模式</b>
    <small>旧版会从该国所有卡组中随机选牌并发起排位。这里已拦截启动，已有对局不受影响。</small>
    {source==='service'&&hasPaired&&!external?
      <button className="kt-btn-secondary" type="button" onClick={()=>changeSource('paired','afk')}>切换到独立后台，重新选择账号</button>:
      <small>请在没有运行任务时退出旧进程，使用 Start-KardsJJ-Admin.cmd 打开独立后台。</small>}
  </section>

  const missing=accounts.filter(a=>!plan.picks?.[a.id]?.length).length
  const unread=accounts.filter(a=>!rows[a.id]).map(a=>a.id)
  const code=plan.queue==='code'
  const selected=accounts.flatMap(a=>rows[a.id]?.decks?.filter(d=>plan.picks?.[a.id]?.includes(d.key))||[])
  const reserve=selected.filter(d=>d.reserve>0).length
  function toggle(id:string,key:string){
    const picks=plan.picks?.[id]||[]
    setPlan({...plan,picks:{...plan.picks,[id]:picks.includes(key)?picks.filter(t=>t!==key):[...picks,key]}})
  }
  return <section className="jj-plan jj-match">
    <div className="jj-heading">
      <b><Layers size={14}/> 出战卡组</b>
      <span>{batch?accounts.length-missing+' / '+accounts.length+' 个账号已选':selected.length+' 套已选'}</span>
      <button type="button" disabled={busy||!accounts.length} onClick={()=>{
        if(unread.length)load(unread)
        else{setPlan({...plan,picks:{}});setRows({});load(accounts.map(a=>a.id))}
      }}><RefreshCw size={13}/>{busy?'读取中':unread.length?'读取所选账号卡组':'重新读取'}</button>
    </div>
    {request&&accounts.length>0&&<div className="jj-decks">
      {accounts.map(a=>{
        const r=rows[a.id]
        return <div key={a.id}>
          {batch&&<div className="jj-heading"><b>{a.alias}</b><span>{plan.picks?.[a.id]?.length||0} 套已选</span></div>}
          {!r||!r.decks?.length?<small>{r?.error||(!r?(busy?'正在读取卡组…':'请点击读取所选账号卡组'):'没有该国卡组，请换国家或先创建卡组。')}</small>:
            r.decks.map((d,i)=>{
              const checked=!!plan.picks?.[a.id]?.includes(d.key)
              return <label key={d.key||i} className={checked?'picked':''}>
                <input type="checkbox" disabled={!!d.issue} checked={checked}
                  aria-label={a.alias+' '+d.name} onChange={()=>toggle(a.id,d.key)}/>
                <strong>{d.name}</strong>
                <span>{d.issue||('盟国 '+d.ally+' · '+(d.reserve?'预备 '+d.reserve+' 张':'标准'))}</span>
              </label>
            })}
        </div>
      })}
    </div>}
    <small>{missing&&batch?'每个账号至少选一套。':''}单选固定，多选每局只在勾选范围内随机。</small>
    <div className="jj-heading"><b>对战模式</b><span>{demo?'模拟请求':code?'仅使用代码房':'公开匹配 · 官服分配待验证'}</span></div>
    <div className="jj-modes jj-queue" role="group" aria-label="对战模式">
      {(['ranked','casual','code'] as const).map(q=><button type="button" key={q} aria-pressed={q===plan.queue}
        onClick={()=>setPlan({...plan,queue:q,battleCode:q==='code'?plan.battleCode:undefined})}>{queues[q]}</button>)}
    </div>
    {code?<><input className="kt-input" type="password" autoComplete="off" spellCheck={false} aria-label="战斗代码"
      placeholder="至少 4 位英文字母或数字" value={plan.battleCode||''}
      onChange={e=>setPlan({...plan,battleCode:e.target.value.trim()})}/>
      <small>{plan.battleCode&&!/^[A-Za-z0-9]{4,}$/.test(plan.battleCode)?'代码格式不正确。':''}代码房可带预备卡，仍需持有卡牌。失败即停止，不改排公开对战。</small></>:
      <small>{reserve?<b>{reserve===selected.length?'本次只进入经典。':reserve+' 套含预备卡，抽中时自动转经典。'}</b>:'每局检查出战卡组，含预备卡自动转经典。'}</small>}
  </section>
}
