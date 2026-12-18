import {computed,ref,reactive,shallowReactive} from 'vue'
import {api} from '../lib/api'
import type {PlanResponse,SplitPlan} from '../lib/types'
import {clamp,cloneData} from '../lib/geometry'
import {classifyHeadingPattern,computePlanStats,computePlanCards,indentPlanRows,shiftPlanPages,togglePlanSplit,changePlan,foldShortCards} from '../lib/splitPlan'
import {history} from './history'
function state(plan:SplitPlan){
return shallowReactive({plan:reactive(plan),stale:false,stack:history<SplitPlan>(),revision:0,saved:0,queued:0,saving:0,pending:Promise.resolve(),timer:undefined as ReturnType<typeof setTimeout>|undefined})
}
export function useSplitPlan(apply:(result:PlanResponse)=>void){
const states=new Map<string,ReturnType<typeof state>>()
const current=ref(''),message=ref(''),warning=ref(false)
const selected=ref(new Set<number>()),cursor=ref(0),anchor=ref(0),preview=ref(1),splitOnly=ref(false),dragging=ref(false)
const active=computed(()=>states.get(current.value))
const plan=computed(()=>active.value?.plan)
const items=computed(()=>plan.value?.items??[])
const cards=computed(()=>plan.value?computePlanCards(plan.value):[])
const stats=computed(()=>plan.value&&computePlanStats(plan.value))
const patterns=computed(()=>{
const counts=new Map<string,number>()
for(const e of items.value){const k=classifyHeadingPattern(e.title);counts.set(k,(counts.get(k)??0)+1)}
return counts
})
const canUndo=computed(()=>{const s=active.value;return !!s?.revision&&!!s.stack.past.length})
const dirty=computed(()=>{const s=active.value;return !!s&&(s.saving>0||s.saved!==s.revision)})
function notify(text:string,error=false){message.value=text;warning.value=error}
function offset(d:number){preview.value=clamp(preview.value+d,1,plan.value?.total_pages??1)}
function show(i:number){const item=items.value[i];if(item){preview.value=item.pdf_page??item.page+plan.value!.offset;offset(0)}}
function select(i:number,e:Partial<MouseEvent>={}){
 if(!items.value[i])return
 if(e.shiftKey) selected.value=new Set(Array.from({length:Math.abs(i-anchor.value)+1},(_,j)=>Math.min(i,anchor.value)+j))
 else if(e.ctrlKey||e.metaKey){selected.value.has(i)?selected.value.delete(i):selected.value.add(i);anchor.value=i}
 else {selected.value=new Set([i]);anchor.value=i}
 cursor.value=i;show(i)
}
function pattern(key:string){
const indices=items.value.flatMap((e,i)=>classifyHeadingPattern(e.title)===key?[i]:[])
if(indices.length){select(indices[0]);selected.value=new Set(indices)}
}
function invalidate(book:string){const s=states.get(book);if(s)s.stale=true}
async function load(book:string){
const old=states.get(book)
const p=old&&!old.stale?old.plan:await api.plan(book)
if(old){old.plan=reactive(p);old.stale=false}
else states.set(book,state(p))
const changed=current.value!==book
current.value=book
if(changed||!items.value[cursor.value])select(0)
else show(cursor.value)
notify(p.has_saved_plan?'已启用自定义目录（toc_plan.json）':'当前使用默认拆分（基准 L'+p.base_level+'，自动跳过同页空父级）')
}
function save(){
const s=active.value
if(!s)return Promise.resolve()
clearTimeout(s.timer)
if(s.saved===s.revision||(s.saving&&s.queued===s.revision))return s.pending
const rev=s.queued=s.revision,payload=cloneData(s.plan)
s.saving++
s.pending=s.pending.catch(()=>{}).then(async()=>{
try{
 const r=await api.savePlan(payload)
 s.saved=rev
 if(s.revision===rev){s.plan=reactive(r.plan);apply(r);notify('已保存')}
}catch(e){notify('保存失败：'+e,true);throw e}
finally{s.saving--}
})
return s.pending
}
async function flush(){await save();while(dirty.value)await save()}
function changed(){
const s=active.value!
s.revision++
if(!warning.value||!message.value.startsWith('保存失败'))notify('正在等待保存…')
clearTimeout(s.timer);s.timer=setTimeout(()=>save().catch(()=>{}),500)
}
function edit(fn:(plan:SplitPlan)=>boolean, emptyMsg='未修改；至少保留一个拆分条目'){
const s=active.value
if(!s||dragging.value)return false
const before=cloneData(s.plan)
if(!fn(s.plan)){notify(emptyMsg,true);return false}
s.stack.record(before);changed()
return true
}
function shiftPage(delta:-1|1, indices:Iterable<number>=selected.value){
const ok=edit(p=>shiftPlanPages(p,indices,delta),'未修改；页码受相邻条目或总页数限制')
if(ok)show(cursor.value)
return ok
}
function undo(redo=false){
const s=active.value
if(!s||dragging.value)return
const prev=s.stack.step(s.plan,redo)
if(prev){s.plan.items=prev.items;s.plan.base_level=prev.base_level;changed();if(!items.value[cursor.value])select(0);else show(cursor.value)}
}
async function reset(){
await flush()
const s=active.value!
const r=await api.savePlan({book:s.plan.book,action:'reset'})
s.stack.record(s.plan);s.plan=reactive(r.plan);s.saved=++s.revision
apply(r);select(Math.min(cursor.value,items.value.length-1));notify('已恢复原始目录')
}
const indent=(d:number)=>edit(p=>indentPlanRows(p,selected.value,d))
const toggle=()=>edit(p=>togglePlanSplit(p,selected.value))
const base=(n:number)=>edit(p=>changePlan(p,d=>d.base_level=n))
const clear=()=>edit(p=>changePlan(p,d=>d.items.forEach(e=>e.override=null)))
const fold=(n:number)=>edit(p=>foldShortCards(p,n))
function key(e:KeyboardEvent){
const k=e.key.toLowerCase()
if((e.ctrlKey||e.metaKey)&&k==='z'){e.preventDefault();undo(e.shiftKey);return}
if(e.ctrlKey||e.metaKey||e.altKey||dragging.value)return
const actions:Record<string,()=>void>={tab:()=>indent(e.shiftKey?-1:1),arrowleft:()=>indent(-1),arrowright:()=>indent(1),'[':()=>shiftPage(-1),']':()=>shiftPage(1),' ':toggle,arrowup:()=>select(cursor.value-1,e),arrowdown:()=>select(cursor.value+1,e)}
if(Object.hasOwn(actions,k)){e.preventDefault();actions[k]()}
}
return reactive({plan,items,cards,stats,patterns,selected,cursor,anchor,preview,splitOnly,dragging,canUndo,dirty,message,warning,notify,invalidate,load,save,flush,reset,select,pattern,show,offset,indent,shiftPage,toggle,base,clear,fold,undo,key})
}
