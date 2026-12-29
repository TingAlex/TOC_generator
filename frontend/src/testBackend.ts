import {vi} from 'vitest'
import {api} from './lib/api'
import {plan,summary,detail,page} from './fixtures'
export function backend(){
vi.spyOn(api,'books').mockResolvedValue({data_dir:'test',books:[summary(),summary('已完成','done'),summary('已归档','archived'),summary('乙','in_progress'),summary('丙','recheck')]})
vi.spyOn(api,'book').mockImplementation(async name=>detail(name))
vi.spyOn(api,'plan').mockImplementation(async name=>plan(name))
vi.spyOn(api,'savePlan').mockImplementation(async data=>({
plan:'action' in data?plan(data.book):{...data,has_saved_plan:true},
book_detail:detail(data.book),book_summary:summary(data.book)
}))
vi.spyOn(api,'savePage').mockImplementation(async data=>({page:{...page(data.pdf_page),...data},book_summary:summary(data.book)}))
vi.spyOn(api,'status').mockImplementation(async (b,a)=>({page:null,book_summary:summary(b,a==='archive'?'archived':a==='done'?'done':'not_started')}))
vi.spyOn(api,'image').mockImplementation(async()=>new Blob())
vi.spyOn(api,'promoteStarts').mockImplementation(async(book,pdf_pages)=>{
const d=detail(book)
const promotedPages=pdf_pages.map(n=>({...page(n),confirmed:false,is_new:true}))
return {promoted:pdf_pages,book_detail:{...d,pages:[...d.pages,...promotedPages],unsplit_pages:[]},book_summary:summary(book,'recheck')}
})
vi.spyOn(api,'syncLibrary').mockImplementation(async data=>({
scope:data.scope||'book',dry_run:!!data.dry_run,unchanged:false,elapsed_ms:42,
output_dir:'C:\\OneDrive\\高中数学教辅库',manifest_path:'C:\\OneDrive\\高中数学教辅库\\_manifest.json',index_db_path:'C:\\Local\\math_search.db',
book_count:1,block_count:4,written:2,skipped:2,pruned:0,
changed_books:[data.book||'甲'],
written_items:[
  {book_key:data.book||'甲',block_id:'001',title:'第一节',rel_path:(data.book||'甲')+'/001-第一节.pdf',action:'updated'},
  {book_key:data.book||'甲',block_id:'002',title:'第二节',rel_path:(data.book||'甲')+'/002-第二节.pdf',action:'updated'},
],
pruned_items:[],errors:[],index_stats:{fast_updated:2}
}))
}
export function deferred<T>(){
let resolve!:(value:T)=>void,reject!:(reason:Error)=>void
const promise=new Promise<T>((ok,fail)=>{resolve=ok;reject=fail})
return {promise,resolve,reject}
}
