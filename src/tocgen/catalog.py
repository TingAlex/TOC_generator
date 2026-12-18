"""Lightweight, editable book profiles. No OCR or model runtime is involved."""
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import _lock, paths, split_plan, toc

LOCK = threading.RLock()
ROLE_ORDER = dict(textbook=0, framework=1, logic=2, practice=3, topic_deep=4, handbook=5, answer=6)
TOPIC_WORDS = {
    "立体几何": ("立体几何", "空间向量", "空间角", "外接球", "内切球", "截面", "空间几何体"),
    "解析几何": ("解析几何", "直线和圆", "直线及其方程", "圆及其方程", "圆的方程", "坐标法"),
    "圆锥曲线": ("圆锥", "椭圆", "双曲线", "抛物线"),
    "函数与导数": ("导数", "函数", "函数的概念", "函数的性质", "指数函数", "对数函数", "函数与导数"),
    "三角函数与解三角形": ("三角函数", "解三角形", "三角恒等", "三角与向量", "正弦定理", "余弦定理"),
    "数列与不等式": ("数列", "不等式", "等差", "等比"),
    "概率与统计": ("概率", "统计", "随机变量", "计数原理", "排列", "组合", "二项式", "期望", "方差"),
    "平面向量与复数": ("平面向量", "复数", "三角与向量", "平面几何", "向量的数量积"),
}
TOPICS = {"全科综合", *TOPIC_WORDS}


def now():
    return datetime.now(timezone.utc).isoformat()


def validate_key(book: str) -> str:
    key = paths.checked_stem(book)
    for root in (paths.books_work(), paths.books_todo(), paths.books_done()):
        paths.within(root / key, root)
    return key


def is_archived(book):
    p = paths.boundaries_dir(book) / 'review_pages.json'
    return p.exists() and json.loads(p.read_text(encoding='utf-8-sig')).get('book_status') == 'archived'


def active_books():
    return [b for b in paths.iter_work_books() if not is_archived(b)]


def topics_in(text):
    text = re.sub(r'\s+', '', text)
    found = [t for t, words in TOPIC_WORDS.items()
             if any(w in (text.replace('三角函数', '') if t == '函数与导数' else text) for w in words)]
    if '圆锥曲线' in found and '解析几何' not in found:
        found.insert(0, '解析几何')
    return found


def infer_book_profile(book_key: str, toc_entries: list[dict] | None = None) -> dict:
    key = validate_key(book_key)
    title = key.split('/')[-1]
    role = 'topic_deep'
    for candidate, words in (
        ('answer', ('答案',)), ('framework', ('框架', '知识清单')),
        ('logic', ('解题逻辑', '分类精讲')), ('practice', ('必刷题', '狂刷', '狂K', '新高掌', '真题精编')),
        ('textbook', ('教材', '教参', '教师用书')), ('handbook', ('大招', '统一定理新100', '120讲'))):
        if any(w in key for w in words):
            role = candidate
            break
    # Explicit topic names take precedence over incidental TOC mentions.
    topics = topics_in(key)
    if any(w in key for w in ('全科', '知识清单', '大招册', '120讲', '提分课堂', '更高更妙', '真题', '必刷题', '全刷2000')):
        topics = ['全科综合']
    elif role == 'textbook' or not topics:
        entries = toc_entries or []
        # Chapter/section headings avoid software appendices and incidental examples.
        headings = [e['title'] for e in entries if e['level'] <= 2 and not any(w in e['title'] for w in
                    ('附录', '软件', 'GeoGebra', '探究与发现', '阅读与思考', '文献阅读', '信息技术'))]
        topics = topics_in(' '.join(headings)) or ['全科综合']
        if len(topics) >= 6:
            topics = ['全科综合']
    difficulty = dict(textbook=1, framework=2, logic=3, practice=3, topic_deep=4, handbook=4, answer=3)[role]
    purpose = dict(textbook='建立定义与基础概念', framework='梳理知识框架', logic='掌握通法与解题逻辑',
                   practice='同步训练与巩固', topic_deep='专题深化与拔高', handbook='按标题检索技巧与结论', answer='核对习题参考答案')[role]
    return dict(title=title, series=key.rpartition('/')[0], topics=topics, role=role,
                difficulty=difficulty, reading_mode='reference' if role in ('handbook', 'answer') else 'linear',
                summary=f"围绕{'、'.join(topics)}，{purpose}。", manual=False)


def atomic_json(path: Path, data):
    content = (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode('utf-8')
    old = path.read_bytes() if path.exists() else None
    split_plan._atomic_write(path, content)
    try:
        if json.loads(path.read_text(encoding='utf-8-sig')) != data:
            raise ValueError('JSON 回读校验失败')
    except Exception:
        if old is None:
            path.unlink(missing_ok=True)
        else:
            split_plan._atomic_write(path, old)
        raise


def validate_profile(p):
    if not isinstance(p, dict) or set(p) != {'title', 'series', 'topics', 'role', 'difficulty', 'reading_mode', 'summary', 'manual'}:
        raise ValueError('画像字段非法')
    if any(not isinstance(p[k], str) for k in ('title', 'series', 'summary')) or not p['title'].strip():
        raise ValueError('书名、系列和说明须为字符串')
    if not isinstance(p['role'], str) or p['role'] not in ROLE_ORDER or p['reading_mode'] not in ('linear', 'reference'):
        raise ValueError('角色或阅读模式非法')
    if type(p['difficulty']) is not int or not 1 <= p['difficulty'] <= 5 or type(p['manual']) is not bool:
        raise ValueError('难度须为 1..5 的整数，manual 须为布尔值')
    if not isinstance(p['topics'], list) or not p['topics'] or any(not isinstance(t, str) or t not in TOPICS for t in p['topics']):
        raise ValueError('专题标签非法')
    return p


def load_catalog():
    p = paths.book_catalog_path()
    return json.loads(p.read_text(encoding='utf-8-sig')) if p.exists() else dict(version=1, books={})


def save_catalog(data):
    with LOCK, _lock.file_lock(paths.book_catalog_path()):
        if data.get('version') != 1 or not isinstance(data.get('books'), dict):
            raise ValueError('书目 schema 非法')
        for key, profile in data['books'].items():
            validate_key(key)
            validate_profile(profile)
        atomic_json(paths.book_catalog_path(), data)
    return data


def sync_catalog():
    with LOCK, _lock.file_lock(paths.book_catalog_path()):
        old = load_catalog()['books']
        books = {b: old[b] if old.get(b, {}).get('manual') else infer_book_profile(b, toc.load_file(paths.toc_parsed_path(b)))
                 for b in active_books()}
        return save_catalog(dict(version=1, books=books, synced_at=now()))


def update_book_profile(book_key: str, patch: dict) -> dict:
    key = validate_key(book_key)
    with LOCK, _lock.file_lock(paths.book_catalog_path()):
        if key not in active_books():
            raise FileNotFoundError('书籍不存在或已归档')
        data = load_catalog()
        if not isinstance(patch, dict):
            raise ValueError('patch 须为对象')
        p = dict(data['books'].get(key) or infer_book_profile(key, toc.load_file(paths.toc_parsed_path(key))))
        p.update(patch)
        p['manual'] = True
        validate_profile(p)
        data['books'][key] = p
        save_catalog(data)
        return p
