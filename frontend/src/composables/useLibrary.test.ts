import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useLibrary, fromMatchedBlock } from './useLibrary'
import { libraryApi, LibraryApiError } from '../lib/libraryApi'
import type { BlockExpertDetail, LibBookDetail, ShelfPlanResponse } from '../lib/libraryTypes'

const sampleShelf: ShelfPlanResponse = {
  query: '定点定值',
  concepts: ['定点定值'],
  domain_terms: ['圆锥曲线'],
  focus_terms: ['定点', '定值'],
  explicit_terms: ['定点定值'],
  detected_topics: ['圆锥曲线'],
  expanded_terms: ['定点', '定值'],
  unavailable_books: [],
  books: [
    {
      step: 1,
      book_key: '系列/圆锥1',
      title: '圆锥1',
      stage_label: '2 · 通法逻辑',
      reason: '命中核心块：定点问题',
      score: 64,
      matched_block_ids: ['001', '002'],
      profile: {
        title: '圆锥1',
        series: '系列',
        topics: ['圆锥曲线'],
        role: 'logic',
        difficulty: 3,
        reading_mode: 'linear',
        summary: '通法讲解',
        manual: false,
      },
      matched_blocks: [
        {
          block_id: '001',
          block_uid: 'blk_1111111111111111',
          title: '定点问题',
          toc_path: ['第1章', '定点问题'],
          printed_start: 10,
          printed_end: 13,
          page_count: 4,
          binding: null,
          matched_terms: ['定点'],
          score: 32,
          has_expert_card: true,
          ocr_done_pages: 4,
          qa_count: 2,
        },
        {
          block_id: '002',
          block_uid: 'blk_2222222222222222',
          title: '定值问题',
          toc_path: ['第1章', '定值问题'],
          printed_start: 14,
          printed_end: 16,
          page_count: 3,
          binding: null,
          matched_terms: ['定值'],
          score: 32,
          has_expert_card: false,
          ocr_done_pages: 0,
          qa_count: 0,
        },
      ],
    },
  ],
}

const sampleBook: LibBookDetail = {
  book_key: '系列/圆锥1',
  title: '圆锥1',
  profile: sampleShelf.books[0].profile,
  toc_items: [],
  detached_bindings: [
    {
      book_key: '系列/圆锥1',
      block_id: '009',
      block_uid: 'blk_detached00000001',
      title: '被合并旧节',
      topic: '圆锥曲线',
      one_path: 'onenote-blocks/old.one',
      pdf_path: 'old.pdf',
      page_count: 2,
      covered_by_block_id: '001',
    },
  ],
  blocks: [
    {
      ...sampleShelf.books[0].matched_blocks[0],
      seq: 1,
      heading_title: '定点问题',
      alias_titles: [],
      level: 2,
      pdf_start: 12,
      pdf_end: 15,
      has_start_mask: true,
      has_end_mask: false,
      sub_headings: [],
    },
  ],
}

const sampleExpert: BlockExpertDetail = {
  book_key: '系列/圆锥1',
  block_id: '001',
  title: '定点问题',
  card: {
    book_key: '系列/圆锥1',
    book_title: '圆锥1',
    block_id: '001',
    title: '定点问题',
    topic: '圆锥曲线',
    role: 'logic',
    difficulty: 3,
    reading_order_rank: 1,
    core_concepts: ['设线法', '齐次化'],
    methods: ['韦达定理'],
    summary: '先猜后证，利用对称性降维',
    pitfall_notes: '注意斜率不存在的讨论',
    typical_problems: [],
    ocr_done_pages: 4,
    page_count: 4,
    qa_count: 1,
    updated_at: '2026-12-17',
  },
  ocr: null,
  qa_links: [
    {
      q_label: '例1',
      q_page: 1,
      q_snippet: '求证直线过定点',
      ans_book_key: '系列/答案',
      ans_book_title: '圆锥1答案',
      ans_block_id: '001',
      ans_page: 5,
      ans_snippet: '解：设直线方程…',
      match_confidence: 0.95,
      match_method: 'exact',
    },
  ],
}

