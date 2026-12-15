import { ArrowUpRight, Database, Layers, Library, MonitorPlay } from 'lucide-react'
import { changeSource, demo, external, source, tracker } from './bridge'
import type { CurrentOverview, NavTab } from './types'
import './integration.css'

export function Integration({tab,overview}:{tab:NavTab;overview:CurrentOverview|null}){
  const local=source==='paired'
  const active=tab==='current' && overview?.hasCredentials
  const book=active?overview?.jjBook:undefined
  return <div className="jj-tools">
    <div className="jj-sources" role="group" aria-label="数据来源">
      <Database size={15}/>{demo&&<b>隔离演示</b>}
      <button aria-pressed={!local} onClick={()=>local&&changeSource('service',tab)}>原版后台</button>
      <button aria-pressed={local} onClick={()=>!local&&changeSource('paired',tab)}>独立后台</button>
    </div>
    <div className="jj-links">
      {book?<a href={'/?from='+source+'&tab=current&book='+book+'#cards'}><Layers size={15}/>角色收藏与卡组</a>:
       !active&&<a href={tracker('cards',tab)}><Layers size={15}/>本机收藏与卡组</a>}
      {!demo&&tab==='current'&&<a href={tracker('sync',tab)}>{local?'同步角色收藏':'同步角色卡组'}</a>}
      <a href={tracker('watch','afk')}><MonitorPlay size={15}/>新版战场</a>
      <a href={tracker('library',tab)}><Library size={15}/>对局库</a>
      <a href={tracker('',tab)}>记牌器<ArrowUpRight size={14}/></a>
    </div>
    {local&&external&&<small>已连接先前启动的独立后台。这里可以观战，手动接管请使用原战场。</small>}
    {tab==='afk'&&<small>{demo?'使用模拟席位，不会发起匹配。':local&&external?'旧进程无法选牌和指定模式，请在空闲时重开独立后台。':local?
      '按账号勾选卡组，默认单局。公开匹配抽到预备卡组转经典，战斗代码不受影响。':
      '原版后台仅可观战和管理已有任务。选牌和指定模式请使用独立后台。'}</small>}
    {local&&tab==='plans'&&<small>独立后台未启动定时调度，保存计划后不会自动执行。</small>}
    {active&&!book&&<small>此角色没有已同步的收藏。请从独立后台同步角色收藏后再打开。</small>}
  </div>
}
