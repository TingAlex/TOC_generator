import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import App from '../App.vue'
import { backend } from '../testBackend'
import { libraryApi } from '../lib/libraryApi'

let wrapper: VueWrapper

beforeEach(async () => {
  localStorage.clear()
  backend()
  vi.stubGlobal('createImageBitmap', async () => ({ width: 500, height: 800, close: vi.fn() }))
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(500)
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(800)
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
    new Proxy({ measureText: () => ({ width: 20 }) }, { get: (o, k) => Reflect.get(o, k) ?? vi.fn() }) as unknown as CanvasRenderingContext2D,
  )
  vi.spyOn(libraryApi, 'health').mockResolvedValue({
    ok: true,
    book_count: 51,
    binding_count: 0,
    data_dir: 'D:/data',
    onenote_available: false,
  })
  vi.spyOn(libraryApi, 'ocrStatus').mockResolvedValue({
    ok: true,
    model: 'PaddleOCR-VL-1.8',
    ocr_root: 'D:/ocr',
    total_pages: 50,
    done_pages: 25,
    error_pages: 0,
    priority_total: 10,
    priority_done: 5,
    running: true,
    pid: 123,
    current_book: '甲',
    current_page: 2,
    avg_sec_per_page: 1.5,
    updated_at: null,
  })
  vi.spyOn(libraryApi, 'bindings').mockResolvedValue({ bindings: [] })
  vi.spyOn(libraryApi, 'book').mockResolvedValue({
    book_key: '甲',
    title: '甲',
    profile: {
      title: '甲',
      series: '',
      topics: ['圆锥曲线'],
      role: 'topic_deep',
      difficulty: 4,
      reading_mode: 'linear',
      summary: '专题深化',
      manual: false,
    },
    detached_bindings: [],
    toc_items: [],
    blocks: [
      {
        block_id: '001',
        block_uid: 'blk_aaaa1111bbbb2222',
        seq: 1,
        title: '定点与定直线',
        heading_title: '定点与定直线',
        alias_titles: [],
        level: 2,
        printed_start: 1,
        printed_end: 3,
        pdf_start: 2,
        pdf_end: 4,
        page_count: 3,
        has_start_mask: false,
        has_end_mask: true,
        toc_path: ['第1章', '定点与定直线'],
        sub_headings: [],
        binding: null,
      },
    ],
  })
  vi.spyOn(libraryApi, 'plan').mockResolvedValue({
    query: '定点定值',
    concepts: ['定点定值'],
    domain_terms: ['圆锥曲线'],
    focus_terms: ['定点'],
    explicit_terms: ['定点定值'],
    detected_topics: ['圆锥曲线'],
    expanded_terms: ['定点', '定值'],
    unavailable_books: [],
    books: [
      {
        step: 1,
        book_key: '甲',
        title: '甲',
        stage_label: '4 · 专题拔高',
        reason: '专题拔高：命中 定点与定直线',
        matched_block_ids: ['001'],
        score: 48,
        profile: {
          title: '甲',
          series: '',
          topics: ['圆锥曲线'],
          role: 'topic_deep',
          difficulty: 4,
          reading_mode: 'linear',
          summary: '专题深化',
          manual: false,
        },
        matched_blocks: [
          {
            block_id: '001',
            block_uid: 'blk_aaaa1111bbbb2222',
            title: '定点与定直线',
            toc_path: ['第1章', '定点与定直线'],
            printed_start: 1,
            printed_end: 3,
            page_count: 3,
            binding: null,
            matched_terms: ['定点'],
            score: 48,
            has_expert_card: true,
            ocr_done_pages: 3,
            qa_count: 1,
          },
        ],
      },
    ],
  })
  vi.spyOn(libraryApi, 'expertBlock').mockResolvedValue({
    book_key: '甲',
    block_id: '001',
    title: '定点与定直线',
    card: {
      book_key: '甲',
      book_title: '甲',
      block_id: '001',
      title: '定点与定直线',
      topic: '圆锥曲线',
      role: 'topic_deep',
      difficulty: 4,
      reading_order_rank: 1,
      core_concepts: ['恒过定点'],
      methods: ['点斜式齐次化'],
      summary: '坐标平移齐次化快速出斜率之和/积',
      pitfall_notes: '分母为零验证',
      typical_problems: [],
      ocr_done_pages: 3,
      page_count: 3,
      qa_count: 1,
      updated_at: '2026-12-17',
    },
    ocr: null,
    qa_links: [],
  })
  vi.spyOn(libraryApi, 'exportBasket').mockResolvedValue({
    ok: true,
    title: '专题备课讲义',
    pdf_path: 'D:/data/.block-cache/baskets/test.pdf',
    filename: 'test.pdf',
    download_url: '/api/lib/basket-pdf?file=test.pdf',
    total_pages: 3,
    block_count: 1,
    items: [],
  })

  wrapper = mount(App, { attachTo: document.body })
  await flushPromises()
})

