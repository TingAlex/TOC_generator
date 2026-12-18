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
}
export function deferred<T>(){
let resolve!:(value:T)=>void,reject!:(reason:Error)=>void
const promise=new Promise<T>((ok,fail)=>{resolve=ok;reject=fail})
return {promise,resolve,reject}
}
