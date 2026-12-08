from datetime import date
from decimal import Decimal as D
from pathlib import Path

from invoice_agent.read_image import read_document
from tests.conftest import make_image_only_pdf

INV = Path("data/invoices")


def test_fcm_scan_rows(m):
    d = read_document(INV/"scan_fcm_0932.jpg", m)
    assert (d.number.value, d.po_ref.value, d.date.value) == ("FCM/0932", "PO-1103", date(2026,11,24))
    assert [(l.qty.value, l.unit.value, l.rate.value, l.amount.value) for l in d.lines] == [(D("15"),"kg",D("240.00"),D("3600.00")), (D("6"),"tray",D("195.00"),D("1170.00"))]
    assert d.lines[0].gst_pct.value is None     # OCR read "D"
def test_whatsapp_photo_rows(m):
    d = read_document(INV/"IMG-20261124-WA0007.jpg", m)
    assert d.number.value == "GB/2611" and [l.amount.value for l in d.lines] == [D("800.00"), D("875.00"), D("600.00"), D("300.00")]
def test_gb2688_missing_gst_cells(m):
    d = read_document(INV/"GB-2688_scan.png", m); assert [l.rate.value for l in d.lines] == [D("48.00"), D("35.00"), D("10.00")]
def test_cash_bill(m):
    d = read_document(INV/"cash_bill_raju.jpg", m)
    assert d.doc_type.value == "cash_bill" and d.paid_marker and d.date_flag == "year_inferred" and d.grand_total.value == D("320")
    assert [(l.description.value, l.unit.value) for l in d.lines] == [("Lemon", "kg"), ("Pudina", "kattu")]
def test_scanned_pdf_without_text_layer(tmp_path, m):
    pdf = make_image_only_pdf(INV/"GB-2688_scan.png", tmp_path)   # helper in conftest: Pillow img.save(path, "PDF")
    assert read_document(pdf, m).grand_total.value == D("1620.00")
def test_low_score_row_is_gated(m):
    d = read_document(INV/"scan_fcm_0932.jpg", m)
    assert "low_ocr_score:lines[0].rate" in d.gate_failures and "(score 0.64)" in d.lines[0].rate.evidence
    assert not any("lines[1]" in g for g in d.gate_failures)
def test_doc_kind_and_hash(m):
    import hashlib
    assert [read_document(INV/f, m).doc_kind for f in ("cash_bill_raju.jpg", "IMG-20261124-WA0007.jpg", "GB-2688_scan.png", "NDD-4471.pdf")] == ["handwritten", "photo", "scan", "pdf"]
    assert read_document(INV/"GB-2688_scan.png", m).file_sha256 == hashlib.sha256((INV/"GB-2688_scan.png").read_bytes()).hexdigest()
def test_header_field_on_low_score_row_is_gated(m):
    d = read_document(INV/"scan_fcm_0932.jpg", m)
    import invoice_agent.read_image as ri
    d.number.evidence = "row 3: 'FCM/0932'"
    d.gate_failures.clear()
    ri._flag_low(d, [1.0, 1.0, 1.0, 0.70] + [1.0] * 12)
    assert "low_ocr_score:number" in d.gate_failures and d.number.evidence.endswith("(score 0.70)")


def test_gb2688_po_ref_in_bill_to_row(m):
    assert read_document(INV/"GB-2688_scan.png", m).po_ref.value == "PO-1106"
