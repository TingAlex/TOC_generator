"""Virtual sections, metadata-only shelf planning and on-demand PDF rendering."""
from collections import OrderedDict
import hashlib
import re
from pathlib import Path
from urllib.parse import quote

import fitz
from . import boundary, catalog, paths, registry, split, split_plan, toc

_LOCK = split_plan.DATA_LOCK
BLOCK_UID_RE = re.compile(r'blk_[0-9a-f]{16}')
_PAGE_CACHE = OrderedDict()
_UNIT_IMAGE_CACHE = OrderedDict()
_DETAIL_CACHE = OrderedDict()
_REGISTRY_CACHE = OrderedDict()
PAGE_CACHE_SIZE = 64
PAGE_CACHE_BYTES = 64 * 1024 * 1024


def make_block_uid(book_key: str, printed_page: int, title: str, occ: int = 0) -> str:
    raw = f'{book_key}\0{printed_page}\0{title}\0{occ}'.encode('utf-8')
    return 'blk_' + hashlib.sha256(raw).hexdigest()[:16]


def _load_registry():
    """Read Excel once per data root/file revision, including missing files."""
    path = paths.books_config_path().resolve()
    stat = path.stat() if path.exists() else None
    key = (path, stat.st_mtime_ns if stat else None, stat.st_size if stat else None)
    with _LOCK:
        if key not in _REGISTRY_CACHE:
            _REGISTRY_CACHE[key] = registry.load()
        _REGISTRY_CACHE.move_to_end(key)
        while len(_REGISTRY_CACHE) > 4:
            _REGISTRY_CACHE.popitem(last=False)
        return _REGISTRY_CACHE[key]


def _book(key):
    key = catalog.validate_key(key)
    if (key.split('/')[0].lower() == 'backups' or not paths.toc_parsed_path(key).is_file()
            or catalog.is_archived(key)):
        raise FileNotFoundError('书籍不存在或已归档')
    return key


def _signature(key):
    files = [paths.source_pdf(key), paths.toc_parsed_path(key), paths.split_plan_path(key),
             paths.boundary_overlap_path(key), paths.boundary_mask_path(key), paths.books_config_path()]
    signature = []
    for path in files:
        resolved = str(path.resolve())
        try:
            stat = path.stat()
        except FileNotFoundError:
            signature.append((resolved, None))
        else:
            signature.append((resolved, stat.st_mtime_ns, stat.st_size))
    return tuple(signature)


