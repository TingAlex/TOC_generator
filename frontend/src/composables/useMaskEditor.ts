import {computed,reactive,ref} from 'vue'
import type {Geometry,PageItem,BookDetail,Selection} from '../lib/types'
import {api} from '../lib/api'
import {clamp,cloneData,applyAllNext,applyAllPrev,deleteSelectedFromGeometry,nonmonotone} from '../lib/geometry'
import {history} from './history'
import type {Books} from './useBooks'

const filters={
all:{label:'全部',match:(_p:PageItem)=>true},
unconfirmed:{label:'未确认',match:(p:PageItem)=>!p.confirmed},
noted:{label:'有备注',match:(p:PageItem)=>!!p.note},
new:{label:'新增',match:(p:PageItem)=>p.is_new}
}
export type MaskFilter=keyof typeof filters|'unsplit'
function pageState(p:PageItem){
 return reactive({saved:0,revision:0,geometryRevision:0,queued:0,saving:0,error:'',confirmed:p.confirmed,pending:Promise.resolve()})
}
export function useMaskEditor(books:Books,invalidate:(book:string)=>void){
const index=ref(0),filter=ref<MaskFilter>('all'),selected=ref<Selection|null>(null)
const activeUnsplit=ref<number|null>(null)
const mode=ref<'frame'|'patch'|''>(''),dragging=ref(false),help=ref(false),adjacent=ref(false)
const pages=computed(()=>books.detail?.pages??[])
const unsplitPages=computed(()=>books.detail?.unsplit_pages??[])
const page=computed<PageItem|undefined>(()=>activeUnsplit.value!==null?unsplitPages.value.find(p=>p.pdf_page===activeUnsplit.value):pages.value[index.value])
const counts=computed(()=>Object.entries(filters).map(([key,f])=>({key:key as keyof typeof filters,label:f.label,count:pages.value.filter(f.match).length})))
const visible=computed(()=>filter.value==='unsplit'?[]:pages.value.map((p,i)=>({p,i})).filter(({p})=>filters[filter.value as keyof typeof filters].match(p)))
const confirmed=computed(()=>pages.value.filter(p=>p.confirmed).length)
const stacks=new Map<string,Map<number,ReturnType<typeof history<Geometry>>>>()
function stack(p:PageItem){
const name=books.active
if(!stacks.has(name))stacks.set(name,new Map())
const group=stacks.get(name)!
if(!group.has(p.pdf_page))group.set(p.pdf_page,history<Geometry>())
return group.get(p.pdf_page)!
}
const states=reactive(new Map<PageItem,ReturnType<typeof pageState>>())
function state(p:PageItem){
if(!states.has(p))states.set(p,pageState(p))
return states.get(p)!
}
const saving=computed(()=>[...states.values()].some(s=>s.saving))
const dirty=computed(()=>[...states.values()].some(s=>s.saved!==s.revision))
const failed=computed(()=>[...states.entries()].find(([,s])=>s.error))
const message=ref('就绪'),warning=ref(false)
function notify(text:string,w=false){message.value=text;warning.value=w}
const status=computed(()=>failed.value?'p'+failed.value[0].pdf_page+' 保存失败：'+failed.value[1].error+'（点击重试）':saving.value?'正在保存…':message.value)
let timer:ReturnType<typeof setTimeout>,tail=Promise.resolve()
function select(n:number){
activeUnsplit.value=null
index.value=clamp(n,0,Math.max(0,pages.value.length-1))
selected.value=null
if(page.value&&nonmonotone(page.value.geometry))notify('归属顺序非递增（允许）',true)
else notify(page.value?'点击切线或标签开始编辑':'就绪')
}
function selectUnsplit(pdfPage:number){
if(dragging.value)return
if(page.value&&(!page.value.unsplit||state(page.value).saved!==state(page.value).revision))void save(page.value).catch(()=>{})
activeUnsplit.value=pdfPage
filter.value='unsplit'
selected.value=null
notify('未拆起点 · 直接点击画布拉切线即可转为共享拆分')
}
function setFilter(next:MaskFilter){
filter.value=next
if(next==='unsplit'){
if(activeUnsplit.value===null&&unsplitPages.value.length)selectUnsplit(unsplitPages.value[0].pdf_page)
}else if(activeUnsplit.value!==null){
activeUnsplit.value=null
selected.value=null
notify(page.value?'点击切线或标签开始编辑':'就绪')
}
}
function load(d:BookDetail,n=0,rebuilt=false){
if(rebuilt)stacks.delete(d.book)
states.clear();books.detail=d;activeUnsplit.value=null
if(filter.value==='unsplit'&&!(d.unsplit_pages?.length))filter.value='all'
select(n)
}
function save(p=page.value,confirm=false):Promise<void>{
if(!p)return Promise.resolve()
if(p===page.value)clearTimeout(timer)
const s=state(p)
if(p.unsplit&&s.saved===s.revision&&!confirm)return s.pending
if(confirm&&!p.confirmed){p.confirmed=true;s.revision++}
if(s.saved===s.revision||(s.saving&&s.queued===s.revision))return s.pending
const rev=s.queued=s.revision
// A note or confirmation alone must leave legacy skipped masks untouched.
const payload={book:books.active,pdf_page:p.pdf_page,note:p.note,confirmed:p.confirmed,
...(s.geometryRevision>s.saved?{geometry:cloneData(p.geometry)}:{})}
s.saving++
s.pending=tail.then(async()=>{
try{
const result=await api.savePage(payload)
s.saved=rev;s.error='';s.confirmed=result.page.confirmed
if(result.book_detail&&books.active===payload.book){
const wasCurrent=activeUnsplit.value===p.pdf_page
books.detail=result.book_detail
states.delete(p)
const ni=result.book_detail.pages.findIndex(x=>x.pdf_page===p.pdf_page)
if(wasCurrent&&ni>=0){
activeUnsplit.value=null;index.value=ni
if(filter.value==='unsplit')filter.value='all'
notify('已转为共享拆分并保存'+(confirm?'并确认':''))
}
}else if(s.revision===rev){
p.note=result.page.note;p.confirmed=result.page.confirmed
if(page.value===p)notify('已保存'+(confirm?'并确认':'')+(nonmonotone(p.geometry)?' · 归属顺序非递增（允许）':''),nonmonotone(p.geometry))
}
invalidate(payload.book);books.update(result.book_summary)
}catch(e){
s.error=String(e)
if(rev===s.revision)p.confirmed=s.geometryRevision>s.saved?false:s.confirmed
throw e
}finally{s.saving--}
})
tail=s.pending.catch(()=>{})
return s.pending
}
async function flush(){
clearTimeout(timer)
const tasks=[...states.keys()].map(p=>save(p))
const results=await Promise.allSettled(tasks)
for(const r of results)if(r.status==='rejected')throw r.reason
if(dirty.value)await flush()
}
function edited(p:PageItem,geometry=true){
const s=state(p)
s.revision++
if(geometry){p.confirmed=false;s.geometryRevision=s.revision}
const warn=nonmonotone(p.geometry)
notify(warn?'归属顺序非递增（允许）':'正在等待保存…',warn)
clearTimeout(timer);timer=setTimeout(()=>save(p).catch(()=>{}),400)
}
function note(value:string){const p=page.value;if(p&&p.note!==value){p.note=value;edited(p,false)}}
function clearNote(){note('');void save().catch(()=>{});notify('已清空本页备注')}
function commit(g:Geometry){
const p=page.value
if(!p||JSON.stringify(p.geometry)===JSON.stringify(g))return
stack(p).record(p.geometry);p.geometry=g;edited(p)
}
function mutate(fn:(g:Geometry)=>void){
if(!page.value||dragging.value)return
const g=cloneData(page.value.geometry);fn(g);commit(g)
}
function undo(redo=false){
const p=page.value;if(!p||dragging.value)return
const g=stack(p).step(p.geometry,redo)
if(g){p.geometry=g;selected.value=null;edited(p)}
}
function remove(line=selected.value){mutate(g=>deleteSelectedFromGeometry(g,line));selected.value=null}
function whole(prev:boolean){
const p=page.value
if(!p||dragging.value||(prev?(!p.can_exclude_next||p.sections.length!==2):p.boundaries[0]?.same_page))return
mutate(g=>prev?applyAllPrev(g):applyAllNext(g,p.sections.length));selected.value=null
notify(prev?'已设为整页归 A（移出 B，B 从下一页开始），确认后生效':'已设为整页归 B（移出 A），确认后生效')
}
async function reset(){
const p=page.value;if(!p)return
await flush()
const r=await api.resetPage(books.active,p.pdf_page)
stack(p).record(p.geometry);Object.assign(p,r.page);states.delete(p)
invalidate(books.active);selected.value=null;books.update(r.book_summary);notify('已恢复自动结果，备注保留')
}
function nextFilteredIndex(delta:number,wrap=false):number|null{
if(filter.value==='all'||filter.value==='unsplit')return null
const list=visible.value
if(!list.length)return null
if(delta>0){
const after=list.find(({i})=>i>index.value)
if(after)return after.i
if(wrap){
const before=list.find(({i})=>i!==index.value)
if(before)return before.i
}
return null
}
for(let k=list.length-1;k>=0;k--)if(list[k].i<index.value)return list[k].i
return null
}
function flipPage(n:number,confirm=false){
if(!page.value||dragging.value)return
void save(page.value,confirm).catch(()=>{})
select(n)
}
function step(delta:number){
if(dragging.value)return
if(activeUnsplit.value!==null){
const i=unsplitPages.value.findIndex(p=>p.pdf_page===activeUnsplit.value)
const next=unsplitPages.value[clamp(i+delta,0,Math.max(0,unsplitPages.value.length-1))]
if(next)selectUnsplit(next.pdf_page)
return
}
if(filter.value!=='all'){
const target=nextFilteredIndex(delta)
if(target!==null)flipPage(target)
return
}
flipPage(index.value+delta)
}
function advance(){
if(!page.value||dragging.value)return
if(activeUnsplit.value!==null){
const cur=page.value
if(state(cur).saved!==state(cur).revision){void save(cur,true).catch(()=>{});return}
const i=unsplitPages.value.findIndex(p=>p.pdf_page===activeUnsplit.value)
if(i>=0&&i+1<unsplitPages.value.length)selectUnsplit(unsplitPages.value[i+1].pdf_page)
else notify('已浏览完所有未拆起点')
return
}
if(filter.value!=='all'&&visible.value.length){
const target=nextFilteredIndex(1,filter.value==='unconfirmed')
if(target!==null)return flipPage(target,true)
const p=page.value
void save(p,true).then(()=>{if(page.value===p&&p.confirmed)notify(confirmed.value===pages.value.length?'本书所有审核页已确认，可标记本书完成':'当前筛选页已全部确认')}).catch(()=>{})
return
}
if(index.value+1<pages.value.length)return flipPage(index.value+1,true)
const p=page.value
void save(p,true).then(()=>{if(page.value===p&&p.confirmed)notify('本书所有审核页已浏览，可标记本书完成')}).catch(()=>{})
}
async function promoteStarts(pdfPages:number[]){
if(!books.active||!pdfPages.length)return
await flush()
const res=await api.promoteStarts(books.active,pdfPages)
const first=res.promoted[0]
const idx=Math.max(0,res.book_detail.pages.findIndex(p=>p.pdf_page===first))
filter.value='unconfirmed'
load(res.book_detail,idx)
invalidate(books.active);books.update(res.book_summary)
notify('已将 '+res.promoted.length+' 页加入遮罩待审队列')
}
async function nextUnconfirmed(){
await flush()
const live=!['done','archived'].includes(books.detail?.status??'')
const after=pages.value.findIndex((p,i)=>i>index.value&&!p.confirmed)
if(live&&after>=0)return select(after)
for(const b of books.unfinished()){
const d=await api.book(b.book)
const i=d.pages.findIndex(p=>!p.confirmed)
if(i>=0&&!['done','archived'].includes(d.status))return load(d,i)
}
const first=pages.value.findIndex(p=>!p.confirmed)
if(live&&first>=0)select(first)
else notify('所有页面已确认')
}
function toggle(m:'frame'|'patch'|''){if(!dragging.value){mode.value=mode.value===m?'':m;selected.value=null}}
return reactive({pages,unsplitPages,activeUnsplit,page,index,filter,counts,visible,confirmed,selected,mode,dragging,adjacent,help,dirty,saving,failed,status,warning,notify,load,save,flush,note,clearNote,commit,mutate,undo,remove,whole,reset,selectUnsplit,setFilter,flipPage,step,advance,promoteStarts,nextUnconfirmed,toggle})
}
