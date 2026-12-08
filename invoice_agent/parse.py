import hashlib
import re
import unicodedata
from datetime import date
from decimal import Decimal
from pathlib import Path

from invoice_agent.dates import parse_date
from invoice_agent.mapping import supplier_match
from invoice_agent.master import Master
from invoice_agent.models import ExtractedDoc, Field, Line
from invoice_agent.money import parse_amount

I = re.I
RE_NUMBER = re.compile(r"\b(?:Invoice No|Bill No)\b\.?\s*[:#]?\s*([A-Z0-9][A-Z0-9/\-]+)"
                       r"|\bNo\b\s*[:#]\s*([A-Z0-9][A-Z0-9/\-]+)", I)
RE_DATE = re.compile(r"Date:?\s*([0-9]{1,2}[/-][0-9A-Za-z]{1,3}(?:[/-][0-9]{2,4})?)", I)
RE_PO = re.compile(r"\b(?:PO\s*R[ée]f|PO|Order)\s*:?\s*(PO-\d+)|\b(PO-\d+)\b", I)
RE_AGAINST = re.compile(r"Against invoice\s+(\S+)", I)
RE_GSTIN = re.compile(r"GSTIN\s+([0-9A-Z]{15})", I)
RE_PAID = re.compile(r"\bpa[i1l]?d\s+(?:in\s+)?cash\b", I)  # OCR may drop the "i" of "paid"
RE_RIGHT = re.compile(r"\b(?:Date|PO\s*R[ée]f|PO|Order)\s*:\s*\S+", I)  # right-hand header cell sharing a row with the bill-to block
RE_BARE_DATE = re.compile(r"^\s*(\d{1,2}[/-]\d{1,2})\s*$")
RE_FMT = re.compile(r"Date format\s+(MM/DD/YYYY|DD/MM/YYYY)", I)
RE_ROW = re.compile(r"^(?:\d+\s+)?(?P<desc>.+?)\s+(?P<qty>-?\d+(?:\.\d+)?)\s+(?P<unit>[A-Za-z]+)\s+"
                    r"(?P<rate>[\d,\.]+)\s+(?:(?P<gst>\S{1,3})\s+)?(?P<amount>-?[\d,\.]+)$")
RE_CASH = re.compile(r"^(?P<desc>[A-Za-z][A-Za-z ]+?)\s+(?P<qty>\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-z]+)\s*[x×]\s*"
                     r"(?P<rate>[\d.]+)\s*=\s*(?P<amount>[\d.]+)")
RE_SUB = re.compile(r"sub-?\s*total\s*:?\s*(-?[\d,\.]+)$", I)
RE_GRAND = re.compile(r"^(?:grand\s+)?total\s*:?\s*(-?[\d,\.]+)(?:\s*/-)?$", I)  # cash bills write "Total 320/-"
RE_TAX = re.compile(r"^([CSI]GST\b.*?)\s*(-?[\d,]+\.\d{2})$", I)
RE_IGNORE = re.compile(r"Payment within|Synthetic document|Subject to|\bDescription\b.*\bQty\b", I)


def _plain(s: str) -> str:
    s = s.replace("×", "x")
    s = re.sub(r"(?<=[A-Za-z])�(?=\s*\d)", "x", s)  # OCR turns a printed "x" between unit and rate into U+FFFD
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def _f(value, source, i=None, raw=None):
    return Field(value, source, f"row {i}: '{raw}'" if i is not None else "")


def _ref_row(line: Line) -> int:
    return int(re.match(r"row (\d+):", line.qty.evidence)[1])


def _hints(po_ref, supplier, master: Master) -> list[date]:
    if po_ref and any(p.po_id == po_ref for p in master.po_lines):
        return ([p.po_date for p in master.po_lines if p.po_id == po_ref]
                + [g.received_on for g in master.grn_rows if g.po_id == po_ref])
    return [g.received_on for g in master.grn_rows if supplier and g.supplier == supplier]