def _layout(key, level=3):
    with _LOCK:
        signature = (key, level, _signature(key))
        if signature in _DETAIL_CACHE:
            _DETAIL_CACHE.move_to_end(signature)
            return _DETAIL_CACHE[signature]
        filtered, from_plan = split_plan.effective_entries(key, level=level, skip_same_page_parent=True)
        toc.check_nondecreasing(filtered)
        effective_skip = not from_plan
        plan, _ = split_plan.load_plan(key, default_level=level)
        items = plan['items']
        offset = _load_registry().get(paths.book_key(key), {}).get('offset', 0) or 0
        total = _total_pages(paths.source_pdf(key))
        overlap, masks = split.load_boundary_overlap(key), split.load_boundary_mask(key)
        boundaries = boundary.compute_mask_boundaries(filtered, offset, total, overlap, skip_same_page_parent=effective_skip)
        sections = split._section_ranges(filtered, offset, total, overlap,
                    exclude_next={k for k, v in masks.items() if v.exclude_next}, skip_same_page_parent=effective_skip)
        section_masks = split._section_masks(sections, boundaries, masks)
        blocks, starts = [], []
        emitted = boundary._emitted_entries(filtered, skip_same_page_parent=effective_skip)
        occ_counts, occ_by_index = {}, {}
        for idx, item in enumerate(items):
            tag = (item['page'], item['title'])
            occ_by_index[idx] = occ_counts.get(tag, 0)
            occ_counts[tag] = occ_by_index[idx] + 1
        # 排序序号只对应实际拆出的节点。按标题查找会把同名折叠行误标为起点。
        selected = [i for i, item in enumerate(items) if item['split']]
        visible = [(i, e, parent) for i, (e, parent) in zip(selected, emitted, strict=True)
                   if 1 <= e['page'] + offset <= total]
        for seq, (section, node) in enumerate(zip(sections, visible, strict=True), 1):
            title, start, end, lv = section
            index, entry, parent = node
            starts.append(index)
            uid = make_block_uid(key, entry['page'], entry['title'], occ_by_index[index])
            blocks.append(dict(block_id=f'{seq:03d}', block_uid=uid, seq=seq, title=title,
                heading_title=entry.get('heading_title') or parent or title, alias_titles=entry.get('alias_titles', []), level=lv,
                printed_start=start-offset, printed_end=end-offset, pdf_start=start, pdf_end=end,
                page_count=end-start+1, has_start_mask=(seq-1, 'start') in section_masks,
                has_end_mask=(seq-1, 'end') in section_masks, toc_path=[], sub_headings=[]))
        stack, toc_items = [], []
        start_map = {idx: b for idx, b in zip(starts, blocks)}
        # 只把连续、同页且层级严格递增的父标题归给首个子块。
        parents = {}
        for i, block in start_map.items():
            j = i - 1
            while (j >= 0 and not items[j]['split'] and items[j]['page'] == items[i]['page']
                   and items[j]['level'] < items[j + 1]['level']):
                parents[j] = block
                j -= 1
        owner = None
        for i, item in enumerate(items):
            while stack and stack[-1]['level'] >= item['level']:
                stack.pop()
            chain = [x['title'] for x in stack] + [item['title']]
            if i in start_map:
                owner = start_map[i]
                owner['toc_path'] = chain
            # Skipped ancestor shells on the same page belong to their first child.
            target = owner
            if i not in start_map:
                target = parents.get(i, owner)
                if target is not None and target is owner:
                    target['sub_headings'].append(item['title'])
            toc_items.append(dict(level=item['level'], title=item['title'], page=item['page'],
                                  block_id=target['block_id'] if target else None,
                                  block_uid=target['block_uid'] if target else None,
                                  is_split=i in start_map))
            stack.append(item)
        for b in blocks:
            b['sub_headings'] = list(dict.fromkeys(b['sub_headings'] + b['alias_titles']))
        result = (blocks, toc_items, section_masks)
        _DETAIL_CACHE[signature] = result
        while len(_DETAIL_CACHE) > 64:
            _DETAIL_CACHE.popitem(last=False)
        return result


def _match_book_bindings(key: str, blocks: list[dict], all_bindings: list[dict]):
    by_uid = {b['block_uid']: b for b in blocks}
    by_id = {b['block_id']: b for b in blocks}
    matched, detached = {}, []
    for rec in all_bindings:
        if rec.get('book_key') != key:
            continue
        uid = rec.get('block_uid')
        target = by_uid.get(uid) if uid else by_id.get(rec.get('block_id'))
        if target is not None:
            matched[target['block_uid']] = rec
        else:
            item = dict(rec)
            p = rec.get('printed_start')
            if type(p) is int:
                cover = next((b for b in blocks if b['printed_start'] <= p <= b['printed_end']), None)
                if cover is not None:
                    item['covered_by_block_id'] = cover['block_id']
                    item['covered_by_block_uid'] = cover['block_uid']
            detached.append(item)
    return matched, detached


def book_detail(book_key: str, *, level=3):
    from . import onenote_blocks
    key = _book(book_key)
    blocks, items, _ = _layout(key, level)
    profile = catalog.load_catalog()['books'].get(key) or catalog.infer_book_profile(key, items)
    matched, detached = _match_book_bindings(key, blocks, onenote_blocks.load_bindings())
    return dict(book_key=key, title=profile['title'], profile=profile,
                blocks=[dict(b, binding=matched.get(b['block_uid'])) for b in blocks],
                detached_bindings=detached, toc_items=items)


