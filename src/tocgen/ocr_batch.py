"""Resumable scheduler; GPU dependencies live exclusively in ocr_worker."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time

from . import catalog, expert_db, library, paths
from .ocr_worker import atomic_write, valid_page

ROLE_ORDER = {r:i for i,r in enumerate(('framework','logic','topic_deep','practice','handbook','textbook','answer'))}


def book_slug(book_key):
    return (re.sub(r'[<>:"/\\|?*\s]+','_',book_key)[:40].strip('_.') or 'book')+'_'+hashlib.sha1(book_key.encode('utf-8')).hexdigest()[:8]


def build_queue(priority_topic='', priority_books=''):
    profiles = catalog.load_catalog()['books']
    books = {}
    for key in catalog.active_books():
        try:
            source = paths.source_pdf(key)
        except FileNotFoundError:
            continue
        total = library._total_pages(source)
        try:
            blocks,_,_ = library._layout(key)
        except (OSError,ValueError,RuntimeError):
            blocks = []  # Full physical-page coverage still includes books with a broken TOC.
        books[key] = dict(source=source,total=total,blocks=blocks,
            profile=profiles.get(key) or catalog.infer_book_profile(key,[]),priority=set())
    terms = (r'排列|组合|计数|二项式|捆绑|插空|隔板|分组分配|定序|涂色' if '排列' in priority_topic or '组合' in priority_topic
             else '|'.join(re.escape(t) for t in library.expand_query(priority_topic)[0]) if priority_topic else '')
    filters = [s.strip() for s in priority_books.split(',') if s.strip()]
    for key,book in books.items():
        if filters and not any(s in key for s in filters):
            continue
        for b in book['blocks']:
            if (terms and re.search(terms,' '.join([key,b['title'],*b.get('toc_path',[])]))) or (filters and not terms):
                book['priority'].update(range(b['pdf_start'],b['pdf_end']+1))
    if paths.ocr_db_path().is_file():
        with expert_db.connect() as conn:
            pairs = {key:expert_db.paired_books(key,books,conn) for key in books}
    else:
        pairs = {key:expert_db.paired_books(key,books) for key in books}
    for key,book in books.items():
        for b in book['blocks']:
            if not set(range(b['pdf_start'],b['pdf_end']+1)) & book['priority']:
                continue
            for ans_key in pairs[key]:
                ans = expert_db.corresponding_block(b,books[ans_key]['blocks'])
                if ans:
                    books[ans_key]['priority'].update(range(ans['pdf_start'],ans['pdf_end']+1))
    keys = sorted(books,key=lambda k:(ROLE_ORDER.get(books[k]['profile']['role'],99),books[k]['profile'].get('difficulty',3),k))
    # Inside a priority topic run, do high-value prep books + paired answers before multi-chapter textbooks.
    prio_order = {r:i for i,r in enumerate(('framework','logic','topic_deep','practice','answer','handbook','textbook'))}
    prio_keys = sorted(books,key=lambda k:(prio_order.get(books[k]['profile']['role'],99),books[k]['profile'].get('difficulty',3),k))
    priority = [(k,p) for k in prio_keys for p in sorted(books[k]['priority'])]
    remaining = [(k,p) for k in keys for p in range(1,books[k]['total']+1) if p not in books[k]['priority']]
    return books,priority,remaining


def _kill_proc_tree(pid):
    if pid is None:
        return
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def run_batch(*, priority_topic='', priority_books='', only_priority=False, chunk_size=20, dpi=150, engine='structure', page_timeout=180, max_pages=None, force=False):
    if chunk_size<1 or dpi<1 or page_timeout<5 or (max_pages is not None and max_pages<0):
        raise ValueError('invalid batch size/dpi/timeout/page limit')
    if engine not in ('structure', 'vl'):
        raise ValueError('engine must be structure or vl')
    model_display = 'PP-StructureV3 + PaddleOCR-VL-1.8 (PaddleOCR 3.8.0)' if engine == 'structure' else 'PaddleOCR-VL-1.8'
    out = paths.ocr_vl_dir().resolve()
    if any(p.lower().startswith('onedrive') for p in out.parts):
        raise ValueError('OCR output must not be written to OneDrive')
    out.mkdir(parents=True,exist_ok=True)
    # Exclusive process lock prevents two schedulers from racing over page and status files.
    lock = out/'batch.lock'
    try:
        fd = os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError:
        try:
            pid = int(lock.read_text())
        except (ValueError,OSError):
            raise RuntimeError('OCR batch lock is unreadable; inspect batch.lock')
        if expert_db._alive(pid):
            raise RuntimeError('OCR batch already running')
        lock.unlink()
        fd = os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    with os.fdopen(fd,'w') as f:
        f.write(str(os.getpid()))
    status = expert_db.get_ocr_status(out)
    child = None
    def save():
        status['updated_at'] = expert_db.now()
        atomic_write(out/'status.json',json.dumps(status,ensure_ascii=False))
    try:
        if os.name == 'nt':
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
        books,priority,remaining = build_queue(priority_topic,priority_books)
        priority_set = set(priority)
        done = set()
        for key,book in books.items():
            folder = out/'books'/book_slug(key)
            atomic_write(folder/'meta.json',json.dumps(dict(book_key=key,slug=book_slug(key),total_pages=book['total'],blocks_count=len(book['blocks']),updated_at=expert_db.now()),ensure_ascii=False))
            done.update((key,p) for p in range(1,book['total']+1) if valid_page(folder/'pages'/f'p{p:04d}.json'))
        status.update(ok=True,model=model_display,ocr_root=str(out),total_pages=sum(b['total'] for b in books.values()),
            done_pages=len(done),priority_total=len(priority),priority_done=len(priority_set & done),running=True,pid=os.getpid(),error_pages=0)
        save()
        queue_items = [item for item in priority+([] if only_priority else remaining) if force or item not in done]
        if max_pages is not None:
            queue_items = queue_items[:max_pages]
        elapsed,completed = 0.,0
        while queue_items:
            key = queue_items[0][0]
            chunk = []
            while queue_items and queue_items[0][0]==key and len(chunk)<chunk_size:
                _,p = queue_items.pop(0)
                if force or not valid_page(out/'books'/book_slug(key)/'pages'/f'p{p:04d}.json'):
                    chunk.append(p)
            if not chunk:
                continue
            interpreter = paths.paddle_python()
            if not interpreter or not Path(interpreter).is_file():
                raise FileNotFoundError('Configure TOCGEN_PADDLE_PYTHON with the isolated GPU interpreter')
            pending = list(chunk)
            while pending:
                status.update(current_book=key,current_page=pending[0])
                save()
                command = [interpreter,str(Path(__file__).with_name('ocr_worker.py')),'--pdf',str(books[key]['source']),
                    '--book-key',key,'--pages',','.join(map(str,pending)),'--book-out-dir',str(out/'books'/book_slug(key)),
                    '--errors-file',str(out/'errors.jsonl'),'--dpi',str(dpi),'--engine',engine]
                if force:
                    command.append('--force')
                env = dict(os.environ,PYTHONIOENCODING='utf-8',PYTHONUNBUFFERED='1')
                failed = set()
                line_q = queue.Queue()
                timed_out = False
                with (out/'worker.log').open('a',encoding='utf-8') as log:
                    child = subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',env=env)
                    def _reader(stream=child.stdout):
                        try:
                            for ln in stream:
                                line_q.put(ln)
                        finally:
                            line_q.put(None)
                    threading.Thread(target=_reader, daemon=True).start()
                    last_progress = time.monotonic()
                    seen_pages = set()
                    while True:
                        remaining_wait = max(0.5, page_timeout - (time.monotonic() - last_progress))
                        try:
                            line = line_q.get(timeout=remaining_wait)
                        except queue.Empty:
                            timed_out = True
                            stalled = next((p for p in pending if p not in seen_pages), pending[0])
                            log.write(f'WATCHDOG_TIMEOUT book={key} page={stalled} timeout={page_timeout}s\n')
                            log.flush()
                            with (out/'errors.jsonl').open('a',encoding='utf-8') as ef:
                                ef.write(json.dumps(dict(book_key=key,page=stalled,error=f'watchdog timeout after {page_timeout}s',ts=expert_db.now()),ensure_ascii=False)+'\n')
                            failed.add(stalled)
                            seen_pages.add(stalled)
                            status['error_pages'] += 1
                            save()
                            _kill_proc_tree(child.pid)
                            break
                        if line is None:
                            break
                        log.write(line)
                        log.flush()
                        match = re.search(r'PAGE_DONE p=(\d+) elapsed=([\d.]+)s',line)
                        if match:
                            p,dt = int(match[1]),float(match[2])
                            seen_pages.add(p)
                            done.add((key,p))
                            elapsed += dt
                            completed += 1
                            last_progress = time.monotonic()
                            status.update(done_pages=len(done),priority_done=len(done & priority_set),current_page=p,avg_sec_per_page=round(elapsed/completed,3))
                            save()
                        error = re.search(r'PAGE_ERROR p=(\d+)',line)
                        if error:
                            ep = int(error[1])
                            seen_pages.add(ep)
                            failed.add(ep)
                            last_progress = time.monotonic()
                            status['error_pages'] += 1
                            save()
                    code = child.wait()
                    child.stdout.close()
                    child = None
                if timed_out:
                    pending = [p for p in pending if p not in seen_pages]
                    continue
                missing = [p for p in pending if not valid_page(out/'books'/book_slug(key)/'pages'/f'p{p:04d}.json') and p not in failed]
                status['error_pages'] += len(missing)
                save()
                if code:
                    raise RuntimeError(f'OCR worker exited with {code}; see {out / "worker.log"}')
                break
            expert_db.ingest_book_blocks(key)
            expert_db.match_block_answers(key)
            # Answer chunks must also refresh their question books, regardless of scheduling order.
            with expert_db.connect() as conn:
                sources = [r[0] for r in conn.execute('SELECT DISTINCT book_key FROM blocks_ocr')]
                dependents = [q for q in sources if key in expert_db.paired_books(q,books,conn)]
            for q in dependents:
                expert_db.match_block_answers(q)
        return status
    finally:
        if child is not None:
            _kill_proc_tree(child.pid)
            child.wait()
            child.stdout.close()
        status['running'] = False
        save()
        if os.name == 'nt':
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        lock.unlink(missing_ok=True)
