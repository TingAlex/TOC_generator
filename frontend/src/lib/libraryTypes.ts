export type BookRole =
  | 'textbook'
  | 'framework'
  | 'logic'
  | 'practice'
  | 'topic_deep'
  | 'handbook'
  | 'answer'

export interface BookProfile {
  title: string
  series: string
  topics: string[]
  role: BookRole
  difficulty: number
  reading_mode: 'linear' | 'reference'
  summary: string
  manual: boolean
}

export interface LibHealth {
  ok: boolean
  book_count: number
  binding_count: number
  data_dir: string
  onenote_available: boolean
}

export interface OcrStatus {
  ok: boolean
  model: string
  ocr_root: string
  total_pages: number
  done_pages: number
  error_pages: number
  priority_total: number
  priority_done: number
  running: boolean
  pid: number | null
  current_book: string
  current_page: number
  avg_sec_per_page: number
  updated_at: string | null
}

export interface OneNoteBinding {
  book_key: string
  block_id: string
  block_uid?: string
  title: string
  book_title?: string
  toc_path?: string[]
  printed_start?: number
  topic: string
  one_path: string
  pdf_path: string
  page_count: number
  created_at?: string
  updated_at?: string
}

export interface DetachedBinding extends OneNoteBinding {
  covered_by_block_id?: string
  covered_by_block_uid?: string
}

export interface VirtualBlock {
  block_id: string
  block_uid: string
  seq: number
  title: string
  heading_title: string
  alias_titles: string[]
  level: number
  printed_start: number
  printed_end: number
  pdf_start: number
  pdf_end: number
  page_count: number
  has_start_mask: boolean
  has_end_mask: boolean
  toc_path: string[]
  sub_headings: string[]
  binding: OneNoteBinding | null
}

export interface LibTocItem {
  level: number
  title: string
  page: number
  block_id: string | null
  block_uid: string | null
  is_split: boolean
}

export interface LibBookDetail {
  book_key: string
  title: string
  profile: BookProfile
  blocks: VirtualBlock[]
  detached_bindings: DetachedBinding[]
  toc_items: LibTocItem[]
}

export interface MatchedBlock {
  block_id: string
  block_uid: string
  title: string
  toc_path: string[]
  printed_start: number
  printed_end: number
  page_count: number
  binding: OneNoteBinding | null
  matched_terms: string[]
  score: number
  has_expert_card: boolean
  ocr_done_pages: number
  qa_count: number
}

export interface ShelfBook {
  step: number
  book_key: string
  title: string
  profile: BookProfile
  stage_label: string
  reason: string
  matched_block_ids: string[]
  matched_blocks: MatchedBlock[]
  score: number
}

export interface ShelfPlanResponse {
  query: string
  concepts: string[]
  domain_terms: string[]
  focus_terms: string[]
  explicit_terms: string[]
  detected_topics: string[]
  expanded_terms: string[]
  books: ShelfBook[]
  unavailable_books: { book_key: string; error: string }[]
}

export interface ExpertCard {
  book_key: string
  book_title: string
  block_id: string
  title: string
  topic: string
  role: string
  difficulty: number
  reading_order_rank: number
  core_concepts: string[]
  methods: string[]
  summary: string
  pitfall_notes: string
  typical_problems: unknown[]
  ocr_done_pages: number
  page_count: number
  qa_count: number
  updated_at: string
}

export interface QaLink {
  q_label: string
  q_page: number
  q_snippet: string
  ans_book_key: string
  ans_book_title: string
  ans_block_id: string
  ans_page: number
  ans_snippet: string
  match_confidence: number
  match_method: string
}

export interface BlockExpertDetail {
  book_key: string
  block_id: string
  title: string
  card: ExpertCard | null
  ocr: {
    md_text: string
    done_pages: number
    page_count: number
    char_count: number
    updated_at: string
  } | null
  qa_links: QaLink[]
}

export interface BasketItem {
  book_key: string
  book_title: string
  block_id: string
  block_uid: string
  title: string
  printed_start: number
  printed_end: number
  page_count: number
}

export interface BasketExportResult {
  ok: boolean
  title: string
  pdf_path: string
  filename: string
  download_url: string
  total_pages: number
  block_count: number
  items: {
    book_key: string
    book_title: string
    block_id: string
    block_uid: string
    title: string
    page_count: number
  }[]
}

export interface BlockSelection {
  book_key: string
  book_title: string
  block_id: string
  block_uid: string
  title: string
  printed_start: number
  printed_end: number
  page_count: number
  toc_path: string[]
  binding: OneNoteBinding | null
}