def list_books():
    from . import onenote_blocks
    data = catalog.load_catalog()
    counts = {}
    for binding in onenote_blocks.load_bindings():
        key = binding['book_key']
        counts[key] = counts.get(key, 0) + 1
    books = []
    for key in catalog.active_books():
        profile = data['books'].get(key) or catalog.infer_book_profile(key, toc.load_file(paths.toc_parsed_path(key)))
        item = dict(book_key=key, title=profile['title'], profile=profile, binding_count=counts.get(key, 0))
        try:
            source = paths.source_pdf(key)
        except FileNotFoundError as e:
            item.update(has_source_pdf=False, unavailable_reason=str(e))
        else:
            item['has_source_pdf'] = True
            try:
                blocks, _, _ = _layout(key)
                item['block_count'] = len(blocks)
                # Reuse the same source metadata cache as layout computation.
                item['total_pages'] = _total_pages(source)
            except (OSError, ValueError, RuntimeError) as e:
                item['unavailable_reason'] = f'无法读取书籍元数据：{e}'
        books.append(item)
    return dict(books=books, catalog_synced_at=data.get('synced_at'))


_PDF_METADATA_CACHE = OrderedDict()


def _total_pages(source):
    stat = source.stat()
    key = (str(source.resolve()), stat.st_mtime_ns, stat.st_size)
    with _LOCK:
        if key not in _PDF_METADATA_CACHE:
            with fitz.open(source) as src:
                _PDF_METADATA_CACHE[key] = len(src)
        _PDF_METADATA_CACHE.move_to_end(key)
        while len(_PDF_METADATA_CACHE) > 64:
            _PDF_METADATA_CACHE.popitem(last=False)
        return _PDF_METADATA_CACHE[key]


def _block(key, block_ref):
    key = _book(key)
    if not isinstance(block_ref, str) or not (re.fullmatch(r'\d{3,}', block_ref) or BLOCK_UID_RE.fullmatch(block_ref)):
        raise ValueError('块编号非法')
    blocks, _, masks = _layout(key)
    field = 'block_uid' if block_ref.startswith('blk_') else 'block_id'
    b = next((b for b in blocks if b[field] == block_ref), None)
    if b is None:
        raise FileNotFoundError('虚拟块不存在')
    return key, b, masks


def _apply(doc, b, masks):
    i = b['seq'] - 1
    if (i, 'start') in masks:
        split._mask_boundary_page(doc[0], masks[i, 'start'], 'pdf2_first')
    if (i, 'end') in masks:
        split._mask_boundary_page(doc[-1], masks[i, 'end'], 'pdf1_last')


def render_block_page(book_key: str, block_id: str, rel_page: int, *, dpi: int = 144) -> bytes:
    if type(dpi) is not int or not 36 <= dpi <= 220:
        raise ValueError('dpi 须为 36..220 的整数')
    with _LOCK:
        key, b, masks = _block(book_key, block_id)
        if type(rel_page) is not int or not 1 <= rel_page <= b['page_count']:
            raise ValueError('块内页码越界')
        cache_key = (key, b['block_uid'], rel_page, dpi, _signature(key))
        if cache_key in _PAGE_CACHE:
            _PAGE_CACHE.move_to_end(cache_key)
            return _PAGE_CACHE[cache_key]
        with fitz.open(paths.source_pdf(key)) as src, fitz.open() as tmp:
            n = b['pdf_start'] + rel_page - 2
            tmp.insert_pdf(src, from_page=n, to_page=n)
            idx = b['seq'] - 1
            if rel_page == 1 and (idx, 'start') in masks:
                split._mask_boundary_page(tmp[0], masks[idx, 'start'], 'pdf2_first')
            if rel_page == b['page_count'] and (idx, 'end') in masks:
                split._mask_boundary_page(tmp[0], masks[idx, 'end'], 'pdf1_last')
            png = tmp[0].get_pixmap(dpi=dpi, alpha=False).tobytes('png')
        _PAGE_CACHE[cache_key] = png
        while len(_PAGE_CACHE) > PAGE_CACHE_SIZE or sum(map(len, _PAGE_CACHE.values())) > PAGE_CACHE_BYTES:
            _PAGE_CACHE.popitem(last=False)
        return png


