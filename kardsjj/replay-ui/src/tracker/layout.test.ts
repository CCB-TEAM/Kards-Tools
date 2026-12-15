/// <reference types="node" />
import {describe,it,expect} from 'vitest'
import {readFileSync} from 'node:fs'
import {convert,type Position,type Option,type Card} from './record'
import {deckRows,gap,line} from './layout'

describe('战场位置与记牌',()=>{
  const raw=JSON.parse(readFileSync('public/samples/controlled-runtime-deploy-move.kardsreplay','utf8'))
  const pack=convert(raw)
  const state=(n:number):Position=>{
    const frame=structuredClone(n?pack.events[n-1].state:pack.initial)
    const support=frame.cards.filter((c:Card)=>c.side==='my'&&c.zone==='support').length
    return {...frame,counts:{my:{support}}}
  }
  it('旧包总部保留在原阵线，分别向左向右插入并在前移后回中',()=>{
    const hq=(n:number)=>line(state(n),'my','support').findIndex(c=>c.hq)
    expect([0,1,2,3,4].map(hq)).toEqual([0,1,0,0,0])
    expect(line(state(1),'my','support').map(c=>c.card?.name||'HQ')).toEqual(['Ar 196','HQ'])
    expect(pack.events[6].target).toBe('hq')
  })
  it('同一单位序号也能区分总部左侧和右侧',()=>{
    expect(gap({type:'deploy',slot:1,beforeHq:true} as Option,1)).toBe(1)
    expect(gap({type:'deploy',slot:1} as Option,1)).toBe(2)
    expect(gap({type:'move',slot:1} as Option,1)).toBe(1)
  })
  it('合并同名牌并按实际位置或费用切换',()=>{
    const cards=['甲','乙','甲'].map((key,slot)=>({id:'i'+slot,side:'my',zone:'deck',slot,key,name:key,cost:key==='甲'?2:1}))
    const s={cards} as Position
    expect(deckRows(s,true).map(g=>g.positions)).toEqual([[1,3],[2]])
    expect(deckRows(s,false).map(g=>g.positions)).toEqual([[2],[1,3]])
  })
  it('未公开单位留在原位',()=>{
    const s=state(1)
    s.counts.my.support=2
    expect(line(s,'my','support').map(p=>p.hidden?'?':p.hq?'HQ':p.card?.name)).toEqual(['Ar 196','HQ','?'])
  })
})
