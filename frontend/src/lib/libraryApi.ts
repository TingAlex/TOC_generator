import type {
  BlockExpertDetail,
  BasketExportResult,
  ChunkBlockSceneResponse,
  ChunkDeleteResponse,
  ChunkJobStatus,
  ChunkLayoutMode,
  ChunkMergeManyResponse,
  ChunkMergeResponse,
  ChunkOverlayResponse,
  ChunkRegionDeleteResponse,
  ChunkRuleCard,
  ChunkSplitResponse,
  ChunkUpdateResponse,
  LibBookDetail,
  LibHealth,
  LogicalChunkBookResponse,
  LogicalChunkOverviewResponse,
  LogicalChunkReviewStatus,
  LogicalChunkType,
  LogicalChunkTypeFilter,
  OcrStatus,
  OneNoteBinding,
  QaRematchResponse,
  QaReviewBookResponse,
  QaReviewCandidatesResponse,
  QaReviewFilter,
  QaReviewOverviewResponse,
  QaReviewSaveResponse,
  ShelfPlanResponse,
  TocSearchResponse,
} from './libraryTypes.ts'

export class LibraryApiError extends Error {
  pdfPath?: string
  status: number
  constructor(message: string, status: number, pdfPath?: string) {
    super(message)
    this.status = status
    this.pdfPath = pdfPath
  }
}

async function request<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(
    '/api/lib/' + path,
    body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {},
  )
  const value = await res.json()
  if (!res.ok) {
    throw new LibraryApiError(value.error || res.statusText, res.status, value.pdf_path)
  }
  return value
}

