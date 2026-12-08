import math
import re
import statistics
from pathlib import Path

import numpy as np

from invoice_agent.config import OCR_MIN_SCORE
from invoice_agent.master import Master
from invoice_agent.models import ExtractedDoc
from invoice_agent.parse import parse_rows
from invoice_agent.read_pdf import pdf_lines

_engine = None


def _ocr():
    global _engine
    if _engine is None:
        from rapidocr import RapidOCR
        _engine = RapidOCR()
    return _engine


def ocr_rows(path_or_array) -> list[tuple[str, float]]:
    """OCR an image, undo the page tilt, and return (row text, minimum token score) per table row."""
    src = str(path_or_array) if isinstance(path_or_array, (str, Path)) else path_or_array
    r = _ocr()(src)
    if r.boxes is None or len(r.boxes) == 0:
        return []
    items, angles = [], []
    for box, txt, sc in zip(r.boxes, r.txts, r.scores):
        (x0, y0), (x1, y1) = box[0], box[1]
        if (x1 - x0) > 40:  # wide boxes give a reliable baseline angle
            angles.append(math.atan2(y1 - y0, x1 - x0))
        cx = sum(pt[0] for pt in box) / 4
        cy = sum(pt[1] for pt in box) / 4
        items.append((cx, cy, abs(box[3][1] - box[0][1]), txt, float(sc)))
    a = statistics.median(angles) if angles else 0.0
    ca, sa = math.cos(-a), math.sin(-a)
    rot = [(cx * ca - cy * sa, cx * sa + cy * ca, h, t, s) for cx, cy, h, t, s in items]
    rot.sort(key=lambda z: z[1])
    tol = statistics.median(z[2] for z in rot) * 0.5
    rows, cur = [], [rot[0]]
    for z in rot[1:]:
        if z[1] - statistics.mean(c[1] for c in cur) <= tol:
            cur.append(z)
        else:
            rows.append(cur)
            cur = [z]
    rows.append(cur)
    return [(" ".join(z[3] for z in sorted(row, key=lambda z: z[0])), min(z[4] for z in row))
            for row in rows]


def _render_first_page(path: Path) -> np.ndarray:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(str(path))
    try:
        return np.array(pdf[0].render(scale=200 / 72).to_pil().convert("RGB"))
    finally:
        pdf.close()


def _kind(path: Path, has_text: bool, doc_type) -> str:
    name = path.name.lower()
    if doc_type == "cash_bill" or name.startswith("cash_bill"):
        return "handwritten"
    if path.suffix.lower() == ".pdf" and has_text:
        return "pdf"
    if re.match(r"img-.*wa", name):
        return "photo"
    return "scan"


def _ref(ev: str) -> int | None:
    m = re.match(r"row (\d+):", ev)
    return int(m[1]) if m else None


def _flag_low(doc: ExtractedDoc, scores: list[float]) -> None:
    fields = []
    for k, ln in enumerate(doc.lines):
        for n in ("qty", "rate", "gst_pct", "amount"):
            fields.append((f"lines[{k}].{n}", getattr(ln, n)))
    fields += [("date", doc.date), ("number", doc.number), ("po_ref", doc.po_ref),
               ("supplier_gstin", doc.supplier_gstin)]
    fields.append(("subtotal", doc.subtotal))
    fields.append(("grand_total", doc.grand_total))
    for k, (_, f) in enumerate(doc.tax_lines):
        fields.append((f"tax_lines[{k}]", f))
    for path, f in fields:
        i = _ref(f.evidence)
        if f.value is None or i is None or i >= len(scores) or scores[i] >= OCR_MIN_SCORE:
            continue
        f.evidence += f" (score {scores[i]:.2f})"
        doc.gate_failures.append(f"low_ocr_score:{path}")


def read_document(path: Path, master: Master) -> ExtractedDoc:
    path = Path(path)
    rows = pdf_lines(path) if path.suffix.lower() == ".pdf" else []
    if rows:
        doc = parse_rows(rows, "pdf_text", path, master)
        doc.doc_kind = _kind(path, True, doc.doc_type.value)
        return doc
    img = _render_first_page(path) if path.suffix.lower() == ".pdf" else str(path)
    ocr = ocr_rows(img)
    doc = parse_rows([t for t, _ in ocr], "ocr", path, master)
    doc.doc_kind = _kind(path, False, doc.doc_type.value)
    _flag_low(doc, [s for _, s in ocr])
    return doc
