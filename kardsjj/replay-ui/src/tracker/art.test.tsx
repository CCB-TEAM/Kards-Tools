import {describe,it,expect,afterEach} from 'vitest'
import {renderToStaticMarkup} from 'react-dom/server'
import {Appearance,CardBack,availableArt,defaults} from './TableArt'
import {HeadquartersFace} from './Battlefield'
import {boardMarks,StatusTabs} from './StatusTabs'

describe('本地战场图片',()=>{
  afterEach(()=>availableArt.clear())
  it('部署、闪击和无等级重甲没有独立图标',()=>{
    const tags=['Deployment','Blitz','HeavyArmor','heavyarmor0','heavyarmor4']
    for(const t of tags)availableArt.add(t.toLowerCase())
    expect(renderToStaticMarkup(<StatusTabs tags={tags}/>)).toBe('')
  })
  it('十字和齿轮按实例效果显示，保留同一张卡上的其他能力',()=>{
    for(const k of ['passive','trigger'])availableArt.add(k)
    expect(boardMarks(['Deployment'],0)).toEqual([])
    expect(boardMarks(['Deployment','Blitz'],9)).toEqual(['passive'])
    expect(boardMarks(['Fury'],13)).toEqual(['fury','trigger'])
    expect(boardMarks(['PassiveEffect','Trigger'],0)).toEqual([])
    expect(boardMarks(['PassiveEffect','passive'])).toEqual(['passive'])
    for(const [type,slot] of [[9,'passive'],[13,'trigger']] as const){
      expect(renderToStaticMarkup(<StatusTabs tags={[]} effectType={type}/>)).toContain('/table-art/'+slot)
    }
  })
  it('只显示当前重甲等级 1、2 或 3',()=>{
    for(const level of [0,1,2,3,4]){
      const list=boardMarks(['HeavyArmor','heavyarmor2'],0,level)
      expect(list).toEqual(level>=1&&level<=3?['heavyarmor'+level]:[])
    }
  })
  it('可用时显示提供的状态图，缺失时仍显示内置标记',()=>{
    availableArt.add('guard')
    availableArt.add('heavyarmor2')
    const html=renderToStaticMarkup(<StatusTabs tags={['Guard','heavyArmor2','fury','OnlySpawnable']}/>)
    expect(html).toContain('/table-art/guard')
    expect(html).toContain('/table-art/heavyarmor2')
    expect(html).toContain('<svg')
    expect(html).not.toContain('OnlySpawnable')
  })
  it('按阵营选择卡背，未知国家仅使用通用卡背',()=>{
    for(const k of ['back','back-uk','back-de'])availableArt.add(k)
    const render=(nation:string)=>renderToStaticMarkup(<CardBack nation={nation} side="enemy"/>)
    expect(render('德国')).toContain('data-art="back-de"')
    expect(render('英国')).toContain('data-art="back-uk"')
    expect(render('../')).toContain('data-art="back"')
    availableArt.add('back-enemy')
    expect(render('英国')).toContain('data-art="back-enemy"')
  })
  it('主题匹配时使用整张总部，缺少时显示城市，保留当前防御数字',()=>{
    availableArt.add('hq-crete-uk')
    const render=(nation:string)=>renderToStaticMarkup(<Appearance.Provider value={{...defaults,hq:'crete'}}>
      <HeadquartersFace nation={nation} hq={14}/>
    </Appearance.Provider>)
    expect(render('英国')).toContain('data-art="hq-crete-uk"')
    expect(render('英国')).toContain('<strong>14</strong>')
    expect(render('德国')).toContain('柏林')
    expect(render('德国')).not.toContain('/table-art/')
  })
})