export const libraryApi = {
  feedbackList: () => request<{items:{code:string;book?:string;module?:string;page?:number;kind?:string;note?:string;point?:{label?:string}}[]}>('feedback-list'),
  feedback: (data: unknown) => request<{ code: string }>('walkthrough', data),
  publishStudy: (items:unknown[])=>request<{inserted:number;skipped:number}>('study-clips',{items}),
  searchBooks: () => request<{books:{book_key:string;title:string;has_source_pdf:boolean;unavailable_reason?:string}[]}>('books'),
  health: () => request<LibHealth>('health'),
  ocrStatus: () => request<OcrStatus>('ocr-status'),
  book: (book: string) => request<LibBookDetail>('book?book=' + encodeURIComponent(book)),
  plan: (q: string, topic = '') => {
    const params = new URLSearchParams({ q })
    if (topic) params.set('topic', topic)
    return request<ShelfPlanResponse>('plan?' + params.toString())
  },
  tocSearch: (q: string, book = '', limit = 120) => {
    const params = new URLSearchParams({ q, limit: String(limit), study: '1' })
    if (book) params.set('book', book)
    return request<TocSearchResponse>('toc-search?' + params.toString())
  },
  bindings: () => request<{ bindings: OneNoteBinding[] }>('bindings'),
  expertBlock: (book: string, block: string) =>
    request<BlockExpertDetail>('expert/block?' + new URLSearchParams({ book, block }).toString()),
  exportBlock: (book: string, block: string) =>
    request<{ pdf_path: string; filename: string; page_count: number; book_key: string; block_id: string; block_uid: string; title: string }>(
      'export-block',
      { book, block },
    ),
  exportBasket: (items: { book: string; block: string }[], title: string) =>
    request<BasketExportResult>('export-basket', { items, title }),
  bindOneNote: (book: string, block: string, topic = '', page?: number) =>
    request<{ ok: boolean; focused?: boolean } & OneNoteBinding>('onenote/bind', { book, block, topic, page }),
  openOneNote: (book: string, block: string, page?: number) =>
    request<{ ok: boolean; focused?: boolean } & OneNoteBinding>('onenote/open', { book, block, page }),
  unbindOneNote: (book: string, block: string) =>
    request<{ ok: boolean; retained_one_path: string | null }>('onenote/unbind', { book, block }),
  blockPageUrl: (book: string, block: string, page: number, dpi = 120) =>
    '/api/lib/block-page?' + new URLSearchParams({ book, block, page: String(page), dpi: String(dpi) }).toString(),
  unitImageUrl: (unitId: string, dpi = 180) =>
    '/api/lib/unit-image?' + new URLSearchParams({ unit: unitId, dpi: String(dpi) }).toString(),
  qaOverview: () => request<QaReviewOverviewResponse>('qa-review/overview'),
  qaBook: (book: string, status: QaReviewFilter = 'all', block = '', q = '', limit = 200, offset = 0) => {
    const params = new URLSearchParams({ book, status, limit: String(limit), offset: String(offset) })
    if (block) params.set('block', block)
    if (q.trim()) params.set('q', q.trim())
    return request<QaReviewBookResponse>('qa-review/book?' + params.toString())
  },
  qaCandidates: (unitId: string, q = '', book = '', block = '', limit = 60) => {
    const params = new URLSearchParams({ unit: unitId, limit: String(limit) })
    if (q.trim()) params.set('q', q.trim())
    if (book) params.set('book', book)
    if (block) params.set('block', block)
    return request<QaReviewCandidatesResponse>('qa-review/candidates?' + params.toString())
  },
  qaSave: (payload: { unit_id: string; status: 'confirmed' | 'rejected' | 'manual' | 'reset'; override_ans_unit_id?: string; note?: string }) =>
    request<QaReviewSaveResponse>('qa-review/save', payload),
  qaRematch: (book: string) => request<QaRematchResponse>('qa-review/rematch', { book }),
  chunkImageUrl: (chunkId: string, dpi = 180, part = '') => {
    const params = new URLSearchParams({ chunk: chunkId, dpi: String(dpi) })
    if (part) params.set('part', part)
    return '/api/lib/chunk-image?' + params.toString()
  },
  chunksOverview: () => request<LogicalChunkOverviewResponse>('chunks/overview'),
  chunksBook: (
    book: string,
    type: LogicalChunkTypeFilter = 'all',
    status: 'all' | 'pending' | LogicalChunkReviewStatus = 'all',
    block = '',
    q = '',
    limit = 300,
    offset = 0,
  ) => {
    const params = new URLSearchParams({ book, type, status, limit: String(limit), offset: String(offset) })
    if (block) params.set('block', block)
    if (q.trim()) params.set('q', q.trim())
    return request<LogicalChunkBookResponse>('chunks/book?' + params.toString())
  },
  chunksOverlay: (book: string, block: string, page: number) =>
    request<ChunkOverlayResponse>(
      'chunks/overlay?' + new URLSearchParams({ book, block, page: String(page) }).toString(),
    ),
  chunkRule: (book: string) =>
    request<ChunkRuleCard>('chunks/rule?' + new URLSearchParams({ book }).toString()),
  saveChunkRule: (book: string, layoutMode: ChunkLayoutMode, ruleText: string) =>
    request<{ ok: boolean; rule_card: ChunkRuleCard }>('chunks/rule', {
      book,
      layout_mode: layoutMode,
      rule_text: ruleText,
    }),
  chunkUpdate: (payload: {
    chunk_id: string
    review_status?: LogicalChunkReviewStatus
    chunk_type?: LogicalChunkType
    label?: string
    title?: string
    review_note?: string
  }) => request<ChunkUpdateResponse>('chunks/update', payload),
  chunkMerge: (chunkId: string, nextChunkId: string) =>
    request<ChunkMergeResponse>('chunks/merge', { chunk_id: chunkId, next_chunk_id: nextChunkId }),
  chunkSplit: (chunkId: string, splitBeforeAtomId: number) =>
    request<ChunkSplitResponse>('chunks/split', {
      chunk_id: chunkId,
      split_before_atom_id: splitBeforeAtomId,
    }),
  chunkRun: (book: string, blockId = '', force = false) =>
    request<{ ok: boolean; job: ChunkJobStatus }>('chunks/run', {
      book,
      ...(blockId ? { block_id: blockId } : {}),
      force,
    }),
  chunkJob: (book: string) =>
    request<ChunkJobStatus>('chunks/job?' + new URLSearchParams({ book }).toString()),
  chunksScene: (book: string, block: string) =>
    request<ChunkBlockSceneResponse>(
      'chunks/scene?' + new URLSearchParams({ book, block }).toString(),
    ),
  chunkUpdateRegion: (chunkId: string, regionIndex: number, bboxNorm: [number, number, number, number]) =>
    request<ChunkUpdateResponse>('chunks/update-region', {
      chunk_id: chunkId,
      region_index: regionIndex,
      bbox_norm: bboxNorm,
    }),
  chunkAddRegion: (chunkId: string, relPage: number, bboxNorm: [number, number, number, number]) =>
    request<ChunkUpdateResponse>('chunks/add-region', {
      chunk_id: chunkId,
      rel_page: relPage,
      bbox_norm: bboxNorm,
    }),
  chunkDeleteRegion: (chunkId: string, regionIndex: number) =>
    request<ChunkRegionDeleteResponse>('chunks/delete-region', {
      chunk_id: chunkId,
      region_index: regionIndex,
    }),
  chunkCreate: (payload: {
    book: string
    block: string
    chunk_type: LogicalChunkType
    label?: string
    title?: string
    atom_ids?: number[]
    manual_region?: { rel_page: number; bbox_norm: [number, number, number, number] }
  }) => request<ChunkUpdateResponse>('chunks/create', payload),
  chunkMergeMany: (chunkIds: string[]) =>
    request<ChunkMergeManyResponse>('chunks/merge-many', { chunk_ids: chunkIds }),
  chunkAppendAtoms: (chunkId: string, atomIds: number[]) =>
    request<ChunkUpdateResponse>('chunks/append-atoms', { chunk_id: chunkId, atom_ids: atomIds }),
  chunkDelete: (chunkId: string) =>
    request<ChunkDeleteResponse>('chunks/delete', { chunk_id: chunkId }),
  shelfMeta: () =>
    request<import('./libraryTypes').ShelfMetaResponse>('shelf-meta'),
  updateShelfMeta: (payload: {
    book: string
    starred?: boolean
    parent_book_key?: string | null
    companion_kind?: 'answer' | 'practice' | 'supplement'
    companion_label?: string
  }) => request<{ ok: boolean; book_key: string; starred: boolean }>('shelf-meta', payload),
}