afterEach(() => {
  wrapper.unmount()
  localStorage.clear()
  vi.unstubAllGlobals()
})

it('preserves 5 sidebar statuses, searches topic shelf, views expert card, and exports prep basket', async () => {
  expect(wrapper.find('#homeView').exists()).toBe(true)
  expect(wrapper.findAll('[data-home-view]')).toHaveLength(4)
  await wrapper.get('[data-home-view="toc-search"]').trigger('click')
  await flushPromises()
  expect(wrapper.find('#libBlockPreviewImg').exists()).toBe(false)
  await wrapper.get('#tocSearchToolbar .lib-chips button').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('.group-title')).toHaveLength(5)

  expect(wrapper.get('#pageTitle').text()).toBe('专题书库 · 备课工作台')
  expect(wrapper.get('#libraryToolbar').text()).toContain('OCR 25/50 页')

  await wrapper.get('#libSearchInput').setValue('定点定值')
  await wrapper.get('.lib-search-form').trigger('submit')
  await flushPromises()

  expect(wrapper.get('#shelfResults').text()).toContain('4 · 专题拔高')
  expect(wrapper.get('#libraryInspector').text()).toContain('坐标平移齐次化')

  await wrapper.get('#shelfResults .block-row-actions button').trigger('click')
  expect(wrapper.get('#viewTabs').text()).toContain('③ 教辅知识库 1')

  await wrapper.get('[data-inspector="basket"]').trigger('click')
  await wrapper.get('#exportBasketBtn').trigger('click')
  await flushPromises()

  expect(wrapper.get('#prepBasket').text()).toContain('test.pdf')
  expect(wrapper.find('.download-link').attributes('href')).toBe('/api/lib/basket-pdf?file=test.pdf')

  await wrapper.get('[data-view="mask"]').trigger('click')
  await flushPromises()
  expect(wrapper.find('#workspace').exists()).toBe(true)
})

it('selects by title, scopes queries explicitly and restores the whole library',async()=>{
  const key='北大源哥 高中数学提分课堂 416'
  vi.spyOn(libraryApi,'searchBooks').mockResolvedValue({books:[
    {book_key:'甲',title:'甲',has_source_pdf:true},
    {book_key:key,title:key,has_source_pdf:true},
  ]})
  const search=vi.spyOn(libraryApi,'tocSearch').mockResolvedValue({
    query:'集合',total:0,truncated:false,book_count:1,hits:[],unavailable_books:[],
  })
  await wrapper.get('[data-view="toc-search"]').trigger('click')
  await flushPromises()
  await wrapper.get('#scopePicker').trigger('click')
  await flushPromises()
  await wrapper.get('.book-picker input').setValue('源哥 提分')
  expect(wrapper.findAll('.book-options button')).toHaveLength(1)
  await wrapper.get('.book-options button').trigger('click')
  expect(wrapper.get('#scopePicker').text()).toContain(key)
  expect(search).not.toHaveBeenCalled()
  await wrapper.get('#tocSearchInput').setValue('集合')
  await wrapper.get('#tocSearchView form').trigger('submit')
  await flushPromises()
  expect(search).toHaveBeenLastCalledWith('集合',key)
  await wrapper.get('.scope-row .mini-btn').trigger('click')
  await flushPromises()
  expect(search).toHaveBeenLastCalledWith('集合','')
  expect(wrapper.get('#scopePicker').text()).toContain('全部书库')
})

