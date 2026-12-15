import type { NavTab } from './types'

const query = new URLSearchParams(location.search)
const tab = query.get('tab')
const allowed: NavTab[] = ['accounts','afk','history','plans','scripts','codes','current','backups','settings']
export const initialTab:NavTab = allowed.find(key=>key===tab) || 'accounts'
const mode = document.querySelector<HTMLMetaElement>('meta[name=backend]')?.content
export const demo = mode==='demo'
export const external = mode==='external'
export const hasPaired = demo || mode==='paired' || external
const token = document.querySelector<HTMLMetaElement>('meta[name=tracker]')!.content
export const source = query.get('source')==='paired' ? 'paired' : 'service'
export const policies=source==='paired'&&(mode==='paired'||demo)
export const queues={ranked:'排位',casual:'随机（休闲）',classic:'经典',code:'战斗代码'}
export type DeckChoice={key:string;name:string;ally:string;reserve:number;issue:string}
export async function readDecks(account:string,faction:string,signal:AbortSignal):Promise<DeckChoice[]>{
  if(!policies)throw new Error('选卡组需要独立后台')
  const r=await fetch('/record',{method:'POST',headers:{'Content-Type':'application/json','X-Tracker':token},
    body:JSON.stringify({op:'admin-decks',account,faction,source}),signal,cache:'no-store'})
  const data=await r.json()
  if(!r.ok||!Array.isArray(data.decks))throw new Error(data.error||'未取得卡组')
  return data.decks
}
let pending=0

export function changeSource(value:string, active:NavTab){
  if(pending){window.alert('操作正在提交，请等待结果后切换。');return}
  if(value==='paired'&&!hasPaired){
    window.alert('请使用 Start-KardsJJ-Admin.cmd 打开含独立后台的版本。')
    return
  }
  // Reload completely. An old selection, dialog or a late response cannot move between sources.
  location.replace('/console/?source='+value+'&tab='+(active==='current'?'accounts':active))
}

export function tracker(page:string,tab:NavTab){
  return '/?from='+source+'&tab='+tab+'#'+page
}

export async function watchSeat(account:string){
  const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(account))
  const seat=Array.from(new Uint8Array(bytes,0,8),n=>n.toString(16).padStart(2,'0')).join('')
  location.assign('/?from='+source+'&tab=afk&seat='+seat+'#watch')
}

export async function backend(url:string,init:RequestInit){
  const method=init.method||'GET'
  const mutation=method!=='GET'
  if (!demo && mutation && url.startsWith('/api/afk/')){
    const label = source==='paired'?'独立后台':'原版后台'
    if (url.endsWith('/start') || url.endsWith('/batch-start')){
      const data=JSON.parse(String(init.body||'{}'))
      const p=data.jj
      const scope=p?.resume?'恢复剩余任务':p?.mode==='games'?'限定 '+p.limit+' 局':p?.mode==='minutes'?'限定 '+p.limit+' 分钟':p?.mode==='continuous'?'连续托管，结算后自动续排':'单局后停止'
      if(!policies||!p)throw new Error('请在新版独立后台选择卡组和对战模式')
      const queue=queues[p.queue as keyof typeof queues]
      if(!queue)throw new Error('请选择对战模式')
      const msg=queue+' · '+(p.queue==='code'?'只用输入的战斗代码。':'抽中预备卡组自动转经典。')+
        '仅使用勾选卡组。'+scope+'。模式尚未经过官服实测。'
      const total=Array.isArray(data.accountIds)?data.accountIds.length:1
      if(!window.confirm(label+' · '+msg+'确认启动所选 '+total+' 个账号？')) throw new Error('已取消启动')
    }
    if (/\/(stop|batch-stop|stop-all)$/.test(url) && !window.confirm(label+' · 停止可能导致投降。确认停止？')) throw new Error('已取消停止')
  }
  if(mutation) pending++
  try{
    return await fetch('/record',{method:'POST',headers:{'Content-Type':'application/json','X-Tracker':token},
      body:JSON.stringify({op:'admin',source,url,method,body:init.body}),signal:init.signal,cache:'no-store'})
  }finally{
    if(mutation) pending--
  }
}

export async function changePolicy(account:string,revision:string,action:string,after?:string){
  if(!policies)throw new Error('此来源不支持托管策略')
  pending++
  try{
    const r=await fetch('/record',{method:'POST',headers:{'Content-Type':'application/json','X-Tracker':token},
      body:JSON.stringify({op:'admin-policy',source,account,revision,action,after}),cache:'no-store'})
    if(!r.ok)throw new Error((await r.json()).error||'请重新核对托管状态')
  }finally{pending--}
}

export async function previewImport(passphrase:string,bundle:string,merge:boolean){
  if(!policies||demo)throw new Error('请在独立后台中预览迁移')
  pending++
  try{
    const r=await fetch('/record',{method:'POST',headers:{'Content-Type':'application/json','X-Tracker':token},
      body:JSON.stringify({op:'admin-migration-preview',source,passphrase,bundle,merge}),cache:'no-store'})
    const state=await r.json()
    if(!r.ok)throw new Error(state.error||'无法预览导入')
    return state as {ticket:string;total:number;added:number;updated:number;removed:number;conflicts:string[];leaving:string[]}
  }finally{pending--}
}
