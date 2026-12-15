"""Rebuild the original 2.0 web client with the KardsJJ entry points. Never copy upstream battle art."""
import ast
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from urllib.request import urlopen

HERE=Path(__file__).resolve().parent
PIN="5d47571cb8055ec32ba1a6d43094b5a59a369c45"
BASE=HERE.parents[1]/"data/kardstool-local"
ORIGINAL=BASE/("web-"+PIN[:7])
WEB=ORIGINAL/"web"
WORK=WEB/"jj"
OUT=HERE/"dist"
BACKEND=BASE/"console-v2/kards_tools"

def sources():
    manifest=json.loads((HERE/"upstream.json").read_text("utf8"))
    for name,sha in manifest.items():
        path=ORIGINAL/name
        if not path.exists():
            with urlopen("https://raw.githubusercontent.com/CCB-TEAM/Kards-Tools/"+PIN+"/"+name,timeout=30) as response:
                data=response.read()
        else:
            data=path.read_bytes()
        if hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()!=sha:
            raise ValueError("原版文件与固定版本不符 "+name)
        if not path.exists():
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(data)

def routes():
    result=[]
    for file in ("app","routes","console"):
        tree=ast.parse((BACKEND/(file+".py")).read_text("utf8"))
        prefix=next((ast.literal_eval(k.value) for x in ast.walk(tree) if isinstance(x,ast.Call)
                     and getattr(x.func,"id","")=="APIRouter" for k in x.keywords if k.arg=="prefix"),"")
        for fn in ast.walk(tree):
            if isinstance(fn,(ast.FunctionDef,ast.AsyncFunctionDef)):
                for dec in fn.decorator_list:
                    if isinstance(dec,ast.Call) and getattr(dec.func,"attr","") in ("get","post","patch","delete"):
                        url=prefix+ast.literal_eval(dec.args[0])
                        if url.startswith("/api/"):
                            result.append([dec.func.attr.upper(),url])
    return result

def edit(name,old,new,count=1):
    path=WORK/"src"/name
    src=path.read_text("utf8")
    if src.count(old)!=count:
        raise ValueError("请检查原版文件 "+name+" "+old[:62])
    path.write_text(src.replace(old,new),encoding="utf8")