it('opens toc-search tab, highlights split match, and previews exact rel_page', async () => {
  vi.spyOn(libraryApi, 'tocSearch').mockResolvedValue({
    query: '三次韦达',
    total: 1,
    truncated: false,
    book_count: 52,
    unavailable_books: [],
    hits: [
      {
        book_key: '2027圆锥曲线/2027圆锥2',
        book_title: '2027圆锥2',
        series: '2027圆锥曲线',
        role: 'topic_deep',
        stage_label: '4 · 专题拔高',
        has_source_pdf: true,
        level: 3,
        title: '2. 三次方程韦达定理与三次齐次化方程',
        toc_path: ['五、斜率积的三次对合', '2. 三次方程韦达定理与三次齐次化方程'],
        printed_page: 347,
        block_id: '018',
        block_uid: 'blk_380f40976d2d3d32',
        block_title: '五、斜率积的三次对合',
        printed_start: 345,
        printed_end: 349,
        page_count: 5,
        rel_page: 3,
        is_split: false,
        binding: null,
        match_kind: 'split',
        matched_terms: ['三次', '韦达'],
        score: 70,
      },
    ],
  })

  await wrapper.get('[data-view="toc-search"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('#pageTitle').text()).toBe('知识检索 · 原页阅读')

  await wrapper.get('#tocSearchInput').setValue('三次韦达')
  await wrapper.get('#tocSearchView .lib-search-form').trigger('submit')
  await flushPromises()

  expect(wrapper.get('#tocSearchResults').text()).toContain('2. 三次方程韦达定理与三次齐次化方程')
  expect(wrapper.findAll('#tocSearchResults mark').map((m) => m.text())).toEqual(['三次', '韦达', '三次'])
  expect(wrapper.get('#libBlockPreviewImg').attributes('src')).toContain('page=3')
  expect(wrapper.get('#libBlockPreviewImg').attributes('src')).toContain('dpi=180')

  const spread = () => wrapper.findAll('.spread img').map(img =>
    new URL(img.attributes('src')!, 'http://localhost').searchParams.get('page'))
  await wrapper.get('.read-rail button').trigger('click')
  expect(wrapper.get('#tocSearchView').classes()).toContain('reader-focus')
  window.dispatchEvent(new KeyboardEvent('keydown', {key:'3'}))
  await flushPromises()
  expect(spread()).toEqual(['3','4','5'])
  await wrapper.get('[aria-label="上一组"]').trigger('click')
  expect(spread()).toEqual(['2','3','4'])
  await wrapper.get('[aria-label="每次翻2页"]').trigger('click')
  await wrapper.get('[aria-label="下一组"]').trigger('click')
  expect(spread()).toEqual(['4','5'])
  await wrapper.get('[aria-label="上一组"]').trigger('click')
  await wrapper.get('[aria-label="每次翻1页"]').trigger('click')
  window.dispatchEvent(new KeyboardEvent('keydown', {key:'2'}))
  window.dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowRight'}))
  await flushPromises()
  expect(spread()).toEqual(['3','4'])
  window.dispatchEvent(new KeyboardEvent('keydown', {key:'1'}))
  window.dispatchEvent(new KeyboardEvent('keydown', {key:'s'}))
  await flushPromises()
  expect(spread()).toEqual(['3'])
  expect(wrapper.get('#tocSearchView').classes()).not.toContain('reader-focus')
  await wrapper.get('#libA4ModalBtn').trigger('click')
  await flushPromises()
  const modalImg = document.body.querySelector('#a4ModalImg')
  expect(modalImg).not.toBeNull()
  expect(modalImg?.getAttribute('src')).toContain('page=3')
  expect(modalImg?.getAttribute('src')).toContain('dpi=200')

  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }))
  await flushPromises()
  expect(document.body.querySelector('#a4ModalImg')?.getAttribute('src')).toContain('page=4')

  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
  await flushPromises()
  expect(document.body.querySelector('#a4PreviewModal')).toBeNull()
  expect(wrapper.get('#libBlockPreviewImg').attributes('title')).toBeUndefined()
  await wrapper.get('.spread figcaption button').trigger('click')
  await flushPromises()
  expect(wrapper.get('.saved-list').text()).toContain('我的收藏 · 1')
  await wrapper.get('[aria-label="收藏笔记"]').setValue('用于切线专题')
  await wrapper.get('[aria-label="收藏笔记"]').trigger('change')
  const tools=()=>wrapper.findAll('.saved-list button').find(b=>b.text()==='精修选区')!
  await tools().trigger('click')
  await flushPromises()
  const layer=wrapper.get('.draw-layer')
  Object.assign(layer.element,{setPointerCapture:()=>{},getBoundingClientRect:()=>({left:0,top:0,width:500,height:800})})
  const drag=async()=>{
    await layer.trigger('pointerdown',{button:0,pointerId:1,clientX:50,clientY:80})
    await layer.trigger('pointerup',{button:0,pointerId:1,clientX:450,clientY:400})
  }
  await drag()
  expect(wrapper.get('.part-outline').attributes('style')).toContain('width: 80%')
  await wrapper.get('[aria-label="下一组"]').trigger('click')
  await flushPromises()
  const other=wrapper.get('.draw-layer')
  Object.assign(other.element,{setPointerCapture:()=>{},getBoundingClientRect:()=>({left:0,top:0,width:500,height:800})})
  await other.trigger('pointerdown',{button:0,pointerId:1,clientX:20,clientY:10})
  await other.trigger('pointerup',{button:0,pointerId:1,clientX:450,clientY:210})
  expect(wrapper.get('.saved-list').text()).toContain('2 处')
  await wrapper.findAll('.saved-list button').find(b=>b.text()==='拆出')!.trigger('click')
  expect(wrapper.get('.saved-list').text()).toContain('我的收藏 · 2')
  await wrapper.findAll('.saved-list button').find(b=>b.text()==='合并到当前收藏')!.trigger('click')
  expect(wrapper.get('.saved-list').text()).toContain('2 处')
  await wrapper.get('[data-view="home"]').trigger('click')
  await flushPromises()
  await wrapper.get('[data-view="toc-search"]').trigger('click')
  await flushPromises()
  const tab = async (name:string)=>wrapper.findAll('.study-tabs button').find(b=>b.text()===name)!.trigger('click')
  await tab('收藏')
  await wrapper.get('.saved-list .entry button').trigger('click')
  await flushPromises()
  expect((wrapper.get('[aria-label="收藏笔记"]').element as HTMLTextAreaElement).value).toBe('用于切线专题')
  expect(wrapper.findAll('.spread .study-outline')).toHaveLength(1)
  await tab('搜索')
  await wrapper.get('.scope-hit').trigger('click')
  await flushPromises()
  expect(libraryApi.tocSearch).toHaveBeenLastCalledWith('三次韦达','2027圆锥曲线/2027圆锥2')
})

