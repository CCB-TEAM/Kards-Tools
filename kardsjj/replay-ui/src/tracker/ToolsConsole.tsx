import {useEffect,useRef,useState} from 'react'
import {request,type Params} from './record'
import './tools-console.css'

type Source='local'|'service'
type Tab='decks'|'accounts'|'rewards'
export type Book={key:string;name:string}
type Profile={name:string;gold:number|null;diamonds:number|null;dust:number|null;stars:number|null;draftAdmissions:number|null;pendingMissionsCount:number|null;unopenedPacksCount:number|null}
type Account=Profile&{id:string;active:boolean;alias:string}
type Connection={token:string;active:boolean;accounts:Account[]}
type Deck={key:string;title:string;issue:string;missing:number;main?:number;ally?:number}
type Reward={key:string;label:string;enabled:boolean}
export type InventorySummary={at:string;types:number;plain:number;gold:number;wildcards:number;emotes:number;equipped:number;unknownCards:number;unknownEmotes:number}
type Overview={token:string;scope:string;profile:Profile;decks:Deck[];rewards:Reward[];missions:(number|null)[];inventory?:InventorySummary;inventoryWarning?:string;unavailable?:boolean}
type Result={label:string;state:string}
const flags=['','德国','英国','日本','苏联','美国','法国','意大利','波兰','芬兰','澳新军团']
const menu={decks:'同步卡组',accounts:'多账号管理',rewards:'免费奖励与日常'}
const actions={decks:'导入所选卡组',accounts:'刷新所选账号',rewards:'核对领取清单'}
const amounts=[['gold','金币'],['diamonds','钻石'],['dust','粉尘'],['stars','天梯星'],['draftAdmissions','门票'],['unopenedPacksCount','未开卡包']] as const

