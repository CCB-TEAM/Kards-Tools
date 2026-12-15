import {useEffect,useState} from 'react'
import {request,type Entry,type Params,type Queue} from './record'
import type {Book} from './ToolsConsole'
import './lobby.css'

type Deck={key:string;version:number;title:string;main:number;nation:string;ally:string;total:number;reason:string;reserve:number}
type Strategy={played:number;rounds:number;updates:number;test:{wins:number;losses:number;draws:number;unfinished:number;failed:number;left_wins?:number;left_losses?:number;left_draws?:number}}
type LobbyData={books:Book[];decks:Deck[];strategy?:Strategy;jpStrategy?:Strategy}
type Notice={slug:string;start?:string;end?:string;note:string}
type Schedule={items:Notice[];live:boolean}
type Send=(op:string,params:Params)=>void
const backs=['','de','uk','jp','su','us']
export const modes={ranked:'排位',casual:'休闲',classic:'经典',training:'训练'}
const verdict={my:'胜利',enemy:'失利',draw:'平局',pending:'未结束'}
const date=(t?:string)=>t&&Number.isFinite(Date.parse(t))?new Date(t).toLocaleString('sv-SE',{timeZone:'Asia/Tokyo'}).slice(0,16):''

function Events(){
  const [list,set]=useState<Schedule>(),[busy,wait]=useState(false),[message,report]=useState('')
  const [now,tick]=useState(Date.now())
  async function load(refresh:boolean){
    wait(true);report('')
    try{
      const result=await request<Schedule>({op:'schedule',refresh})
      set(result)
      if(refresh&&!result.live)report('未能获取最新公告，保留本机存档。')
    }catch{report('未能读取公告。')}
    finally{wait(false)}
  }
  useEffect(()=>{
    void load(false)
    const timer=setInterval(()=>tick(Date.now()),30000)
    return ()=>clearInterval(timer)
  },[])
  return <section className="ll-events">
    <div className="ll-row"><strong>{list?.live?'官网近期公告':'公告存档'} · 东京时间</strong>
      <button className="outline" disabled={busy} onClick={()=>load(true)}>{busy?'读取中…':'刷新官网赛程'}</button></div>
    {message&&<p role="status">{message}</p>}
    {list?.items.map(e=>{
      const status=!e.start||!e.end?'时间未核实':now>=Date.parse(e.end)?'已结束':now<Date.parse(e.start)?'未开放':'公告时段内'
      return <div key={e.slug} className="ll-event">
        <div className="ll-row"><b>{e.slug.includes('tournament')?'锦标赛':'特别行动'}　<span>{status}</span></b>
        <a target="_blank" rel="noreferrer" href={'https://www.kards.com/news/'+e.slug}>查看原公告 ↗</a></div>
        {e.start&&e.end&&<p>开放　{date(e.start)}　—　{date(e.end)}</p>}
        <small>{e.note} · 单独报名及入场时间未核实</small>
      </div>
    })}
    <p>只读取公开的特别行动与锦标赛公告。报名、费用和入场资格请在游戏内核对。</p>
  </section>
}

