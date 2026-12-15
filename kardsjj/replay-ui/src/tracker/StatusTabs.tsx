import {availableArt,SlotImage} from './TableArt'
// Board symbols describe the current frame. Card database annotations such as
// VeteranOf or OnlySpawnable are not in-play effects.
const marks:Record<string,[string,string]>={
  fury:['奋战','M10 5H23L15 13H21L6 27L11 17H5Z'],
  guard:['警戒','M6 6H26V16Q26 23 16 27Q6 23 6 16Z'],
  pinned:['被压制','M6 10L10 6 16 12 22 6 26 10 20 16 26 22 22 26 16 20 10 26 6 22 12 16Z'],
  smokescreen:['烟幕','M9 23A5 5 0 0 1 8 13A8 8 0 0 1 23 12A6 6 0 0 1 23 24H9Z'],
  ambush:['伏击','M2 16Q16 0 30 16Q16 32 2 16ZM10 16A6 6 0 1 0 22 16A6 6 0 1 0 10 16ZM13 16A3 3 0 1 0 19 16A3 3 0 1 0 13 16Z'],
  shock:['冲击','M16 2L19 10 26 6 22 13 31 16 22 19 26 26 19 22 16 30 13 22 6 26 10 19 1 16 10 13 6 6 13 10Z'],
  mobilize:['动员','M5 15L16 3 27 15H20V26H12V15Z'],
  pincer:['钳击','M4 5H9V13L14 17V24L4 16ZM28 5H23V13L18 17V24L28 16Z'],
}
const armorPath='M5 5H27V16Q27 24 16 28Q5 24 5 16ZM9 9V16Q9 21 16 24Q23 21 23 16V9Z'
const effect:Record<string,string>={
  destruction:'亡计',guarded:'受保护',guardfromleft:'左侧警戒',guardfromright:'右侧警戒',
  immune:'免疫',more:'更多效果',passive:'被动效果',salvage:'回收',salvaged:'已回收',
  takecontrol:'控制权转移',trigger:'触发效果',timer:'计时',veteran:'老兵',
}
type Status = {tags:string[];effectType?:number;armor?:number}
export function boardMarks(tags:string[],effectType?:number,armor?:number){
  // Current instance values override printed keywords, including a cleared effect (0).
  const current=tags.map(t=>t.toLowerCase().replace(/^passive-?effect$/,'passive'))
    .filter(t=>effectType===undefined || (t!=='passive' && t!=='trigger'))
    .filter(t=>armor===undefined || !t.startsWith('heavyarmor'))
  if(armor===1 || armor===2 || armor===3)current.push('heavyarmor'+armor)
  if(effectType===9)current.push('passive')
  if(effectType===13)current.push('trigger')
  return [...new Set(current)]
    .filter(tag=>Object.hasOwn(marks,tag)||/^heavyarmor[123]$/.test(tag)||
      (Object.hasOwn(effect,tag)&&availableArt.has(tag))).slice(0,4)
}
export function StatusTabs({tags,effectType,armor}:Status){
  const list=boardMarks(tags,effectType,armor)
  if(!list.length)return null
  return <span className="tabsOnCard">{list.map(tag=>{
    const level=tag.match(/^heavyarmor([123])$/)?.[1]
    const [label,path]=level?['重甲',armorPath]:marks[tag]||[effect[tag],'']
    return <span key={tag} data-status={tag} role="img" aria-label={label+(level||'')}>
      <SlotImage slots={[tag]} cls="effectTexture" fallback={path&&<svg viewBox="0 0 32 32" aria-hidden>
      <path d={path} fillRule="evenodd"/>
      {level&&<text x="16" y="20" textAnchor="middle" fontSize="13" fontWeight="bold">{level}</text>}
    </svg>}/></span>
  })}</span>
}
