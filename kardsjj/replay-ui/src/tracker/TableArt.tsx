import {createContext,useContext,useState,type ReactNode} from 'react'
import type {Side} from './record'

export const availableArt = new Set(
  (typeof document==='undefined' ? '' : document.querySelector('meta[name="table-art"]')?.getAttribute('content')||'')
    .split(',').filter(k=>/^[a-z0-9-]+$/.test(k))
)
const nations:Record<string,string>={'英国':'uk','德国':'de','美国':'us','日本':'jp','苏联':'su','法国':'fr'}
export function nationId(name:string){return Object.hasOwn(nations,name)?nations[name]:''}
const choices={
  board:{board:'经典木桌','board-wood':'旧木桌'},
  hq:{city:'城市与国徽',crete:'克里特岛',bunker:'地堡','fortress-darwin':'达尔文要塞',
      'iwo-jima':'硫磺岛',reykjavik:'雷克雅未克','supply-train':'补给列车',flotilla:'舰队'},
  back:{nation:'按阵营',regiment:'按部队',common:'战火号召'},
}
export type Theme=Record<keyof typeof choices,string>
export const defaults:Theme={board:'board',hq:'city',back:'nation'}
export const Appearance=createContext<Theme>(defaults)
// Serve only names advertised by the loopback server. Never build a URL from record text.
export function SlotImage({slots,cls,fallback=null}:{slots:string[];cls:string;fallback?:ReactNode}){
  const [failed,fail]=useState<string[]>([])
  const slot=slots.find(s=>availableArt.has(s)&&!failed.includes(s))
  return slot?<img key={slot} className={cls} data-art={slot} src={'/table-art/'+slot} alt=""
    draggable={false} onError={()=>fail(prev=>[...prev,slot])}/>:<>{fallback}</>
}
export function backKeys(theme:string,side:Side,nation:string){
  const id=nationId(nation)
  return ['back-'+side,...(theme==='common'?['back']:theme==='regiment'?['back-regiment-'+id]:[]),'back-'+id,'back']
}
export function CardBack({nation,side,stack=false}:{nation:string;side:Side;stack?:boolean}){
  const theme=useContext(Appearance)
  return <SlotImage slots={backKeys(theme.back,side,nation)} cls="backTexture"
    fallback={stack?<i aria-hidden>✦</i>:<span className="backMark">✦</span>}/>
}
export function TableSettings({save}:{save:(next:Theme)=>void}){
  const [theme,update]=useState(useContext(Appearance))
  const labels={board:'战场桌面',hq:'总部',back:'卡背'}
  return <section className="artSettings">
    {(Object.keys(labels) as (keyof Theme)[]).map(k=><fieldset key={k}>
      <legend>{labels[k]}</legend>
      <div className={'samples-'+k}>{Object.entries(choices[k]).map(([id,name])=>{
        const present=k==='board'?availableArt.has(id):k==='hq'?id==='city'||availableArt.has('hq-'+id+'-uk'):
          id==='common'?availableArt.has('back'):id==='nation'||availableArt.has('back-regiment-uk')
        const sample=k==='back'?backKeys(id,'my','英国'):k==='hq'?[id==='city'?'hq-paper':'hq-'+id+'-uk']:[id]
        return present&&<button key={id} aria-pressed={id===theme[k]} onClick={()=>update({...theme,[k]:id})}>
          {id==='city'?<span className="swatch sampleCity" aria-hidden>
            <SlotImage slots={sample} cls="mapTexture"/>
            <SlotImage slots={['emblem-uk']} cls="hqCrest"/>
            <b>伦敦</b>
          </span>:<SlotImage slots={sample} cls="swatch"/>}
          {name}
        </button>
      })}</div>
    </fieldset>)}
    <small>仅改变本机显示。主题图取自本地图片，城市模式使用地图和阵营徽记组合。缺少相应图片时自动回退。</small>
    <footer><button onClick={()=>update(defaults)}>恢复默认</button><button className="gold" onClick={()=>save(theme)}>完成</button></footer>
  </section>
}
