import type {BookSummary,BookDetail,PageItem,Status,StatusAction,PageUpdate,SplitPlan,PlanResponse,SyncLibraryResult,SyncScope} from './types.ts'
async function request<T>(path:string,body?:unknown):Promise<T>{
const res=await fetch('/api/'+path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})
const value=await res.json()
if(!res.ok) throw Error(value.error||res.statusText)
return value
}
const query=(book:string)=>'?book='+encodeURIComponent(book)
type Update={book_summary:BookSummary;page:PageItem;book_detail?:BookDetail}
export const api={
books:()=>request<{data_dir:string;books:BookSummary[]}>('books?quick=1'),
reviewStarts:(book:string)=>request<BookDetail>('review-starts',{book}),
promoteStarts:(book:string,pdf_pages:number[])=>request<{promoted:number[];book_detail:BookDetail;book_summary:BookSummary}>('promote-starts',{book,pdf_pages}),
pageThumbUrl:(book:string,page:number,top=0.45,dpi=84)=>'/api/page-image'+query(book)+'&dpi='+dpi+'&top='+top+'&page='+page,
notes:()=>request<{data_dir:string;total:number;notes:(PageItem & {book:string;status:Status;book_status:Status})[]}>('notes'),
book:(book:string)=>request<BookDetail>('book'+query(book)),
plan:(book:string)=>request<SplitPlan>('split-plan'+query(book)),
async image(book:string,page:number,signal?:AbortSignal){
 const res=await fetch('/api/page-image'+query(book)+'&dpi=110&page='+page,{signal})
 if(!res.ok)throw Error('页面加载失败：'+res.statusText)
 return res.blob()
},
savePage:(data:PageUpdate)=>request<Update>('save-page',data),
resetPage:(book:string,pdf_page:number)=>request<Update>('reset-page',{book,pdf_page}),
status:(book:string,action:StatusAction)=>request<{book_summary:BookSummary;page:null}>('book-status',{book,action}),
savePlan:(data:SplitPlan|{book:string;action:'reset'})=>request<PlanResponse>('split-plan',data),
syncLibrary:(data:{book?:string;scope?:SyncScope;dry_run?:boolean;prune?:boolean})=>request<SyncLibraryResult>('sync-library',data)
}