export function Lobby({book,initial,busy,send,edit}:{book?:Book;initial?:string;busy:boolean;send:Send;edit:(b?:Book)=>void}){
  const [scope,choose]=useState(book?.key||''),[selection,pick]=useState(initial)
  const [data,set]=useState<LobbyData>(),[error,fail]=useState(''),[events,see]=useState(false)
  const [mode,change]=useState<Queue>('casual')
  const [trained,useTrained]=useState(false)
  const test=data?.strategy?.test
  const jp=data?.jpStrategy
  const policy=trained&&data?.strategy?{trained:true,episodes:data.strategy.played,rounds:data.strategy.rounds}:{}
  useEffect(()=>{
    let valid=true
    fail('');set(undefined)
    request<LobbyData>({op:'lobby',scope:scope||undefined}).then(result=>{
      if(valid)set(result)
    }).catch(e=>{if(valid)fail(e.message)})
    return ()=>{valid=false}
  },[scope])
  const decks=data?.decks||[]
  const chosen=decks.find(d=>d.key===selection)??decks.find(d=>!d.reason)??decks[0]
  const queue=chosen?.reserve?'classic':mode
  const selectedBook=data?.books.find(b=>b.key===scope)
  return <div className="lobby">
    <div className="ll-tabs">
      <button aria-pressed={!events} onClick={()=>see(false)}>本机练习</button>
      <button disabled={busy} onClick={()=>{location.hash='watch'}}>实时观战</button>
      <button aria-pressed={events} onClick={()=>see(true)}>赛事日历</button>
    </div>
    {events?<Events/>:<>
      <div className="ll-row">
        <label>卡组档案　<select aria-label="卡组档案" value={scope} disabled={busy} onChange={e=>{choose(e.target.value);pick(undefined)}}>
          <option value="">本机收藏</option>
          {data?.books.map(b=><option value={b.key} key={b.key}>{b.name}</option>)}
        </select></label>
        <button className="outline" disabled={busy||!data} onClick={()=>edit(selectedBook)}>管理卡组</button>
      </div>
      {test&&data?.strategy&&<section className="ll-policy">
        <label><input type="checkbox" checked={trained} disabled={busy} onChange={e=>useTrained(e.target.checked)}/> 我方使用自训策略 · {data.strategy.played} 局自我对战{data.strategy.rounds?' · 筛选 '+data.strategy.rounds+' 轮':''}</label>
        <small>德英训练组对初始策略　{test.wins} 胜 / {test.losses} 负 / {test.draws} 平　{test.unfinished} 未结束　{test.failed} 失败</small>
        <small>适用于本机收藏和德英训练组的完整信息托管。日波自残使用独立测试策略。</small>
      </section>}
      {error?<p className="warn">{error}</p>:!data?<p>正在核对持有量…</p>:!chosen?
        <div className="ll-empty"><b>这份档案还没有卡组</b><p>可以切换档案、导入卡组，或直接用下方训练组开始。</p></div>:
        <div className="ll-grid">
          <div className="ll-decks">{decks.map(d=><button key={d.key} aria-pressed={chosen.key===d.key} disabled={busy} onClick={()=>pick(d.key)}>
            <img src={'/table-art/back-'+backs[d.main]} alt=""/>
            <div><b>{d.title}</b><small>{d.nation} / {d.ally}　·　{d.total} / 39</small>
              <small className={d.reason?'ll-bad':''}>{d.reason||(d.reserve?'预备卡 '+d.reserve+' 张':'持有齐全')}</small></div>
          </button>)}</div>
          <div className="ll-start">
            <small>第 {chosen.version} 版　·　对手为{chosen.main===1?'英国':'德国'} AI</small>
            <h2>{chosen.title}</h2>
            <div className="ll-modes">{(['ranked','casual','classic'] as const).map(k=>
              <button key={k} aria-pressed={queue===k} disabled={busy||!!chosen.reserve&&k!=='classic'} onClick={()=>change(k)}>{modes[k]}</button>)}</div>
            <p>{chosen.reason||(chosen.reserve?'携带预备卡，只能选择经典。':'可手动出牌，或将双方交给 AI。')}</p>
            <button className="gold" disabled={busy||!!chosen.reason} onClick={()=>send('local-start',{scope:scope||undefined,deck:chosen.key,version:chosen.version,queue,...policy})}>开始{modes[queue]}练习</button>
          </div>
        </div>}
      <h3>快速训练</h3>
      <div className="ll-quick">{['德国','英国'].map((nation,i)=>
        <button key={nation} disabled={busy} onClick={()=>send('local-start',{nation,...policy})}>
          <b>{nation} · {i?'亚历山大港':'但泽'}</b><small>对手为{i?'德国':'英国'} AI</small></button>)}</div>
      <section className="ll-policy">
        <div className="ll-row"><b>日波自残 · 日本 / 波兰</b><div className="spacer"/>
          <button className="outline" disabled={busy} onClick={()=>send('local-start',{preset:'jp-pl'})}>普通练习</button>
          {jp&&<button className="gold" disabled={busy} onClick={()=>send('local-start',{preset:'jp-pl',trained:true,episodes:jp.played,rounds:jp.rounds})}>使用日波自训策略</button>}
        </div>
        <small>固定 39 张，迎战英国 AI。仅供离线测试，不写入收藏。</small>
        {jp&&<small>自我对战 {jp.played} 局 · 换边对初始策略 {jp.test.wins} 胜 / {jp.test.losses} 负 / {jp.test.draws} 平 · {jp.test.unfinished+jp.test.failed} 未计入</small>}
      </section>
      <p>各模式共用本机规则，区别在卡组准入和对局记录。不会连接官服匹配或改变段位。</p>
    </>}
  </div>
}

