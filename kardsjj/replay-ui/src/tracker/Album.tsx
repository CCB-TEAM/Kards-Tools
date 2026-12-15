import {useEffect,useRef,useState} from 'react'
import type {ReactNode} from 'react'
import type {InventorySummary} from './ToolsConsole'
import {request,type Params} from './record'
import './album.css'

type CardInfo={code:string;name:string;en:string;pack:string;kind:string;cost:number;nation:number;exile:number;reserve:boolean;limit:number;text:string;art:string|null;attack:number|null;defense:number|null;op:number|null}
type Inventory=Record<string,(number|null)[]>
type Counts=Record<string,number>
type List={main:number;ally:number;cards:Counts}
type Draft=List&{key?:string;version?:number;title:string}
type Saved=Draft&{key:string;version:number;saved:string;code:string;missing:Counts}
type Library={archiveName?:string;cards:Record<string,CardInfo>;build:number;decks:Saved[];owned:{data:Inventory};choices:Record<string,string[][]>;emotes:{version:number;data:Record<string,string[]>};inventory?:InventorySummary;equipped?:Record<string,string[]>;unavailable?:boolean}
type Preview={token:string;cards?:Inventory;nation?:number;slots?:string[]}
type Tab='cards'|'decks'|'pick'|'edit'|'emotes'
const nations=['','德国','英国','日本','苏联','美国','法国','意大利','波兰','芬兰','澳新军团']
const major=[1,2,4,5,3],all=[...major,6,7,8,9,10]
const backs=['','de','uk','jp','su','us']
const crests=['','✠','◉','◉','★','✪','◈','▥','♜','✚','✺']
const kinds:Record<string,string>={infantry:'步兵',artillery:'火炮',tank:'坦克',bomber:'轰炸机',fighter:'战斗机',order:'指令',countermeasure:'反制'}
const packs:Record<string,string>={CallToArms:'战火号召',OceaniaStorm:'澳新风暴',Homefront:'国土阵线',NavalWarfare:'海战',BloodAndIron:'血与铁',CovertOps:'秘密行动',WinterWar:'冬季战争',BrothersInArms:'战友',WorldAtWar:'世纪大战',Legions:'军团',Breakthrough:'突破',TheatersOfWar:'战区',Allegiance:'忠诚',Base:'基础'}
const rarities=['','精英','特殊','限定','普通']
const labels=['开始','结束','优秀','差劲','欢呼','嘲讽','批评','宣告']
const owned=(inv:Inventory,key:string)=>inv[key]?.reduce<number>((n,v)=>n+(v??0),0)??0
const sum=(counts:Counts)=>Object.values(counts).reduce((a,b)=>a+b,0)
const belongs=(card:CardInfo,n:number)=>card.nation===n||card.exile===n
const pic=(name:string)=>'/collection-art/'+name+'.png'
const back=(n:number)=>'/table-art/back-'+backs[n]
const filterDefaults={query:'',cost:-1,nation:0,kind:'',limit:0,pack:'',status:'',reserve:''}
const badge=(n:number)=><span className={'al-mark al-n'+n}>{crests[n]}</span>
function Face({c,gold=false}:{c:CardInfo;gold?:boolean}){
  if(c.art?.startsWith('/cards/'))return <img className={'al-face'+(gold?' al-gold':'')} alt={c.name} src={c.art} loading="lazy" draggable={false}/>
  return <div className={'al-face al-generated'+(gold?' al-gold':'')}>
    {c.art&&<img src={c.art} alt="" loading="lazy"/>}
    <div><b>{c.cost}<sup>K</sup></b><strong>{c.name}</strong>{badge(c.nation)}</div>
    <span>{c.attack!=null&&<b>{c.attack}</b>}{kinds[c.kind]}{c.defense!=null&&<b>{c.defense}</b>}</span>
    <p>{c.text||c.en}</p></div>
}