def render_unit_image(unit_id: str, *, dpi: int = 180) -> bytes:
    """Render cropped and vertically stitched PNG for a logical question/answer unit."""
    if type(dpi) is not int or not 72 <= dpi <= 240:
        raise ValueError('dpi 须为 72..240 的整数')
    from . import expert_db
    unit = expert_db.get_unit(unit_id)
    if unit is None or not unit.get('regions'):
        raise FileNotFoundError('逻辑题块不存在或暂无区域坐标')
    with _LOCK:
        key, b, masks = _block(unit['book_key'], unit['block_id'])
        cache_key = (unit_id, dpi, _signature(key), unit.get('updated_at'))
        if cache_key in _UNIT_IMAGE_CACHE:
            _UNIT_IMAGE_CACHE.move_to_end(cache_key)
            return _UNIT_IMAGE_CACHE[cache_key]
        crops = []
        with fitz.open(paths.source_pdf(key)) as src:
            idx = b['seq'] - 1
            for reg in unit['regions']:
                rel_page = int(reg['rel_page'])
                if not 1 <= rel_page <= b['page_count']:
                    continue
                bbox = reg['bbox_norm']
                if not bbox or len(bbox) != 4:
                    continue
                with fitz.open() as tmp:
                    n = b['pdf_start'] + rel_page - 2
                    tmp.insert_pdf(src, from_page=n, to_page=n)
                    page = tmp[0]
                    if rel_page == 1 and (idx, 'start') in masks:
                        split._mask_boundary_page(page, masks[idx, 'start'], 'pdf2_first')
                    if rel_page == b['page_count'] and (idx, 'end') in masks:
                        split._mask_boundary_page(page, masks[idx, 'end'], 'pdf1_last')
                    r = page.rect
                    x0 = max(0.0, bbox[0] - 0.010)
                    y0 = max(0.0, bbox[1] - 0.0025)
                    x1 = min(1.0, bbox[2] + 0.010)
                    y1 = min(1.0, bbox[3] + 0.0025)
                    clip = fitz.Rect(r.x0 + r.width * x0, r.y0 + r.height * y0,
                                     r.x0 + r.width * x1, r.y0 + r.height * y1)
                    if clip.width <= 1 or clip.height <= 1:
                        continue
                    crops.append(page.get_pixmap(clip=clip, dpi=dpi, alpha=False))
        if not crops:
            raise FileNotFoundError('逻辑题块区域无效')
        if len(crops) == 1:
            png = crops[0].tobytes('png')
        else:
            margin, gap = 16, 18
            total_w = max(c.width for c in crops) + margin * 2
            total_h = sum(c.height for c in crops) + margin * 2 + gap * (len(crops) - 1)
            with fitz.open() as canvas:
                cpage = canvas.new_page(width=total_w, height=total_h)
                y = float(margin)
                for i, cp in enumerate(crops):
                    if i > 0:
                        sep_y = y - gap / 2.0
                        cpage.draw_line(fitz.Point(margin, sep_y), fitz.Point(total_w - margin, sep_y),
                                        color=(0.82, 0.85, 0.90), width=1.0)
                    cpage.insert_image(fitz.Rect(margin, y, margin + cp.width, y + cp.height), pixmap=cp)
                    y += cp.height + gap
                png = cpage.get_pixmap(dpi=72, alpha=False).tobytes('png')
        _UNIT_IMAGE_CACHE[cache_key] = png
        while len(_UNIT_IMAGE_CACHE) > PAGE_CACHE_SIZE or sum(map(len, _UNIT_IMAGE_CACHE.values())) > PAGE_CACHE_BYTES:
            _UNIT_IMAGE_CACHE.popitem(last=False)
        return png


