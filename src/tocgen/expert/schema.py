"""SQLite schema, connection management and shared OCR store helpers."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .. import paths


DEFAULT_BOOK_PAIRS = [
 ('2027数学真题分类全刷2000/2027高考数学分类狂刷2000题主书', '2027数学真题分类全刷2000/2000题答案', 'companion_book', .98, '按章节编号一一对应'),
 ('育甲-导数解题技巧分类精讲/导数解题技巧分类精讲-178', '育甲-导数解题技巧分类精讲/导数解题技巧分类精讲-答案30', 'companion_book', .95, '同目录答案册'),
 *[(f'新高掌（2026版3+3）/新高掌-{topic}', f'新高掌（2026版3+3）/新高掌i练习-{topic}', 'practice_companion', .85, '主书与i练习配套') for topic in ('立体几何与概率统计', '函数与导数', '解析几何')],
]


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def root(ocr_dir=None):
    return Path(ocr_dir) if ocr_dir is not None else paths.ocr_vl_dir()


def ensure_schema(conn):
    conn.executescript('''
    CREATE TABLE IF NOT EXISTS blocks_ocr(book_key TEXT, block_id TEXT, title TEXT, toc_path_json TEXT,
      pdf_start INTEGER, pdf_end INTEGER, page_count INTEGER, ocr_done_pages INTEGER, md_text TEXT,
      plain_text TEXT, char_count INTEGER, updated_at TEXT, PRIMARY KEY(book_key,block_id));
    CREATE VIRTUAL TABLE IF NOT EXISTS blocks_fts USING fts5(book_key UNINDEXED, block_id UNINDEXED, title, md_text, tokenize='unicode61');
    CREATE TABLE IF NOT EXISTS expert_cards(book_key TEXT, block_id TEXT, topic TEXT, role TEXT, difficulty INTEGER,
      reading_order_rank INTEGER, core_concepts_json TEXT, methods_json TEXT, summary TEXT, pitfall_notes TEXT,
      typical_problems_json TEXT, updated_at TEXT, PRIMARY KEY(book_key,block_id));
    CREATE TABLE IF NOT EXISTS book_pairs(q_book_key TEXT, ans_book_key TEXT, pair_type TEXT, confidence REAL,
      note TEXT, PRIMARY KEY(q_book_key,ans_book_key));
    CREATE TABLE IF NOT EXISTS qa_links(id INTEGER PRIMARY KEY AUTOINCREMENT, q_book_key TEXT, q_block_id TEXT,
      q_label TEXT, q_page INTEGER, q_snippet TEXT, ans_book_key TEXT, ans_block_id TEXT, ans_page INTEGER,
      ans_snippet TEXT, match_confidence REAL, match_method TEXT, updated_at TEXT,
      q_unit_id TEXT, ans_unit_id TEXT, q_regions_json TEXT, ans_regions_json TEXT);
    CREATE INDEX IF NOT EXISTS qa_question ON qa_links(q_book_key,q_block_id);
    CREATE TABLE IF NOT EXISTS qa_units(unit_id TEXT PRIMARY KEY, book_key TEXT NOT NULL, block_id TEXT NOT NULL,
      unit_kind TEXT NOT NULL, label TEXT NOT NULL, seq_in_block INTEGER NOT NULL,
      start_page INTEGER NOT NULL, end_page INTEGER NOT NULL, regions_json TEXT NOT NULL,
      md_text TEXT NOT NULL, plain_text TEXT NOT NULL, meta_json TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS qa_units_block ON qa_units(book_key, block_id, unit_kind, seq_in_block);
    CREATE TABLE IF NOT EXISTS qa_reviews(
      q_book_key TEXT NOT NULL,
      q_block_id TEXT NOT NULL,
      q_unit_id TEXT NOT NULL,
      q_label TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL,
      override_ans_unit_id TEXT,
      override_ans_book_key TEXT,
      override_ans_block_id TEXT,
      note TEXT NOT NULL DEFAULT '',
      updated_at TEXT NOT NULL,
      PRIMARY KEY(q_book_key, q_block_id, q_unit_id)
    );
    CREATE INDEX IF NOT EXISTS qa_reviews_book ON qa_reviews(q_book_key, status);
    CREATE TABLE IF NOT EXISTS block_atoms(
      book_key TEXT NOT NULL,
      block_id TEXT NOT NULL,
      atoms_json TEXT NOT NULL,
      atom_count INTEGER NOT NULL,
      updated_at TEXT NOT NULL,
      PRIMARY KEY(book_key, block_id)
    );
    CREATE TABLE IF NOT EXISTS logical_chunks(
      chunk_id TEXT PRIMARY KEY,
      book_key TEXT NOT NULL,
      block_id TEXT NOT NULL,
      seq_in_block INTEGER NOT NULL,
      chunk_type TEXT NOT NULL,
      label TEXT NOT NULL DEFAULT '',
      title TEXT NOT NULL DEFAULT '',
      start_page INTEGER NOT NULL,
      end_page INTEGER NOT NULL,
      atom_ids_json TEXT NOT NULL,
      parts_json TEXT NOT NULL,
      regions_json TEXT NOT NULL,
      md_text TEXT NOT NULL DEFAULT '',
      plain_text TEXT NOT NULL DEFAULT '',
      meta_json TEXT NOT NULL DEFAULT '{}',
      review_status TEXT NOT NULL DEFAULT 'auto',
      review_note TEXT NOT NULL DEFAULT '',
      audit_flags_json TEXT NOT NULL DEFAULT '[]',
      model TEXT NOT NULL DEFAULT '',
      updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_chunks_book_block ON logical_chunks(book_key, block_id, seq_in_block);
    CREATE INDEX IF NOT EXISTS idx_chunks_book_status ON logical_chunks(book_key, review_status);
    ''')
    existing_cols = {r[1] for r in conn.execute('PRAGMA table_info(qa_links)')}
    for col in ('q_unit_id', 'ans_unit_id', 'q_regions_json', 'ans_regions_json'):
        if col not in existing_cols:
            conn.execute(f'ALTER TABLE qa_links ADD COLUMN {col} TEXT')
    conn.executemany('INSERT OR IGNORE INTO book_pairs VALUES(?,?,?,?,?)', DEFAULT_BOOK_PAIRS)


@contextmanager
def connect(ocr_dir=None):
    db = root(ocr_dir) / 'expert_library.db'
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('PRAGMA journal_mode=WAL')
        ensure_schema(conn)
        conn.commit()
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _title(key):
    return key.rsplit('/', 1)[-1]


def _parse_json_safe(raw, fallback):
    try:
        return json.loads(raw) if raw else fallback
    except (ValueError, TypeError):
        return fallback
