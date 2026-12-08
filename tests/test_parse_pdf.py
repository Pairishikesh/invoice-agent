from datetime import date
from decimal import Decimal as D


def test_sgt_header_and_lines(docs):
    d = docs["SGT-2026-118"]
    assert (d.supplier.value, d.number.value, d.date.value, d.po_ref.value) == ("Shree Ganesh Traders", "SGT/2026/118", date(2026,11,25), "PO-1104")
    assert [(l.description.value, l.qty.value, l.unit.value, l.rate.value, l.amount.value) for l in d.lines][1] == ("Sunflower oil (refined)", D("15"), "L", D("165.00"), D("2475.00"))
    assert d.grand_total.value == D("11009.25") and len(d.lines) == 5
def test_fcm0951_glued_date(docs): assert docs["FCM-0951"].date.value == date(2026,11,29) and docs["FCM-0951"].po_ref.value is None
def test_credit_note(docs):
    d = docs["NDD-CN-212"]; assert d.doc_type.value == "credit_note" and d.against_invoice.value == "NDD-4471" and d.lines[0].amount.value == D("-220.00")
def test_bare_po_ref(docs): assert docs["PR-INV-556"].po_ref.value == "PO-1105"
def test_all_six_pdfs_parse(docs): assert all(d.lines and d.grand_total.value is not None for d in docs.values() if d.doc_kind == "pdf")


# --- fix round 1: synthetic-row coverage ---
import re
from pathlib import Path

from invoice_agent.parse import parse_rows
from invoice_agent.read_pdf import pdf_lines

HDR = ["Green Basket Vegetables", "TAX INVOICE No: GB/1", "Date: 23/11/2026", "Bill to: Bean & Leaf Cafe",
       "No. 14, 5th Block, Koramangala, Bengaluru 560095", "# Description Qty Unit Rate (Rs.) GST % Amount (Rs.)"]


def _parse(rows, m): return parse_rows(rows, "pdf_text", Path("x.pdf"), m)


def test_unreadable_number_does_not_pick_address(m):
    rows = [r for r in HDR if "No: GB/1" not in r and "TAX" not in r]
    assert _parse(rows, m).number.value is None
def test_real_number_unchanged(docs):
    assert [d.number.value for d in docs.values() if d.doc_kind == "pdf"] == ["FCM/0951", "GB/2611", "NDD-4471", "NDD-CN-212", "PR/INV/556", "SGT/2026/118"]
def test_ndd_number_row_stripped(m):
    rows = pdf_lines(Path("data/invoices/NDD-4471.pdf"))
    assert _parse([r for r in rows if "No: NDD-4471" not in r], m).number.value is None
def test_bad_gst_token(m):
    d = _parse(HDR + ["1 Tamatar 20 kg 40.00 1B 800.00"], m)
    assert d.lines[0].gst_pct.value is None and d.lines[0].amount.value == D("800.00")
def test_cash_bill(m):
    d = _parse(["Raju Vegetables", "Tomato 2 kg x 40 = 80", "paid cash"], m)
    assert d.doc_type.value == "cash_bill" and len(d.lines) == 1 and d.paid_marker is True
def test_unknown_doc(m): assert _parse(["hello", "world"], m).doc_type.value == "unknown"
def test_no_text_pdf(tmp_path):
    from pypdf import PdfWriter
    w = PdfWriter(); w.add_blank_page(200, 200); p = tmp_path / "b.pdf"
    with open(p, "wb") as f: w.write(f)
    assert pdf_lines(p) == []
def test_ambiguous_date_flows(m):
    d = _parse(["Shree Ganesh Traders", "TAX INVOICE No: A-1", "Date: 05/06/2026"], m)
    assert d.date_flag == "ambiguous" and d.date.value is None
def test_evidence_format(docs):
    assert re.match(r"^row \d+: '.*'$", docs["SGT-2026-118"].number.evidence)
def test_hint_fallback_supplier_grn(m):  # PO-9999 not in master: use supplier's GRN dates (23 Nov)
    d = _parse(["Green Basket Vegetables", "BILL OF SUPPLY No: GB/9", "Date: 10/11/2026", "PO-9999"], m)
    assert d.date.value == date(2026, 11, 10) and d.date_flag == ""


def test_supplier_gstin_header_only(docs):
    assert docs["GB-2611"].supplier_gstin.value is None
    exp = {"FCM-0951": "29AAJFF0000L1Z0", "NDD-4471": "29AAKFN0000Q1Z0", "NDD-CN-212": "29AAKFN0000Q1Z0",
           "PR-INV-556": "29AAGFP0000R1Z0", "SGT-2026-118": "29AAPFS0000M1Z0"}
    for k, v in exp.items():
        assert docs[k].supplier_gstin.value == v != "29AAHFB0000X1Z0"


# --- fix round 1 (task 4): bare-date fallback is cash-bill only ---
CASH = ["Raju Fresh Greens - KR Market", "Lemon 2 kg x 120 = 240", "Total 240/-", "paid cash"]
def test_stray_bare_date_on_invoice_is_ignored(m):
    d = _parse(["Green Basket Vegetables", "TAX INVOICE No: GB/1", "PO: PO-1104", "28/11",
                "Description Qty Unit Rate GST % Amount", "1 Tamatar 20 kg 40.00 0 800.00", "Grand total 800.00"], m)
    assert d.date.value is None and d.date_flag == ""
def test_cash_bill_bare_date_after_items_ignored(m):
    assert _parse(CASH + ["28/11"], m).date.value is None
def test_cash_bill_two_bare_dates_ignored(m):
    assert _parse([CASH[0], "28/11", "27/11"] + CASH[1:], m).date.value is None
def test_cash_bill_one_bare_date_before_items(m):
    d = _parse([CASH[0], "28/11"] + CASH[1:], m)
    assert d.date.value is not None and d.date_flag == "year_inferred"
