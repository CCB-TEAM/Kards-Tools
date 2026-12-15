import {useEffect,useMemo,useRef,useState,type ReactNode} from 'react'
import {request,sides,zones,type TableView,type Card,type Row,type Position,type Side,type Zone,type Option} from './record'
import {Appearance,defaults,type Theme} from './TableArt'
import {History} from './History'
import {Battlefield} from './Battlefield'
import {Art,Icon,Tracker,Top,describe} from './Panels'
import './watch.css'

type Board={id:string;revision:number;elapsed:number;state:Position;rows:Row[]}
type Control={mode:'manual'|'ai';ownership:string;ticket:string;options:Option[];pending:boolean;error:string;after?:string}
type Feed={seats:{key:string;label:string;match:number|null}[];selected:string;match:number|null
  paired?:boolean;consolePort?:number;control?:Control;demo?:boolean
  board?:Board;result?:string;theme?:Theme;notice?:string;archive?:Board;archiveResult?:string}
type Page={feed?:Feed;table?:TableView;elapsed?:number;result?:string;notice?:string;live?:boolean;file?:boolean}
type Replay={frames:Board[];gaps:boolean;theme?:Theme;result:string;manual?:boolean|null;demo?:boolean}

export function replayPage(data:Replay,index:number):Page{
  const frame=data.frames[index]
  const archive={...frame,rows:data.frames.flatMap(f=>f.rows)}
  return updateWatch({},{seats:[],selected:'',match:null,archive,theme:data.theme,demo:data.demo,archiveResult:data.result})
}

export function updateWatch(old:Page,feed:Feed):Page{
  const board=feed.board||feed.archive
  const fresh=!!feed.board
  const sameSeat=old.feed?.selected===feed.selected
  if(!board){
    // Preserve the last observed board through settlement, never across a seat or match change.
    const keep=old.table&&sameSeat&&(!feed.match||String(feed.match)===old.table.id)
    return {...(keep?old:{}),feed,notice:feed.notice,live:false,result:feed.result||(keep?old.result:undefined)}
  }
  const same=sameSeat&&old.table?.id===board.id
  if(same&&old.table&&old.table.cursor>board.revision){
    return {...old,live:false,notice:'收到较早的局面，保留最后一次有效快照'}
  }
  const table:TableView=same&&old.live===fresh&&old.table?.cursor===board.revision&&old.feed?.control?.ticket===feed.control?.ticket?old.table:{
    id:board.id,kind:'watch',mode:'public',cursor:board.revision,rows:board.rows,
    state:board.state,deckSort:'cost',played:[],options:fresh?feed.control?.options:undefined}
  return {feed,table,elapsed:board.elapsed,live:fresh,result:fresh?feed.result:feed.archiveResult,notice:feed.notice}
}

