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
def test_all_six_pdfs_parse(docs): assert all(d.lines and d.grand_total.value is not None for d in docs.values())