def export_block_pdf(book_key: str, block_id: str, out_path: Path | None = None) -> dict:
    with _LOCK:
        key, b, masks = _block(book_key, block_id)
        digest = hashlib.sha256(repr((key, b['block_uid'], _signature(key))).encode()).hexdigest()[:24]
        filename = f"{b['block_id']}-{re.sub(r'[<>:\"/\\|?*]', '_', b['title'])[:100]}.pdf"
        dest = Path(out_path) if out_path is not None else paths.block_cache_dir() / digest / filename
        if out_path is None:
            paths.within(dest, paths.block_cache_dir())
        if dest.resolve() == paths.source_pdf(key).resolve():
            raise ValueError('不能覆盖源 PDF')
        if out_path is not None or not dest.exists():
            with fitz.open(paths.source_pdf(key)) as src, fitz.open() as tmp:
                tmp.insert_pdf(src, from_page=b['pdf_start']-1, to_page=b['pdf_end']-1)
                _apply(tmp, b, masks)
                split_plan._atomic_write(dest, tmp.tobytes(garbage=3, deflate=True))
        return dict(pdf_path=str(dest.resolve()), filename=filename, page_count=b['page_count'], book_key=key,
                    block_id=b['block_id'], block_uid=b['block_uid'], title=b['title'])


BASKET_DIR_NAME = 'baskets'


def _basket_dir() -> Path:
    return paths.block_cache_dir() / BASKET_DIR_NAME


def export_basket_pdf(items: list[dict], *, title: str = '') -> dict:
    if not isinstance(items, list) or not 1 <= len(items) <= 50:
        raise ValueError('备课篮须包含 1 到 50 个知识块')
    if not isinstance(title, str):
        raise ValueError('讲义标题须为字符串')
    clean_title = title.strip() or '备课讲义'
    safe_prefix = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', clean_title).strip('. ')[:60] or '备课讲义'
    with _LOCK:
        resolved = []
        sig_parts = [clean_title]
        data_books = catalog.load_catalog().get('books', {})
        for item in items:
            if not isinstance(item, dict) or 'book' not in item or 'block' not in item:
                raise ValueError('备课篮条目须包含 book 与 block')
            key, b, masks = _block(item['book'], item['block'])
            sig = _signature(key)
            book_title = (data_books.get(key) or {}).get('title') or key.rsplit('/', 1)[-1]
            resolved.append((key, book_title, b, masks))
            sig_parts.append((key, b['block_uid'], sig))
        digest = hashlib.sha256(repr(sig_parts).encode('utf-8')).hexdigest()[:12]
        filename = f'{safe_prefix}-{digest}.pdf'
        basket_dir = _basket_dir()
        dest = paths.within(basket_dir / filename, basket_dir)
        total_pages = 0
        if dest.exists():
            with fitz.open(dest) as existing:
                total_pages = len(existing)
        else:
            with fitz.open() as merged:
                toc_rows = []
                opened = {}
                try:
                    for key, book_title, b, masks in resolved:
                        src = opened.get(key)
                        if src is None:
                            src = fitz.open(paths.source_pdf(key))
                            opened[key] = src
                        with fitz.open() as tmp:
                            tmp.insert_pdf(src, from_page=b['pdf_start'] - 1, to_page=b['pdf_end'] - 1)
                            _apply(tmp, b, masks)
                            start_page = len(merged) + 1
                            merged.insert_pdf(tmp)
                            toc_rows.append([1, f"{book_title} · {b['title']}", start_page])
                finally:
                    for src in opened.values():
                        src.close()
                if toc_rows:
                    merged.set_toc(toc_rows)
                total_pages = len(merged)
                split_plan._atomic_write(dest, merged.tobytes(garbage=3, deflate=True))
        return dict(
            ok=True,
            title=clean_title,
            pdf_path=str(dest.resolve()),
            filename=filename,
            download_url=f'/api/lib/basket-pdf?file={quote(filename)}',
            total_pages=total_pages,
            block_count=len(resolved),
            items=[dict(book_key=k, book_title=bt, block_id=b['block_id'], block_uid=b['block_uid'],
                        title=b['title'], page_count=b['page_count']) for k, bt, b, _ in resolved],
        )