def parse_rows(rows: list[str], source: str, source_file: Path, master: Master) -> ExtractedDoc:
    source_file = Path(source_file)
    sha = hashlib.sha256(source_file.read_bytes() if source_file.exists()
                         else "\n".join(rows).encode()).hexdigest()
    plain = [_plain(r) for r in rows]

    # header text only: the bill-to block never supplies number, date or PO
    hdr, in_block = [], False
    for r in plain:
        low = r.lower()
        if re.search(r"Description.*Qty", r, I):
            in_block = False
            hdr.append(r)
        elif in_block:
            hdr.append(" ".join(RE_RIGHT.findall(r)))
        else:
            cuts = [k for k in (low.find("bill to"), low.find("bean & leaf")) if k >= 0]
            hdr.append(r[:min(cuts)] + " " + " ".join(RE_RIGHT.findall(r[min(cuts):])) if cuts else r)
            in_block = "bill to" in low

    def first(rx, group=1, src=None):
        for i, r in enumerate(src if src is not None else plain):
            if m := rx.search(r):
                return i, next(g for g in m.groups() if g) if group == 1 else m, m.group(0)
        return None

    def fld(hit, conv=lambda v: v):
        return _f(conv(hit[1]), source, hit[0], hit[1]) if hit else Field(None, source)

    text = "\n".join(plain)
    if re.search(r"CREDIT NOTE", text, I):
        dtype, di = "credit_note", next(i for i, r in enumerate(plain) if re.search(r"CREDIT NOTE", r, I))
    elif m := re.search(r"TAX INVOICE|BILL OF SUPPLY", text, I):
        dtype, di = "invoice", next(i for i, r in enumerate(plain) if re.search(r"TAX INVOICE|BILL OF SUPPLY", r, I))
    else:
        dtype, di = None, None

    # supplier: first row that is not addressed to Bean & Leaf
    sup_i = next((i for i, r in enumerate(plain) if "bean & leaf" not in r.lower()), None)
    sup_raw = rows[sup_i] if sup_i is not None else ""
    sup_name = (supplier_match(sup_raw, master) or sup_raw) if sup_raw else None
    supplier = _f(sup_name, source, sup_i, sup_raw) if sup_raw else Field(None, source)

    number = fld(first(RE_NUMBER, src=hdr))
    po = fld(first(RE_PO, src=hdr), lambda v: v.upper())
    against = fld(first(RE_AGAINST))
    gstin = fld(first(RE_GSTIN, src=hdr), lambda v: v.upper())
    paid = any(RE_PAID.search(r) for r in plain)

    fmt_hit = first(RE_FMT)
    stated = fmt_hit[1].upper() if fmt_hit else None
    hints = _hints(po.value, sup_name, master)
    # a yearless date takes its year from its own order/delivery, else the latest year in the order files; never the clock
    data_years = [p.po_date.year for p in master.po_lines] + [g.received_on.year for g in master.grn_rows]
    run_year = hints[0].year if hints else (max(data_years) if data_years else None)
    date_f, flag = Field(None, source), ""
    dh = first(RE_DATE, src=hdr)
    if dh:
        d, flag = parse_date(dh[1], hints, run_year, stated)
        date_f = _f(d, source, dh[0], dh[1])

    lines: list[Line] = []
    tax_lines: list[tuple[str, Field]] = []
    subtotal = grand = Field(None, source)
    has_header = any(re.search(r"\bDescription\b.*\bQty\b", r, I) for r in plain)
    cash_seen = False
    for i, r in enumerate(plain):
        if RE_IGNORE.search(r):
            continue
        if m := RE_SUB.search(r):
            subtotal = _f(parse_amount(m[1]), source, i, m[1]); continue
        if m := RE_GRAND.search(r):
            grand = _f(parse_amount(m[1]), source, i, m[1]); continue
        if m := RE_TAX.match(r):
            name = re.sub(r"\s+on\s+[\d,\.]+", "", m[1], flags=I).strip()
            tax_lines.append((name, _f(parse_amount(m[2]), source, i, m[2]))); continue
        if m := RE_ROW.match(r):
            g = m["gst"]
            gst = Field(Decimal(g), source, f"row {i}: '{g}'") if g and g.isdigit() and 0 <= int(g) <= 28 \
                else Field(None, source, f"row {i}: '{g}'" if g else "")
            lines.append(Line(len(lines) + 1, _f(m["desc"].strip(), source, i, m["desc"]),
                              _f(parse_amount(m["qty"]), source, i, m["qty"]),
                              _f(m["unit"], source, i, m["unit"]),
                              _f(parse_amount(m["rate"]), source, i, m["rate"]), gst,
                              _f(parse_amount(m["amount"]), source, i, m["amount"])))
        elif not has_header and (m := RE_CASH.match(r)):
            cash_seen = True
            lines.append(Line(len(lines) + 1, _f(m["desc"].strip(), source, i, m["desc"]),
                              _f(parse_amount(m["qty"]), source, i, m["qty"]),
                              _f(m["unit"], source, i, m["unit"]),
                              _f(parse_amount(m["rate"]), source, i, m["rate"]), Field(None, source),
                              _f(parse_amount(m["amount"]), source, i, m["amount"])))
    if dh is None and dtype is None and cash_seen:
        # handwritten bill: a bare "28/11" counts only if exactly one such row sits before the first item
        first_item = min(int(_ref_row(l)) for l in lines)
        bare = [(i, m[1], m[0]) for i, r in enumerate(plain[:first_item]) if (m := RE_BARE_DATE.match(r))]
        if len(bare) == 1:
            i, v, raw = bare[0]
            d, flag = parse_date(v, hints, run_year, stated)
            date_f = _f(d, source, i, v)
    if dtype is None:
        dtype = "cash_bill" if cash_seen else "unknown"
        doc_type = Field(dtype, source)
    else:
        doc_type = _f(dtype, source, di, rows[di])
    return ExtractedDoc(source_file.name, sha, "pdf" if source == "pdf_text" else "scan", doc_type, supplier,
                        gstin, number, date_f, flag, po, against, paid, lines, tax_lines, subtotal, grand)