function Overview({cards,inventory,sync}:{cards:CardInfo[];inventory:Inventory;sync?:InventorySummary}){
  const [nation,set]=useState(0),[pack,choose]=useState('CallToArms')
  const visible=cards.filter(c=>!nation||c.nation===nation)
  function stat(group:CardInfo[]){
    const total=group.reduce((a,c)=>a+c.limit,0)
    const count=group.reduce((a,c)=>a+Math.min(owned(inventory,c.code),c.limit),0)
    const known=!!sync||group.some(c=>inventory[c.code])
    return {value:known?Math.floor(100*count/total):0,label:known?count+' / '+total:'未记录'}
  }
  return <><div className="al-national">{all.map(n=><button key={n} title={nations[n]} className={nation===n?'on':''} onClick={()=>set(n===nation?0:n)}>{badge(n)}</button>)}</div>
    <p>{sync?'角色收藏 · '+new Date(sync.at).toLocaleString('zh-CN'):'按截图已确认的份数统计'}。普通版和金卡合计，最多按可带上限计算。</p>
    {Object.entries(packs).map(([key,title])=>{
      const group=visible.filter(c=>c.pack===key)
      if(!group.length)return null
      const info=stat(group)
      return <div key={key}><button className="al-pack" onClick={()=>choose(key===pack?'':key)}>{title}　{info.label==='未记录'?info.label:info.value+'%'}<span>{key===pack?'⌃':'⌄'}</span></button>
        {key===pack&&<div className="al-bars">{[1,2,3,4].map(r=>{
          const s=stat(group.filter(c=>c.limit===r))
          return <div key={r}><b>{rarities[r]}</b><span><i style={{width:s.value+'%'}}/>{s.label}</span></div>
        })}</div>}</div>
    })}</>
}