def read_basket_pdf(filename: str) -> bytes:
    if (not isinstance(filename, str) or not filename or not filename.lower().endswith('.pdf')
            or any(tok in filename for tok in ('/', '\\', '..', ':', '\0'))):
        raise ValueError('讲义文件名非法')
    basket_dir = _basket_dir()
    target = paths.within(basket_dir / filename, basket_dir)
    if not target.is_file():
        raise FileNotFoundError('未找到已导出的备课讲义 PDF')
    return target.read_bytes()


# Each group is a concept with alternate wording, not a dependency on a tokenizer.
CONCEPTS = {
 '排列组合': ('排列组合', '排列与组合', '排列', '组合', '捆绑法', '插空法', '隔板法', '分组分配', '定序', '涂色', '染色', '错排', '相邻', '不相邻', '特殊元素'),
 '计数原理': ('计数原理', '分类加法', '分步乘法', '两个计数原理', '加法原理', '乘法原理'),
 '二项式定理': ('二项式定理', '二项式', '二项展开式', '二项式系数', '杨辉三角', '赋值法'),
 '圆锥曲线': ('解析几何', '圆锥曲线', '椭圆', '双曲线', '抛物线'),
 '定点定值': ('定点定值', '定点', '定值', '恒过定点', '定直线', '斜率和积', '斜率之和', '斜率之积', '斜率和', '斜率积', '非对称', '齐次化', '齐次式', '曲线系'),
 '齐次化': ('齐次化', '齐次式', '齐次'), '非对称': ('非对称', '不对称'),
 '极点极线': ('极点极线', '极点', '极线'), '调和点列': ('调和点列', '调和分割', '调和'),
 '阿波罗尼斯圆': ('阿波罗尼斯圆', '阿氏圆', '阿波罗尼奥斯圆'), '双切线': ('双切线', '两条切线'),
 '极值点偏移': ('极值点偏移', '极值偏移', '极值点'), '隐零点': ('隐零点', '隐形零点', '隐式零点'),
 '同构': ('同构', '同构函数'), '放缩': ('放缩', '放缩法', '缩放'),
 '洛必达': ('洛必达', '洛必塔'), '泰勒': ('泰勒', 'Taylor'),
 '外接球': ('外接球', '球的外接', '外接球半径'), '内切球': ('内切球', '内切球半径'),
 '空间角': ('空间角', '二面角', '线面角', '异面直线'), '截面': ('截面', '截面面积'),
 '动点轨迹': ('动点轨迹', '轨迹', '动点'), '裂项': ('裂项', '裂项相消'),
 '错位相减': ('错位相减', '错位相减法'), '奇偶项': ('奇偶项', '奇数项', '偶数项'),
 '条件概率': ('条件概率', '贝叶斯'), '全概率': ('全概率', '全概率公式'),
 '期望方差': ('期望方差', '期望', '方差', '数学期望'),
 '马尔可夫链': ('马尔可夫链', '马尔科夫链', '概率递推'),
}
DOMAIN_CONCEPTS = {
 '圆锥曲线': ('圆锥曲线', '定点定值', '齐次化', '非对称', '极点极线', '调和点列', '阿波罗尼斯圆', '双切线'),
 '函数与导数': ('极值点偏移', '隐零点', '同构', '洛必达', '泰勒'),
 '立体几何': ('外接球', '内切球', '空间角', '截面'),
 '数列与不等式': ('裂项', '错位相减', '奇偶项'),
 '概率与统计': ('条件概率', '全概率', '期望方差', '马尔可夫链', '排列组合', '计数原理', '二项式定理'),
}
STAGES = dict(textbook='0 · 基础概念', framework='1 · 搭骨架', logic='2 · 通法逻辑',
              practice='3 · 同步刷题', topic_deep='4 · 专题拔高', handbook='5 · 速查工具书', answer='6 · 参考答案')