export function ToolsConsole({close,openBook}:{close:()=>void;openBook:(b?:Book)=>void}){
  const [source,choose]=useState<Source>(new URLSearchParams(location.search).get('from')==='service'?'service':'local'),[books,list]=useState<Book[]>([])
  const [ready,setReady]=useState(false),[connection,connect]=useState<Connection>(),[view,show]=useState<Overview>()
  const [active,setTab]=useState<Tab>('decks'),[keys,select]=useState<string[]>([])
  const [busy,work]=useState(''),[error,fail]=useState(''),[report,results]=useState<Result[]>([])
  const [confirm,review]=useState(false),[dirty,mark]=useState(false)
  const token=useRef('')
  const [query,search]=useState('')
  const user=view?.profile
  const inventory=view?.inventory
  function booksList(){
    request<{books:Book[];installed:boolean}>({op:'tools-books'}).then(r=>{list(r.books);setReady(r.installed)}).catch(e=>fail(e.message))
  }
  useEffect(()=>{
    booksList()
    return ()=>{if(token.current)void request({op:'tools-disconnect',token:token.current}).catch(()=>{})}
  },[])
  useEffect(()=>{
    if(!confirm)return
    const cancel=(e:KeyboardEvent)=>{if(e.key==='Escape')review(false)}
    window.addEventListener('keydown',cancel)
    return ()=>window.removeEventListener('keydown',cancel)
  },[confirm])
  function clear(){select([]);review(false);results([]);fail('');search('')}
  function switchTo(t:Tab){clear();setTab(t)}
  async function call<T,>(op:string,label:string,args:Params,done:(data:T)=>void){
    if(busy)return
    work(label);fail('');results([])
    try{done(await request<T>({op:'tools-'+op,token:token.current,...args}))}
    catch(e){fail((e as Error).message)}
    finally{work('')}
  }
  function first(){
    clear();show(undefined);connect(undefined)
    void call<Connection>('connect','正在连接后台',{source},v=>{
      connect(v);token.current=v.token;mark(false)
      setTab(v.active?'decks':'accounts')
    })
  }
  function disconnect(){
    clear();connect(undefined);show(undefined);mark(false)
    void call('disconnect','正在断开连接',{},()=>{token.current=''})
  }
  function login(){
    clear();show(undefined)
    void call<Overview>('login',source==='local'?'正在核对角色、卡组、收藏和表情':'正在核对当前角色与卡组',{},r=>{
      token.current=r.token;show(r);mark(false);booksList()
    })
  }
  const rowMatches=(value:string)=>value.toLowerCase().includes(query.trim().toLowerCase())
  const decks=(view?.decks??[]).filter(d=>rowMatches(d.title))
  const accounts=(connection?.accounts??[]).filter(a=>rowMatches(a.alias+' '+a.name))
  const rewards=view?.rewards??[]
  const available=active==='decks'?decks.filter(d=>!d.issue).map(d=>d.key):
    active==='accounts'?accounts.map(a=>a.id):rewards.filter(r=>r.enabled&&!dirty).map(r=>r.key)
  const checked=(key:string,desc:string,disabled=false)=><input type="checkbox" aria-label={desc} disabled={!!busy||disabled} checked={keys.includes(key)}
    onChange={e=>{results([]);select(e.target.checked?[...keys,key]:keys.filter(k=>k!==key))}}/>
  const canShow=active==='accounts'?!!connection:!!view
  const currentAccount=connection?.accounts.find(a=>a.active)
  const labels=active==='decks'?decks.filter(d=>keys.includes(d.key)).map(d=>d.title):
    active==='accounts'?accounts.filter(a=>keys.includes(a.id)).map(a=>a.alias):rewards.filter(r=>keys.includes(r.key)).map(r=>r.label)
  function submit(){
    const op=active==='decks'?'import':active==='accounts'?'refresh':'claim'
    review(false)
    if(active==='rewards')mark(true)
    void call<{accounts?:Account[];results:Result[]}>(op,active==='rewards'?'正在领取所选奖励':actions[active],{keys,confirm:active==='rewards'},r=>{
      if(r.accounts&&connection)connect({...connection,accounts:r.accounts})
      results(r.results);select([])
    })
  }
  return <div className="kt">
    <div className="kt-top" inert={confirm}><button disabled={!!busy} onClick={close}>« 返回后台</button>
      <b>KardsTool</b><span>角色同步</span><div/>
      <button disabled={!!busy} onClick={()=>{location.hash='watch'}}>实时观战</button>
      <span className={connection?'kt-ok':''}>{busy||(!connection?'尚未连接':user?'已读取当前角色':'已连接后台')}</span>
      {connection&&<button disabled={!!busy} onClick={disconnect}>断开连接</button>}
    </div>
    <div className="kt-layout" inert={confirm}>
      <div className="kt-menu">
        <small>工作台</small>
        {(Object.keys(menu) as Tab[]).map(tab=><button key={tab} disabled={!!busy} className={active===tab?'on':''} onClick={()=>switchTo(tab)}>{menu[tab]}
          <span>{tab==='accounts'?connection?.accounts.length:tab==='decks'?view?.decks.length:view?.rewards.length}</span></button>)}
        <small>本机档案</small>
        <button disabled={!!busy} onClick={()=>openBook()}>原有卡组与收藏</button>
        {books.map(b=><button className={view?.scope===b.key?'kt-ok':''} key={b.key} onClick={()=>openBook(b)} disabled={!!busy}>{b.name}<span>›</span></button>)}
      </div>
      <div className="kt-panel">
        <div className="kt-title"><h1>{menu[active]}</h1>
          {view&&<><span>{user?.name}</span><button className="outline" disabled={!!busy} onClick={login}>重新读取</button>
            <button disabled={!!busy} onClick={()=>openBook({key:view.scope,name:view.profile.name+' · '+view.scope.slice(0,5)})}>打开角色卡组 ›</button></>}
        </div>
        {!connection&&<div className="kt-entry">
          <div className="kt-symbol">K</div><h2>连接本机 Kards-Tools</h2>
          <p>请先在 KARDS 客户端登录目标账号。连接后先核对账号，再选择读取角色资料。这里不收取邮箱密码，也不会切换游戏账号。</p>
          <label className={source==='local'?'on':''}><input type="radio" name="src" checked={source==='local'} disabled={!!busy} onChange={()=>choose('local')}/>
            <div><b>独立后台 · 2.0</b><small>{ready?'按需运行，独立保存会话，不启动挂机或计划任务。':'本机后台环境尚未就绪。'}</small></div></label>
          <label className={source==='service'?'on':''}><input type="radio" name="src" checked={source==='service'} disabled={!!busy} onChange={()=>choose('service')}/>
            <div><b>已运行的 Kards-Tools</b><small>使用 127.0.0.1:3939 已保存的账号列表。仅连接你信任的本机服务。</small></div></label>
          <button className="gold" disabled={!!busy||(source==='local'&&!ready)} onClick={first}>连接后台</button></div>}
        {connection&&!user&&<div className="kt-callout">
          <div><b>{connection.active?currentAccount?'本机当前账号 · '+currentAccount.alias:'检测到本机游戏登录':'本机未检测到游戏登录'}</b>
            <small>{connection.active?source==='local'?'请先核对游戏账号。登录后将同步本角色的收藏和表情到本机。':'请先核对游戏账号。此连接不更新个人收藏。':'请在游戏中登录目标账号后重新连接。'}</small></div>
          <button className="gold" disabled={!!busy} onClick={connection.active?login:first}>{connection.active?'使用本机登录':'重新连接'}</button></div>}
        {user&&<div className="kt-balances">{amounts.map(([key,label])=><div key={key}><small>{label}</small><b>{user[key]??'—'}</b></div>)}</div>}
        {view?.inventoryWarning&&<p className="kt-alert" role="alert">{view.inventoryWarning}</p>}
        {active==='decks'&&inventory&&<div className="kt-inventory" role="status">
          <span><b>收藏 {inventory.types} 种</b>　普通 {inventory.plain} 张 · 金卡 {inventory.gold} 张 · 万能牌 {inventory.wildcards} 张</span>
          <span><b>表情 {inventory.emotes} 种</b>　已装备 {inventory.equipped} / 40 槽</span>
          <small>{view?.inventoryWarning?'上次同步':'已同步'} {new Date(inventory.at).toLocaleString('zh-CN',{hour12:false})}</small>
          {!!(inventory.unknownCards+inventory.unknownEmotes)&&<small className="kt-warn">未识别 {inventory.unknownCards} 种卡牌、{inventory.unknownEmotes} 种表情，已排除。</small>}
        </div>}
        {busy&&<p className="kt-alert" role="status">{busy}…</p>}
        {error&&<p className="kt-alert" role="alert">{error}</p>}
        {!!report.length&&<div className="kt-report" role="status">{report.map((r,i)=><div key={i}><b>{r.label}</b><span>{r.state}</span></div>)}</div>}
        {canShow&&<>
          <div className="kt-tools">
            {active!=='rewards'&&<input type="search" aria-label="筛选" placeholder={active==='decks'?'搜索卡组':'搜索角色或别名'} value={query} disabled={!!busy}
              onChange={e=>{search(e.target.value);select([]);results([])}}/>}
            <button className="outline" disabled={!available.length||!!busy} onClick={()=>select(keys.length===available.length?[]:available)}>{keys.length&&keys.length===available.length?'取消全选':'全选可用项'}</button>
            <span>已选 {keys.length} / {available.length}</span>
            <button className="gold" disabled={!keys.length||!!busy||(active==='rewards'&&dirty)} onClick={()=>active==='rewards'?review(true):submit()}>{actions[active]}</button>
          </div>
          {active==='decks'&&<>
            <p>{view?.unavailable?'当前无法核对持有量。':inventory?'已按该角色的收藏核对。':'角色收藏尚未同步。'}导入只在本机记录，重复记录会跳过。</p>
            <div className="kt-table">{decks.map(d=><label key={d.key}>{checked(d.key,d.title,!!d.issue)}<b>{d.title}</b>
              {d.issue?<span className="kt-warn">{d.issue}</span>:<><span>{flags[d.main!]} / {flags[d.ally!]}</span><span className={d.missing?'kt-warn':'kt-ok'}>{view?.unavailable?'待重新核对':d.missing?(inventory?'缺少 ':'缺少或未确认 ')+d.missing+' 张':'持有齐全'}</span></>}</label>)}
              {!decks.length&&<p>没有匹配的卡组，或后台未返回卡组数据。</p>}</div></>}
          {active==='accounts'&&<>
            <p>只刷新勾选账号的资料，逐项报告结果。改变筛选条件会清空勾选。</p>
            <div className="kt-table">{accounts.map(a=><label key={a.id}>{checked(a.id,a.alias)}<b>{a.alias}{a.active?' · 当前':''}</b>
              <span>{a.name}</span><span>金币 {a.gold??'—'}</span><span>钻石 {a.diamonds??'—'}</span><span>待办 {a.pendingMissionsCount??'—'}</span></label>)}
              {!accounts.length&&<p>没有匹配的已保存账号。已有多账号库时，断开后选择「已运行的 Kards-Tools」。</p>}</div></>}
          {active==='rewards'&&view&&<>
            <p>{dirty?'请重新读取角色以核实奖励状态。':'只对当前角色领取勾选项。商店仅在独立后台确认零价且禁用货币重试时开放。'}</p>
            <div className="kt-table">{rewards.map(r=><label key={r.key}>{checked(r.key,r.label,!r.enabled||dirty)}<b>{r.label}</b><span>{!r.enabled?'无法保证零消耗':dirty?'等待刷新':'可领取'}</span></label>)}
              {!rewards.length&&<p>后台未返回可领取的奖励。</p>}</div>
            <h3>日常任务 · 只读</h3>
            <p>显示后台返回的进度，不提交未完成任务。</p>
            <div className="kt-table">{view.missions.map((v,i)=><div key={i}><b>任务 {i+1}</b>当前计数 {v??'—'}</div>)}
              {!view.missions.length&&<p>暂无待办记录。</p>}</div></>}
        </>}
      </div>
    </div>
    {confirm&&<div className="kt-shade"><div role="dialog" aria-label="确认领取"><h2>确认领取 · {user?.name}</h2>
      <p>将向当前游戏账号提交以下 {labels.length} 项领取请求。领取后无法撤回。</p>
      {labels.map((v,i)=><div className="kt-confirm" key={i}>{v}</div>)}
      <div className="kt-tools"><button autoFocus className="outline" onClick={()=>review(false)}>取消</button><button className="gold" onClick={submit}>确认领取</button></div>
    </div></div>}
  </div>
}