it('opens chunks tab from home, renders full PDF pages with interactive chunk boxes and handles', async () => {
  const sampleChunk = {
    chunk_id: 'chk-1',
    book_key: '甲',
    block_id: '001',
    block_title: '定点与定直线',
    seq_in_block: 1,
    chunk_type: 'worked_example' as const,
    label: '例1.1',
    title: '证明直线过定点',
    start_page: 1,
    end_page: 1,
    pdf_page: 2,
    atom_ids: [0, 1],
    parts: [],
    regions: [{ rel_page: 1, pdf_page: 2, col: 0, bbox_norm: [0.05, 0.1, 0.9, 0.45] }],
    atoms: [
      { id: 0, rel_page: 1, pdf_page: 2, label: 'text', bbox_norm: [0.05, 0.1, 0.9, 0.25], text: '【例1.1】求证过定点' },
      { id: 1, rel_page: 1, pdf_page: 2, label: 'text', bbox_norm: [0.05, 0.28, 0.9, 0.45], text: '【解析】联立得定点(1,0)' },
    ],
    md_text: '【例1.1】求证过定点',
    plain_text: '【例1.1】求证过定点\n【解析】联立得定点(1,0)',
    meta: {},
    review_status: 'needs_review' as const,
    review_note: '',
    audit_flags: ['auto_repaired'],
    model: 'gpt-6-luna',
    updated_at: '2026-12-20T21:00:00+08:00',
    next_chunk_id: null,
  }
  const baseSummary = {
    chunks: 1,
    examples: 1,
    concepts: 0,
    methods: 0,
    exercises: 0,
    noise: 0,
    needs_review: 1,
    auto_repaired: 1,
    confirmed: 0,
    edited: 0,
  }
  vi.spyOn(libraryApi, 'chunksOverview').mockResolvedValue({
    books: [
      {
        book_key: '甲',
        book_title: '甲',
        family: 'xingaozhang_main',
        blocks: 1,
        chunked_blocks: 1,
        pages: 2,
        ...baseSummary,
      },
    ],
    totals: { books: 1, blocks: 1, chunked_blocks: 1, pages: 2, ...baseSummary },
  })
  vi.spyOn(libraryApi, 'chunksBook').mockResolvedValue({
    book_key: '甲',
    book_title: '甲',
    family: 'xingaozhang_main',
    rule_card: { family: 'xingaozhang_main', layout_mode: 'single', rule_text: '测试规则卡' },
    summary: baseSummary,
    blocks: [{ block_id: '001', title: '定点与定直线', page_count: 2, chunk_count: 1, chunked: true }],
    total: 1,
    offset: 0,
    limit: 1,
    items: [sampleChunk],
  })
  vi.spyOn(libraryApi, 'chunksScene').mockResolvedValue({
    book_key: '甲',
    book_title: '甲',
    block_id: '001',
    block_title: '定点与定直线',
    page_count: 2,
    pdf_start: 2,
    family: 'xingaozhang_main',
    rule_card: { family: 'xingaozhang_main', layout_mode: 'single', rule_text: '测试规则卡' },
    summary: baseSummary,
    chunks: [sampleChunk],
    atoms: sampleChunk.atoms,
  })
  vi.spyOn(libraryApi, 'chunkJob').mockResolvedValue({
    running: false,
    book_key: '甲',
    block_id: null,
    done_blocks: 0,
    total_blocks: 0,
    current_block: '',
    error: '',
    updated_at: '',
  })

  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(() => new DOMRect(0, 0, 900, 700))

  await wrapper.get('[data-home-view="chunks"]').trigger('click')
  await flushPromises()

  expect(wrapper.get('#pageTitle').text()).toContain('逻辑组块审校')
  expect(wrapper.findAll('.book-page-frame')).toHaveLength(2)
  expect(wrapper.get('.book-page-frame img').attributes('src')).toContain('/api/lib/block-page')
  expect(wrapper.findAll('.chunk-piece')).toHaveLength(1)

  await wrapper.get('.chunk-piece').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('.reframe-handle')).toHaveLength(4)
  expect(wrapper.findAll('.resize-edge')).toHaveLength(4)
  expect(wrapper.find('[data-role="reframe-move-grip"]').exists()).toBe(true)
  expect(wrapper.find('[data-role="chunk-floating-bar"]').exists()).toBe(true)

  await wrapper.get('#homeBtn').trigger('click')
  await flushPromises()
  expect(wrapper.find('#homeView').exists()).toBe(true)
})


it('opens deep links to a physical book and offers manual study when the block has no indexed pairs',async()=>{
  const qa=vi.spyOn(libraryApi,'qaBook').mockResolvedValue({book_key:'甲',book_title:'甲',family:'',summary:{} as never,blocks:[],items:[],total:0,offset:0,limit:300})
  history.replaceState(null,'','/?clip=clip_cross_browser&book=甲&block=001&page=2')
  await wrapper.get('[data-view="toc-search"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('#libBlockPreviewImg').attributes('src')).toContain('page=2')
  await wrapper.findAll('.study-tabs button').find(b=>b.text()==='题答')!.trigger('click')
  await flushPromises()
  expect(qa).toHaveBeenCalledWith('甲','all','001','',300)
  expect(wrapper.get('.qa-study').text()).toContain('暂无题号索引')
  expect(wrapper.get('.read-rail button[title*=OneNote]').text()).toMatch(/手写|续写/)
})
