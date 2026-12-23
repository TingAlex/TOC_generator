import type { StudyItem, Part } from '../composables/useStudyItems'
const prefix='tocgen.study.item.v1.'
function validPart(p:Part){
  if(!p?.block?.book_key || !p.block.block_uid || !Number.isInteger(p.printed) ||
    !Number.isInteger(p.n) || p.n<1 || p.n>p.block.page_count || p.printed!==p.block.printed_start+p.n-1)return false
  if(!p.box)return true
  const {x,y,w,h}=p.box
  return [x,y,w,h].every(Number.isFinite)&&x>=0&&y>=0&&w>0&&h>0&&x+w<=1.00000001&&y+h<=1.00000001
}
export function backup(){
  const items=[]
  for(let i=0;i<localStorage.length;i++){
    const key=localStorage.key(i)
    if(key?.startsWith(prefix))items.push(JSON.parse(localStorage.getItem(key)!))
  }
  return JSON.stringify({format:'tocgen-study-v1',items},null,2)
}
export function restore(text:string){
  const data=JSON.parse(text)
  if(data?.format!=='tocgen-study-v1'||!Array.isArray(data.items)||!data.items.every((i:StudyItem)=>
    typeof i?.id==='string'&&/^[a-zA-Z0-9_-]{1,80}$/.test(i.id)&&Number.isFinite(i.updated)&&
    [i.title,i.note,i.kind].every(s=>typeof s==='string')&&Array.isArray(i.parts)&&i.parts.length&&i.parts.every(validPart) && (!i.answers || Array.isArray(i.answers)&&i.answers.every(validPart))
  ))throw Error('无效的收藏备份，请检查原文件')
  let inserted=0
  for(const item of data.items){
    const key=prefix+item.id
    if(localStorage.getItem(key)!==null)continue
    localStorage.setItem(key,JSON.stringify(item))
    inserted++
  }
  return {inserted,skipped:data.items.length-inserted}
}
