"""Study search uses page text independently of editable logical chunks."""
import json
import re
import uuid
from datetime import datetime, timezone
from . import expert_db

TOPICS = (
    ('切点弦', '极点极线', '极线方程'), ('韦达定理', '根与系数的关系'),
    ('外接球', '外接球半径'), ('极值点偏移', '极值点偏移问题'),
    ('错位相减', '等差乘等比'), ('裂项相消', '裂项求和'),
    ('导数',), ('恒成立', '参数分离'), ('端点效应',), ('齐次化',),
    ('定点问题', '过定点'), ('线面角', '直线与平面所成的角'),
    ('二面角',), ('马尔可夫链',), ('最值',), ('单调性',), ('双曲线',), ('抛物线',), ('椭圆',),
)

def interpret(q):
    if len(q) > 200:
        raise ValueError('请将问题缩短到 200 字以内')
    if re.search('两.{0,3}切点|两条切线|两个切点', q) and re.search('连线|直线|切点|方程', q):
        return list(TOPICS[0])
    if '等差' in q and '等比' in q and '求和' in q:
        return list(TOPICS[4])
    if '球' in q and ('顶点' in q or '四面体' in q):
        return ['外接球']
    if re.search('怎么|如何|为什么|怎样|什么|求解|[？?]|我想|不会|找一下', q):
        for group in TOPICS:
            for t in group:
                if t in q:
                    return [t] + [a for a in group if a != t]
        q = re.sub('请问|怎么|如何|为什么|怎样|是什么|我想学|找一下|[？?]', '', q).strip() or q
    for group in TOPICS:
        if q in group:
            return [q] + [a for a in group if a != q]
    return [q]

def category(text, default='正文'):
    if re.search('专项练习|习题|自测|训练|答案|巩固|练习|真题|测试卷', text):
        return '练习与答案'
    if re.search(r'例题|典例|例\s*\d|变式', text):
        return '典型例题'
    if re.search('方法|技巧|策略|总结|思路', text):
        return '方法总结'
    if re.search('知识点|概念|定义|定理|性质|讲解|推导|知识梳理', text):
        return '知识讲解'
    return default

def page_matches(terms, books):
    db = expert_db.root() / 'expert_library.db'
    if not db.exists():
        return {}
    import sqlite3
    from contextlib import closing
    result = {}
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro', uri=True)) as c:
        c.row_factory = sqlite3.Row
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='blocks_ocr'").fetchone():
            return {}
        atoms = bool(c.execute("SELECT 1 FROM sqlite_master WHERE name='block_atoms'").fetchone())
        parts = [t.lower().split() for t in terms]
        sql = 'SELECT book_key,block_id,pdf_start,md_text FROM blocks_ocr WHERE ' + ' OR '.join(
            'instr(lower(md_text),?)>0' for _ in parts)
        for key, bid, start, text in c.execute(sql, [max(p,key=len) for p in parts]):
            if key not in books:
                continue
            row = c.execute('SELECT atoms_json FROM block_atoms WHERE book_key=? AND block_id=?',(key,bid)).fetchone() if atoms else None
            regions = json.loads(row[0]) if row else []
            pages = re.split(r'<!--\s*page:\s*(\d+)\s*-->', text)
            for num, raw in (zip(pages[1::2],pages[2::2]) if len(pages)>1 else [('1',text)]):
                clean = re.sub('<[^>]+>', ' ', raw)
                low = clean.lower()
                for rank, words in enumerate(parts):
                    if not all(w in low for w in words):
                        continue
                    page = int(num)
                    if page < 1:
                        continue
                    pos = low.index(words[0])
                    line = clean[clean.rfind('\n',0,pos)+1:pos+len(words[0])+12]
                    kind = category(line, category(clean[:100]))
                    box = next((a['bbox_norm'] for a in regions if a.get('rel_page')==page
                        and a.get('pdf_page')==start+page-1 and a.get('bbox_norm')
                        and all(w in (a.get('text') or '').lower() for w in words)),None)
                    result.setdefault((key,bid),[]).append(dict(rel_page=page,pdf_start=start,
                        snippet=' '.join(clean[max(0,pos-28):pos+64].split()), box=box,
                        score=80-rank*25+min(low.count(words[0]),8), matched_terms=words,kind=kind))
                    break
    return result

def feedback(data):
    content = json.dumps(data, ensure_ascii=False, allow_nan=False)
    if len(content)>12000 or not (data.get('point') or str(data.get('note','')).strip()):
        raise ValueError('请标记位置或填写简短反馈')
    folder = expert_db.root() / 'walkthrough'
    folder.mkdir(exist_ok=True,parents=True)
    code = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-')+uuid.uuid4().hex[:8]
    (folder / (code+'.json')).write_text(content,encoding='utf8')
    return dict(code=code)


def reports():
    folder = expert_db.root() / 'walkthrough'
    rows = []
    for f in sorted(folder.glob('*.json'), reverse=True):
        try:
            item = json.loads(f.read_text(encoding='utf8'))
        except (ValueError, OSError):
            continue
        if isinstance(item, dict) and item.get('note') != '开发自测，忽略此条':
            rows.append(dict(item, code=f.stem))
    return dict(items=rows)
