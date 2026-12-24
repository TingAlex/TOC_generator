"""Public API for the local OCR knowledge store."""

from .schema import DEFAULT_BOOK_PAIRS, now, root, ensure_schema, connect
from .ingest import (
    BRACKET_UNIT_RE, GENERAL_UNIT_RE, SECTION_BREAK_RE, INLINE_SOL_RE, ingest_book_blocks,
    page_texts, LABEL, SOLUTION, extract_entries, chapter, paired_books,
    corresponding_block,
)
from .qa_review import (
    get_unit, list_block_units, match_block_answers, qa_review_overview, qa_review_book,
    qa_review_candidates, save_qa_review, rematch_book, save_qa_unit_regions,
    bind_qa_unit_answer,
)
from .cards import (
    get_ocr_status, upsert_expert_card, list_expert_cards, get_block_expert,
    search_expert, block_signals,
)
from .chunks import (
    CHUNK_TYPE_GROUPS, VALID_CHUNK_TYPES, VALID_CHUNK_REVIEW_STATUSES, get_chunk,
    get_block_atoms, save_block_chunks, chunk_review_overview, chunk_review_book,
    chunk_page_overlay, update_chunk_review, merge_chunks, split_chunk, chunk_block_scene,
    update_chunk_region, add_chunk_region, delete_chunk_region, create_chunk,
    merge_many_chunks, append_atoms_to_chunk, delete_chunk,
)

__all__ = [
    'DEFAULT_BOOK_PAIRS', 'now', 'root', 'ensure_schema', 'connect',
    'BRACKET_UNIT_RE', 'GENERAL_UNIT_RE', 'SECTION_BREAK_RE', 'INLINE_SOL_RE',
    'ingest_book_blocks', 'page_texts', 'LABEL', 'SOLUTION', 'extract_entries', 'chapter',
    'paired_books', 'corresponding_block',
    'get_unit', 'list_block_units', 'match_block_answers', 'qa_review_overview',
    'qa_review_book', 'qa_review_candidates', 'save_qa_review', 'rematch_book',
    'save_qa_unit_regions', 'bind_qa_unit_answer',
    'get_ocr_status', 'upsert_expert_card', 'list_expert_cards', 'get_block_expert',
    'search_expert', 'block_signals',
    'CHUNK_TYPE_GROUPS', 'VALID_CHUNK_TYPES', 'VALID_CHUNK_REVIEW_STATUSES', 'get_chunk',
    'get_block_atoms', 'save_block_chunks', 'chunk_review_overview', 'chunk_review_book',
    'chunk_page_overlay', 'update_chunk_review', 'merge_chunks', 'split_chunk',
    'chunk_block_scene', 'update_chunk_region', 'add_chunk_region', 'delete_chunk_region',
    'create_chunk', 'merge_many_chunks', 'append_atoms_to_chunk', 'delete_chunk',
]
