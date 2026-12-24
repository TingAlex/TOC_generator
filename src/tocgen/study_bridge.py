"""Convert local study selections into immutable original-PDF anchors."""
import hashlib
import json
import math
import re
from datetime import datetime, timezone
from functools import lru_cache
from http.client import HTTPConnection
import fitz
from . import library, paths


@lru_cache(maxsize=128)
def _digest(path, size, mtime, ctime):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def fingerprint(path):
    s = path.stat()
    return _digest(path, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def box_values(values):
    x,y,w,h = map(float, values)
    if not all(math.isfinite(v) for v in (x,y,w,h)) or min(x,y)<0 or min(w,h)<=0 or max(x+w,y+h)>1.00000001:
        raise ValueError('选区坐标越界')
    return [x,y,min(1-x,w),min(1-y,h)]


def render(q):
    key = library._book(q['book'][0])
    path = paths.source_pdf(key)
    if fingerprint(path) != q['sha256'][0]:
        raise ValueError('原书版本发生变化，请重新核对定位')
    page = int(q['page'][0])
    box = box_values(q['box'][0].split(',')) if 'box' in q else None
    with library._LOCK, fitz.open(path) as doc:
        if not 1 <= page <= len(doc):
            raise ValueError('PDF 页码越界')
        leaf = doc[page-1]
        rect = leaf.rect
        if box:
            x,y,w,h = box
            rect = fitz.Rect(x*rect.width,y*rect.height,(x+w)*rect.width,(y+h)*rect.height)
        return leaf.get_pixmap(dpi=180,clip=rect,alpha=False).tobytes('png')


def _region_box(pdf, region):
    page = pdf[region['pdf_page'] - 1]
    rect = library._readable_unit_rect(page, region['bbox_norm'])
    w, h = page.rect.width, page.rect.height
    return [rect.x0/w, rect.y0/h, rect.width/w, rect.height/h]


def read_saved_ocr(anchors, kind):
    # Historical clips may have no unit ID. Never infer one from the title alone.
    from . import expert_db
    if kind not in ('question', 'answer') or not isinstance(anchors, list) or not 1 <= len(anchors) <= 40:
        raise ValueError('无效的题答选区')
    key, block, _ = library._block(anchors[0]['book_key'], anchors[0]['block_id'])
    path = paths.source_pdf(key)
    digest = fingerprint(path)
    for a in anchors:
        if a['sha256'] != digest or a['book_key'] != key or a['block_id'] != block['block_id']:
            raise ValueError('原书或章节已变更')
        if not a.get('box') or not 1 <= a['rel_page'] <= block['page_count'] or a['page'] != block['pdf_start']+a['rel_page']-1:
            return ''
    def matches(pdf, a, r):
        if a['page'] != r['pdf_page']:
            return False
        x,y,right,bottom=r['bbox_norm']
        box=box_values(a['box'])
        def same(candidate):
            return all(abs(v-w)<0.00001 for v,w in zip(box, candidate))
        if same([x,y,right-x,bottom-y]):
            return True
        # The adaptive crop expands at most 2% vertically and 1% horizontally.
        if abs(box[1]-y)>.021 or abs(box[0]-x)>.011:
            return False
        return same(_region_box(pdf,r))
    found=[]
    candidates=expert_db.list_block_units(key,block['block_id'],kind)
    with library._LOCK, fitz.open(path) as pdf:
        for unit in candidates:
            regions=unit.get('regions') or []
            if len(anchors)==len(regions) and all(matches(pdf,a,r) for a,r in zip(anchors,regions)):
                found.append(unit.get('md_text') or '')
    return found[0][:20000] if len(found)==1 else ''


def to_clip(item, *, is_answer=False):
    uid = item['id']
    if not re.fullmatch('[a-zA-Z0-9_-]{1,80}', uid):
        raise ValueError('收藏 ID 无效')
    anchors = []
    for part in item['parts']:
        old = part['block']
        with library._LOCK:
            try:
                key,b,_ = library._block(old['book_key'], old['block_uid'])
            except (KeyError,FileNotFoundError,ValueError) as exc:
                raise ValueError('章节已变化，请核对原书后再同步') from exc
        n = part['n']
        if type(n) is not int or not 1 <= n <= b['page_count'] or b['printed_start']+n-1!=part['printed']:
            raise ValueError('章节页码已变化，请核对原书后再同步')
        anchor = dict(sha256=fingerprint(paths.source_pdf(key)), page=b['pdf_start']+n-1,
                      book_key=key,block_id=b['block_id'],rel_page=n)
        if part.get('box'):
            anchor['box'] = box_values(part['box'][k] for k in 'xywh')
        if not anchors:
            source = dict(kind='block',book_key=key,block_id=b['block_id'],book_title=old['book_title'],
                          block_title=b['title'],pages=[n,n])
        if key==source['book_key'] and b['block_id']==source['block_id']:
            source['pages']=[min(source['pages'][0],n),max(source['pages'][1],n)]
        anchors.append(anchor)
    if not anchors:
        raise ValueError('收藏内容为空')
    stamp = datetime.fromtimestamp(item['updated']/1000, timezone.utc).isoformat()
    clip = dict(clip_id='clip_'+uid,title=item['title'],md_note=item['note'],source=source,
                anchors=anchors,updated_at=stamp,created_at=stamp,tags=[item['kind']],status='collected')
    if item.get('unitId'):
        from . import expert_db
        unit=expert_db.get_unit(item['unitId'])
        if unit and unit['unit_kind']==('answer' if is_answer else 'question') and unit['book_key']==source['book_key'] and unit['block_id']==source['block_id']:
            regions=unit['regions']
            def same(a,r):
                x,y,right,bottom=r['bbox_norm']
                return (a['book_key']==unit['book_key'] and a['page']==r['pdf_page'] and a.get('box') and
                        all(abs(v-w)<0.0001 for v,w in zip(a['box'],[x,y,right-x,bottom-y])))
            if len(regions)==len(anchors) and all(same(a,r) for a,r in zip(anchors,regions)):
                clip['ocr_answer' if is_answer else 'ocr_stem']=(unit.get('md_text') or '')[:20000]
                with library._LOCK, fitz.open(paths.source_pdf(unit['book_key'])) as pdf:
                    for anchor, region in zip(anchors, regions):
                        anchor['box'] = _region_box(pdf, region)
    if item.get('answers'):
        answer = to_clip({**item, 'unitId':item.get('answerUnitId'), 'answers':None, 'parts':item['answers']}, is_answer=True)
        clip.update(answer=answer['source'],answer_anchors=answer['anchors'],ocr_answer=answer.get('ocr_answer',''))
    return clip


def publish(items):
    clips = [to_clip(i) for i in items]
    conn = HTTPConnection('127.0.0.1',8791,timeout=20)
    try:
        conn.request('POST','/api/study/clips',json.dumps(dict(clips=clips),ensure_ascii=False).encode(),
                     {'Content-Type':'application/json'})
        response = conn.getresponse()
        if response.status not in (200,201):
            raise ValueError(f'教学工作台未接收收藏（HTTP {response.status}）')
        result = json.load(response)
        return dict(inserted=result['inserted'], skipped=result['skipped'])
    except OSError as e:
        raise ValueError('无法连接教学工作台 8791，本地收藏已保留，可重试') from e
    finally:
        conn.close()
