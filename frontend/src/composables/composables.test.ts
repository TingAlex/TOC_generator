import {effectScope} from 'vue'
import {it,beforeEach,afterEach,expect,vi} from 'vitest'
import {api} from '../lib/api'
import {plan,summary,page,detail} from '../fixtures'
import {backend,deferred} from '../testBackend'
import {createWorkbench} from './workbench'
import {useImageCache} from './useImageCache'
let a:ReturnType<typeof createWorkbench>,scope:ReturnType<typeof effectScope>
beforeEach(async()=>{
vi.useFakeTimers()
backend()
scope=effectScope();a=scope.run(createWorkbench)!
await a.init()
await a.switchView('mask')
})
afterEach(()=>{scope.stop();vi.useRealTimers();vi.unstubAllGlobals()})
it('debounces at 500 ms, serializes revisions and discards stale responses',async()=>{
await a.switchView('plan')
const p=a.plan
const req=deferred<Awaited<ReturnType<typeof api.savePlan>>>()
vi.mocked(api.savePlan).mockReturnValueOnce(req.promise)
p.select(1);p.indent(1);p.indent(-1)
await vi.advanceTimersByTimeAsync(499)
expect(api.savePlan).not.toHaveBeenCalled()
await vi.advanceTimersByTimeAsync(1)
expect(api.savePlan).toHaveBeenCalledTimes(1)
p.indent(1)
await vi.advanceTimersByTimeAsync(501)
expect(api.savePlan).toHaveBeenCalledTimes(1)
req.resolve({plan:plan(),book_detail:{...detail(),pages:[]},book_summary:summary()})
await p.flush()
expect(api.savePlan).toHaveBeenCalledTimes(2)
expect(p.items[1].level).toBe(3);expect(p.dirty).toBe(false)
})
it('blocks plan navigation after failure and refreshes boundaries on retry',async()=>{
await a.switchView('plan')
a.plan.select(1);a.plan.toggle()
vi.mocked(api.savePlan).mockRejectedValueOnce(Error('offline'))
await a.switchView('mask')
expect(a.view).toBe('plan');expect(a.plan.message).toContain('offline');expect(a.plan.dirty).toBe(true)
vi.mocked(api.savePlan).mockResolvedValueOnce({plan:plan(),book_detail:{...detail(),pages:[]},book_summary:summary()})
await a.switchView('mask')
expect(a.mask.page).toBeUndefined();expect(a.plan.dirty).toBe(false)
await a.switchView('plan')
expect(api.plan).toHaveBeenCalledTimes(1)
})
it('flushes before changing books, isolates undo and restores reset without reverting overlap keys',async()=>{
await a.switchView('plan')
const p=a.plan
p.select(1);p.indent(1)
await a.choose('乙')
expect(vi.mocked(api.savePlan).mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(api.book).mock.invocationCallOrder[1])
expect(a.view).toBe('plan');expect(p.canUndo).toBe(false)
await a.choose('甲');expect(p.items[1].level).toBe(3)
await a.navigate(p.reset);expect(p.items[1].level).toBe(2)
p.plan!.overlap_keys=[[5,'新']]
p.undo();expect(p.items[1].level).toBe(3)
expect(p.plan!.overlap_keys).toEqual([[5,'新']])
p.undo(true);expect(p.items[1].level).toBe(2)
p.undo();await p.flush();expect(api.savePlan).toHaveBeenLastCalledWith(expect.objectContaining({book:'甲',items:p.items}))
})
it('mask writes finish before any plan fetch and block a failed switch',async()=>{
const req=deferred<Awaited<ReturnType<typeof api.savePage>>>()
vi.mocked(api.savePage).mockReturnValueOnce(req.promise)
a.mask.note('保留')
const save=a.mask.save(),nav=a.switchView('plan')
await vi.advanceTimersByTimeAsync(0)
expect(api.plan).not.toHaveBeenCalled()
req.reject(Error('offline'));await expect(save).rejects.toThrow();await nav
expect(a.view).toBe('mask');expect(a.mask.dirty).toBe(true)
await a.switchView('plan');expect(a.view).toBe('plan')
})
it('immediately flips, rolls back the exact failed page and retains dirty geometry',async()=>{
const m=a.mask,first=m.page!
vi.mocked(api.savePage).mockRejectedValueOnce(Error('网络异常'))
m.whole(false);m.advance()
expect(m.index).toBe(1);expect(first.confirmed).toBe(true)
await vi.advanceTimersByTimeAsync(0)
expect(first.confirmed).toBe(false);expect(m.status).toContain('p1 保存失败');expect(m.dirty).toBe(true)
const e=new Event('beforeunload',{cancelable:true})
a.unload(e as BeforeUnloadEvent);expect(e.defaultPrevented).toBe(true)
await m.flush()
expect(api.savePage).toHaveBeenLastCalledWith(expect.objectContaining({pdf_page:1,geometry:first.geometry,confirmed:false}))
expect(m.dirty).toBe(false)
m.page!.confirmed=true;m.advance();await m.flush()
expect(api.savePage).toHaveBeenCalledTimes(2)
})
it('never overwrites a newer edit when the previous confirmation resolves',async()=>{
const m=a.mask
m.advance();m.flipPage(0);m.whole(false);m.note('新')
await m.flush()
expect(m.page!.note).toBe('新');expect(m.page!.confirmed).toBe(false)
expect(m.page!.geometry.owners).toEqual([1])
})
it('keeps independent geometry stacks on each page and guards same-page boundaries',async()=>{
const m=a.mask
m.whole(false);m.flipPage(1);m.undo();expect(m.page!.geometry.owners).toEqual([0,1])
m.flipPage(0);m.undo();expect(m.page!.geometry.owners).toEqual([0,1])
m.page!.boundaries[0].same_page=true;m.whole(false);expect(m.page!.geometry.owners).toEqual([0,1])
m.undo(true);expect(m.page!.geometry.owners).toEqual([1])
vi.spyOn(api,'resetPage').mockResolvedValue({page:page(),book_summary:summary()})
await m.reset();expect(m.page!.geometry.owners).toEqual([0,1]);m.undo();expect(m.page!.geometry.owners).toEqual([1])
})
it('clears notes immediately without altering skipped legacy masks',async()=>{
a.mask.clearNote();await a.mask.flush()
expect(api.savePage).toHaveBeenCalledExactlyOnceWith({book:'甲',pdf_page:1,note:'',confirmed:false})
})
it('N goes forward, skips archived/done, then wraps only after searching other books',async()=>{
await a.mask.nextUnconfirmed();expect(a.mask.index).toBe(1)
await a.mask.nextUnconfirmed();expect(a.books.active).toBe('乙')
expect(vi.mocked(api.book).mock.calls.flat()).toEqual(['甲','乙'])
a.books.list=[summary('乙')];a.mask.flipPage(1)
await a.mask.nextUnconfirmed();expect(a.mask.index).toBe(0)
})
it('archives and opens the next active book and allows reopening',async()=>{
await a.status('archive');expect(a.books.active).toBe('乙')
expect(api.status).toHaveBeenCalledWith('甲','archive')
await a.status('unarchive');expect(a.books.active).toBe('乙')
expect(a.mask.status).toBe('已取消归档')
})
it('prioritizes current image, aborts stale prefetch, shares requests and releases LRU bitmaps',async()=>{
const close=vi.fn()
vi.stubGlobal('createImageBitmap',async()=>({close}))
const cache=scope.run(()=>useImageCache(2))!
const current=cache.focus('甲',1,[2,3])
expect(cache.get('甲',1)).toBe(current)
await cache.focus('甲',1,[2])
const calls=vi.mocked(api.image).mock.calls
expect(calls.map(c=>c[1])).toEqual([1,2,3])
expect(calls[2][2]?.aborted).toBe(true)
await cache.get('甲',1);await cache.get('甲',4)
expect(close).toHaveBeenCalled()
await cache.get('甲',1);expect(api.image).toHaveBeenCalledTimes(4)
cache.clear();expect(close).toHaveBeenCalledTimes(4)
})
it('revokes object URLs even on decoding failure',async()=>{
const revoke=vi.fn()
vi.stubGlobal('createImageBitmap',undefined)
vi.stubGlobal('URL',{createObjectURL:()=> 'blob:test',revokeObjectURL:revoke})
vi.stubGlobal('Image',class{async decode(){throw Error('decode')}})
await expect(a.cache.get('甲',5)).rejects.toThrow('decode')
expect(revoke).toHaveBeenCalledWith('blob:test')
})
it('shifts plan row pages -1/+1, updates preview, supports undo/redo and persists orig_page',async()=>{
await a.switchView('plan')
const p=a.plan
p.select(1)
expect(p.preview).toBe(3)
expect(p.shiftPage(-1)).toBe(true)
expect(p.items[1]).toMatchObject({page:1,orig_page:2})
expect(p.preview).toBe(2)
expect(p.shiftPage(-1)).toBe(false)
expect(p.message).toContain('相邻条目或总页数限制')
p.undo()
expect(p.items[1].page).toBe(2);expect(p.items[1].orig_page).toBeUndefined();expect(p.preview).toBe(3)
p.undo(true)
expect(p.items[1]).toMatchObject({page:1,orig_page:2})
await p.flush()
expect(api.savePlan).toHaveBeenLastCalledWith(expect.objectContaining({
 items:expect.arrayContaining([expect.objectContaining({title:'知识点一',page:1,orig_page:2})])
}))
})
