import {useEffect,useState} from 'react'
import {request,sides,type View,type Forecast,type Point,type Estimate} from './record'
import './forecast.css'

type Result={key:string;report?:Forecast;error?:string}
export function useForecast(v:View|undefined,enabled:boolean){
  const [result,set]=useState<Result>(),[more,deepen]=useState(''),[retryKey,retry]=useState(0)
  const key=v?[v.id,v.cursor,v.rev,v.mode].join('/'):''
  const current=result?.key===key?result:undefined
  const report=current?.report||v?.forecast
  const samples=more===key?48:12
  const needed=!!v?.canForecast&&(!report||report.target<samples)
  const pending=needed&&enabled&&!current?.error
  useEffect(()=>{
    if(!v||!pending)return
    let stale=false
    const {id,rev,mode,cursor}=v
    const timer=setTimeout(()=>{
      request<Forecast>({op:'forecast',id,rev,mode,cursor,samples}).then(data=>{
        if(!stale&&data.mode===mode)set({key,report:data})
      }).catch(e=>{if(!stale)set({key,error:e.message})})
    },100)
    return ()=>{stale=true;clearTimeout(timer)}
  },[key,pending,retryKey,samples])
  return {report,error:current?.error,pending,more:()=>deepen(key),retry:()=>{set(undefined);retry(n=>n+1)}}
}
type Model=ReturnType<typeof useForecast>
function percent(r:Estimate){return r.rate===null?'—':r.rate+'%'}
function summary(r:Estimate){return r.wins+' 胜 · '+r.losses+' 负 · '+r.draws+' 平'}
function Trend({points,seek}:{points:Point[];seek:(n:number)=>void}){
  if(!points.length)return null
  const shown=points.slice(-60)
  return <div className="fc-trend">
    <div><b>我方推荐走法的模拟胜率</b><small>最近 {shown.length} 个已分析决策点 · 点击跳转</small></div>
    <div className="fc-bars">{shown.map(p=><button key={p.cursor} onClick={()=>seek(p.cursor)}
      title={'第 '+p.cursor+' 步后 · '+p.rate+'% · '+p.samples+' 局'} aria-label={'跳到第 '+p.cursor+' 步后，模拟胜率 '+p.rate+'%'}><i style={{height:Math.max(3,p.rate)+'%'}}/></button>)}</div>
  </div>
}

export function ForecastStrip({v,model,open,playing}:{v:View;model:Model;open:()=>void;playing:boolean}){
  const [simple,compact]=useState(false)
  const {report:r,pending,error}=model
  if(!v.local&&v.kind!=='demo-replay'&&v.kind!=='strategy-demo'&&!r)return null
  const status=error?'计算中断 · 点击重试':pending?'正在模拟后续走法…':v.state.winner?'对局结束 · 查看胜率记录':
    !v.canForecast?'对手行动中 · 不推测隐藏手牌':playing?'暂停回放可计算此步':'等待分析'
  return <section className="fc-strip" aria-label="逐行动胜率">
    <button className="fc-heading" onClick={open}><b>{r?sides[r.side]+'模拟胜率':'模拟胜率'}</b>
      <small>{v.mode==='public'?'不透明抽样':'完整信息'}{r?' · 每项 '+r.samples+' 次':''}</small></button>
    {r?<div className="fc-previews">{r.rows.slice(0,simple?1:3).map(row=>
      <button key={row.index} className={row.index===r.best?'fc-first':''} onClick={open}
       title={row.label+' · '+summary(row)+' · '+row.reason}>
        <strong>{percent(row)}</strong>
        <span>{row.label}<small>{row.index===v.recordedAction?'实走 · ':''}{row.index===r.best?'推荐 · ':''}{row.reason}</small></span>
      </button>)}</div>:<button className="fc-message" onClick={open}>{status}</button>}
    {r&&<button className="fc-compact" onClick={()=>compact(!simple)}>{simple?'显示前三':'简洁'}</button>}
    <button className="outline" onClick={open}>走法对比{r?' · '+r.rows.length:''}</button>
  </section>
}

export function Compare({v,model,manual,go,seek}:{v:View;model:Model;manual:boolean;go:(i:number)=>void;seek:(n:number)=>void}){
  const {report:r,pending,error}=model
  const top=r?.rows.find(row=>row.index===r.best)
  const actual=r?.rows.find(row=>row.index===v.recordedAction)
  const points=[...(v.trend||[])]
  if(top&&top.rate!==null&&r?.side==='my')points.push({cursor:v.cursor,rate:top.rate,samples:top.completed})
  return <div className="fc-panel">
    <div className="fc-header">
      <div><b>第 {v.cursor} 步后　·　{v.mode==='public'?'不透明抽样':'完整信息'}</b>
        <small>{r?sides[r.side]+'胜率 · '+r.rows.length+' 种行动 · 每项模拟 '+r.samples+' 次'+(r.archived?' · 导入存档':''):''}</small></div>
      {v.canForecast&&<button className="outline" disabled={pending||r?.target===48} onClick={error?model.retry:model.more}>
        {error?'重新计算':pending?'正在计算…':r?.target===48?'已加算':'增加模拟次数'}</button>}
    </div>
    {error&&<p className="warn" role="alert">{error}</p>}
    <Trend points={points} seek={seek}/>
    {!r&&!error&&<p>{pending?'按同一批样本推演每个合法行动，请稍候…':v.state.winner?'本局已结束，可以回到任一决策点。':'不透明模式只分析己方决策。'}</p>}
    {r&&<>
      <div className="fc-conclusion">
        {top?<><b>推荐　{top.label}　{percent(top)}</b><span>{top.reason}{top.effect&&'　·　'+top.effect}</span></>:<b>有效样本不足，暂停自动选择。</b>}
        {actual&&<span>实走　{actual.label}　{percent(actual)}</span>}
      </div>
      <p>{v.mode==='public'?'根据可见牌、己方构筑和对手训练组抽样。双方牌序、敌方手牌和可能的反制均为假设。':'使用当前双方手牌、牌序和反制状态，重新抽样未来的随机效果。'}
        双方按模拟策略继续行动。胜率为胜场占已结束局数的比例，平局计入分母。{r.samples<30?'样本较少，微小差距不可靠。':''}模拟全胜也不能证明必胜。</p>
      <div className="fc-columns"><span>行动与理由</span><span>模拟胜率</span><span>模拟结果</span></div>
      {r.rows.map(row=><div className={'fc-line'+(row.index===r.best?' fc-picked':'')} key={row.index}>
        <div><b>{row.label}</b><small>{row.index===v.recordedAction?'实走 · ':''}{row.index===r.best?'推荐 · ':''}{row.reason}</small>
          {row.effect&&<small>{row.effect}</small>}</div>
        <div><strong>{percent(row)}</strong><div className="fc-meter"><i style={{width:(row.rate??0)+'%'}}/></div></div>
        <div>{summary(row)}<small>完成 {row.completed} / {r.samples}{row.limited?' · 未结束 '+row.limited:''}{row.failed?' · 失败 '+row.failed:''}</small></div>
        {manual&&<button className="outline" aria-label={'执行 '+row.label} disabled={pending} onClick={()=>go(row.index)}>执行</button>}
      </div>)}
      <p>每次最多续走 160 步。按胜场数优先排序，未完成或结算失败不会算作胜场。有效终局不足一半时不推荐该项。已复验的斩杀优先。</p>
    </>}
  </div>
}