describe('useLibrary', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.spyOn(libraryApi, 'health').mockResolvedValue({
      ok: true,
      book_count: 51,
      binding_count: 1,
      data_dir: 'D:/data',
      onenote_available: true,
    })
    vi.spyOn(libraryApi, 'ocrStatus').mockResolvedValue({
      ok: true,
      model: 'PaddleOCR-VL-1.8',
      ocr_root: 'D:/ocr',
      total_pages: 100,
      done_pages: 40,
      error_pages: 0,
      priority_total: 20,
      priority_done: 10,
      running: false,
      pid: null,
      current_book: '',
      current_page: 0,
      avg_sec_per_page: 0,
      updated_at: null,
    })
    vi.spyOn(libraryApi, 'bindings').mockResolvedValue({ bindings: [] })
    vi.spyOn(libraryApi, 'plan').mockResolvedValue(structuredClone(sampleShelf))
    vi.spyOn(libraryApi, 'book').mockResolvedValue(structuredClone(sampleBook))
    vi.spyOn(libraryApi, 'expertBlock').mockResolvedValue(structuredClone(sampleExpert))
    vi.spyOn(libraryApi, 'exportBasket').mockResolvedValue({
      ok: true,
      title: '专题备课讲义',
      pdf_path: 'D:/data/.block-cache/baskets/out.pdf',
      filename: 'out.pdf',
      download_url: '/api/lib/basket-pdf?file=out.pdf',
      total_pages: 7,
      block_count: 2,
      items: [],
    })
  })

  afterEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
  })

  it('paginates across chapters and skips duplicate physical pages only in original mode', async ()=>{
    const book=structuredClone(sampleBook)
    book.blocks.push({...book.blocks[0], ...sampleShelf.books[0].matched_blocks[1],
      seq:2,pdf_start:15,pdf_end:17,printed_start:13,printed_end:15})
    vi.mocked(libraryApi.book).mockResolvedValueOnce(book)
    const lib=useLibrary()
    await lib.openBook(book.book_key)
    lib.previewPage=4
    expect(lib.relativePage(1)?.page).toBe(1)
    expect(lib.relativePage(1,true)?.page).toBe(2)
    lib.stepPreviewPage(2)
    expect(lib.selected?.block_id).toBe('002')
    expect(lib.previewPage).toBe(2)
    lib.stepPreviewPage(-2,true)
    expect(lib.selected?.block_id).toBe('001')
    expect(lib.previewPage).toBe(3)
    lib.stepPreviewPage(2,true)
    expect(lib.previewPage).toBe(2)
    lib.stepPreviewPage(2,true)
    expect(lib.previewPage).toBe(3)
    expect(lib.relativePage(1)).toBeNull()
  })

  it('searches shelf, loads expert card, manages basket order, and exports merged PDF', async () => {
    const lib = useLibrary()
    await lib.search('定点定值')
    expect(lib.shelf?.books).toHaveLength(1)
    expect(lib.selected?.block_uid).toBe('blk_1111111111111111')
    expect(lib.expertDetail?.card?.summary).toContain('先猜后证')
    expect(lib.expertDetail?.qa_links[0].ans_book_title).toBe('圆锥1答案')

    const b1 = fromMatchedBlock(sampleShelf.books[0].matched_blocks[0], '系列/圆锥1', '圆锥1')
    const b2 = fromMatchedBlock(sampleShelf.books[0].matched_blocks[1], '系列/圆锥1', '圆锥1')
    lib.addToBasket(b1)
    lib.addToBasket(b1) // Duplicate ignored.
    lib.addToBasket(b2)
    expect(lib.basket.map((x) => x.block_id)).toEqual(['001', '002'])
    lib.moveBasket(1, -1)
    expect(lib.basket.map((x) => x.block_id)).toEqual(['002', '001'])

    await lib.exportBasket()
    expect(libraryApi.exportBasket).toHaveBeenCalledWith(
      [
        { book: '系列/圆锥1', block: 'blk_2222222222222222' },
        { book: '系列/圆锥1', block: 'blk_1111111111111111' },
      ],
      '专题备课讲义',
    )
    expect(lib.lastExport?.total_pages).toBe(7)
    expect(JSON.parse(localStorage.getItem('tocgen_prep_basket_v1') || '[]')).toHaveLength(2)
  })

  it('surfaces 503 fallback PDF on offline OneNote and unbinds detached blocks safely', async () => {
    vi.spyOn(libraryApi, 'bindOneNote').mockRejectedValue(
      new LibraryApiError('桌面 OneNote 不可用', 503, 'D:/cache/block.pdf'),
    )
    vi.spyOn(libraryApi, 'unbindOneNote').mockResolvedValue({
      ok: true,
      retained_one_path: 'onenote-blocks/old.one',
    })
    const lib = useLibrary()
    await lib.openBook('系列/圆锥1')
    await lib.bindOrOpenSelected()
    expect(lib.warning).toBe(true)
    expect(lib.fallbackPdfPath).toBe('D:/cache/block.pdf')

    await lib.unbindBlock('系列/圆锥1', 'blk_detached00000001')
    expect(libraryApi.unbindOneNote).toHaveBeenCalledWith('系列/圆锥1', 'blk_detached00000001')
    expect(lib.currentBookDetail?.detached_bindings).toHaveLength(0)
    expect(lib.message).toContain('仍保留')
  })

  it('searches global TOC and jumps inspector preview to hit rel_page', async () => {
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
    const lib = useLibrary()
    await lib.searchToc('三次韦达')
    expect(libraryApi.tocSearch).toHaveBeenCalledWith('三次韦达', '')
    expect(lib.selected?.block_id).toBe('018')
    expect(lib.previewPage).toBe(3)
  })
})
