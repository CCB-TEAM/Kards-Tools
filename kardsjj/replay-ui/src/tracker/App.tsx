import {useEffect,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {request,convert,sides,zones,type View,type Card,type Params} from './record'
import {Top,Tracker,Strip,Icon,Art,describe} from './Panels'
import {History} from './History'
import {Battlefield} from './Battlefield'
import {byZone} from './layout'
import type {Side,Zone} from './record'
import './desk.css'
import './table.css'
import './history.css'
import {Appearance,availableArt,TableSettings,defaults} from './TableArt'
import './art.css'
import {Album} from './Album'
import {ToolsConsole,type Book} from './ToolsConsole'
import {Archive,Lobby,modes} from './Lobby'
import {Compare,ForecastStrip,useForecast} from './Forecast'
import {Watch} from './Watch'

const examples=[
  ['table','前线推演 · 英德','拖动部署、前移或攻击 · 5 步'],
  ['panel','双向记牌测试局','抽牌、部署与追加回手'],
  ['klink','KLink 离线构造局','16 步 · 前线、反制与总部受击'],
  ['opening','KardsTool 结构化样例','5 步 · 开局与双方部署'],
  ['lethal','突破警戒','本回合分析与人工分支'],
  ['match','换牌到终局','27 步 · 赛后自动检查漏斩'],
  ['attack','KLink 前线突破','真实单位 · 移动与攻击总部'],
  ['old','旧版对局记录','局部记录 · 部署、移动和战斗'],
  ['bad','偏差定位样例','局部记录 · 首个无法还原的动作']
]
type Popup='newGame'|'art'|'library'|'card'|'actions'|'input'|'analysis'|'branch'|'pile'|'choice'|'compare'|null
const headings={compare:'逐行动胜率',newGame:'对战大厅',art:'战场外观',library:'对局库',card:'卡牌轨迹',actions:'全部行动',input:'接收本地记录',analysis:'本回合分析',branch:'独立模拟',pile:'牌区明细',choice:'选择行动或目标'}
type Control='manual'|'auto'|'paused'
function App(){
  const params=new URLSearchParams(location.search)
  const from=params.get('from')
  const admin=from==='service'||from==='paired'?'/console/?source='+from+'&tab='+encodeURIComponent(params.get('tab')||'accounts'):'/console/'
  const [album,browse]=useState<'cards'|'decks'|'tools'|undefined>(()=>location.hash==='#cards'?'cards':location.hash==='#sync'?'tools':undefined)
  const [book,chooseBook]=useState<Book|undefined>(()=>params.has('book')?
    {key:params.get('book')||'',name:'角色档案'}:undefined)
  const [v,set]=useState<View>(),[popup,show]=useState<Popup>(location.hash==='#library'?'library':null),[picked,pick]=useState<Card>()
  const [error,fail]=useState(''),[playing,play]=useState(false),[busy,wait]=useState(false)
  const [area,sideOf]=useState<{side:Side;zone:Zone}>({side:'my',zone:'deck'})
  const [choices,choose]=useState<number[]>([])
  const [feed,type]=useState('')
  const [paused,pause]=useState(false)
  const [control,drive]=useState<Control>('paused')
  const [delay,speed]=useState(900)
  const [rate,setRate]=useState(1),[deck,selectDeck]=useState<string>()
  const [smart,watch]=useState(false),[stopped,stopAt]=useState('')
  const [computeReplay,followAnalysis]=useState(false)
  const model=useForecast(v,!album&&(!playing||computeReplay)&&(!popup||popup==='compare')&&!busy)
  const report=model.report
  const recommendation=report?.rows.find(r=>r.index===report.best)
  const file=useRef<HTMLInputElement>(null),dialog=useRef<HTMLDialogElement>(null)
  const row=v?.rows[v.cursor-1]
  const lock=useRef(false)
  const id={id:v?.id,rev:v?.rev}
  function open(x:Popup){play(false);show(x);fail('');if(control==='auto')drive('paused')}
  async function send(op:string,args:Params={}){
    if(lock.current)return
    if(!['local-play','local-ai','sort','theme'].includes(op))drive('paused')
    lock.current=true
    wait(true);fail('')
    try{
      const data=await request({...id,...args,op})
      set(data)
      if(op==='local-start')drive('manual')
      if(data.state.winner)drive('paused')
      if(op==='replay'||op==='demo-replay')play(data.rows.length>0)
      else if(op!=='seek'||data.cursor>=data.rows.length)play(false)
      if(op==='open'||op==='sample'||op==='import'||op==='replay')pause(op==='replay')
      if(op!=='read'&&op!=='return')show(null)
    }catch(err){play(false);drive('paused');fail(String(err))}
    finally{wait(false);lock.current=false}
  }
  function seek(cursor:number){play(false);void send('seek',{cursor})}
  useEffect(()=>{void send('read')},[])
  const position=v?.id+'-'+v?.cursor+'-'+v?.mode
  const caution=v?.analysis.verified?'发现斩杀':v?.options?.some(a=>a.type==='select'||a.type==='hand_target'||(a.choiceCount||0)>1)?'需要选择':''
  // Exactly one in-flight decision. Pausing cannot cancel a move already committed.
  useEffect(()=>{
    if(album||!v?.local?.live||busy||popup||playing||error||control==='paused')return
    if(v.state.active==='my'&&control!=='auto')return
    const trained=!!v.local.strategy&&v.mode==='full'&&v.state.active==='my'
    if(v.canForecast&&!trained){
      if(model.pending)return
      if(!recommendation){
        drive('paused')
        fail(model.error||'模拟样本不足，已暂停托管。可在走法对比里加算，或恢复手动。')
        return
      }
    }
    if(smart&&v.state.active==='my'&&caution&&position!==stopped){
      stopAt(position);drive('paused');return
    }
    const timer=setTimeout(()=>void send('local-ai',{useForecast:!!v.canForecast&&!trained,mode:v.mode,expectedBest:recommendation?.index}),delay)
    return ()=>clearTimeout(timer)
  },[v,control,delay,busy,popup,playing,error,album,smart,caution,position,stopped,model.pending,model.error,recommendation])
  useEffect(()=>{
    if(album||!v?.live||paused||popup||playing||busy)return
    let ignore=false
    const timer=setInterval(async()=>{
      if(lock.current)return
      try{
        const next=await request({op:'poll'})
        if(!ignore&&!lock.current&&(next.rev!==v.rev||next.id!==v.id||next.live?.warning!==v.live?.warning))set(next)
      }catch{if(!ignore){pause(true);fail('与本机服务失去连接，已暂停跟随。')}}
    },950)
    return ()=>{ignore=true;clearInterval(timer)}
  },[v,paused,popup,playing,busy,album])
  useEffect(()=>{
    function key(e:KeyboardEvent){
      if(album)return
      if(!v||popup||e.ctrlKey||e.metaKey||e.altKey||e.target instanceof HTMLInputElement||e.target instanceof HTMLSelectElement)return
      if(e.key==='ArrowLeft'&&v.cursor>0)seek(v.cursor-1)
      if(e.key==='ArrowRight'&&v.cursor<v.rows.length)seek(v.cursor+1)
    }
    window.addEventListener('keydown',key)
    return ()=>window.removeEventListener('keydown',key)
  },[v,popup,album])
  useEffect(()=>{
    if(!playing||!v||busy||popup||album||v.cursor>=v.rows.length||computeReplay&&model.pending)return
    const timer=setTimeout(()=>void send('seek',{cursor:v.cursor+1}),1000/rate)
    return ()=>clearTimeout(timer)
  },[playing,v,rate,busy,popup,album,computeReplay,model.pending])
  useEffect(()=>{
    if(popup)dialog.current?.showModal()
    else dialog.current?.close()
  },[popup,!!v])
  async function load(text:string){
    try{await send('import',{data:convert(JSON.parse(text.replace(/^\uFEFF/,'')))})}catch(e){fail(String(e))}
  }
  async function sample(key:string){
    if(key==='old'||key==='bad'){
      const f=key==='old'?'controlled-runtime-deploy-move':'multi-step-problem'
      await load(await (await fetch('/samples/'+f+'.kardsreplay')).text())
    }else await send('sample',{key})
  }
  async function save(){
    try{
      const raw=await request({...id,op:'export'})
      const link=document.createElement('a')
      link.href=URL.createObjectURL(new Blob([JSON.stringify(raw)],{type:'application/json'}))
      link.download='KardsTool-'+id.id?.slice(0,8)+'.json'
      link.click()
      setTimeout(()=>URL.revokeObjectURL(link.href),30000)
    }catch(e){fail(String(e))}
  }
  function inspect(c:Card){pick(c);open('card')}
  if(!v)return <main>{error||'正在读取本机记录…'}</main>
  function exitAlbum(){if(from)location.assign(admin);else browse(undefined)}
  if(album==='tools')return <ToolsConsole close={exitAlbum} openBook={b=>{chooseBook(b);browse('decks')}}/>
  if(album)return <Album initial={album} book={book} nationName={v.state.my.nation} close={exitAlbum}
    battle={key=>{browse(undefined);selectDeck(key);open('newGame')}}/>
  const end=v.rows.length,full=v.mode==='full',last=v.cursor===end
  const isDemo=['table','panel','klink','opening','lethal','match','attack','demo-replay','strategy-demo'].includes(v.kind)
  const r=v.analysis
  const local=v.local
  const match=v.games.find(g=>g.id===v.id)?.match
  const manual=local?.live&&v.state.active==='my'&&control==='manual'
  const endIndex=v.options?.findIndex(a=>a.type==='end')??-1
  function takeControl(){fail('');drive('manual')}
  const turn=!local?.live?undefined:control==='paused'&&v.state.active==='enemy'
    ?{label:'恢复对局',hint:'让对方继续，轮到我方时手动出牌',run:takeControl}
    :v.state.active==='enemy'?{label:'敌方',hint:'等待敌方回合结束'}
    :control!=='manual'?{label:'手动接管',hint:'切换为手动出牌',run:takeControl}
    :endIndex<0?{label:'待选择',hint:'请先完成当前选择',run:busy?undefined:()=>open('branch')}
    :{label:'结束回合',hint:'结束我方回合，交给对方行动',run:busy?undefined:()=>go([endIndex])}
  const suggestion=v.state.active==='my'?recommendation:undefined
  const origin=v.origin
  function pile(side:Side,zone:Zone){sideOf({side,zone});open('pile')}
  function go(indexes:number[]){
    if(local&&!manual)return
    if(indexes.length===1)void send(local?'local-play':'try',{index:indexes[0]})
    else {choose(indexes);open('choice')}
  }
  const pileCards=area.zone==='played'?v.played.filter(c=>c.side===area.side):byZone(v.state,area.side,area.zone)
  const hidden=v.state.counts[area.side]['hidden_'+area.zone]||0
  const result={confirmed:'必定斩杀',conditional:'条件斩杀',unknown:'尚不能确定',none:'本回合无法斩杀'}[r.status]
  const actions=[{label:'初始局面',turn:v.state.turn,changes:[],ids:[],side:null},...v.rows]
  const notice=error||v.message
  const turns=v.rows.map((r,i)=>({turn:r.turn,i:i+1,side:r.side})).filter((r,i)=>r.turn&&(i===0||r.turn!==v.rows[i-1].turn||r.side!==v.rows[i-1].side))
  return <Appearance.Provider value={v.theme||defaults}>
  <header><section>
    <div className="brand"><svg width="32" height="32" viewBox="0 0 32 32" aria-hidden><path fill="currentColor" d="M4 3h6v26H4zm9 0h6v8l7-8h6L21 16l11 13h-7l-6-8v8h-6z"/></svg>KardsTool</div>
    <div className="matchTitle"><h1>{v.title}</h1><span>{local?(match?'本机'+modes[match.queue]+'练习':'离线练习'):isDemo?'离线构造局':v.kind==='branch'?'独立模拟分支':'本地导入'}　/　{v.build}</span></div>
    <div className="spacer"/>
      <div className="seg">{(['full','public'] as const).map(mode=><button key={mode} className={mode===v.mode?'active':''} onClick={()=>send('mode',{mode})}>{mode==='full'?'完整信息':'不透明'}</button>)}</div>

    <div className="spacer"/>
    <button className="outline" disabled={busy} onClick={()=>{selectDeck(undefined);open('newGame')}}><Icon name="plus"/>对战大厅</button>
    <button className="watchLink" disabled={busy} onClick={()=>{open(null);location.hash='watch'}}>实时观战</button>
    <button className="album-launch" disabled={busy} onClick={()=>{open(null);browse('cards')}}>收藏</button>
    <button className="album-launch" disabled={busy} onClick={()=>{open(null);browse('decks')}}>卡组</button>
    <button className="album-launch" disabled={busy} onClick={()=>{open(null);location.assign(admin)}}>账号后台</button>
    {!!availableArt.size&&<button disabled={busy} onClick={()=>open('art')} title="战场外观">外观</button>}
    <button onClick={()=>open('library')}><Icon name="library"/>对局库</button>
    <button onClick={()=>{open(null);file.current?.click()}}><Icon name="open"/>导入</button>
    <input hidden ref={file} type="file" accept=".json,.kardsreplay" onChange={async ev=>{
      const f=ev.target.files?.[0];ev.target.value=''
      if(f){if(f.size>33554432)return fail('记录超过 32 MB');await load(await f.text())}
    }}/>
    <button onClick={save} disabled={!full} title={full?'保存完整对局':'不透明视角不可导出完整局面'}><Icon name="save"/>导出</button>
  </section></header>
  <main>
    {v.live&&<div className="review"><button onClick={()=>{pause(!paused);fail('')}}><Icon name={paused?'play':'pause'}/>{paused?'恢复接收':'暂停接收'}</button>
      {v.live.warning|| (paused?'已暂停，下次恢复将核对遗漏的步骤。':last?'正在跟随本地文件 · 只读':'正在复盘，新增记录会追加到末尾。')}
      {!last&&<button onClick={()=>seek(end)}>跟到最新</button>}</div>}
    {v.issue&&<div className="warn">第 {v.issue.index} 步中断 · {v.issue.message}。保留前 {end} 步。</div>}
    {v.state.incomplete&&<div className="warn">此记录只含部分牌区。未记录的费用、回合及卡牌不参与判断。</div>}
    {v.review&&<div className="review">赛后检查 · 已分析 {v.review.checked} 处，未核验 {v.review.unknown} 处{!v.review.missed.length&&' · 已核验处未发现漏斩'}
      {v.review.missed.map(m=><button key={m.cursor} onClick={()=>v.cursor===m.cursor?open('analysis'):seek(m.cursor)}>
        第 {m.turn} 回合漏斩 · {m.damage} 点 · {v.cursor===m.cursor?'查看路线':'定位第 '+m.cursor+' 步'} <Icon name="arrow"/></button>)}</div>}
    <Top v={v} pick={inspect} deck={()=>pile('enemy','deck')}/>
    <div className="desk">
      <div className="arena">
        <History key={v.id+'-'+v.mode} v={v} seek={seek}/>
        <Battlefield v={local&&!manual?{...v,options:[]}:v} turn={turn} pick={inspect} play={go} pile={pile} freeze={()=>play(false)} message={fail}/>
      </div>
      <Tracker v={v} pick={inspect} ledger={()=>pile('my','played')} flip={()=>send('sort',{sort:v.deckSort==='cost'?'position':'cost'})}/>
    </div>
    <ForecastStrip v={v} model={model} open={()=>open('compare')} playing={playing}/>
    {local&&<div className="localControls">
      <strong>{!last?'历史回看':v.state.winner?({my:'我方胜利',enemy:'对方胜利',draw:'平局'}[v.state.winner]):control==='paused'?'已暂停':control==='auto'?'AI 托管中':manual?'我方行动':'对方 AI 行动'}</strong>
      {!last?<button className="outline" onClick={()=>seek(end)}>回到最新一步</button>:local.live?<>
        {manual&&<button disabled={busy} className="outline" onClick={()=>open('branch')}>可选行动</button>}
        {suggestion&&manual&&<button className="suggest" title={'执行建议 · '+suggestion.label} disabled={busy||model.pending} onClick={()=>send('local-ai',{assist:true,useForecast:true,mode:v.mode,expectedBest:suggestion.index})}>{local.strategy?'采用模拟建议':'采用 AI 建议'} · {suggestion.label}</button>}
        {local.strategy&&v.state.active==='my'?<span className="suggest" title={local.strategy}>自训策略 · {v.options?.[local.best??-1]?.label||'等待可选行动'}</span>:
          suggestion&&!manual&&<span className="suggest" title={suggestion.label}>{stopped===position&&control==='paused'?caution+' · ':''}AI 预览 · {suggestion.label}</span>}
        <div className="spacer"/>
        <label className="ll-smart" title="我方发现斩杀或需要选择时自动暂停。再次托管可放行这一步。">
          <input type="checkbox" checked={smart} onChange={e=>watch(e.target.checked)}/>关键步暂停</label>
        <select aria-label="托管速度" value={delay} onChange={e=>speed(Number(e.target.value))}>
          <option value={1800}>慢速</option><option value={900}>标准</option><option value={280}>快速</option><option value={40}>极速</option>
        </select>
        {control!=='paused'&&<button className="outline" onClick={()=>drive('paused')}>暂停</button>}
        {control!=='manual'&&<button className="gold" onClick={takeControl}>{control==='auto'?'接管':'恢复手动'}</button>}
        {control!=='auto'&&<button className="outline" onClick={()=>{fail('');drive('auto')}}>AI 托管</button>}
      </>:<span>整局已保存在对局库，可回看任意一步。</span>}
    </div>}
    <section className="track">
      <div className="player">
        <button title="初始局面" disabled={!v.cursor} onClick={()=>seek(0)}><Icon name="first"/></button>
        <button title="上一步" disabled={!v.cursor} onClick={()=>seek(v.cursor-1)}><Icon name="prev"/></button>
        <button className="play" title={playing?'暂停':last?'重新播放':'播放'} disabled={!end} onClick={()=>{drive('paused');if(last)void send('replay',{key:v.id});else play(!playing)}}><Icon name={playing?'pause':'play'}/></button>
        <button title="下一步" disabled={last} onClick={()=>seek(v.cursor+1)}><Icon name="next"/></button>
        <button title="最后一步" disabled={last} onClick={()=>seek(end)}><Icon name="last"/></button>
        <input type="range" aria-label="行动进度" min={0} max={end} value={v.cursor} onChange={ev=>seek(Number(ev.target.value))} style={{background:'linear-gradient(to right,var(--gold) '+v.cursor/(end||1)*100+'%, #414d54 0)'}}/>
        <b className="counter">{v.cursor} / {end}</b>
        <select aria-label="回放速度" value={rate} onChange={e=>setRate(Number(e.target.value))}>{[.5,1,2,4,8].map(x=><option key={x} value={x}>{x}×</option>)}</select>
        {local&&!last&&<label className="ll-smart" title="遇到尚无模拟记录的局面时等待计算结束"><input type="checkbox" checked={computeReplay} onChange={e=>followAnalysis(e.target.checked)}/>边播边算</label>}
        <select value="" aria-label="回合跳转" onChange={e=>seek(Number(e.target.value))}><option value="" disabled>回合跳转</option><option value="0">初始局面</option>
        {turns.map(r=><option value={r.i} key={r.i}>回合 {r.turn} · {r.side&&sides[r.side]} · 步骤 {r.i}</option>)}</select>
        {local?<div className="branches">
          {origin!=null&&<button className="outline" onClick={()=>send('back')}>返回原局</button>}
          <button className="outline" disabled={!full||!!v.state.winner} onClick={()=>send('fork')}><Icon name="branch"/>从此试走</button>
        </div>:origin!=null?<div className="branches">
          <button title="撤销" disabled={v.cursor<=origin} onClick={()=>send('undo')}><Icon name="undo"/></button>
          <button title="重做" disabled={v.cursor<origin||last} onClick={()=>send('redo')}><Icon name="redo"/></button>
          <button title="重新推演" onClick={()=>send('restart')}><Icon name="reset"/></button>
          <button className="outline" disabled={!full} onClick={()=>open('branch')}>可选行动</button>
          <button className="outline" onClick={()=>send('back')}><Icon name="return"/>返回原局</button>
        </div>:<button className="outline" disabled={!full} onClick={()=>send('fork')}><Icon name="branch"/>进入推演</button>}
        <button className="gold" onClick={()=>open('analysis')}><Icon name="analysis"/>{r.status==='unknown'?'斩杀分析':result}</button>
      </div>
      <div className="change">
        <button onClick={()=>open('actions')} title="全部行动"><Icon name="list"/>全部行动</button>
        {v.kind==='panel'&&last&&end>=5&&end<=6?<button className="return" onClick={()=>send('return')}><Icon name="plus"/>{end===5?'追加回手':'重复送入回手'}</button>:null}
        {!local&&!match&&v.kind!=='follow'&&<button onClick={()=>open('input')}><Icon name="plus"/>追加记录</button>}
        {notice&&!popup?<div role="status" className={error?'warn':'message'}>{notice}</div>:<><b>{row?.side&&sides[row.side]}{row?' · '+row.label:'初始局面'}</b>
        <div className="logDetail" title={row?.changes.join(' / ')}>{row?row.changes.join('　 /　 ')||'状态无变化':local?'拖动手牌或选择行动，每步自动保存。':v.options?.length?'拖动亮边卡牌试走，自动保留原局。':end?'点击播放，或用左右箭头逐步查看双方变化。':'当前记录没有后续动作。'}</div></>}
        <div className="status"><i/>{busy?'正在更新':'本机已保存'}</div>
      </div>
    </section>
  </main>
  <dialog ref={dialog} className={popup==='compare'?'fc-wide':popup==='newGame'||popup==='library'?'ll-wide':''} onCancel={()=>show(null)} onClick={ev=>{if(ev.target===dialog.current)open(null)}}>
    {popup&&<article><div className="modalHead"><h2>{local&&popup==='branch'?'本回合可选行动':headings[popup]}</h2><button title="关闭" onClick={()=>open(null)}><Icon name="close"/></button></div>
    {error&&<div className="warn">{error}</div>}
    {popup==='compare'&&<Compare v={v} model={model} manual={!!manual&&!busy} go={i=>go([i])} seek={seek}/>}
    {popup==='art'&&<TableSettings save={theme=>send('theme',{theme})}/>}
    {popup==='newGame'&&<Lobby book={book} initial={deck} busy={busy} send={send}
      edit={b=>{open(null);chooseBook(b);browse('decks')}}/>}
    {popup==='library'&&<>
      <Archive games={v.games} current={v.id} full={full} send={send}/>
      <details className="ll-samples"><summary>新建离线示例</summary>
      <div className="examples">{examples.map(([key,name,hint])=><button key={key} onClick={()=>sample(key)}><b>{name}</b><small>{hint}</small></button>)}</div>
      </details>
    </>}
    {popup==='pile'&&<>
      <div className="picks">{(['enemy','my'] as const).map(side=><button key={side} className={area.side===side?'chosen':''} onClick={()=>sideOf({...area,side})}>{sides[side]}</button>)}</div>
      <div className="picks">{(['hand','deck','discard','played','removed'] as const).map(zone=>
        <button className={zone===area.zone?'chosen':''} key={zone} onClick={()=>sideOf({...area,zone})}>{zones[zone]} {zone==='played'?v.played.filter(c=>c.side===area.side).length:v.state.counts[area.side][zone]||0}</button>)}</div>
      {!!hidden&&<p>{hidden} 张未公开，仅显示数量。</p>}
      {!hidden&&!pileCards.length&&<p>这个牌区当前为空。</p>}
      {pileCards.map((c,i)=><Strip c={c} pick={inspect} key={i} detail={c.step?'第 '+c.step+' 步':'第 '+(i+1)+' 张'}/>)}
    </>}
    {popup==='actions'&&actions.map((r,i)=><button className={'entry '+(v.cursor===i?'selected':'')} key={i} onClick={()=>seek(i)}>
      <span>{i}</span><div><b>{r.side&&sides[r.side]+' · '}{r.label}</b><small>{r.changes.join(' · ')}</small></div><Icon name="next"/></button>)}
    {popup==='input'&&<>
      <p>粘贴一个结算后的 frame 事件，写入当前记录末尾。若正在复盘，将保留当前阅读位置。</p>
      <textarea value={feed} onChange={e=>type(e.target.value)} placeholder="在此粘贴单步 JSON"/>
      <button className="gold" disabled={!feed} onClick={async()=>{try{await send('append',{event:JSON.parse(feed)})}catch{fail('请检查 JSON 格式')}}}>追加到本机</button>
    </>}
    {popup==='card'&&picked&&<>
      <div className="detail"><Art c={picked} large/><div><h2>{picked.name}</h2><p>{describe(picked)} · {picked.cost} 费</p><p>原属{sides[picked.owner]} · {sides[picked.side]}{zones[picked.zone]} #{picked.slot+1+Number(picked.zone==='support'&&picked.slot>=(v.state[picked.side].hqSlot??0))}</p>
      {picked.kind==='unit'&&<p>攻防 {picked.attack} / {picked.defense}　行动费 {picked.op}<br/>剩余移动 {picked.moves}　剩余攻击 {picked.attacks}</p>}
      <small>实例 {picked.id}{picked.origin&&' · 来自 '+picked.origin}</small></div></div>
      {picked.zone==='deck'&&full&&<div className="picks">{byZone(v.state,picked.side,'deck').filter(c=>c.key===picked.key).map(c=>
        <button key={c.id} className={picked.id===c.id?'chosen':''} onClick={()=>pick(c)}>第 {c.slot+1} 张</button>)}</div>}
      {(!local||manual)&&v.options?.map((a,i)=>picked.id===a.card&&<button className="entry" key={i} onClick={()=>go([i])}><span>{a.cost} 费</span><div>{a.label}</div><Icon name="branch"/></button>)}
      <h3>{picked.origin||'这张牌'}的行动轨迹</h3>
      {!v.rows.some((r,i)=>i<v.cursor&&(r.ids.includes(picked.id)||picked.origin&&r.traces?.[picked.origin]))&&<p>此时还没有相关行动。</p>}
      {v.rows.map((r,i)=>{
        const trace=picked.origin&&r.traces?.[picked.origin]
        return i<v.cursor&&(r.ids.includes(picked.id)||trace)&&<button className="entry" key={i} onClick={()=>seek(i+1)}><span>{i+1}</span><div>{r.label}<small>{trace||r.changes.filter(t=>t.includes(picked.name)).join(' · ')}</small></div><Icon name="next"/></button>
      })}
    </>}
    {(popup==='choice'||popup==='branch')&&<>
      <p>{local?'选择后立即结算并记入本机对局。':'只改变当前模拟分支，原始对局始终保留。请选择一个本地动作。'}</p>
      {!v.options?.length&&<p>{v.state.winner?'此分支已结束。':r.reasons[0]||'没有可用的推演动作。'} 可通过「追加记录」继续写入已知局面。</p>}
      {v.options?.map((a,index)=>(popup==='branch'||choices.includes(index))&&<button className="entry" key={index} onClick={()=>go([index])}><span>{a.cost} 费</span><div>{a.label}
        {a.outcome!=null&&<small>选择随机结果 {a.outcome}</small>}</div><Icon name="next"/></button>)}
    </>}
    {popup==='analysis'&&<>
      <h3>第 {v.cursor} 步 · {full?'完整信息':'不透明'} · 仅针对当前记录的局面与已支持规则</h3>
      <h2>{result}</h2>
      <p>{r.nodes?(local?(r.verified?'路线伤害 '+r.damage+' 点 · ':'')+'敌方总部 '+v.state.enemy.hq+' 点':(r.complete?'最大确认伤害 ':'已确认伤害下界 ')+r.damage+' 点 · 敌方总部 '+v.state.enemy.hq+' 点'):'暂无可验证的伤害数值'}</p>
      {r.status==='conditional'&&<div className="warn">{r.conditions.join('，')}时可造成 {r.possibleDamage} 点伤害</div>}
      {r.reasons.map((x,i)=><p key={i}>{x}</p>)}
      {r.steps.map((step,i)=><div className="entry" key={i}><span>{i+1}</span><div>{step.label}<small>费用 {step.before} → {step.after}　总部伤害 {step.damage}　剩余防御 {step.hq}</small></div></div>)}
      <p>{r.complete?'搜索完整':r.verified?'已有获胜路线':'搜索未完成或信息不全'} · {r.nodes} 个局面 · {r.elapsedMs} ms {r.verified&&' · 已复验'}</p>
      {full&&r.verified&&r.status==='confirmed'&&<button className="gold" onClick={()=>send('route')}><Icon name="branch"/>另存获胜路线</button>}
      {!r.nodes&&!local&&<button className="outline" onClick={()=>sample('lethal')}>打开可推演的示例</button>}
    </>}
    </article>}
  </dialog></Appearance.Provider>
}
function Root(){
  const [watching,select]=useState(location.hash==='#watch')
  useEffect(()=>{
    const sync=()=>select(location.hash==='#watch')
    window.addEventListener('hashchange',sync)
    return ()=>window.removeEventListener('hashchange',sync)
  },[])
  return watching?<Watch/>:<App/>
}
createRoot(document.getElementById('root')!).render(<Root/>)
