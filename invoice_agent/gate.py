import re
from decimal import Decimal

from invoice_agent import config
from invoice_agent.gstin import gstin_norm
from invoice_agent.models import ExtractedDoc, Field

RE_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def _pass(*fields: Field):
    for f in fields:
        if "arithmetic" not in f.validated_by:
            f.validated_by.append("arithmetic")


def _fail(doc: ExtractedDoc, code: str):
    if code not in doc.gate_failures:
        doc.gate_failures.append(code)


def apply_gate(doc: ExtractedDoc) -> ExtractedDoc:
    # a re-run drops the codes this gate produced earlier (keeps low_ocr_score:* and any others)
    doc.gate_failures[:] = [c for c in doc.gate_failures
                            if not (c.startswith(("missing:", "line:", "tax:")) or c in ("subtotal", "grand_total_inconsistent"))]
    # a re-run starts clean: a stale mark must not survive a changed value
    for f in [doc.subtotal, doc.grand_total] + [f for _, f in doc.tax_lines]             + [x for ln in doc.lines for x in (ln.qty, ln.rate, ln.amount)]:
        if "arithmetic" in f.validated_by:
            f.validated_by.remove("arithmetic")
    g = doc.supplier_gstin
    if g.value and gstin_norm(g.value) == gstin_norm(config.OWN_GSTIN):
        doc.supplier_gstin = Field(None, g.source, "own GSTIN (Bean & Leaf) read as supplier's; dropped")

    for name, f in (("number", doc.number), ("date", doc.date), ("supplier", doc.supplier)):
        if f.value in (None, ""):
            _fail(doc, f"missing:{name}")

    for ln in doc.lines:
        q, r, a = ln.qty.value, ln.rate.value, ln.amount.value
        if None in (q, r, a) or abs(q * r - a) > config.LINE_TOLERANCE:
            _fail(doc, f"line:{ln.no}:qty_x_rate")
        else:
            _pass(ln.qty, ln.rate, ln.amount)

    amounts = [ln.amount.value for ln in doc.lines]
    line_sum = None if None in amounts else sum(amounts, Decimal(0))
    cash = doc.doc_type.value == "cash_bill"

    if cash:
        # cash bills have no subtotal or tax lines: the total is the sum of the lines
        t = doc.grand_total.value
        if t is not None and line_sum is not None:
            if abs(t - line_sum) > config.TOTAL_TOLERANCE:
                _fail(doc, "grand_total_inconsistent")
            else:
                _pass(doc.grand_total)
        return doc

    sub = doc.subtotal.value
    if sub is not None:
        if line_sum is None or abs(line_sum - sub) > config.TOTAL_TOLERANCE:
            _fail(doc, "subtotal")
        else:
            _pass(doc.subtotal)

    taxes_ok = True
    covered = set()
    for label, f in doc.tax_lines:
        # The printed base is not kept by the parser: derive it from the lines at the matching GST rate
        # (CGST/SGST print half the line rate, IGST the full rate).
        pct = RE_PCT.search(label)
        if f.value == 0 and not pct:  # e.g. "GST (exempt items) 0.00": changes no total
            _pass(f); continue
        if f.value is None or not pct:
            _fail(doc, f"tax:{label}"); taxes_ok = False; continue
        pct = Decimal(pct[1])
        rate = pct if label.upper().startswith("IGST") else pct * 2
        covered.add(rate)
        base = [ln.amount.value for ln in doc.lines if ln.gst_pct.value == rate and ln.amount.value is not None]
        if not base or abs(sum(base, Decimal(0)) * pct / 100 - f.value) > config.TAX_TOLERANCE:
            _fail(doc, f"tax:{label}"); taxes_ok = False
        else:
            _pass(f)

    # a taxed line with no tax line at its rate means a row was not read, not that the bill is wrong
    for rate in sorted({ln.gst_pct.value for ln in doc.lines if ln.gst_pct.value and ln.gst_pct.value > 0} - covered):
        _fail(doc, f"tax:missing:{rate.normalize():f}%"); taxes_ok = False

    t = doc.grand_total.value
    base_total = sub if sub is not None else line_sum
    if t is not None and base_total is not None and taxes_ok:
        expected = base_total + sum((f.value for _, f in doc.tax_lines), Decimal(0))
        if abs(t - expected) > config.TOTAL_TOLERANCE:
            _fail(doc, "grand_total_inconsistent")
        else:
            _pass(doc.grand_total)
    return doc