def prepare():
    sources()
    if not (WEB/"node_modules/.bin/tsc.cmd").is_file():
        subprocess.run(["npm.cmd","ci","--ignore-scripts","--no-fund","--no-audit"],cwd=WEB,check=True)
    shutil.copytree(WEB/"src",WORK/"src",dirs_exist_ok=True)
    for file in ("index.html","tsconfig.json","vite.config.ts"):
        shutil.copyfile(WEB/file,WORK/file)
    for name in ("Integration.tsx","bridge.ts","integration.css","Policy.tsx","MatchSetup.tsx"):
        shutil.copyfile(HERE/name,WORK/"src"/name)
    index=WORK/"index.html"
    index.write_text(index.read_text("utf8").replace("<head>",'<head>\n    <meta name="tracker" content="__SESSION_KEY__">\n    <meta name="backend" content="__BACKEND__">'),encoding="utf8")
    edit("api.ts","import type {","import { backend } from './bridge'\nimport type {")
    edit("api.ts","await fetch(url, {","await backend(url, {")
    edit("App.tsx","import { CurrentAccountView }","import { Integration } from './Integration'\nimport { initialTab } from './bridge'\nimport { CurrentAccountView }")
    edit("App.tsx","useState<NavTab>('accounts')","useState<NavTab>(initialTab)")
    edit("App.tsx","{desk.error &&",'<Integration tab={activeTab} overview={overviewLoading?null:overview} />\n          {desk.error &&')
    edit("App.tsx","const res = await api.getCurrentOverview(forceRefresh)","setOverview(null)\n      const res = await api.getCurrentOverview(forceRefresh)")
    edit("types.ts","export interface CurrentOverview {","export interface CurrentOverview {\n  jjBook?: string")
    edit("App.tsx",".getServerConfig()",".getVersion()")
    edit("api.ts","  getStatus:","  getVersion: () => request<{version:string}>('/api/version'),\n  getStatus:")
    edit("components/Sidebar.tsx","API 在线","后台在线")
    edit("components/Sidebar.tsx","API 不可达","后台未连接")
    edit("App.tsx","已启动人机挂机","已启动挂机")
    edit("components/SettingsView.tsx","人机挂机设置","挂机设置")
    edit("components/SettingsView.tsx","留空则不发送 X-Api-Key 请求头","留空沿用现有设置，已保存的密钥不回显")
    dashboard="components/AfkDashboardView.tsx"
    edit(dashboard,"暂无已完成的人机对局记录","暂无已完成的对局记录")
    edit(dashboard,"多账号对局状态、随机卡组、国家等级 XP 进度与实时日志监控","多账号对局状态、出战卡组、国家等级 XP 进度与实时日志监控")
    edit(dashboard,"import { BattleViewer } from './BattleViewer'","import { watchSeat } from '../bridge'")
    edit(dashboard,"  const [watch, setWatch] = useState('')","")
    edit(dashboard,"{watch && <BattleViewer initial={watch} workers={dashboard.workers} close={() => setWatch('')} />}","")
    edit(dashboard,"setWatch(w.accountId)","watchSeat(w.accountId)",2)
    edit("types.ts","export interface AfkMatchRecord {",'''export interface AfkMatchRecord {
  jjReplay?: {key:string; count:number; gaps:boolean}
  jjManual?: boolean''')
    edit(dashboard,"import { watchSeat }","import { watchSeat, policies, queues }")
    edit("types.ts","  jjManual?: boolean","  jjManual?: boolean\n  jjQueue?: keyof typeof import('./bridge').queues\n  jjConfirmedQueue?: keyof typeof import('./bridge').queues")
    edit(dashboard,'text-right">日志</th>','text-right">回放与日志</th>')
    mid="{m.matchId ? `#${m.matchId}` : '—'}"
    edit(dashboard,mid,mid+"{typeof m.jjManual==='boolean'&&<small> · {m.jjManual?'手动':'AI'}</small>}{m.jjQueue&&<small> · {m.jjConfirmedQueue?'确认'+queues[m.jjConfirmedQueue]:'请求'+queues[m.jjQueue]}</small>}")
    edit(dashboard,'                        {m.logFile ? (','''                        {policies&&m.jjReplay ? (
                          <a href={'/?from=paired&replay='+encodeURIComponent(m.jjReplay.key)+'#watch'}
                             className="kt-btn-secondary inline-flex items-center gap-1 px-2 py-0.5 text-[11px] mr-2">
                            <Play size={12}/>公开回放 · {m.jjReplay.count} 帧{m.jjReplay.gaps?' · 缺帧':''}
                          </a>
                        ):<small className="mr-2">无回放帧</small>}
                        {m.logFile ? (''')

    policy_controls()
    migration_controls()

def migration_controls():
    name="components/BackupsMigrationView.tsx"
    edit(name,"import { api } from '../api'","import { api } from '../api'\nimport { policies,source,previewImport } from '../bridge'")
    edit(name,"管理本机注册表历史快照，或使用独立迁移密码加密导出/导入账号库（不依赖本机 DPAPI）。",
         "加密包包含账号和设置，导入只应用账号。分组、计划、兑换记录、托管进度和回放不会迁移。")
    edit(name,"确认导入","{policies?'预览导入':'核对导入范围'}")
    edit(name,"      const res = await api.importVault(importPass, importBundle, mergeMode)",r'''      let ticket:string|undefined
      const target=source==='paired'?'独立后台':'原版后台'
      let message='当前进程不提供逐账号预览。'
      if(policies){
        const state=await previewImport(importPass,importBundle,mergeMode)
        ticket=state.ticket
        message='文件内 '+state.total+' 个账号，新增 '+state.added+' 个，同设备 '+state.updated+' 个，移出 '+state.removed+' 个。'
        if(state.updated)message+='\n同设备资料将更新（最多列出 6 个）　'+state.conflicts.join('、')
        if(state.removed)message+='\n将从本地移出（最多列出 6 个）　'+state.leaving.join('、')
      }
      message+='\n仅导入账号。设置、分组、计划、兑换记录、托管进度及回放不会随包导入。'
      if(!mergeMode)message+='\n覆盖会替换目标账号库，建议先导出备份。'
      if(!await ask(target+' · '+(mergeMode?'合并账号':'覆盖账号库'),message,mergeMode?'确认合并':'确认覆盖'))return
      const res = await api.importVault(importPass, importBundle, mergeMode,ticket)''')
    edit("api.ts","bundle: string, merge = true)","bundle: string, merge = true,jjTicket?:string)")
    edit("api.ts","{ passphrase, bundle, merge }","{ passphrase, bundle, merge,jjTicket }")

