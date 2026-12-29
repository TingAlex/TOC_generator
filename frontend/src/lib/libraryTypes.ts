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

export type TocMatchKind = 'exact' | 'tokens' | 'split' | 'subseq'

export interface TocSearchHit {
  kind?: string
  locations?: {rel_page:number; kind:string; snippet?:string; box?:number[]}[]
  book_key: string
  book_title: string
  series: string
  role: BookRole
  stage_label: string
  has_source_pdf: boolean
  level: number
  title: string
  toc_path: string[]
  printed_page: number
  block_id: string | null
  block_uid: string | null
  block_title: string
  printed_start: number
  printed_end: number
  page_count: number
  rel_page: number
  is_split: boolean
  binding: OneNoteBinding | null
  match_kind: TocMatchKind
  matched_terms: string[]
  score: number
}

export interface TocSearchResponse {
  terms?: string[]
  query: string
  total: number
  truncated: boolean
  hits: TocSearchHit[]
  book_count: number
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

export type QaReviewStatus = 'auto_ok' | 'suspect' | 'unmatched' | 'confirmed' | 'rejected' | 'manual'
export type QaReviewFilter = 'all' | 'pending' | 'matched' | QaReviewStatus

export interface QaReviewSummary {
  questions: number
  answers: number
  matched: number
  auto_ok: number
  suspect: number
  unmatched: number
  confirmed: number
  rejected: number
  manual: number
}

export interface QaReviewOverviewBook extends QaReviewSummary {
  book_key: string
  book_title: string
  family: string
  is_answer_book: boolean
}

export interface QaReviewOverviewResponse {
  books: QaReviewOverviewBook[]
  totals: QaReviewSummary & { books: number }
}

export interface QaReviewMatchedAnswer {
  ans_unit_id: string | null
  ans_book_key: string
  ans_book_title: string
  ans_block_id: string
  ans_block_title: string
  ans_page: number
  ans_end_page: number
  ans_regions: { rel_page: number; pdf_page: number; col: number; bbox_norm: number[] }[]
  ans_snippet: string
  match_confidence: number
  match_method: string
}

export interface QaReviewItem {
  unit_id: string
  book_key: string
  block_id: string
  block_title: string
  label: string
  seq_in_block: number
  start_page: number
  end_page: number
  pdf_page: number
  regions: { rel_page: number; pdf_page: number; col: number; bbox_norm: number[] }[]
  plain_text: string
  meta: {
    year?: string
    exam_source?: string
    stars?: number
    qtype?: string
    answer_routing?: string
    parse_confidence?: string
    has_figure?: boolean
    anomalies?: string[]
  }
  anomalies: string[]
  review_status: QaReviewStatus
  review_note: string
  matched_answer: QaReviewMatchedAnswer | null
}

export interface QaReviewBookResponse {
  book_key: string
  book_title: string
  family: string
  summary: QaReviewSummary
  blocks: { block_id: string; title: string; page_count: number; q_count: number }[]
  total: number
  offset: number
  limit: number
  items: QaReviewItem[]
}

export interface QaReviewCandidate {
  unit_id: string
  book_key: string
  book_title: string
  block_id: string
  block_title: string
  label: string
  start_page: number
  end_page: number
  pdf_page: number
  plain_text: string
  score: number
}

export interface QaReviewCandidatesResponse {
  q_unit_id: string
  target_books: string[]
  candidates: QaReviewCandidate[]
}

export interface QaReviewSaveResponse {
  ok: boolean
  item: QaReviewItem | null
  summary: QaReviewSummary
}

export interface QaRematchResponse {
  ok: boolean
  book_key: string
  links_count: number
  summary: QaReviewSummary
}

export type LogicalChunkType =
  | 'chapter_intro'
  | 'section_header'
  | 'concept_explain'
  | 'concept_theorem'
  | 'concept_framework'
  | 'method_summary'
  | 'method_note'
  | 'pitfall_warning'
  | 'inline_demo'
  | 'worked_example'
  | 'variant_problem'
  | 'exercise'
  | 'noise'

export type LogicalChunkTypeFilter = 'all' | 'examples' | 'concepts' | 'methods' | 'exercises' | 'noise' | LogicalChunkType
export type LogicalChunkReviewStatus = 'auto' | 'auto_repaired' | 'needs_review' | 'confirmed' | 'edited'
export type LogicalChunkPartRole = 'stem' | 'figure' | 'analysis' | 'solution' | 'comment' | 'side_note' | 'body'
export type ChunkLayoutMode = 'single' | 'main_plus_margin' | 'two_col'

export interface ChunkRegion {
  rel_page: number
  pdf_page: number
  col: number
  bbox_norm: number[]
}

export interface ChunkPart {
  role: LogicalChunkPartRole
  atom_ids: number[]
  regions: ChunkRegion[]
}

export interface ChunkAtom {
  id: number
  rel_page: number
  pdf_page: number
  label: string
  bbox_norm: number[]
  text: string
}

export interface ChunkRuleCard {
  family: string
  display_name?: string
  layout_mode: ChunkLayoutMode
  rule_text: string
  intra_atom_split_re?: string
  has_override?: boolean
}

export interface LogicalChunkSummary {
  chunks: number
  examples: number
  concepts: number
  methods: number
  exercises: number
  noise: number
  needs_review: number
  auto_repaired: number
  confirmed: number
  edited: number
}

export interface LogicalChunkOverviewBook extends LogicalChunkSummary {
  book_key: string
  book_title: string
  family: string
  blocks: number
  chunked_blocks: number
  pages: number
}

export interface LogicalChunkOverviewResponse {
  books: LogicalChunkOverviewBook[]
  totals: LogicalChunkSummary & { books: number; blocks: number; chunked_blocks: number; pages: number }
}

export interface LogicalChunkItem {
  chunk_id: string
  book_key: string
  block_id: string
  block_title: string
  seq_in_block: number
  chunk_type: LogicalChunkType
  label: string
  title: string
  start_page: number
  end_page: number
  pdf_page: number
  atom_ids: number[]
  parts: ChunkPart[]
  regions: ChunkRegion[]
  atoms?: ChunkAtom[]
  md_text: string
  plain_text: string
  meta: Record<string, unknown>
  review_status: LogicalChunkReviewStatus
  review_note: string
  audit_flags: string[]
  model: string
  updated_at: string
  next_chunk_id: string | null
}

export interface LogicalChunkBookBlock {
  block_id: string
  title: string
  page_count: number
  chunk_count: number
  chunked: boolean
}

export interface LogicalChunkBookResponse {
  book_key: string
  book_title: string
  family: string
  rule_card: ChunkRuleCard
  summary: LogicalChunkSummary
  blocks: LogicalChunkBookBlock[]
  total: number
  offset: number
  limit: number
  items: LogicalChunkItem[]
}

export interface ChunkOverlayItem {
  chunk_id: string
  seq_in_block: number
  chunk_type: LogicalChunkType
  label: string
  title: string
  review_status: LogicalChunkReviewStatus
  regions: ChunkRegion[]
}

export interface ChunkOverlayResponse {
  book_key: string
  block_id: string
  rel_page: number
  chunks: ChunkOverlayItem[]
}

export interface ChunkJobStatus {
  running: boolean
  book_key: string
  block_id: string | null
  done_blocks: number
  total_blocks: number
  current_block: string
  error: string
  updated_at: string
}

export interface ChunkUpdateResponse {
  ok: boolean
  item: LogicalChunkItem
  summary: LogicalChunkSummary
}

export interface ChunkMergeResponse {
  ok: boolean
  item: LogicalChunkItem
  removed_chunk_id: string
  summary: LogicalChunkSummary
}

export interface ChunkSplitResponse {
  ok: boolean
  first: LogicalChunkItem
  second: LogicalChunkItem
  summary: LogicalChunkSummary
}

export interface ChunkBlockSceneResponse {
  book_key: string
  book_title: string
  block_id: string
  block_title: string
  page_count: number
  pdf_start: number
  family: string
  rule_card: ChunkRuleCard
  summary: LogicalChunkSummary
  chunks: LogicalChunkItem[]
  atoms: ChunkAtom[]
}

export interface ChunkRegionDeleteResponse {
  ok: boolean
  deleted: boolean
  chunk_id?: string
  item?: LogicalChunkItem
  summary: LogicalChunkSummary
}

export interface ChunkMergeManyResponse {
  ok: boolean
  item: LogicalChunkItem
  removed_chunk_ids: string[]
  summary: LogicalChunkSummary
}

export interface ChunkDeleteResponse {
  ok: boolean
  deleted_chunk_id: string
  summary: LogicalChunkSummary
}

export interface ShelfBookMeta {
  starred: boolean
  parent_book_key: string | null
  companion_kind: 'answer' | 'practice' | 'supplement' | null
  companion_label: string
  companions: Array<{
    book_key: string
    title: string
    kind: 'answer' | 'practice' | 'supplement'
    label: string
    has_source_pdf: boolean
    total_pages?: number
    block_count?: number
  }>
  box_stats: {
    curated_chunks: number
    starred_chunks: number
    curated_pages: number
    paired_questions: number
  }
}

export interface ShelfMetaResponse {
  version: number
  books: Record<string, ShelfBookMeta>
}
