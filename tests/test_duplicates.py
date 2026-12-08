import copy
import csv
from datetime import date
from decimal import Decimal

from invoice_agent.duplicates import find_duplicates, norm_number
from invoice_agent.models import Decision
from invoice_agent.register import append_register, load_register


def test_norm(): assert norm_number("GB/2611") == norm_number("GB-2611") == "682611"  # G→6, B→8
def test_photo_is_duplicate_of_pdf(all_docs):
    dups = find_duplicates(list(all_docs.values()), [])
    assert dups[all_docs["IMG-20261124-WA0007"].file_sha256] == ("duplicate", "GB-2611.pdf") and len(dups) == 1
def test_ocr_confusion_pair_is_duplicate(all_docs):
    d = copy.deepcopy(all_docs["GB-2611"]); d.number.value = "GB/26I1"; d.file_sha256 = "x"
    assert find_duplicates([all_docs["GB-2611"], d], [])["x"][0] == "duplicate"
def test_one_char_off_same_total_is_suspected(all_docs):
    d = copy.deepcopy(all_docs["GB-2611"]); d.number.value = "GB/2617"; d.file_sha256 = "y"
    assert find_duplicates([all_docs["GB-2611"], d], [])["y"][0] == "suspected"
def test_register_catches_earlier_run(all_docs, tmp_path):
    reg = [{"supplier": "Green Basket Vegetables", "number_norm": norm_number("GB/2611"), "amount_paid": "2575.00", "file_sha256": "old", "run_date": "2026-11-28"}]
    assert find_duplicates([all_docs["GB-2611"]], reg)[all_docs["GB-2611"].file_sha256] == ("paid_earlier", "2026-11-28")


def test_register_sha_match(all_docs):
    reg = [{"supplier": "x", "number_norm": "1", "amount_paid": "1.00",
            "file_sha256": all_docs["FCM-0951"].file_sha256, "run_date": "2026-11-20"}]
    assert find_duplicates([all_docs["FCM-0951"]], reg)[all_docs["FCM-0951"].file_sha256] == ("paid_earlier", "2026-11-20")


def test_credit_note_not_matched_with_invoice(all_docs):
    d = copy.deepcopy(all_docs["NDD-4471"]); d.doc_type.value = "credit_note"; d.file_sha256 = "cn"
    d.number.value = "NDD-4472"; d.grand_total.value = Decimal("10120.40")
    assert find_duplicates([all_docs["NDD-4471"], d], []) == {}


def test_same_supplier_date_total_other_number_is_suspected(all_docs):
    d = copy.deepcopy(all_docs["GB-2611"]); d.number.value = "GB/9999"; d.file_sha256 = "z"
    d.grand_total.value = Decimal("2575.50")
    assert find_duplicates([all_docs["GB-2611"], d], [])["z"][0] == "suspected"


def test_register_round_trip(tmp_path):
    p = tmp_path / "reg.csv"
    assert load_register(p) == []
    p.write_text("supplier,number_norm,amount_paid,file_sha256,run_date\n")
    assert load_register(p) == []

    def dec(n, pay):
        return Decision("a/x.pdf", "sha" + n, "Green Basket Vegetables", "GB/2611", Decimal("10"),
                        Decimal(pay), Decimal("0"), "pay", "full", [], "", [])
    append_register(p, [dec("1", "2575"), dec("2", "0")], date(2026, 12, 8))
    rows = load_register(p)
    assert rows == [{"supplier": "Green Basket Vegetables", "number_norm": "682611",
                     "amount_paid": "2575.00", "file_sha256": "sha1", "run_date": "2026-12-08", "kind": "invoice"}]
    append_register(p, [dec("3", "5.5")], date(2026, 12, 9))
    assert [r["file_sha256"] for r in load_register(p)] == ["sha1", "sha3"]
    assert len(list(csv.reader(p.open()))) == 3


def test_register_supplier_whitespace_still_matches(all_docs):
    reg = [{"supplier": "Green  Basket Vegetables ", "number_norm": norm_number("GB/2611"),
            "amount_paid": "2575.00", "file_sha256": "old", "run_date": "2026-11-28"}]
    assert find_duplicates([all_docs["GB-2611"]], reg)[all_docs["GB-2611"].file_sha256] == ("paid_earlier", "2026-11-28")


def test_register_number_match_skips_credit_note(all_docs):
    d = copy.deepcopy(all_docs["NDD-CN-212"]); d.number.value = "NDD-4471"; d.file_sha256 = "fresh"
    reg = [{"supplier": "Nandi Dairy Distributors", "number_norm": norm_number("NDD-4471"),
            "amount_paid": "10120.40", "file_sha256": "old", "run_date": "2026-11-28"}]
    assert find_duplicates([d], reg) == {}


def test_append_register_collapses_supplier_whitespace(tmp_path):
    p = tmp_path / "r.csv"
    d = Decision("a.pdf", "s", " Green  Basket ", "GB/1", Decimal("1"), Decimal("1"), Decimal("0"), "pay", "full", [], "", [])
    append_register(p, [d], date(2026, 12, 8))
    assert load_register(p)[0]["supplier"] == "Green Basket"


def test_pdf_copy_is_kept_when_haiku_read_both(all_docs):
    from invoice_agent.second_reader import compare
    from tests.conftest import model_dict_from
    docs = [compare(d, model_dict_from(d)) for d in all_docs.values()]
    photo = docs[list(all_docs).index("IMG-20261124-WA0007")]
    pdf = docs[list(all_docs).index("GB-2611")]
    for d in (photo, pdf):  # both copies' numbers now come from Haiku; the photo even passes the gate as well
        assert d.number.source == "model"
    rev = list(reversed(docs))  # the PDF must win on its kind, not on file order
    assert find_duplicates(rev, [])[photo.file_sha256] == ("duplicate", "GB-2611.pdf")