def policy_controls():
    edit("types.ts","export interface AfkDashboard {","export interface AfkDashboard {\n  jj?: import('./Policy').Jobs")
    edit("api.ts","minutes=0, finishMatch=true)","minutes=0, finishMatch=true, jj?:import('./Policy').Plan)",2)
    edit("api.ts","faction, minutes, finishMatch })","faction, minutes, finishMatch, jj })",2)
    edit("App.tsx","import { Integration }","import { Assignments, type Plan } from './Policy'\nimport { Integration }")
    edit("App.tsx","{desk.error &&","{activeTab==='afk'&&<Assignments jobs={afkDashboard.jj} accounts={accounts} refresh={async()=>setAfkDashboard(await api.getAfkDashboard())}/>}\n          {desk.error &&")
    edit("App.tsx","            finishMatch: boolean,","            finishMatch: boolean,\n            jj?: Plan,",2)
    edit("App.tsx","faction, minutes, finishMatch)","faction, minutes, finishMatch, jj)",2)
    edit("App.tsx","  const [batchAfkOpen,","  const [skipped,showSkipped]=useState<Array<{accountId:string;error:string}>>([])\n  const [batchAfkOpen,")
    edit("App.tsx","{desk.error &&",'''{(activeTab==='afk'||activeTab==='accounts')&&skipped.length>0&&<section className="jj-progress" role="alert">
            <div className="jj-heading"><b>未启动的账号 · {skipped.length}</b><button onClick={()=>showSkipped([])}>关闭</button></div>
            <div className="jj-rows">{skipped.map(x=><p key={x.accountId}>{accounts.find(a=>a.id===x.accountId)?.alias||'已失效账号'} · {x.error}</p>)}</div>
          </section>}
          {desk.error &&''')
    edit("App.tsx","            if (res.errors.length)\n              toast.warning(","            showSkipped(res.errors)\n            if (res.errors.length)\n              toast.warning(")
    edit("App.tsx","toast.success(`已批量启动","if(res.count)toast.success(`已批量启动")
    edit("App.tsx","if (afkDashboard.runningCount === 0) return","if (afkDashboard.runningCount === 0 && activeTab!=='afk') return")
    edit("App.tsx","}, [afkDashboard.runningCount])","}, [afkDashboard.runningCount,activeTab])")
    edit("components/AfkDashboardView.tsx","!runningIds.has(a.id)","!runningIds.has(a.id) && dashboard.jj?.[a.id]?.status!=='paused'")
    dashboard="components/AfkDashboardView.tsx"
    edit(dashboard,"<StatusBadge status={w.status} />","{dashboard.jj?.[w.accountId]?.status==='paused'?<span className=\"jj-status paused\">已暂停</span>:<StatusBadge status={w.status} />}",2)
    edit(dashboard,"accountObj && (\n                          <button","accountObj && dashboard.jj?.[w.accountId]?.status!=='paused' && (\n                          <button",2)
    edit(dashboard,"{isRunning && <button type=\"button\" onClick={() => watchSeat","{isRunning && !!w.currentMatchId && <button type=\"button\" onClick={() => watchSeat",2)
    edit("App.tsx","&& !activeIds.has(a.id))","&& !activeIds.has(a.id) && afkDashboard.jj?.[a.id]?.status!=='paused')")
    for batch in (False,True):
        tag=("Batch" if batch else "")+"StartAfkModal"
        name="components/"+tag+".tsx"
        edit("App.tsx","<"+tag+"\n","<"+tag+" jobs={afkDashboard.jj}\n")
        edit(name,"import {TimeLimit,failure}",'''import { policies } from '../bridge'
import { Setup, defaults, preparePlan, ready, type Jobs, type Plan } from '../Policy'
import { MatchSetup } from '../MatchSetup'
import {failure}''')
        edit(name,"  onClose: () => void","  jobs?: Jobs\n  onClose: () => void")
        edit(name,"function "+tag+"({","function "+tag+"({ jobs,")
        edit(name,"finishMatch:boolean)","finishMatch:boolean,jj?:Plan)")
        edit(name,"  const [minutes,setMinutes]","  const [plan,setPlan]=useState(defaults)\n  const [minutes,setMinutes]")
        edit(name,"      setMinutes(0);setFinish(true)","      setMinutes(0);setFinish(true);setPlan(defaults())")
        edit(name,",minutes,finish)",",minutes,finish,preparePlan(plan,"+("ids" if batch else "[account.id]")+",jobs))")
        original='<TimeLimit minutes={minutes} finish={finish} onChange={(m,f)=>{setMinutes(m);setFinish(f)}}/>'
        accounts="idleAccounts.filter(a=>selectedIds.has(a.id))" if batch else "[account]"
        nation="faction" if batch else "selected"
        setter="setFaction" if batch else "setSelected"
        edit(name,"onClick={() => "+setter+"(n.id)}",
             "onClick={() => {if("+nation+"!==n.id){"+setter+"(n.id);setPlan({...plan,picks:{}})}}}")
        edit(name,original,
             "<MatchSetup key={"+(nation if batch else "account.id+selected")+"} batch={"+str(batch).lower()+"} faction={"+nation+"} accounts={"+accounts+"} plan={plan} setPlan={setPlan}/>\n"+
             "        {policies&&<Setup jobs={jobs} accounts={"+accounts+"} plan={plan} setPlan={setPlan}/>}")
        edit(name,"onClick={() => void handleSubmit()}\n"+("              " if batch else "            ")+
             "disabled={submitting"+(" || selectedIds.size === 0" if batch else "")+"}",
             "onClick={() => void handleSubmit()} disabled={submitting || !ready(plan,"+accounts+".map(a=>a.id))}")
        edit(name,"      onClose()\n    } catch","      setPlan(defaults())\n      onClose()\n    } catch")
        edit(name,"onClick={onClose}","onClick={()=>{setPlan(defaults());onClose()}}",2)
        edit(name,'border-t border-[var(--border-default)] px-5 py-3.5','jj-start-footer border-t border-[var(--border-default)] px-5 py-3.5')
        if batch:
            edit(name,'flex-1 min-h-24 space-y-1.5','shrink-0 max-h-36 min-h-24 space-y-1.5')
            edit(name,'flex max-h-[95dvh] overflow-y-auto w-full max-w-lg flex-col','max-h-[95dvh] overflow-y-auto w-full max-w-lg')
        else:
            edit(name,"选择挂机国家","选择挂机国家与卡组")
            edit(name,"将自动随机选用该国家主阵营卡组","选择主阵营后勾选出战卡组")
            edit(name,'className="space-y-2 p-5"','className="jj-nations"')
            edit(name,'max-w-md','max-w-lg')

def build():
    prepare()
    subprocess.run([str(WEB/"node_modules/.bin/tsc.cmd"),"--noEmit"],cwd=WORK,check=True)
    subprocess.run([str(WEB/"node_modules/.bin/vite.cmd"),"build","--base","/console/"],cwd=WORK,check=True)
    dest=WORK/"dist"
    (dest/"routes.json").write_text(json.dumps(routes()),encoding="utf8")
    shutil.copyfile(ORIGINAL/"LICENSE",dest/"LICENSE.txt")
    shutil.copytree(dest,OUT,dirs_exist_ok=True)

if __name__=="__main__":
    build()
