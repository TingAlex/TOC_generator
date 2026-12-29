import {mount,flushPromises,type VueWrapper} from '@vue/test-utils'
import {nextTick} from 'vue'
import {it,expect,vi,beforeEach,afterEach} from 'vitest'
import App from '../App.vue'
import {api} from '../lib/api'
import {backend} from '../testBackend'
import {detail,page} from '../fixtures'
let wrapper:VueWrapper
const ctx=new Proxy({measureText:()=>({width:20})},{get:(o,k)=>Reflect.get(o,k)??vi.fn()})
const key=async(key:string,extra:KeyboardEventInit={})=>{
document.dispatchEvent(new KeyboardEvent('keydown',{key,...extra,bubbles:true,cancelable:true}))
await nextTick()
}
const click=async(selector:string)=>{await wrapper.get(selector).trigger('click');await flushPromises()}
const pointer=async(selector:string,type:string,x:number,y:number,extra:MouseEventInit={})=>{
wrapper.get(selector).element.dispatchEvent(new MouseEvent('pointer'+type,{bubbles:true,clientX:x,clientY:y,...extra}));await nextTick()
}
beforeEach(async()=>{
backend()
vi.stubGlobal('createImageBitmap',async()=>({width:500,height:800,close:vi.fn()}))
vi.spyOn(HTMLCanvasElement.prototype,'getContext').mockReturnValue(ctx as unknown as CanvasRenderingContext2D)
vi.spyOn(HTMLElement.prototype,'clientWidth','get').mockReturnValue(500)
vi.spyOn(HTMLElement.prototype,'clientHeight','get').mockReturnValue(800)
vi.spyOn(HTMLElement.prototype,'getBoundingClientRect').mockImplementation(function(this:HTMLElement){
const row=this.classList.contains('plan-row')
return new DOMRect(0,row?Number(this.dataset.index)*40:0,500,row?35:800)
})
wrapper=mount(App,{attachTo:document.body});await flushPromises()
await wrapper.get('[data-home-view="mask"]').trigger('click');await flushPromises()
})
afterEach(()=>{wrapper.unmount();vi.unstubAllGlobals();localStorage.clear()})
it('initializes five groups with two collapsed and supports search, progress and copy',async()=>{
expect(wrapper.findAll('.group-title').map(g=>g.text())).toEqual(['★ 需复查 (1) ▾','⏳ 进行中 (1) ▾','○ 未开始 (1) ▾','✅ 已完成 (1) ▸','📦 已归档 (1) ▸'])
expect(wrapper.findAll('.book')).toHaveLength(3)
expect(wrapper.get('.current .book-meta').text()).toContain('目录已改注 1')
const writeText=vi.fn()
vi.stubGlobal('navigator',{clipboard:{writeText}})
await click('#copyBookBtn')
expect(writeText).toHaveBeenCalledWith('甲');expect(wrapper.get('#copyBookBtn').text()).toContain('✓ 已复制')
await wrapper.get('#search').setValue('乙');await click('.book-copy')
expect(writeText).toHaveBeenCalledWith('乙');expect(wrapper.get('.book-copy').text()).toBe('✓ 已复制')
expect(api.book).toHaveBeenCalledTimes(1)
})
it('filters live counts, clears notes and dispatches shortcuts only outside input',async()=>{
expect(wrapper.findAll('#pageFilters button').map(b=>b.text())).toEqual(['全部 (2)','未确认 (2)','有备注 (1)','新增 (1)'])
await click('[data-filter="noted"]');expect(wrapper.findAll('.pill')).toHaveLength(1)
await click('#clearNote');expect(wrapper.get('#clearNote').isVisible()).toBe(false)
expect(wrapper.findAll('.pill')).toHaveLength(0)
await wrapper.get('#note').trigger('keydown',{key:'x'});expect(wrapper.find('.removed-banner').exists()).toBe(false)
await key('x');expect(wrapper.get('.removed-banner').text()).toContain('移出 A')
await key('z');expect(wrapper.get('.removed-banner').text()).toContain('移出 B')
await key('z',{ctrlKey:true});expect(wrapper.get('.removed-banner').text()).toContain('移出 A')
await key('Enter');await flushPromises()
expect(wrapper.get('#pageTitle').text()).toContain('PDF p2')
expect(wrapper.get('#bookProgress').text()).toContain('1/2')
})
it('opens help and neighbours, remembers range, renders TOC tags and closes with Esc',async()=>{
await key('?');expect(document.querySelector('#shortcutHelp')?.textContent).toContain('Ctrl+Shift+Z')
await key('Escape');expect(document.querySelector('#shortcutHelp')).toBeNull()
await key('p');await flushPromises()
expect(document.querySelectorAll('.neighbor')).toHaveLength(2)
document.querySelector<HTMLButtonElement>('[data-range="2"]')!.click();await flushPromises()
expect(document.querySelector('.toc-tag')?.textContent).toContain('第三节')
expect(localStorage.getItem('tocgen_adj_range')).toBe('2')
await key('Escape');expect(document.querySelector('#adjacentModal')).toBeNull()
await click('#adjacent');expect(document.querySelectorAll('.neighbor')).toHaveLength(3)
})
it('handles patch roles, moving, cancellation, tiny boxes, deletion and undo',async()=>{
await key('f');await key('b')
expect(wrapper.get('#frameToggle').classes()).not.toContain('active')
const drag=async(x:number,y:number,u:number,v:number,cancel=false)=>{
await pointer('#stage','down',x,y);await pointer('#stage','move',u,v)
await pointer('#stage',cancel?'cancel':'up',u,v,{altKey:true})
}
await drag(100,160,300,400)
for(const label of ['公共','仅 A','仅 B','全盖']){expect(wrapper.get('.patch').text()).toBe(label);await click('.patch')}
await drag(200,280,600,960)
expect(wrapper.get('.patch').attributes('style')).toContain('61%')
await key('z',{ctrlKey:true});await drag(100,160,50,80,true)
await drag(400,640,402,643)
expect(wrapper.findAll('.patch')).toHaveLength(1)
await drag(300,400,50,80)
await key('Delete');expect(wrapper.findAll('.patch')).toHaveLength(0)
await key('z',{ctrlKey:true});expect(wrapper.findAll('.patch')).toHaveLength(1)
await key('z',{ctrlKey:true,shiftKey:true});expect(wrapper.findAll('.patch')).toHaveLength(0)
await click('#confirmNext')
})
it('supports range, toggle, pattern, marquee selection, cancellation and plan hotkeys',async()=>{
await click('[data-view="plan"]')
expect(wrapper.findAll('.pdf-card')).toHaveLength(4)
const selected=()=>wrapper.findAll('.plan-row.selected').map(r=>Number(r.attributes('data-index')))
const pick=async(i:number,extra:MouseEventInit={})=>{
const row='[data-index="'+i+'"]'
await pointer(row,'down',10,40*i+5,extra);await pointer(row,'up',10,40*i+5,extra)
}
await pick(1);await pick(3,{shiftKey:true});expect(selected()).toEqual([1,2,3])
await pick(2,{ctrlKey:true});expect(selected()).toEqual([1,3])
await wrapper.get('#planPatternSelect').setValue('知识点X');expect(selected()).toEqual([1,2])
expect(wrapper.get('#planPreviewLabel').text()).toContain('PDF p3')
await click('#planPreviewNext');expect(wrapper.get('#planPreviewLabel').text()).toContain('PDF p4')
await pointer('#planList','down',10,5);await pointer('#planList','move',200,70)
expect(selected()).toEqual([0,1]);expect(wrapper.get('#planMarquee').isVisible()).toBe(true)
await pointer('#planList','up',200,70)
await pointer('#planList','down',10,125,{shiftKey:true});await pointer('#planList','move',200,150)
await pointer('#planList','up',200,150);expect(selected()).toEqual([0,1,3])
await pointer('#planList','down',10,85);await pointer('#planList','move',200,110);await pointer('#planList','cancel',0,0)
expect(selected()).toEqual([0,1,3])
await pick(2);await key('Tab');expect(wrapper.get('.cursor .row-level').text()).toBe('L3')
await key('z',{ctrlKey:true});expect(wrapper.get('.cursor .row-level').text()).toBe('L2')
await key('z',{metaKey:true,shiftKey:true});await key('Tab',{shiftKey:true})
await key(' ');expect(wrapper.get('.cursor .row-split').text()).toBe('↳')
await key('ArrowDown');expect(selected()).toEqual([3]);await key('ArrowUp');expect(selected()).toEqual([2])
await click('#planSplitOnly');expect(wrapper.get('.pdf-card').classes()).toContain('split-only')
await click('#planGoMask');expect(api.savePlan).toHaveBeenCalledOnce()
})
it('enables completion for zero boundaries and allows reopening',async()=>{
vi.mocked(api.book).mockResolvedValueOnce({...detail('乙'),pages:[]}).mockResolvedValueOnce({...detail('乙'),pages:[],status:'done'})
await wrapper.get('#search').setValue('乙');await click('.book')
expect(wrapper.get('#bookDone').attributes('disabled')).toBeUndefined()
await click('#bookDone');expect(api.status).toHaveBeenCalledWith('乙','done')
expect(wrapper.get('#bookDone').text()).toContain('重新打开')
await click('#bookDone');expect(api.status).toHaveBeenCalledWith('乙','reopen')
})
it('adjusts plan row pages via toolbar, inline buttons and [ / ] hotkeys',async()=>{
await click('[data-view="plan"]')
await pointer('[data-index="1"]','down',10,45);await pointer('[data-index="1"]','up',10,45)
expect(wrapper.get('#planPreviewLabel').text()).toContain('PDF p3')
await click('#planPageDec')
expect(wrapper.get('[data-index="1"] .row-page').text()).toBe('p1*')
expect(wrapper.get('[data-index="1"] .row-page').classes()).toContain('modified')
expect(wrapper.get('#planPreviewLabel').text()).toContain('PDF p2')
await key(']')
expect(wrapper.get('[data-index="1"] .row-page').text()).toBe('p2')
expect(wrapper.get('[data-index="1"] .row-page').classes()).not.toContain('modified')
const rowBtns=wrapper.findAll('[data-index="1"] .row-page-btn')
await rowBtns[0].trigger('click')
expect(wrapper.get('[data-index="1"] .row-page').text()).toBe('p1*')
await rowBtns[1].trigger('click')
expect(wrapper.get('[data-index="1"] .row-page').text()).toBe('p2')
})
it('previews and executes incremental OneDrive library sync from header button',async()=>{
await click('#syncLibraryBtn')
expect(document.querySelector('#syncLibraryModal')).not.toBeNull()
expect(api.syncLibrary).toHaveBeenCalledWith({book:'甲',scope:'book',dry_run:true,prune:true})
expect(document.querySelectorAll('.sync-item')).toHaveLength(2)
document.querySelector<HTMLButtonElement>('#syncScopeAll')!.click();await flushPromises()
expect(api.syncLibrary).toHaveBeenCalledWith({book:undefined,scope:'all',dry_run:true,prune:true})
document.querySelector<HTMLButtonElement>('#confirmSyncBtn')!.click();await flushPromises()
expect(api.syncLibrary).toHaveBeenCalledWith({book:undefined,scope:'all',dry_run:false,prune:true})
expect(document.querySelector('.sync-done-banner')?.textContent).toContain('增量同步完成')
await key('Escape')
expect(document.querySelector('#syncLibraryModal')).toBeNull()
})
it('scans unsplit section starts and promotes selected pages into review queue',async()=>{
const base=detail('乙')
const unsplit={
...page(5),
sections:['上一节','6.3.1 条件概率的应用'],
boundaries:[{page:5,title:'6.3.1 条件概率的应用',same_page:false}],
geometry:{frame_x:[0,1],vlines:[],cols:[{top:0.04,bottom:0.94}],hcuts:[],owners:[1],patches:[]},
auto_geometry:{frame_x:[0,1],vlines:[],cols:[{top:0.04,bottom:0.94}],hcuts:[],owners:[1],patches:[]},
confirmed:false,note:'',is_new:false,unsplit:true
}
vi.mocked(api.book).mockResolvedValueOnce({...base,unsplit_pages:[unsplit]})
await wrapper.get('#search').setValue('乙');await click('.book')
expect(wrapper.get('#scanStartsBtn').text()).toContain('漏拆快扫 (1)')
await click('[data-filter="unsplit"]')
expect(wrapper.get('.pill.unsplit').text()).toContain('p5')
expect(wrapper.get('#pageTitle').text()).toContain('PDF p5')
await click('#scanStartsBtn')
expect(document.querySelector('#scanStartsModal')).not.toBeNull()
document.querySelector<HTMLElement>('.scan-thumb-wrap')!.click();await flushPromises()
document.querySelector<HTMLButtonElement>('#promoteStartsBtn')!.click();await flushPromises()
expect(api.promoteStarts).toHaveBeenCalledWith('乙',[5])
expect(document.querySelector('#scanStartsModal')).toBeNull()
expect(wrapper.get('#pageTitle').text()).toContain('PDF p5')
})
it('steps and advances strictly within active filter pills instead of jumping into hidden confirmed pages',async()=>{
vi.mocked(api.book).mockResolvedValueOnce({
...detail('丙'),
pages:[
{...page(1),confirmed:false,note:''},
{...page(2),confirmed:true},
{...page(3),confirmed:false},
{...page(4),confirmed:true},
]
})
await wrapper.get('#search').setValue('丙');await click('.book')
await click('[data-filter="unconfirmed"]')
expect(wrapper.findAll('.pill').map(b=>b.text())).toEqual(['p1','p3'])
await key('ArrowRight');expect(wrapper.get('#pageTitle').text()).toContain('PDF p3')
await key('ArrowLeft');expect(wrapper.get('#pageTitle').text()).toContain('PDF p1')
await key('Enter');await flushPromises()
expect(wrapper.get('#pageTitle').text()).toContain('PDF p3')
await key('Enter');await flushPromises()
expect(wrapper.get('#pageTitle').text()).toContain('PDF p3')
expect(wrapper.get('#bookProgress').text()).toContain('4/4')
})
