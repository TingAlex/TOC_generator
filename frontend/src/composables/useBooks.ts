import {computed,reactive,ref} from 'vue'
import {api} from '../lib/api'
import {libraryApi} from '../lib/libraryApi'
import type {ShelfBookMeta} from '../lib/libraryTypes'
import type {BookDetail, BookSummary,StatusAction} from '../lib/types'
  const names = {
    recheck: "★ 需复查",
    in_progress: "⏳ 进行中",
    not_started: "○ 未开始",
    done: "✅ 已完成",
    archived: "📦 已归档",
  };

export function useBooks(){
const list=ref<BookSummary[]>([]), detail=ref<BookDetail>(), search=ref(''),dataDir=ref('')
const shelfMeta=ref<Record<string,ShelfBookMeta>>({})
const onlyStarred=ref(false)
const collapsed=reactive(new Set(['done','archived']))
const groups=computed(()=>Object.entries(names).map(([key,label])=>{
  const q=search.value.toLowerCase()
  const books=list.value.filter(b=>{
    if(b.status!==key) return false
    const meta=shelfMeta.value[b.book]
    if(onlyStarred.value && !meta?.starred) return false
    // Collapse companion books (answer / i练习 / supplement) under their main book when not searching
    if(!q && meta?.parent_book_key && list.value.some(x=>x.book===meta.parent_book_key)) return false
    return !q || b.book.toLowerCase().includes(q)
  })
  return {key,label,books}
}))
const active=computed(()=>detail.value?.book??'')
async function loadShelfMeta(){
  try{
    const res=await libraryApi.shelfMeta()
    shelfMeta.value=res.books||{}
  }catch{}
}
async function toggleStar(bookKey:string){
  const cur=Boolean(shelfMeta.value[bookKey]?.starred)
  try{
    const res=await libraryApi.updateShelfMeta({book:bookKey,starred:!cur})
    if(!shelfMeta.value[bookKey]){
      shelfMeta.value[bookKey]={starred:res.starred,parent_book_key:null,companion_kind:null,companion_label:'',companions:[],box_stats:{curated_chunks:0,starred_chunks:0,curated_pages:0,paired_questions:0}}
    }else{
      shelfMeta.value[bookKey].starred=res.starred
    }
  }catch{}
}
async function load(){
 const r=await api.books()
 // Old servers may include stale review snapshots. Verify flagged books
 // against their current boundaries without blocking the selected book.
 list.value=r.books;dataDir.value=r.data_dir
 void loadShelfMeta()
 void verifyFlags(list.value.filter(b=>b.status==='recheck' && b.new_pages===0 && b.confirmed<b.pages))
 return list.value.find(b=>b.book===new URLSearchParams(location.search).get('book'))??list.value[0]
}
async function verifyFlags(flags:BookSummary[]){
 for (const entry of flags){
  try {
   const detail=await api.book(entry.book)
   if (!list.value.includes(entry) || active.value===entry.book) continue
   update({...entry,status:detail.status,pages:detail.pages.length,
    confirmed:detail.pages.filter(p=>p.confirmed).length,
    noted:detail.pages.filter(p=>p.note).length,new_pages:detail.pages.filter(p=>p.is_new).length})
  } catch { /* Preserve the original flag if the book cannot be verified. */ }
 }
}
function update(s:BookSummary){
const i=list.value.findIndex(b=>b.book===s.book)
if(i>=0)list.value[i]=s
if(detail.value?.book===s.book) detail.value.status=s.status
}
function unfinished(){
const i=list.value.findIndex(b=>b.book===active.value)
return [...list.value.slice(i+1),...list.value.slice(0,i)].filter(b=>!['done','archived'].includes(b.status))
}
async function status(action:StatusAction){
const {book_summary}=await api.status(active.value,action)
update(book_summary)
if(action==='archive')detail.value?.pages.forEach(p=>p.is_new=false)
return action==='archive'?unfinished()[0]?.book:active.value
}
const copied=ref('')
let timer:ReturnType<typeof setTimeout>
async function copy(text:string,key:string){
  let ok = false;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      ok = true;
    }
  } catch {}
  if (!ok) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.append(ta);
    ta.select();
    try { ok = document.execCommand("copy"); } catch {}
    ta.remove();
  }

if(ok){copied.value=key;clearTimeout(timer);timer=setTimeout(()=>copied.value='',1400)}
return ok?'已复制书名：'+text:'复制失败，请手动选中标题复制'
}
return reactive({list,detail,active,search,dataDir,shelfMeta,onlyStarred,collapsed,groups,load,loadShelfMeta,toggleStar,update,status,unfinished,copied,copy})
}
export type Books=ReturnType<typeof useBooks>