export function Watch(){
  const query=new URLSearchParams(location.search)
  const from=query.get('from')
  const source=from==='paired'||from==='service'?from:undefined
  const incoming=query.get('seat')||''
  const key=query.get('replay')
  const replay=key!==null
  const [record,read]=useState<Replay>(),[index,step]=useState(0),[playing,run]=useState(false),[speed,rate]=useState(1)
  const endIndex=(record?.frames.length||1)-1
  const recorded=useMemo(()=>record?replayPage(record,index):null,[record,index])
  function seek(i:number){run(false);step(i)}
  const [page,put]=useState<Page>({})
  const [seat,choose]=useState(/^[a-f0-9]{16}$/.test(incoming)?incoming:''),[paused,pause]=useState(false),[round,retry]=useState(0)
  const [detail,show]=useState<{title:string;body:ReactNode}>()
  const dialog=useRef<HTMLDialogElement>(null),input=useRef<HTMLInputElement>(null)
  const current=useRef(page)
  const sending=useRef(false),epoch=useRef(0)
  const [busy,wait]=useState(false),[issue,warn]=useState('')
  const [menu,chooseMove]=useState<{ticket:string;indices:number[]}>()
  const visible=recorded||page
  const {table:v,feed,live,notice,result,file}=visible
  const control=live&&!paused&&!file?feed?.control:undefined
  const manual=control?.mode==='manual', actions=control?.options||[]
  const canPlay=manual&&!busy&&!control.pending&&!!actions.length
  const end=actions.findIndex(x=>x.type==='end')
  const turn=control&&v?.state.active==='my'
    ?manual?control.pending?{label:'结算中',hint:'等待服务器回执'}
      :end>=0?{label:'结束回合',hint:'交给对方行动',run:canPlay?()=>void command('play',end):undefined}
      :{label:actions.length?'待选择':'同步中',hint:'查看可选行动',run:canPlay?()=>moves():undefined}
    :{label:'手动接管',hint:'取消未提交的 AI 行动',run:busy?undefined:()=>void command('manual')}
    :{label:result||(!live||paused?'快照':v?.state.active==='my'?'我方':'敌方'),hint:control?'对方行动中，仍可切换控制权':'公开视角 · 只读观战'}
  function set(next:Page){current.current=next;put(next)}
  async function command(cmd:'manual'|'ai'|'play',index?:number){
    if(sending.current||!control||!v||!feed||!live)return
    sending.current=true;epoch.current++;wait(true);warn('');chooseMove(undefined)
    try{
      await request({op:'watch-control',source,seat:feed.selected,match:feed.match,revision:v.cursor,
        ownership:control.ownership,ticket:control.ticket,command:cmd,index})
    }catch(err){warn('请核对当前控制权与最近行动。'+String(err))}
    finally{sending.current=false;retry(r=>r+1)}
  }
  function moves(indices=actions.map((_,i)=>i)){
    if(!control||!canPlay)return
    chooseMove({ticket:control.ticket,indices})
  }
  function play(indices:number[]){
    if(!canPlay)return
    if(indices.length===1)void command('play',indices[0])
    else moves(indices)
  }
  useEffect(()=>{
    if(paused||file||replay)return
    let stopped=false,timer:number
    async function tick(){
      const last=current.current,version=epoch.current
      if(sending.current)return
      try{
        const next=await request<Feed>({op:'watch',source,seat:seat||last.feed?.selected,previous:last.table?.id,initial:!last.table&&!seat})
        if(stopped||version!==epoch.current)return
        wait(false)
        if(!next.selected&&!next.seats.length&&last.table){
          set({...last,feed:next,notice:next.notice,live:false})
        }else set(updateWatch(last,next))
      }catch(err){
        if(stopped||version!==epoch.current)return
        wait(false)
        set({...last,notice:String(err),live:false})
      }
      if(!stopped)timer=window.setTimeout(tick,current.current.feed?.control?300:current.current.feed?.paired?650:current.current.live?950:2800)
    }
    void tick()
    return ()=>{stopped=true;clearTimeout(timer)}
  },[seat,paused,round,file,replay])
  useEffect(()=>{
    if(!replay)return
    let disposed=false
    request<Replay>({op:'watch-replay',source,key}).then(data=>{if(!disposed)read(data)})
      .catch(err=>{if(!disposed)warn(String(err))})
    return ()=>{disposed=true}
  },[replay,key,source])
  useEffect(()=>{
    if(!playing)return
    if(index>=endIndex){run(false);return}
    const id=window.setTimeout(()=>step(i=>i+1),1100/speed)
    return ()=>clearTimeout(id)
  },[index,playing,endIndex,speed])
  const visibleMenu=menu&&control?.ticket===menu.ticket&&canPlay?menu:undefined
  function dismiss(){show(undefined);chooseMove(undefined)}
  useEffect(()=>{if(detail||visibleMenu)dialog.current?.showModal();else dialog.current?.close()},[detail,visibleMenu])
  useEffect(()=>{
    if(!manual)return
    const leave=(event:BeforeUnloadEvent)=>{event.preventDefault();event.returnValue=true}
    window.addEventListener('beforeunload',leave)
    return ()=>window.removeEventListener('beforeunload',leave)
  },[manual])
  function follow(key=''){
    choose(key);pause(false);set({});retry(r=>r+1);dismiss();warn('')
  }
  async function load(f:File){
    pause(true)
    try{
      if(f.size>2*1024*1024)return show({title:'载入失败',body:'请使用 2 MB 以内的观战快照。'})
      const data=JSON.parse((await f.text()).replace(/^\uFEFF/,''))
      const response=await request<{board:Board;theme?:Theme}>({op:'watch-file',data})
      set({...updateWatch({}, {selected:'',seats:[],match:null,archive:response.board,theme:response.theme}),file:true})
    }catch{show({title:'载入失败',body:'请使用含 snapshot 的观战 JSON。完整回放请从主界面导入。'})}
  }
  function inspect(c:Card){
    if(record)run(false)
    const draws=v?.state.drawCards?.find(r=>r.card.key===c.key)
    const history=c.origin?v?.rows.filter(r=>r.eventId!==undefined&&r.eventId<=v.cursor&&r.traces?.[c.origin!]):[]
    show({title:c.name,body:<div className="detail"><Art c={c} large/><div>
      <h3>{sides[c.side]} · {zones[c.zone]} · {describe(c)}</h3>
      <p>费用 {c.cost}　行动 {c.op}</p>
      {c.kind==='unit'&&<p>攻击 {c.attack}　防御 {c.defense}</p>}
      {draws&&v&&c.side==='my'&&<p>牌库余量 {draws.count} 张 · {v.state.untracked?'概率待核对':'下张抽取 '+(100*draws.count/v.state.counts.my.deck).toFixed(1)+'%'}</p>}
      {c.origin&&!!history?.length&&<><h3>{c.origin} · 行动轨迹</h3>
        {history.map(r=><button className="entry" key={r.eventId} onClick={()=>{dismiss();events(r.eventId)}}>
          <span>#{r.eventId}</span><div>{r.label}<small>{r.traces?.[c.origin!]}</small></div><Icon name="next"/></button>)}</>}
    </div></div>})
  }
  function pile(side:Side,z:Zone){
    if(side==='my'&&z==='deck'&&v?.state.drawCards?.length){
      const p=v.state
      return show({title:'我方牌库 · '+p.counts.my.deck+' 张',body:<>
        <p>{p.untracked?'未知 '+p.untracked+' 张，暂不估算概率':'按剩余张数等概率估算，不含定向抽牌'}</p>
        {p.drawCards?.map(({card,count})=><button className="entry" key={card.key} onClick={()=>inspect(card)}>
          <span>{card.cost} 费</span><div>{card.name} ×{count}</div>{!p.untracked&&(100*count/p.counts.my.deck).toFixed(1)+'%'}</button>)}</>})
    }
    show({title:sides[side]+zones[z],body:<p>共 {v?.state.counts[side][z]||0} 张。观战数据只提供此牌区的数量。</p>})
  }
  function events(id?:number){
    if(record){
      run(false)
      if(id!==undefined){
        const at=record.frames.findIndex(f=>f.revision===id)
        if(at>=0)seek(at)
        return
      }
      show({title:'回放行动',body:<div className="watchRows">{record.frames.map((f,i)=>
        <button className="liveChoice" key={f.revision} onClick={()=>{seek(i);dismiss()}}>
          <b>#{f.revision}</b><div>第 {f.state.turn} 回合　{f.rows.at(-1)?.label||'可见局面'}
          {f.rows.flatMap(r=>r.changes).map((change,k)=><small key={k}>{change}</small>)}</div></button>)}</div>})
      return
    }
    show({title:'行动与牌库变化',body:<><p>共 {v?.rows.length} 条可见行动。衍生编号在本局内跟随同一张牌。</p>
      <div className="watchRows">{v?.rows.slice().reverse().map(r=><div key={r.eventId} className={r.eventId===id?'focused':''}>
        <span>#{r.eventId}　回合 {r.turn}　{r.side&&sides[r.side]}</span><div><b>{r.label}</b>
        {r.changes.map((change,i)=><small key={i}>{change}</small>)}</div>
      </div>)}</div></>})
  }
  const last=record?record.frames[index].rows.at(-1):v?.rows.at(-1),elapsed=visible.elapsed||0
  const title=replay?record?.demo?'演示回放':'公开回放':feed?.demo?'隔离演示':control?'在线对局':file?'文件快照':paused?'观战已暂停':live?'实时观战':v?'上局快照':feed?.paired?'接管版战场':'实时观战'
  return <Appearance.Provider value={feed?.theme||defaults}>
    <header><section className="watchHeader">
      <button className="outline" disabled={manual||busy} onClick={()=>{if(source)location.assign('/console/?source='+source+'&tab=afk');else location.hash=''}}><Icon name="prev"/>{source?'返回挂机中心':'返回对局'}</button>
      <div className="matchTitle">
        <h1>{title} {v&&' · #'+v.id}</h1>
        <span>{v?v.state.my.nation+' 对 '+v.state.enemy.nation+'　·　'+Math.floor(elapsed/60)+' 分 '+elapsed%60+' 秒　·　动作 '+v.cursor:'KardsTool · 观战席'}</span>
      </div>
      <div className="spacer"/>
      <span className={'watchStatus'+(live&&!paused?' on':'')} role="status">
        {replay?record?.gaps?'公开视角 · 有缺帧':'公开视角 · 只读':control?manual?'手动操作':'AI 托管中':file?'只读':paused?'已暂停接收':live?'正在接收 · 只读':notice||'正在连接本机后台'}
      </span>
      {!file&&!!feed?.seats.length&&<select aria-label="观战席位" disabled={manual||busy} value={feed.selected} onChange={e=>follow(e.target.value)}>
        {!feed.selected&&<option value="">选择席位</option>}
        {feed.seats.map(s=><option value={s.key} key={s.key}>{s.label}</option>)}
      </select>}
      {!control&&!source&&feed?.consolePort&&<button className="gold" title="在新标签页打开配套后台，核对托管模式"
        onClick={()=>window.open('/console/?source=paired&tab=afk','_blank','noopener,noreferrer')}>配套后台</button>}
      {!control&&!replay&&<button disabled={busy} onClick={()=>input.current?.click()}><Icon name="open"/>打开快照</button>}
      <input type="file" accept=".json" hidden ref={input} onChange={e=>{const f=e.target.files?.[0];e.target.value='';if(f)void load(f)}}/>
      {replay?<button onClick={()=>{run(false);show({title:'回放范围',body:<p>仅播放已保存的公开局面，末帧可能早于最终结算。{record?.gaps?'部分行动缺少画面，播放时将跳过。':''}缺少完整规则状态，无法可靠计算胜率、斩杀或漏斩。</p>})}}>回放范围</button>
        :control?<button className="gold" disabled={busy} onClick={()=>command(manual?'ai':'manual')}>{manual?'交还 AI':'接管'}</button>
        :file?<button className="gold" onClick={()=>follow()}>返回实时</button>:
        <button className="outline" onClick={()=>pause(!paused)}><Icon name={paused?'play':'pause'}/>{paused?'恢复接收':'暂停接收'}</button>}
    </section></header>
    {v?<main>
      <Top v={v} pick={inspect} deck={()=>pile('enemy','deck')}/>
      <div className="desk">
        <div className="arena">
          <History key={v.id} v={v} seek={events}/>
          <Battlefield key={v.id} v={v.options?.length&&!canPlay?{...v,options:[]}:v} pick={inspect} play={play} freeze={()=>{}} pile={pile}
            turn={turn}
            message={text=>show({title:'总部',body:text})}/>
        </div>
        <Tracker v={v} pick={inspect} ledger={()=>events()} flip={()=>{}}/>
      </div>
      {control&&<div className="localControls">
        <strong>{busy?'更新中':control.pending?'等待行动确认':!manual?'AI 托管中':v.state.active==='enemy'?'等待对方':'我方行动'}</strong>
        {control.after&&<span>{control.after}</span>}
        {manual&&<button className="outline" disabled={!canPlay} onClick={()=>moves()}>可选行动 · {actions.length}</button>}
        <span>{control.error||(control.pending?'已发出的行动将等待确认。':manual?
          v.state.active==='enemy'?'对方结束回合后由你行动。':end<0&&actions.length?'先完成卡牌选择。':'拖动卡牌或从可选行动中选择。':
          '接管会取消尚未发出的 AI 行动。')}</span>
      </div>}
      {issue&&<div role="alert" className="warn">{issue}<button onClick={()=>warn('')}>知道了</button></div>}
      <section className="track">
        {record&&<div className="player">
          <button title="首帧" disabled={!index} onClick={()=>seek(0)}><Icon name="first"/></button>
          <button title="上一步" disabled={!index} onClick={()=>seek(index-1)}><Icon name="prev"/></button>
          <button className="play" title={playing?'暂停':index===endIndex?'重新播放':'播放'} disabled={!endIndex}
            onClick={()=>{if(index===endIndex)step(0);run(!playing)}}><Icon name={playing?'pause':'play'}/></button>
          <button title="下一步" disabled={index===endIndex} onClick={()=>seek(index+1)}><Icon name="next"/></button>
          <button title="末帧" disabled={index===endIndex} onClick={()=>seek(endIndex)}><Icon name="last"/></button>
          <input type="range" aria-label="行动进度" min={0} max={endIndex} value={index} onChange={e=>seek(Number(e.target.value))}
            style={{background:'linear-gradient(to right,var(--gold) '+index/(endIndex||1)*100+'%, #414d54 0)'}}/>
          <b className="counter">{index+1} / {endIndex+1}</b>
          <select aria-label="回放速度" value={speed} onChange={e=>rate(Number(e.target.value))}>
            {[.5,1,2,4,8].map(x=><option key={x} value={x}>{x}×</option>)}</select>
        </div>}
        <div className="change">
        <button onClick={()=>events()}><Icon name="list"/>{record?'回放行动':'最近行动'} · {v.rows.length}</button>
        {last&&<b>#{last.eventId}　{last.side&&sides[last.side]} · {last.label}</b>}
        <div className="spacer"/>
        {result&&<strong>结算 · {result}</strong>}
        <span>{record?record.manual==null?'演示片段':record.manual?'手动结算':'AI 结算':(live&&!paused?'当前公开局面':'最后可见局面')+' · '+(control?manual?'手动':'AI 托管':'仅观战')}</span>
      </div></section>
    </main>:replay?<main className="watchEmpty"><div><h2>{issue||'正在读取公开回放'}</h2></div></main>:<main className="watchEmpty"><div>
      <Icon name="time"/><h2>{paused?'已暂停接收':notice||'正在读取观战席位'}</h2>
      <p>{feed?.paired?'在独立后台选国家、勾选卡组和对战模式。单选固定，多选每局随机。':'当本机 Kards-Tools 有公开对局时，战场会自动显示。也可打开已保存的观战快照。'}</p>
      {feed?.paired&&<p>默认单局，续排按账号设置执行。开局后回到这里点「接管」，「停止挂机」可能导致投降。</p>}
        <button className="gold" onClick={()=>follow()}>重新检测</button>
    </div></main>}
    <dialog ref={dialog} onCancel={dismiss} onClick={e=>{if(e.target===dialog.current)dismiss()}}>
      {visibleMenu&&<article>
        <div className="modalHead"><h2>选择行动与目标</h2><button title="关闭" onClick={dismiss}><Icon name="close"/></button></div>
        {visibleMenu.indices.map(i=><button key={i} className="liveChoice" disabled={busy} onClick={()=>command('play',i)}>
          <b>{actions[i].cost} K</b>{actions[i].label}
        </button>)}
      </article>}
      {detail&&<article><div className="modalHead"><h2>{detail.title}</h2><button title="关闭" onClick={()=>show(undefined)}><Icon name="close"/></button></div>
      {detail.body}</article>}
    </dialog>
  </Appearance.Provider>
}
