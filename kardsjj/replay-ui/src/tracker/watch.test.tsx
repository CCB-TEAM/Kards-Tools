import {describe,expect,it} from 'vitest'
import {renderToStaticMarkup} from 'react-dom/server'
import {Battlefield} from './Battlefield'
import {availableArt} from './TableArt'
import {replayPage,updateWatch} from './Watch'
import {historySteps} from './History'
import {line} from './layout'
import type {Position,Row} from './record'

const player={nation:'德国',name:'测试',hq:9,credits:2,limit:7,hqSlot:1}
const state:Position={turn:7,my:player,enemy:player,winner:null,active:'enemy',cards:[],
  counts:{my:{support:1,hand:0},enemy:{hand:3,support:1}}}
const rows:Row[]=[{eventId:111,turn:7,side:'enemy',action:'move',changes:[],label:'移动',ids:[]}]
const data={selected:'a',seats:[],match:12,board:{id:'12',revision:111,elapsed:100,state,rows}}
describe('实时观战',()=>{
  it('缺帧回放可以按真实行动编号前后跳转，始终保持只读',()=>{
    const next={...data.board,revision:114,rows:[{...rows[0],eventId:114}]}
    const replay={frames:[data.board,next],gaps:true,result:'战败'}
    const last=replayPage(replay,1),first=replayPage(replay,0)
    expect(last.table?.cursor).toBe(114)
    expect(first.table?.cursor).toBe(111)
    expect(first.table?.rows.map(r=>r.eventId)).toEqual([111,114])
    expect(first.table?.options).toBeUndefined()
    expect(last.live).toBe(false)
    expect(last.result).toBe('战败')
  })
  it('同一帧可切换接管和交还，已存快照不继承操作',()=>{
    const end={type:'end' as const,card:'',cost:0,label:'结束回合'}
    const control={mode:'manual' as const,ticket:'1',ownership:'test',options:[end],pending:false,error:''}
    const manual=updateWatch(updateWatch({},data),{...data,control})
    expect(manual.table?.options).toEqual([end])
    const ai=updateWatch(manual,{...data,control:{...control,ticket:'2',mode:'ai',options:[]}})
    expect(ai.table?.options).toEqual([])
    const saved=updateWatch(manual,{...data,board:undefined,archive:data.board,control})
    expect(saved.table?.options).toBeUndefined()
    expect(saved.live).toBe(false)
  })
  it('中立部队在地面单位位置显示本机导出的步兵图标',()=>{
    const v=updateWatch({},data).table!
    v.state={...v.state,front:'enemy',counts:{...state.counts,enemy:{...state.counts.enemy,front:1}},
      cards:[{id:'72',role:'ground',zone:'front',owner:'enemy',side:'enemy',
      slot:0,key:'card_unit_neutral_force',kind:'unit',name:'中立部队',cost:0,op:1,attack:3,defense:3,
      moves:0,attacks:0,tags:[],known:true,armed:false}]}
    const previous=availableArt.has('infantry')
    availableArt.add('infantry')
    try{
      const html=renderToStaticMarkup(<Battlefield v={v} pick={()=>{}} play={()=>{}} freeze={()=>{}}
        message={()=>{}} pile={()=>{}} turn={{label:'敌方',hint:'等待'}}/>)
      expect(html).toContain('data-art="infantry"')
      expect(html).not.toContain('<span>步</span>')
    }finally{if(!previous)availableArt.delete('infantry')}
  })
  it('受控席位刷新时拒绝过期帧，同一动作不反复播放动画',()=>{
    const live=updateWatch({},data)
    expect(updateWatch(live,data).table).toBe(live.table)
    const newer=updateWatch(live,{...data,board:{...data.board,revision:112}})
    expect(newer.table?.cursor).toBe(112)
    expect(updateWatch(newer,data).table?.cursor).toBe(112)
    expect(updateWatch(newer,{selected:'a',match:13,seats:[]}).table).toBeUndefined()
    expect(updateWatch(newer,{selected:'b',match:null,seats:[]}).table).toBeUndefined()
  })
  it('对局停止保留最后快照，结算和导入不会显示为实时',()=>{
    const live=updateWatch({},data)
    const stopped=updateWatch(live,{selected:'a',match:null,seats:[],result:'战败'})
    expect(stopped.table).toBe(live.table)
    expect(stopped.live).toBe(false)
    expect(stopped.result).toBe('战败')
    const saved=updateWatch({},{selected:'',match:null,seats:[],archive:data.board})
    expect(saved.live).toBe(false)
    expect(saved.table?.mode).toBe('public')
    expect(historySteps(saved.table!.rows)[0].step).toBe(111)
  })
  it('未公开信息保留牌背和总部位置，观战不提供结束回合',()=>{
    const v=updateWatch({},data).table!
    expect(line(v.state,'enemy','hand').filter(p=>p.hidden)).toHaveLength(3)
    expect(line(v.state,'enemy','support')[1].hq).toBe(true)
    const render=(turn:{label:string;hint:string;run?:()=>void})=>renderToStaticMarkup(
      <Battlefield v={v} pick={()=>{}} play={()=>{}} freeze={()=>{}} message={()=>{}} pile={()=>{}} turn={turn}/>)
    const html=render({label:'敌方',hint:'等待'})
    expect(html).toContain('disabled="" title="等待"')
    expect(html).not.toContain('结束回合')
    expect(render({label:'结束回合',hint:'交给对方',run:()=>{}})).toContain('aria-label="结束回合"')
  })
})
