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
  expect(wrapper.findAll('.group-title')).toHaveLength(5)
  await wrapper.get('[data-view="library"]').trigger('click')
  await flushPromises()

  expect(wrapper.get('#pageTitle').text()).toBe('专题书库 · 备课工作台')
  expect(wrapper.get('#libraryToolbar').text()).toContain('OCR 25/50 页')

  await wrapper.get('#libSearchInput').setValue('定点定值')
  await wrapper.get('.lib-search-form').trigger('submit')
  await flushPromises()

  expect(wrapper.get('#shelfResults').text()).toContain('4 · 专题拔高')
  expect(wrapper.get('#libraryInspector').text()).toContain('坐标平移齐次化')

  await wrapper.get('#shelfResults .block-row-actions button').trigger('click')
  expect(wrapper.get('#viewTabs').text()).toContain('③ 专题书库 1')

  await wrapper.get('[data-inspector="basket"]').trigger('click')
  await wrapper.get('#exportBasketBtn').trigger('click')
  await flushPromises()

  expect(wrapper.get('#prepBasket').text()).toContain('test.pdf')
  expect(wrapper.find('.download-link').attributes('href')).toBe('/api/lib/basket-pdf?file=test.pdf')

  await wrapper.get('[data-view="mask"]').trigger('click')
  await flushPromises()
  expect(wrapper.find('#workspace').exists()).toBe(true)
})
