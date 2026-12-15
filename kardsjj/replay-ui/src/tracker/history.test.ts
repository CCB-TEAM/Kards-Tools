import {describe,it,expect} from 'vitest'
import {historySteps} from './History'
import {boardMarks} from './StatusTabs'
import type {Row} from './record'

const row=(turn:number,side:'my'|'enemy',action:string):Row=>({
  turn,side,action,label:action,changes:[],ids:[]
})

describe('战斗记录与状态图标',()=>{
  it('回合开始和结束只用于分组，点击仍对应原回放步号',()=>{
    const rows=[row(7,'enemy','turn'),row(7,'enemy','deploy'),row(7,'enemy','move'),
      row(7,'my','counter'),row(7,'enemy','end'),row(8,'my','turn'),row(8,'my','attack')]
    expect(historySteps(rows).map(e=>[e.step,e.newTurn,e.newSide])).toEqual([
      [2,true,true],[3,false,false],[4,false,true],[7,true,true]])
  })
  it('不把未公开的将来步骤放进历史列表',()=>{
    const hidden:Row={turn:null,side:null,label:'尚未播放',ids:[],changes:[]}
    expect(historySteps([row(2,'my','attack'),hidden]).map(e=>e.step)).toEqual([1])
  })
  it('混合大小写的状态不会重复或挤出图标，忽略内部卡表标记',()=>{
    expect(boardMarks(['OnlySpawnable','Fury','fury','Guard','VeteranOf:x','heavyArmor2'])).toEqual(['fury','guard','heavyarmor2'])
    expect(boardMarks(['BecomesVeteran:x','unknown'])).toEqual([])
  })
})