export function Album({close,initial,nationName,book,battle}:{close:()=>void;initial:Tab;nationName:string;book?:{key:string;name:string};battle?:(key:string)=>void}){
  const [lib,assign]=useState<Library>(),[tab,go]=useState<Tab>(initial),[selected,select]=useState('')
  const [filters,filter]=useState(filterDefaults),[drawer,toggle]=useState(false)
  const [draft,edit]=useState<Draft>(),[main,setMain]=useState(0)
  const [dialog,show]=useState<''|'overview'|'detail'|'import'|'history'|'preview'|'exit'|'copy'>('')
  const [focused,focus]=useState<CardInfo>(),[history,versions]=useState<Saved[]>([])
  const [code,input]=useState(''),[decoded,parse]=useState<List>(),[title,name]=useState('')
  const [error,fail]=useState(''),[busy,wait]=useState(false),[message,tell]=useState('')
  const [proof,preview]=useState<Preview>(),[nation,choose]=useState(Math.max(1,nations.indexOf(nationName)))
  const [skip,exclude]=useState<string[]>([])
  const [speech,say]=useState(''),[fileType,mode]=useState<'cards'|'emotes'>('cards')
  const file=useRef<HTMLInputElement>(null),grid=useRef<HTMLDivElement>(null)
  useEffect(()=>{request<Library>({op:'collection-read',scope:book?.key}).then(assign).catch(e=>fail(e.message))},[book?.key])
  useEffect(()=>{if(!message)return;const t=setTimeout(()=>tell(''),3600);return ()=>clearTimeout(t)},[message])
  useEffect(()=>{grid.current?.scrollTo(0,0)},[filters,tab])
  useEffect(()=>{
    function escape(e:KeyboardEvent){if(e.key==='Escape'&&!busy){if(dialog)show('');else leave()}}
    window.addEventListener('keydown',escape)
    return ()=>window.removeEventListener('keydown',escape)
  })
  if(!lib)return <div className="album"><button onClick={close}>‹ 返回对局</button>{error||'正在载入收藏…'}</div>
  const data=lib,inv=data.owned.data,cards=Object.values(data.cards),current=data.decks.find(d=>d.key===selected)??data.decks[0]
  const sync=data.inventory,gameSlots=data.equipped?.[nation]
  const source=data.unavailable?'请回账号后台重新读取收藏和表情':sync?'同步于 '+new Date(sync.at).toLocaleString('zh-CN'):'本机截图'
  const manual=!sync&&!data.unavailable
  const isEdit=tab==='edit'&&!!draft, browsing=isEdit||tab==='cards'
  const list=draft?.cards||{},total=sum(list),allies=Object.entries(list).reduce((t,[k,n])=>t+(belongs(data.cards[k],draft?.main||-1)?0:n),0)
  const missing=(d:List)=>Object.entries(d.cards).reduce((t,[k,n])=>t+Math.max(0,n-owned(inv,k)),0)
  function leave(){
    fail('')
    if(tab==='edit')show('exit')
    else if(tab==='pick'&&main)setMain(0)
    else if(tab==='pick'||tab==='emotes')go('decks')
    else close()
  }
  async function run<T,>(op:string,body:Params,success:(v:T)=>void){
    if(busy)return
    wait(true);fail('')
    try{success(await request<T>({op:'collection-'+op,...body,scope:book?.key}))}
    catch(e){fail((e as Error).message)}
    finally{wait(false)}
  }
  function start(d:Draft){
    edit({...d,cards:{...d.cards}});go('edit');toggle(false);filter(filterDefaults);fail('')
  }
  function save(imported=false){
    const body=imported?{title,code}:draft!
    void run<{decks:Saved[]}>(imported?'import':'save',body,r=>{
      assign({...data,...r});select(r.decks[0].key);go('decks');edit(undefined);show('');tell('卡组已保存到本机')
    })
  }
  function canAdd(c:CardInfo){
    return !!draft&&total<39&&(list[c.code]||0)<Math.min(c.limit,owned(inv,c.code))&&
      (belongs(c,draft.main)||(belongs(c,draft.ally)&&allies<12))
  }
  function change(c:CardInfo,delta:number){
    if(!draft||busy||(delta>0&&!canAdd(c)))return
    const next={...list,[c.code]:(list[c.code]||0)+delta}
    if(next[c.code]<=0)delete next[c.code]
    edit({...draft,cards:next})
  }
  function inspect(c:CardInfo){focus(c);show('detail')}
  function chooseFile(kind:'cards'|'emotes'){mode(kind);file.current?.click()}
  function read(f:File){
    if(f.size>23*1024*1024)return fail('请选择小于 23 MB 的 PNG 截图')
    const r=new FileReader()
    r.onload=()=>void run<Preview>('preview',{kind:fileType,image:String(r.result).split(',')[1]},v=>{preview(v);exclude([]);show('preview')})
    r.onerror=()=>fail('读取图片失败');r.readAsDataURL(f)
  }
  const accept=()=>run<Partial<Library>>('accept',{token:proof?.token,skip},v=>{
    assign({...data,...v});if(proof?.nation)choose(proof.nation);show('');preview(undefined);tell('已记录到本机截图档案')
  })
  function copy(d:Saved){
    if(!d.code||missing(d)||sum(d.cards)!==39)return
    void run<{code:string}>('copy',{key:d.key,version:d.version},v=>{
      const fallback=()=>{input(v.code);show('copy')}
      if(!navigator.clipboard)return fallback()
      navigator.clipboard.writeText(v.code).then(()=>tell('已复制，可到 KARDS 新建卡组时导入')).catch(fallback)
    })
  }
  const check=(k:string)=><input type="checkbox" checked={!skip.includes(k)} onChange={e=>exclude(e.target.checked?skip.filter(v=>v!==k):[...skip,k])}/>
  function rows(d:List,editable=false){
    return Object.keys(d.cards).sort((a,b)=>data.cards[a].cost-data.cards[b].cost).map(k=>{
      const c=data.cards[k],n=d.cards[k],lack=Math.max(0,n-owned(inv,k))
      return <div className={'al-row'+(lack?' absent':'')} key={k}>
        <button title={c.name+' · '+c.text} onClick={()=>{if(editable)inspect(c)}}><b>{c.cost}</b><span>{c.name}</span></button>
        {lack>0&&<small>缺 {lack}</small>}
        <b>×{n}</b>{editable&&<button aria-label={'移除 '+c.name} disabled={busy} onClick={()=>change(c,-1)}>−</button>}</div>
    })
  }
  function overlay(heading:string,content:ReactNode){
    return <div className="al-shade" onMouseDown={e=>{if(e.target===e.currentTarget&&!busy)show('')}}><div className="al-dialog" role="dialog" aria-label={heading}>
      <div className="al-heading"><h2>{heading}</h2><button disabled={busy} aria-label="关闭" onClick={()=>{show('');fail('')}}>×</button></div>{content}
    </div></div>
  }
  function set(part:Partial<typeof filters>){filter({...filters,...part})}
  const query=filters.query.trim().toLowerCase()
  const visible=browsing?cards.filter(c=>{
    const qty=owned(inv,c.code)
    if(isEdit&&draft&&(!qty||(!belongs(c,draft.main)&&!belongs(c,draft.ally))))return false
    if(filters.cost!==-1&&Math.min(c.cost,7)!==filters.cost)return false
    if(filters.nation&&!belongs(c,filters.nation))return false
    if(filters.kind&&c.kind!==filters.kind||filters.limit&&c.limit!==filters.limit||filters.pack&&c.pack!==filters.pack)return false
    if(filters.reserve&&c.reserve!==(filters.reserve==='reserve'))return false
    if(filters.status==='owned'&&!qty||filters.status==='gold'&&!inv[c.code]?.[1]||filters.status==='unknown'&&inv[c.code])return false
    return !query||[c.name,c.text,c.en,c.code].some(v=>v.toLowerCase().includes(query))
  }).sort((a,b)=>a.cost-b.cost||Number(a.reserve)-Number(b.reserve)||a.en.localeCompare(b.en)):[]
  const known=Object.values(inv).filter(v=>v.some(Boolean)).length
  const options=data.choices[nation],slots=data.emotes.data[nation]??Array<string>(8).fill('')
  function saveSlots(next:string[],sample=''){
    void run<Partial<Library>>('emotes',{nation,slots:next,version:data.emotes.version},v=>{assign({...data,...v});say(sample)})
  }
  const cover=(n:number)=><img className="al-cover" src={back(n)} alt={nations[n]+'卡背'}/>
  const chooseNation=(n:number)=>{choose(n);say('')}
  const controls=<div className="al-filters">
    <h3>类型</h3><div className="al-types">{Object.entries(kinds).map(([k,v])=><button className={filters.kind===k?'on':''} key={k} onClick={()=>set({kind:filters.kind===k?'':k})}>{v}</button>)}</div>
    <h3>国家</h3><div className="al-nations">{(isEdit?[draft!.main,draft!.ally]:all).map(n=>
      <button key={n} className={filters.nation===n?'on':''} onClick={()=>set({nation:filters.nation===n?0:n})}>{badge(n)}{nations[n]}</button>)}</div>
    <h3>稀有度</h3><div className="al-types">{[4,3,2,1].map(n=><button key={n} className={filters.limit===n?'on':''} onClick={()=>set({limit:filters.limit===n?0:n})}>{rarities[n]}</button>)}</div>
    <h3>套装</h3><select aria-label="套装" value={filters.pack} onChange={e=>set({pack:e.target.value})}><option value="">全部套装</option>
      {Object.entries(packs).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>
    <h3>状态</h3>
    {!isEdit&&<select aria-label="收藏状态" value={filters.status} onChange={e=>set({status:e.target.value})}>
      <option value="">全部卡牌</option><option value="owned">已确认持有</option><option value="gold">持有金卡</option><option value="unknown">{sync?'未持有':'尚未记录'}</option></select>}
    <select aria-label="卡池" value={filters.reserve} onChange={e=>set({reserve:e.target.value})}><option value="">全部卡池</option><option value="active">现役</option><option value="reserve">预备</option></select>
    <button onClick={()=>filter(filterDefaults)}>清除筛选</button>
  </div>
  return <div className="album">
    <input ref={file} hidden type="file" accept="image/png" onChange={e=>{const f=e.target.files?.[0];e.target.value='';if(f)read(f)}}/>
    <div className="al-top">
      <button onClick={leave} disabled={busy}>« {tab==='cards'||tab==='decks'?'返回对局':'返回'}</button>
      {isEdit?<input aria-label="卡组名称" maxLength={40} value={draft!.title} onChange={e=>edit({...draft!,title:e.target.value})}/>:<>
        <button className={tab==='decks'?'on':''} onClick={()=>go('decks')}>卡组</button>
        <button className={tab==='cards'?'on':''} onClick={()=>{filter(filterDefaults);go('cards')}}><img src={pic('collection')} alt=""/>收藏</button></>}
      {browsing&&<>
        <button aria-label="收藏总览" title="收藏总览" disabled={data.unavailable} onClick={()=>show('overview')}><img src={pic('collection-overview')} alt=""/></button>
        <input aria-label="搜索卡牌" placeholder="搜索" value={filters.query} onChange={e=>set({query:e.target.value})}/>
        <div className="al-cost">{Array.from({length:8},(_,n)=><button key={n} className={filters.cost===n?'on':''} onClick={()=>set({cost:filters.cost===n?-1:n})}>{n}<sup>K{n===7?'+':''}</sup></button>)}</div></>}
      <div className="al-space"/>
      {tab!=='pick'&&<span className="al-source" title={source}>{data.archiveName||book?.name||'本机截图'} · {data.unavailable?'请在账号后台重新读取':(sync?'已同步':'已确认')+' '+known+' 种'}</span>}
      {manual&&tab==='cards'&&<button onClick={()=>chooseFile('cards')} disabled={busy}>读取收藏截图</button>}
      {isEdit&&<button onClick={()=>toggle(!drawer)}><img src={pic('filter')} alt=""/>{drawer?'卡组列表':'筛选'}</button>}
      {tab==='decks'&&<><button onClick={()=>{input('');parse(undefined);name('');show('import')}}>导入卡组码</button>
        <button onClick={()=>{chooseNation(current?.main||nation);go('emotes')}}><img alt="" src={pic('emote')}/>表情</button></>}
    </div>
    {browsing&&<div className="al-body">
      <div className="al-scroll" ref={grid}>
        {!visible.length?<div className="al-empty"><h2>{isEdit?'没有可添加的持有卡牌':'没有匹配的卡牌'}</h2>
          <button onClick={()=>filter(filterDefaults)}>清除筛选</button>
          {isEdit&&manual&&<button disabled={busy} onClick={()=>chooseFile('cards')}>读取收藏截图</button>}</div>:
          <div className="al-grid">{visible.flatMap(c=>{
            const q=inv[c.code],qty=owned(inv,c.code)
            return (!isEdit&&q?.[1]&&filters.status!=='gold'&&q[0]?[false,true]:[!!q?.[1]&&(!q[0]||filters.status==='gold')]).map(gold=>{
              const count=isEdit?qty:q?.[gold?1:0]
              return <div key={c.code+String(gold)} className="al-tile">
                <button className="al-art" title={c.name+' · '+c.text} aria-label={(isEdit?'添加 ':'查看 ')+c.name+(gold?' 金卡':'')} disabled={isEdit&&(!canAdd(c)||busy)}
                  onClick={()=>isEdit?change(c,1):inspect(c)} onContextMenu={e=>{e.preventDefault();inspect(c)}}>
                  <Face c={c} gold={gold}/></button>
                <button className="al-qty" title="卡牌详情" onClick={()=>inspect(c)}>{isEdit?(list[c.code]||0)+' / '+Math.min(c.limit,qty):count==null?sync?'未持有':'未记录':
                  Array.from({length:c.limit},(_,i)=><i className={i<count?'filled':''} key={i}/>)}</button></div>
            })
          })}</div>}
      </div>
      <div className="al-rail">
        {isEdit&&!drawer&&draft?<><div className="al-deckhead">{nations[draft.main]}　{nations[draft.ally]}<small>含总部 {total+1} / 40　盟国 {allies} / 12</small></div>
          <div className="al-list">{rows(draft,true)}</div>
          {!!missing(draft)&&<p className="al-warning">缺 {missing(draft)} 张 · 不可使用<br/>移除后无法加回缺少的份数</p>}</>:controls}
        <div className="al-foot"><small>{isEdit?'仅可加入已确认持有的卡':visible.length+' 种 · 构建 '+data.build}</small>
          <button className="paper" disabled={busy||(isEdit&&!draft!.title.trim())} onClick={()=>isEdit?save():close()}>{isEdit?'保存卡组':'完成'}</button></div>
      </div>
    </div>}
    {tab==='decks'&&<div className="al-body">
      <div className="al-shelf"><button className="al-create" onClick={()=>{setMain(0);go('pick')}}><span>＋</span>新卡组</button>
        {data.decks.map(d=><button key={d.key} className={current?.key===d.key?'al-book on':'al-book'} onClick={()=>select(d.key)} onDoubleClick={()=>start(d)}>
          {cover(d.main)}<b>{d.title}</b><small>{nations[d.main]} · {nations[d.ally]}　{1+sum(d.cards)}/40</small>
          <small className={d.code?'':'al-warning'}>{sum(d.missing)?'缺 '+sum(d.missing)+' 张 · 不可使用':d.code?'持有齐全':'未组满'}</small></button>)}
      </div><div className="al-rail al-selection">
        {current?<><h2>{current.title}</h2>{cover(current.main)}
          <p>{nations[current.main]} / {nations[current.ally]}　版本 {current.version}</p>
          <small>{current.saved}</small>
          {missing(current)>0&&<p className="al-warning">缺 {missing(current)} 张或未确认持有<br/>当前卡组不可使用</p>}
          {Object.keys(current.cards).some(k=>data.cards[k].reserve)&&<small>包含预备卡，请核对对局模式</small>}
          {battle&&<button className="paper" disabled={!current.code} onClick={()=>battle(current.key)}>带入对战大厅</button>}
          <button onClick={()=>start(current)}>编辑卡组</button>
          <button disabled={!current.code} onClick={()=>copy(current)}>复制到 KARDS</button>
          <button disabled={!!missing(current)} onClick={()=>start({title:(current.title+' 副本').slice(0,40),main:current.main,ally:current.ally,cards:current.cards})}>另存副本</button>
          <button onClick={()=>run<{decks:Saved[]}>('history',{key:current.key},r=>{versions(r.decks);show('history')})}>版本记录</button></>:
          <><h2>我的卡组</h2><p>选择「新卡组」从已确认持有的卡牌组牌，或粘贴游戏导出的卡组码。</p><button className="paper" onClick={()=>go('cards')}>查看收藏</button></>}
      </div></div>}
    {tab==='pick'&&<div className="al-pick"><h1>{main?'选择盟国':'选择主国'}</h1>
      <p>{main?nations[main]+' · 盟国卡牌上限为 12 张':'主国决定总部，卡组共 40 张，含 1 张总部。'}</p>
      <div>{(main?all:major).filter(n=>n!==main).map(n=><button key={n} onClick={()=>main?start({main,ally:n,cards:{},title:nations[main]+'卡组'}):setMain(n)}>{badge(n)}{nations[n]}</button>)}</div>
    </div>}
    {tab==='emotes'&&<div className="al-body al-green">
      <div className="al-emotes"><div className="al-heading"><h2>表情</h2>适用于所有{nations[nation]}卡组 · 仅本机预览</div>
        <div className="al-pairs">{labels.map((t,i)=><div key={t}><label>{t}<select aria-label={t} disabled={busy||!options?.[i]?.length} value={slots[i]} onChange={e=>{
          const next=slots.slice();next[i]=e.target.value
          saveSlots(next,next[i])
        }}><option value="">{options?.[i]?.length?'不装备':'未确认持有'}</option>{options?.[i]?.map(v=><option key={v}>{v}</option>)}</select></label>
          {slots[i]&&<button onClick={()=>say(slots[i])}>预览</button>}</div>)}</div>
        {speech&&<div className="al-speech">{speech}</div>}</div>
      <div className="al-rail al-selection"><select aria-label="表情主国" value={nation} onChange={e=>chooseNation(Number(e.target.value))}>{major.map(n=><option key={n} value={n}>{nations[n]}卡组</option>)}</select>
        {cover(nation)}<img className="al-envelope" alt="" src={pic('emote')}/>
        {data.unavailable?<p>{source}</p>:sync&&gameSlots?<><p>已持有 {sync.emotes} 种表情。此处更改只保存在本机。</p>
          <button disabled={busy||gameSlots.every((v,i)=>v===slots[i])} onClick={()=>saveSlots(gameSlots)}>还原为上次同步的装备</button></>:
          <><p>只显示表情页中已核实的台词。读取时请使用同一账号的截图。</p>
          <button disabled={busy} onClick={()=>chooseFile('emotes')}>读取表情截图</button></>}
        <button className="paper" onClick={()=>go('decks')}>完成</button></div>
    </div>}
    {dialog==='overview'&&overlay('收藏总览',<Overview cards={cards} inventory={inv} sync={sync}/>)}
    {dialog==='detail'&&focused&&overlay(focused.name,<div className="al-detail"><Face c={focused}/><div><h3>{nations[focused.nation]} · {rarities[focused.limit]}</h3><p>{packs[focused.pack]} · {focused.reserve?'预备':'现役'}</p>
      <p>{focused.text}</p><p>普通版 {inv[focused.code]?.[0]??(sync?0:'未记录')}　金卡 {inv[focused.code]?.[1]??(sync?0:'未记录')}</p><p>最多携带 {focused.limit} 张</p></div></div>)}
    {dialog==='preview'&&proof&&overlay('核对截图记录',<>
      <p>请核对同一账号的截图，取消勾选有误的项目。只合并勾选项，未识别的记录保持原样。截图仅在本机识别。</p>
      {proof.cards&&Object.entries(proof.cards).map(([k,q])=><label className="al-proof" key={k}>{check(k)}{data.cards[k].name}<span>普通版 {q[0]??'—'}　金卡 {q[1]??'—'}</span></label>)}
      {proof.slots&&<><h3>{nations[proof.nation!]}卡组</h3>{proof.slots.map((s,i)=><label key={i} className="al-proof">{s&&check(String(i))}{labels[i]}<span>{s||'未识别'}</span></label>)}</>}
      <button className="paper" disabled={busy||skip.length===(proof.cards?Object.keys(proof.cards).length:proof.slots?.filter(Boolean).length)} onClick={accept}>确认记录</button></>)}
    {dialog==='history'&&overlay('版本记录',<>{history.map(d=><details key={d.version}><summary>版本 {d.version}　{d.title}　{d.saved}</summary>{rows(d)}</details>)}</>)}
    {dialog==='import'&&overlay('导入卡组码',<>
      <textarea aria-label="卡组码" rows={4} placeholder="粘贴游戏导出的卡组文本或 %% 开头的代码" value={code} onChange={e=>{input(e.target.value);parse(undefined)}}/>
      {decoded?<><input aria-label="导入名称" maxLength={40} value={title} onChange={e=>name(e.target.value)}/>
        <p>{nations[decoded.main]} / {nations[decoded.ally]} · 含总部 40 张</p>
        {!!missing(decoded)&&<p className="al-warning">缺 {missing(decoded)} 张或未确认持有。只可保存记录，不可使用。移除缺卡后无法加回。</p>}
        <button className="paper" disabled={!title.trim()||busy} onClick={()=>save(true)}>保存导入记录</button><div className="al-list">{rows(decoded)}</div></>:
        <button className="paper" disabled={!code.trim()||busy} onClick={()=>run<List>('decode',{code},d=>{parse(d);name(nations[d.main]+' / '+nations[d.ally])})}>检查卡组</button>}</>)}
    {dialog==='copy'&&overlay('复制卡组码',<textarea readOnly onFocus={e=>e.target.select()} value={code}/>)}
    {dialog==='exit'&&overlay('离开编辑',<><button className="paper" disabled={!draft?.title.trim()||busy} onClick={()=>save()}>保存卡组</button><button onClick={()=>{show('');go('decks');edit(undefined)}}>放弃本次编辑</button></>)}
    {(busy||error||message)&&<button role="status" className="al-status" onClick={()=>{fail('');tell('')}}>{busy?'正在核对本机数据…':error||message}</button>}
  </div>
}