DOMAIN_TERMS = {
 '圆锥曲线': ('解析几何', '圆锥曲线', '圆锥', '椭圆', '双曲线', '抛物线'),
 '函数与导数': ('函数与导数', '函数', '导数'),
 '三角函数与解三角形': ('三角函数与解三角形', '三角函数', '解三角形', '三角'),
 '立体几何': ('立体几何', '空间几何'),
 '数列与不等式': ('数列与不等式', '数列', '不等式'),
 '概率与统计': ('概率与统计', '概率统计', '概率', '统计', '计数原理', '排列组合', '二项式'),
 '平面向量与复数': ('平面向量与复数', '平面向量', '复数'),
}
CORE_FOCUS_TERMS = CONCEPTS['定点定值'][:10]


def _query_terms(query, topic_hint=None):
    raw = re.sub(r'\s+', ' ', query).strip()
    domain_terms = list(dict.fromkeys(w for words in DOMAIN_TERMS.values()
                        if any(w in raw for w in words) for w in words))
    # Keep specific phrases such as 条件概率 intact while removing broad 概率.
    protected = []
    focus_vocabulary = {w for c, words in CONCEPTS.items() if c != '圆锥曲线' for w in words}
    def protect(match):
        protected.append(match.group())
        return f'\x01{len(protected)-1}\x02'
    remainder = re.sub('|'.join(re.escape(w) for w in sorted(focus_vocabulary, key=len, reverse=True)), protect, raw, flags=re.I)
    for term in sorted({w for words in DOMAIN_TERMS.values() for w in words}, key=len, reverse=True):
        remainder = remainder.replace(term, ' ')
    for i, term in enumerate(protected):
        remainder = remainder.replace(f'\x01{i}\x02', term)
    literal_focus = [t for t in re.split(r'[\s,，、;；]+', remainder) if t]
    concepts = [c for c, words in CONCEPTS.items() if c != '圆锥曲线' and
                any(w.lower() in remainder.lower() for w in (CORE_FOCUS_TERMS if c == '定点定值' else words))]
    explicit = catalog.topics_in(raw)
    detected = explicit or list(dict.fromkeys(t for t, cs in DOMAIN_CONCEPTS.items() if any(c in concepts for c in cs)))
    if '圆锥曲线' in detected and '解析几何' not in detected:
        detected.insert(0, '解析几何')
    if topic_hint:
        detected = catalog.topics_in(topic_hint)
        if not detected and topic_hint != '全科综合':
            raise ValueError('未知专题提示')
    focus_terms = list(dict.fromkeys(literal_focus + [w for c in concepts for w in CONCEPTS[c]]))
    explicit_terms = [t for t in focus_terms if t.lower() in remainder.lower()]
    return dict(concepts=concepts, domain_terms=domain_terms, focus_terms=focus_terms, explicit_terms=explicit_terms,
                detected_topics=detected, expanded_terms=focus_terms or domain_terms)


def expand_query(query, topic_hint=None):
    """Preserve the original (matching terms, topics) interface."""
    details = _query_terms(query, topic_hint)
    return details['expanded_terms'], details['detected_topics']


