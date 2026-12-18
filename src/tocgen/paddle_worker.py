"""Batch layout inference, executable by a separate Paddle Python environment.

Usage: python paddle_worker.py request.json  (or --request request.json / stdin).
Only stdlib, PyMuPDF and paddleocr are needed; tocgen need not be installed.
Page numbers are 1-based; bbox coordinates refer to the displayed page.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
import tempfile

try:
    import pymupdf as fitz
except ImportError:
    import fitz


def _recognize_title(rec, pix: fitz.Pixmap, bbox: list[float], crop_path: Path) -> str:
    """Recognize a padded title crop; one bad crop must not abort the batch."""
    try:
        if not (bbox[0] < bbox[2] and bbox[1] < bbox[3]):
            return ""
        x0 = max(0, math.floor(bbox[0] * pix.width) - 4)
        y0 = max(0, math.floor(bbox[1] * pix.height) - 4)
        x1 = min(pix.width, math.ceil(bbox[2] * pix.width) + 4)
        y1 = min(pix.height, math.ceil(bbox[3] * pix.height) + 4)
        if x0 >= x1 or y0 >= y1:
            return ""
        source = pix.samples
        samples = b"".join(source[y * pix.stride + x0 * pix.n:y * pix.stride + x1 * pix.n]
                           for y in range(y0, y1))
        crop = fitz.Pixmap(pix.colorspace, x1 - x0, y1 - y0, samples, pix.alpha)
        crop.save(str(crop_path))
        result = next(iter(rec.predict(str(crop_path))), {})
        return str(result.get("rec_text") or "").strip()
    except Exception:
        return ""


def run_jobs(jobs: list[dict]) -> None:
    if not jobs:
        return
    from paddleocr import LayoutDetection, TextRecognition

    ld = LayoutDetection(model_name="PP-DocLayout_plus-L")
    rec = TextRecognition()
    with tempfile.TemporaryDirectory(prefix="tocgen-layout-") as tmp:
        image = Path(tmp) / "page.png"
        crop_path = Path(tmp) / "title.png"
        for job in jobs:
            page_number = int(job["page"])
            with fitz.open(job["pdf"]) as doc:
                if not 1 <= page_number <= len(doc):
                    raise ValueError(f"PDF page out of range: {page_number}: {job['pdf']}")
                pix = doc[page_number - 1].get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                pix.save(str(image))
            result = next(iter(ld.predict(str(image))))
            w, h = pix.width, pix.height
            boxes = []
            for box in result.get("boxes", []):
                coords = box.get("coordinate")
                if coords is None or len(coords) != 4 or box.get("label") is None:
                    continue
                if not all(math.isfinite(float(v)) for v in coords) or not math.isfinite(float(box.get("score", 0))):
                    continue
                bbox = [max(0.0, min(1.0, float(v) / scale))
                        for v, scale in zip(coords, (w, h, w, h))]
                if bbox[0] < bbox[2] and bbox[1] < bbox[3]:
                    entry = {"label": str(box["label"]),
                             "score": float(box.get("score", 0)), "bbox": bbox}
                    if entry["label"] in {"paragraph_title", "doc_title"}:
                        entry["text"] = (_recognize_title(rec, pix, bbox, crop_path)
                                         if entry["score"] >= 0.25 else "")
                    boxes.append(entry)
            payload = {"pdf_page": page_number, "width": w, "height": h,
                       "model": "PP-DocLayout_plus-L", "boxes": boxes}
            out = Path(job["out_json"])
            out.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=out.parent) as staging:
                staged = Path(staging) / out.name
                staged.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                staged.replace(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request_file", nargs="?", help="JSON list of jobs; '-' reads stdin")
    parser.add_argument("--request", type=Path)
    args = parser.parse_args()
    request = args.request or args.request_file
    raw = (Path(request).read_text(encoding="utf-8-sig")
           if request and str(request) != "-" else sys.stdin.read())
    jobs = json.loads(raw)
    if not isinstance(jobs, list):
        parser.error("request must be a JSON list of jobs")
    run_jobs(jobs)


if __name__ == "__main__":
    main()
