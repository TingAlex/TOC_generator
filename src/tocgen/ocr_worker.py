"""Isolated GPU worker. May be executed directly with the Paddle interpreter."""
import argparse
import gc
import json
import os
from pathlib import Path
import time
import traceback
from datetime import datetime

os.environ.setdefault('PADDLE_PDX_MODEL_SOURCE', 'BOS')
os.environ.setdefault('PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK', 'True')
os.environ.setdefault('FLAGS_allocator_strategy', 'auto_growth')


def _pixmap_to_bgr(pix):
    import numpy as np

    rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    return np.ascontiguousarray(rgb[:, :, :3][:, :, ::-1])


def _clear_cuda_cache(paddle):
    gc.collect()
    try:
        if paddle.is_compiled_with_cuda():
            paddle.device.cuda.empty_cache()
    except Exception:
        pass


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(text, encoding='utf-8')
    os.replace(tmp,path)


def valid_page(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return isinstance(data,dict) and isinstance(data.get('parsing_res_list'),list) and data.get('width',0)>0 and data.get('height',0)>0
    except (OSError,ValueError,TypeError):
        return False


def parse_pages(value, total):
    if value == 'all':
        return list(range(1,total+1))
    pages = set()
    for part in value.split(','):
        bounds = part.strip().split('-')
        if len(bounds) == 1:
            pages.add(int(bounds[0]))
        elif len(bounds) == 2:
            start,end = map(int,bounds)
            if start>end:
                raise ValueError('reversed page range')
            pages.update(range(start,end+1))
        else:
            raise ValueError('invalid pages')
    if any(p<1 or p>total for p in pages):
        raise ValueError('page out of bounds')
    return sorted(pages)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('pdf','book-key','pages','book-out-dir'):
        parser.add_argument('--'+name,required=True)
    parser.add_argument('--status-file')
    parser.add_argument('--errors-file')
    parser.add_argument('--dpi',type=int,default=150)
    parser.add_argument('--engine',choices=('structure','vl'),default='structure')
    parser.add_argument('--model-version',default='v1.8')
    parser.add_argument('--max-new-tokens',type=int,default=2048)
    parser.add_argument('--cache-clear-every',type=int,default=1)
    parser.add_argument('--lines-only',action='store_true')
    parser.add_argument('--force',action='store_true')
    args = parser.parse_args(argv)
    import fitz
    import paddle
    out = Path(args.book_out_dir).resolve()
    # Direct invocation also must never place artifacts in OneDrive.
    for target in (out, Path(args.errors_file).resolve() if args.errors_file else out,
                   Path(args.status_file).resolve() if args.status_file else out):
        if any(part.lower().startswith('onedrive') for part in target.parts):
            raise ValueError('OCR output must not be written to OneDrive')
    pages_dir = out/'pages'
    pages_dir.mkdir(parents=True,exist_ok=True)
    errors = Path(args.errors_file) if args.errors_file else out/'errors.jsonl'

    def _extract_ocr_lines(overall):
        if not isinstance(overall, dict):
            return []
        rec_texts = overall.get('rec_texts') or []
        rec_boxes = overall.get('rec_boxes') or []
        lines = []
        for txt, box in zip(rec_texts, rec_boxes):
            if txt and isinstance(box, (list, tuple)) and len(box) == 4:
                lines.append([int(round(box[0])), int(round(box[1])), int(round(box[2])), int(round(box[3])), str(txt)])
        return lines

    def _extract_res_dict(res):
        data = res.json
        if isinstance(data, str):
            data = json.loads(data)
        if isinstance(data, dict) and isinstance(data.get('res'), dict):
            return data['res']
        return data if isinstance(data, dict) else {}

    if args.lines_only:
        from paddleocr import PaddleOCR
        ocr_pipe = PaddleOCR(use_doc_orientation_classify=False, use_doc_unwarping=False,
                             use_textline_orientation=False, lang='ch')
        since_clear = 0
        with fitz.open(args.pdf) as doc:
            for p in parse_pages(args.pages, len(doc)):
                dest = pages_dir / f'p{p:04d}.json'
                if not valid_page(dest):
                    continue
                existing = json.loads(dest.read_text(encoding='utf-8'))
                if not args.force and isinstance(existing.get('ocr_lines'), list) and existing['ocr_lines']:
                    continue
                started = time.monotonic()
                pix = img_bgr = results = res = None
                try:
                    pix = doc[p - 1].get_pixmap(dpi=int(existing.get('dpi') or args.dpi), colorspace=fitz.csRGB, alpha=False)
                    img_bgr = _pixmap_to_bgr(pix)
                    results = list(ocr_pipe.predict(img_bgr))
                    if not results:
                        raise ValueError('empty PaddleOCR line result')
                    res = results[0]
                    ldata = _extract_res_dict(res)
                    ocr_lines = _extract_ocr_lines(ldata)
                    existing['ocr_lines'] = ocr_lines
                    existing['updated_at'] = datetime.now().astimezone().isoformat()
                    atomic_write(dest, json.dumps(existing, ensure_ascii=False))
                    dt = time.monotonic() - started
                    print(f'LINES_DONE p={p} elapsed={dt:.3f}s lines={len(ocr_lines)}', flush=True)
                    since_clear += 1
                    if args.cache_clear_every > 0 and since_clear >= args.cache_clear_every:
                        _clear_cuda_cache(paddle)
                        since_clear = 0
                except Exception:
                    errors.parent.mkdir(parents=True, exist_ok=True)
                    with errors.open('a', encoding='utf-8') as f:
                        f.write(json.dumps(dict(book_key=args.book_key, page=p, error=traceback.format_exc(), ts=datetime.now().astimezone().isoformat()), ensure_ascii=False) + '\n')
                    print(f'LINES_ERROR p={p}', flush=True)
                    _clear_cuda_cache(paddle)
                    since_clear = 0
                finally:
                    del pix, img_bgr, results, res
        _clear_cuda_cache(paddle)
        return

    if args.engine == 'structure':
        from paddleocr import PPStructureV3
        pipe = PPStructureV3(use_doc_orientation_classify=False, use_doc_unwarping=False,
            use_textline_orientation=False, use_chart_recognition=False)
        model_name = 'PP-StructureV3 (PaddleOCR-3.8.0)'
        predict_kwargs = {}
    else:
        from paddleocr import PaddleOCRVL
        pipe = PaddleOCRVL(pipeline_version=args.model_version, use_doc_orientation_classify=False,
            use_doc_unwarping=False, use_queues=False)
        model_name = 'PaddleOCR-VL-' + args.model_version
        predict_kwargs = {'max_new_tokens': args.max_new_tokens}
    since_clear = 0
    with fitz.open(args.pdf) as doc:
        for p in parse_pages(args.pages,len(doc)):
            dest = pages_dir/f'p{p:04d}.json'
            if not args.force and valid_page(dest):
                continue
            started = time.monotonic()
            pix = img_bgr = results = res = None
            try:
                pix = doc[p-1].get_pixmap(dpi=args.dpi,colorspace=fitz.csRGB,alpha=False)
                img_bgr = _pixmap_to_bgr(pix)
                results = list(pipe.predict(img_bgr, **predict_kwargs))
                if not results:
                    raise ValueError('empty OCR result')
                res = results[0]
                data = _extract_res_dict(res)
                md = res.markdown
                if isinstance(md,dict):
                    md = md.get('markdown_texts','')
                elif md is None:
                    md = ''
                blocks = data.get('parsing_res_list') or []
                ocr_lines = _extract_ocr_lines(data.get('overall_ocr_res'))
                dt = time.monotonic()-started
                record = dict(book_key=args.book_key,page=p,dpi=args.dpi,
                    width=int(data.get('width') or pix.width),height=int(data.get('height') or pix.height),
                    model=model_name,elapsed_sec=dt,parsing_res_list=blocks,ocr_lines=ocr_lines,
                    md_text=md,updated_at=datetime.now().astimezone().isoformat())
                atomic_write(pages_dir/f'p{p:04d}.md',md)
                atomic_write(dest,json.dumps(record,ensure_ascii=False))
                print(f'PAGE_DONE p={p} elapsed={dt:.3f}s blocks={len(record["parsing_res_list"])}',flush=True)
                if args.status_file:
                    atomic_write(args.status_file,json.dumps(dict(book_key=args.book_key,current_page=p,updated_at=record['updated_at'])))
                since_clear += 1
                if args.cache_clear_every > 0 and since_clear >= args.cache_clear_every:
                    _clear_cuda_cache(paddle)
                    since_clear = 0
            except Exception:
                errors.parent.mkdir(parents=True,exist_ok=True)
                with errors.open('a',encoding='utf-8') as f:
                    f.write(json.dumps(dict(book_key=args.book_key,page=p,error=traceback.format_exc(),ts=datetime.now().astimezone().isoformat()),ensure_ascii=False)+'\n')
                print(f'PAGE_ERROR p={p}',flush=True)
                _clear_cuda_cache(paddle)
                since_clear = 0
            finally:
                del pix, img_bgr, results, res
    _clear_cuda_cache(paddle)


if __name__ == '__main__':
    main()