def plan_topic_shelf(query: str, *, topic_hint: str | None = None, max_books: int = 20) -> dict:
    if not isinstance(query, str) or not query.strip() or type(max_books) is not int or not 1 <= max_books <= 100:
        raise ValueError('须提供查询文本，max_books 为 1..100')
    query_terms = _query_terms(query, topic_hint)
    terms, topics = query_terms['expanded_terms'], query_terms['detected_topics']
    from . import expert_db, onenote_blocks
    data = catalog.load_catalog()
    all_bindings = onenote_blocks.load_bindings()
    try:
        expert_signals = expert_db.block_signals() if paths.ocr_db_path().is_file() else {}
    except Exception:
        expert_signals = {}
    results = []
    unavailable_books = []
    for key in catalog.active_books():
        p = data['books'].get(key)
        if p is None:
            p = catalog.infer_book_profile(key, toc.load_file(paths.toc_parsed_path(key)))
        if topics and '全科综合' not in p['topics'] and not set(topics).intersection(p['topics']):
            continue
        if p['role'] == 'answer' and '答案' not in query:
            continue
        try:
            blocks, _, _ = _layout(key)
        except (OSError, ValueError, RuntimeError) as e:
            unavailable_books.append(dict(book_key=key, error=str(e)))
            continue
        matched_bindings, _ = _match_book_bindings(key, blocks, all_bindings)
        matches = []
        for b in blocks:
            sig = expert_signals.get((key, b['block_id']))
            text = ' '.join([b['title'], *b['toc_path'], *b['sub_headings']]).lower()
            hits = [t for t in terms if t.lower() in text]
            ocr_hits = []
            if sig and sig['plain_text']:
                low_plain = sig['plain_text'].lower()
                ocr_hits = [t for t in terms if t.lower() in low_plain and t not in hits]
            all_hits = hits + ocr_hits
            if not all_hits:
                continue
            score = sum((32 if t in query_terms['explicit_terms'] else 16 if t in CORE_FOCUS_TERMS else 1)
                        * (3 if t.lower() in b['title'].lower() else 1) for t in hits)
            score += sum(8 if t in query_terms['explicit_terms'] else 1 for t in ocr_hits)
            if sig and sig['has_expert_card']:
                score += 6
            extra = dict(has_expert_card=bool(sig and sig['has_expert_card']),
                         ocr_done_pages=sig['ocr_done_pages'] if sig else 0,
                         qa_count=sig['qa_count'] if sig else 0)
            matches.append({k: b[k] for k in ('block_id', 'block_uid', 'title', 'toc_path', 'printed_start', 'printed_end', 'page_count')}
                           | dict(binding=matched_bindings.get(b['block_uid']), matched_terms=all_hits, score=score) | extra)
        matches.sort(key=lambda b: (-b['score'], b['block_id']))
        name_hits = [t for t in terms if t.lower() in key.lower()]
        if not matches and not name_hits:
            continue
        reason = f"{STAGES[p['role']]}：{p['summary']}"
        if matches:
            reason += ' 命中核心块：' + '；'.join(b['title'] for b in matches[:3]) + '。'
        else:
            reason += ' 书名命中：' + '、'.join(name_hits) + '。'
        if p['role'] == 'handbook' and len(matches) > 20:
            reason += '建议作为速查工具书按标题检索，不必通读。'
        results.append(dict(book_key=key, title=p['title'], profile=p, stage_label=STAGES[p['role']], reason=reason,
                            matched_block_ids=[b['block_id'] for b in matches], matched_blocks=matches,
                            score=sum(b['score'] for b in matches)+len(name_hits)))
    results.sort(key=lambda b: (catalog.ROLE_ORDER[b['profile']['role']], b['profile']['difficulty'], -b['score'], b['title']))
    results = results[:max_books]
    for i, b in enumerate(results, 1):
        b['step'] = i
    return dict(query=query, **query_terms, books=results,
                unavailable_books=unavailable_books)
