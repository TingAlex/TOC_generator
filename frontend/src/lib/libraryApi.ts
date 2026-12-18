import type {
  BlockExpertDetail,
  BasketExportResult,
  LibBookDetail,
  LibHealth,
  OcrStatus,
  OneNoteBinding,
  ShelfPlanResponse,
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
  health: () => request<LibHealth>('health'),
  ocrStatus: () => request<OcrStatus>('ocr-status'),
  book: (book: string) => request<LibBookDetail>('book?book=' + encodeURIComponent(book)),
  plan: (q: string, topic = '') => {
    const params = new URLSearchParams({ q })
    if (topic) params.set('topic', topic)
    return request<ShelfPlanResponse>('plan?' + params.toString())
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
  bindOneNote: (book: string, block: string, topic = '') =>
    request<{ ok: boolean } & OneNoteBinding>('onenote/bind', { book, block, topic }),
  openOneNote: (book: string, block: string) =>
    request<{ ok: boolean } & OneNoteBinding>('onenote/open', { book, block }),
  unbindOneNote: (book: string, block: string) =>
    request<{ ok: boolean; retained_one_path: string | null }>('onenote/unbind', { book, block }),
  blockPageUrl: (book: string, block: string, page: number, dpi = 120) =>
    '/api/lib/block-page?' + new URLSearchParams({ book, block, page: String(page), dpi: String(dpi) }).toString(),
}