export function Archive({games,current,send,full}:{games:Entry[];current:string;send:Send;full:boolean}){
  const [query,search]=useState(''),[day,filterDay]=useState(''),[mode,filterMode]=useState('')
  const [result,filterResult]=useState(''),[operator,filterOperator]=useState('')
  const stamp=(g:Entry)=>date(g.match?.started)||g.updated.slice(0,16)
  const rows=games.filter(g=>{
    const m=g.match
    return [g.title,m?.nation,m?.enemy,m?.deck].join(' ').toLowerCase().includes(query.trim().toLowerCase())&&
      (!day||stamp(g).startsWith(day))&&(!mode||mode===m?.queue)&&
      (!result||m&&(m.result||'pending')===result)&&(!operator||typeof m?.auto==='boolean'&&operator===(m.auto?'auto':'manual'))
  })
  return <>
    <div className="ll-filter">
      <input type="search" placeholder="国家或卡组名称" aria-label="搜索对局" value={query} onChange={e=>search(e.target.value)}/>
      <input type="date" aria-label="开局日期" value={day} onChange={e=>filterDay(e.target.value)}/>
      <select aria-label="对战模式" value={mode} onChange={e=>filterMode(e.target.value)}><option value="">全部模式</option>
        {Object.entries(modes).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select>
      {full&&<><select aria-label="对局结果" value={result} onChange={e=>filterResult(e.target.value)}><option value="">全部结果</option>
        {Object.entries(verdict).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select>
      <select aria-label="是否托管" value={operator} onChange={e=>filterOperator(e.target.value)}><option value="">全部操作</option>
        <option value="auto">曾托管</option><option value="manual">未托管</option></select></>}
    </div>
    <div className="ll-row ll-archive"><strong>本机记录 · {rows.length} / {games.length}</strong>
      <div className="spacer"/>
      <button className="gold" onClick={()=>send('strategy-demo',{})}>胜率对比示例</button>
      <button className="outline" onClick={()=>send('demo-replay',{})}>播放示例 · 70 步</button></div>
    {!rows.length&&<p>没有找到符合条件的对局。</p>}
    {rows.map(g=>{
      const m=g.match
      return <div key={g.id} className={'ll-game'+(g.id===current?' ll-current':'')}>
        <button onClick={()=>send('open',{key:g.id})}>
          <b>{g.title}</b>
          <small>{stamp(g)}　·　{g.cursor} / {g.steps} 步{g.kind==='import'?'　·　导入':''}</small>
          {m&&<small>{m.nation} · {modes[m.queue]}练习{m.revision?' · 版本 '+m.revision:''}
            {full&&' · '+verdict[m.result||'pending']+(m.auto?' · 曾托管':'')}</small>}
        </button>
        <button className="outline" onClick={()=>send('open',{key:g.id})}>打开</button>
        <button className="gold" disabled={!g.steps} onClick={()=>send('replay',{key:g.id})}>播放回放</button>
      </div>
    })}
  </>
}
