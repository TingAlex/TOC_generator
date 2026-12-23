import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import type { BlockSelection } from '../lib/libraryTypes'
import type { NormBox } from '../lib/chunkBoxGeometry'

export interface SourcePage {block:BlockSelection; n:number; printed:number}
export interface Part extends SourcePage {box?:NormBox}
export interface StudyItem {
  id:string; unitId?:string; answerUnitId?:string; title:string; kind:string; note:string; parts:Part[]; answers?:Part[]; updated:number
}
const prefix='tocgen.study.item.v1.'
export const kinds=['整页','知识讲解','例题','方法总结','练习','答案解析','其他']
function load(){
  const result:StudyItem[]=[]
  for(let i=0;i<localStorage.length;i++){
    const key=localStorage.key(i)
    if(!key?.startsWith(prefix))continue
    try{
      const item=JSON.parse(localStorage.getItem(key)!)
      if(item?.parts?.length && item.id===key.slice(prefix.length))result.push(item)
    }catch{ /* Keep unreadable records intact. */ }
  }
  return result.sort((a,b)=>b.updated-a.updated)
}
export function samePage(a:SourcePage,b:SourcePage){
  return a.block.book_key===b.block.book_key && a.block.block_uid===b.block.block_uid && a.n===b.n
}
export function useStudyItems(){
  const items=ref(load())
  const current=ref('')
  const active=computed(()=>items.value.find(i=>i.id===current.value))
  const editing=ref(false)
  const message=ref('')
  const error=ref('')
  const deleted=ref<StudyItem>()
  function reload(){items.value=load();if(!active.value)editing.value=false}
  function sync(e:StorageEvent){if(!e.key||e.key.startsWith(prefix))reload()}
  onMounted(()=>window.addEventListener('storage',sync))
  onUnmounted(()=>window.removeEventListener('storage',sync))
  function save(item:StudyItem){
    const key=prefix+item.id
    try{
      const old=localStorage.getItem(key)
      if(item.updated && (!old||JSON.parse(old).updated!==item.updated)){
        reload()
        error.value='另一窗口已更改此收藏，请检查后再操作。'
        return false
      }
      const saved={...item,updated:Math.max(Date.now(),item.updated+1)}
      localStorage.setItem(key,JSON.stringify(saved))
      items.value=[saved,...items.value.filter(i=>i.id!==item.id)]
      current.value=item.id
      error.value=''
      message.value='已保存'
      return true
    }catch{error.value='收藏未保存，请检查浏览器本地存储空间。';return false}
  }
  function create(p:SourcePage,box?:NormBox){
    const part={block:p.block,n:p.n,printed:p.printed,box}
    const existing=!box && items.value.find(i=>i.parts.length===1 && !i.parts[0].box && samePage(i.parts[0],part))
    if(existing){current.value=existing.id;message.value='已在收藏中';return true}
    return save({id:crypto.randomUUID(),updated:0,title:p.block.title,kind:box?'例题':'整页',note:'',parts:[part]})
  }
  function change(patch:Partial<Pick<StudyItem,'title'|'kind'|'note'|'parts'|'answers'>>){
    if(active.value)return save({...active.value,...patch})
    return false
  }
  function draw(p:SourcePage,box:NormBox,index=-1){
    const item=active.value
    if(!item)return create(p,box)
    if(item.parts[0].block.book_key!==p.block.book_key){
      error.value='补框限同一本教辅，请结束编辑再新建收藏。'
      return false
    }
    const parts=item.parts.slice()
    const part={block:p.block,n:p.n,printed:p.printed,box}
    if(index>=0)parts[index]=part
    else if(parts.length===1 && !parts[0].box && samePage(parts[0],p))parts[0]=part
    else parts.push(part)
    return change({parts})
  }
  function pair(title:string,parts:Part[],answers:Part[],unitId?:string,answerUnitId?:string){
    const same=(a:Part[],b:Part[])=>a.length===b.length&&a.every((part,i)=>
      samePage(part,b[i])&&part.printed===b[i].printed&&JSON.stringify(part.box)===JSON.stringify(b[i].box))
    const old=unitId&&items.value.find(r=>r.unitId===unitId&&r.answerUnitId===answerUnitId&&
      same(r.parts,parts)&&same(r.answers||[],answers))
    if(old){
      current.value=old.id
      error.value=''
      message.value='已定位到原收藏，保留笔记和分类'
      return true
    }
    return save({id:crypto.randomUUID(),updated:0,title,kind:'例题',note:'',parts,answers,unitId,answerUnitId})
  }
  function split(index:number){
    const item=active.value
    if(!item||item.parts.length<2)return
    const parts=item.parts.slice()
    const part=parts.splice(index,1)[0]
    if(save({...item,id:crypto.randomUUID(),updated:0,title:item.title+' · 拆分',parts:[part]})){
      current.value=item.id
      if(change({parts}))message.value='已拆为独立收藏'
    }
  }
  function remove(){
    const item=active.value
    if(!item)return
    const key=prefix+item.id
    if(JSON.parse(localStorage.getItem(key)||'null')?.updated!==item.updated){reload();return}
    localStorage.removeItem(key)
    deleted.value=item
    current.value=''
    editing.value=false
    reload()
    message.value='已移除收藏'
  }
  function undo(){
    if(deleted.value && save({...deleted.value,updated:0}))deleted.value=undefined
  }
  return reactive({pair,reload,items,active,current,editing,message,error,deleted,create,change,draw,split,remove,undo})
}
export type StudyItems=ReturnType<typeof useStudyItems>
