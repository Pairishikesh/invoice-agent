"""Fixes from the final whole-branch review: re-runs against the paid register, person answers that change
the money, and the smaller report, mapping and path fixes."""
import copy
import csv
import inspect
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from invoice_agent.duplicates import norm_number
from invoice_agent.ledger import decide, offered_fields
from invoice_agent.models import Decision, Field
from invoice_agent.register import append_register, load_register
from tests.conftest import by_file, entry, finding

ROOT = Path(__file__).resolve().parents[1]


def _row(doc, amount, kind="invoice", run_date="2026-12-08", sha=None):
    return {"supplier": str(doc.supplier.value), "number_norm": norm_number(str(doc.number.value)),
            "amount_paid": amount, "file_sha256": sha or doc.file_sha256, "run_date": run_date, "kind": kind}


def _dec(sha, pay, status="pay", supplier="Green Basket Vegetables", number="GB/2611"):
    return Decision("x.pdf", sha, supplier, number, D("10"), D(pay), D("0"), status, "full", [], "", [])


# ---- 1 and 12: the register --------------------------------------------------------------------------------

def test_register_records_credits_with_a_kind(tmp_path):
    p = tmp_path / "reg.csv"
    append_register(p, [_dec("a", "2575"), _dec("b", "-231", "credit", "Nandi Dairy Distributors", "NDD-CN-212"),
                        _dec("c", "0")], date(2026, 12, 8))
    rows = load_register(p)
    assert [(r["file_sha256"], r["amount_paid"], r["kind"]) for r in rows] == [("a", "2575.00", "invoice"),
                                                                              ("b", "-231.00", "credit")]


def test_register_old_file_without_kind_or_newline(tmp_path):
    p = tmp_path / "reg.csv"
    p.write_text("supplier,number_norm,amount_paid,file_sha256,run_date\nGreen Basket Vegetables,682611,2575.00,old,2026-11-28",
                 encoding="utf-8")  # no kind column, no trailing newline
    assert load_register(p)[0]["kind"] == "invoice"
    append_register(p, [_dec("new", "5")], date(2026, 12, 8))
    rows = load_register(p)
    assert [(r["file_sha256"], r["amount_paid"], r["kind"]) for r in rows] == [("old", "2575.00", "invoice"),
                                                                              ("new", "5.00", "invoice")]


def test_register_append_after_missing_newline(tmp_path):
    p = tmp_path / "reg.csv"
    append_register(p, [_dec("a", "1")], date(2026, 12, 8))
    p.write_bytes(p.read_bytes().rstrip(b"\r\n"))
    append_register(p, [_dec("b", "2")], date(2026, 12, 9))
    assert [(r["file_sha256"], r["amount_paid"]) for r in load_register(p)] == [("a", "1.00"), ("b", "2.00")]


def test_credit_taken_in_an_earlier_run_is_not_taken_again(all_docs, m):
    cn = all_docs["NDD-CN-212"]
    for reg in ([_row(cn, "-231.00", "credit")], [_row(cn, "-231.00", "credit", sha="other-copy")]):
        d = by_file(decide(list(all_docs.values()), m, reg, {}))["NDD-CN-212"]
        assert (d.status, d.pay_now, d.hold, d.group) == ("duplicate", D("0"), D("0"), "nothing"), reg
        assert "already taken" in d.reason


def test_committed_run_twice_takes_the_credit_once(tmp_path, all_docs, m):
    p = tmp_path / "reg.csv"
    docs = list(all_docs.values())
    append_register(p, decide(docs, m, [], {}), date(2026, 12, 8))
    assert any(r["kind"] == "credit" and r["amount_paid"] == "-231.00" for r in load_register(p))
    again = by_file(decide(docs, m, load_register(p), {}))
    assert again["NDD-CN-212"].status == "duplicate" and again["NDD-CN-212"].pay_now == D("0")
    assert not any(d.pay_now != 0 for d in again.values())


# ---- 2: a partly-paid bill keeps its hold open -------------------------------------------------------------

def test_partly_paid_bill_keeps_its_hold_and_can_be_approved(all_docs, m):
    sgt = all_docs["SGT-2026-118"]
    reg = [_row(sgt, "9591.75")]
    d = by_file(decide(list(all_docs.values()), m, reg, {}))["SGT-2026-118"]
    assert (d.pay_now, d.hold, d.group, d.paid_before) == (D("0"), D("1417.50"), "needs_answer", D("9591.75"))
    assert "₹9,591.75 paid on 2026-12-08; ₹1,417.50 still held" in d.reason
    assert any(a["id"] == "approve_line" for a in d.owner_actions)
    ok = {sgt.file_sha256: [entry("approve_line", D("1260"), line_no=5)]}
    d = by_file(decide(list(all_docs.values()), m, reg, ok))["SGT-2026-118"]
    assert (d.pay_now, d.hold, d.status) == (D("1260.00"), D("157.50"), "part")


def test_approved_extra_is_recorded_and_amounts_add_up(tmp_path, all_docs, m):
    sgt = all_docs["SGT-2026-118"]
    p = tmp_path / "reg.csv"
    docs = list(all_docs.values())
    append_register(p, decide(docs, m, [], {}), date(2026, 12, 8))
    ok = {sgt.file_sha256: [entry("approve_line", D("1260"), line_no=5)]}
    append_register(p, decide(docs, m, load_register(p), ok), date(2026, 12, 9))
    mine = [r for r in load_register(p) if r["file_sha256"] == sgt.file_sha256]
    assert [r["amount_paid"] for r in mine] == ["9591.75", "1260.00"]
    d = by_file(decide(docs, m, load_register(p), ok))["SGT-2026-118"]
    assert (d.pay_now, d.hold, d.paid_before) == (D("0"), D("157.50"), D("10851.75"))
    assert "₹10,851.75 paid on 2026-12-08 and 2026-12-09; ₹157.50 still held" in d.reason


def test_fully_paid_bill_is_already_paid(all_docs, m):
    d = by_file(decide(list(all_docs.values()), m, [_row(all_docs["GB-2611"], "2575.00")], {}))["GB-2611"]
    assert (d.status, d.pay_now, d.hold, d.group) == ("duplicate", D("0"), D("0"), "nothing")
    assert "paid on 2026-12-08" in d.reason


# ---- 3: the running ledger remembers earlier-paid bills ---------------------------------------------------

def test_earlier_paid_bill_counts_in_the_running_ledger(all_docs, m):
    a = all_docs["GB-2688_scan"]
    b = copy.deepcopy(a)
    b.source_file, b.file_sha256, b.number.value, b.date.value = "GB-2699.png", "b" * 64, "GB/2699", date(2026, 11, 28)
    d = by_file(decide([a, b], m, [_row(a, "1500.00")], {}))["GB-2699"]
    assert d.pay_now == D("0") and finding(d, "QTY_SHORT")
    assert "already billed on GB/2688" in d.reason


# ---- 4: every person answer changes something -------------------------------------------------------------

def _tax_missing(all_docs):
    d = copy.deepcopy(all_docs["PR-INV-556"])
    d.gate_failures.append("tax:missing:18%")
    return d


def test_totals_question_offers_real_fields(all_docs, m):
    doc = _tax_missing(all_docs)
    d = by_file(decide([doc], m, [], {}))["PR-INV-556"]
    assert (d.pay_now, d.group) == (D("0"), "needs_answer")
    assert {a["field"] for a in d.owner_actions} == {"totals", "grand_total"}
    assert {"totals", "grand_total"} <= offered_fields(doc, m)


def test_totals_confirm_lets_the_bill_follow_its_lines(all_docs, m):
    doc = _tax_missing(all_docs)
    d = by_file(decide([doc], m, [], {doc.file_sha256: [entry("confirm_value", field="totals")]}))["PR-INV-556"]
    assert (d.pay_now, d.hold, d.group) == (D("6272.00"), D("0.00"), "full")


def test_totals_correct_grand_total(all_docs, m):
    doc = _tax_missing(all_docs)
    a = {doc.file_sha256: [entry("correct_value", value="6372.00", field="grand_total")]}
    d = by_file(decide([doc], m, [], a))["PR-INV-556"]
    assert (d.billed, d.pay_now, d.hold, d.group) == (D("6372.00"), D("6372.00"), D("0.00"), "full")


def _rate_misread(all_docs):
    from invoice_agent.gate import apply_gate
    d = copy.deepcopy(all_docs["GB-2688_scan"])
    d.lines[0].rate.value = D("43.00")  # printed 48; 15 x 43 is not the printed 720
    return apply_gate(d)


def test_line_figures_question_offers_real_fields(all_docs, m):
    doc = _rate_misread(all_docs)
    d = by_file(decide([doc], m, [], {}))["GB-2688_scan"]
    assert d.group == "needs_answer"
    assert {(a["id"], a["field"]) for a in d.owner_actions} == {
        ("confirm_value", "lines[0]"), ("correct_value", "lines[0].qty"), ("correct_value", "lines[0].rate"),
        ("correct_value", "lines[0].amount")}
    assert {"lines[0]", "lines[0].rate"} <= offered_fields(doc, m)


def test_line_figures_confirm_checks_the_printed_amount(all_docs, m):
    doc = _rate_misread(all_docs)
    d = by_file(decide([doc], m, [], {doc.file_sha256: [entry("confirm_value", field="lines[0]")]}))["GB-2688_scan"]
    assert (d.pay_now, d.hold, d.group) == (D("1500.00"), D("120.00"), "part")


def test_confirmed_line_rate_is_rounded_to_paise(all_docs, m):
    from invoice_agent.ledger import apply_corrections
    doc = _rate_misread(all_docs)
    doc.lines[0].qty.value = D("7")  # 720 / 7 = 102.857...
    d = apply_corrections(doc, {doc.file_sha256: [entry("confirm_value", field="lines[0]")]}, m)
    assert d.lines[0].rate.value == D("102.86")


def test_line_figure_correction(all_docs, m):
    doc = _rate_misread(all_docs)
    a = {doc.file_sha256: [entry("correct_value", value="48.00", field="lines[0].rate")]}
    d = by_file(decide([doc], m, [], a))["GB-2688_scan"]
    assert (d.pay_now, d.hold, d.group) == (D("1500.00"), D("120.00"), "part")


def test_unoffered_answer_on_the_line_changes_nothing(all_docs, m):
    doc = _rate_misread(all_docs)
    before = by_file(decide([doc], m, [], {}))["GB-2688_scan"]
    a = {doc.file_sha256: [entry("confirm_value", field="lines[0].rate")]}  # only correct is offered for it
    d = by_file(decide([doc], m, [], a))["GB-2688_scan"]
    assert (d.pay_now, d.hold, d.group) == (before.pay_now, before.hold, "needs_answer")


def test_no_confirm_for_a_value_that_was_not_read(all_docs, m):
    doc = copy.deepcopy(all_docs["GB-2688_scan"])
    doc.lines[1].qty.value = None
    d = by_file(decide([doc], m, [], {}))["GB-2688_scan"]
    assert [a["id"] for a in d.owner_actions if a.get("field") == "lines[1].qty"] == ["correct_value"]


# ---- 5, 6, 13: report -------------------------------------------------------------------------------------

def test_disputed_or_empty_field_is_low_confidence(all_docs, dec):
    from invoice_agent.report import doc_json
    doc = copy.deepcopy(all_docs["GB-2688_scan"])
    assert "arithmetic" in doc.grand_total.validated_by
    doc.disagreements = ["grand_total"]
    j = doc_json(doc, dec["GB-2688_scan"])
    assert j["grand_total_printed"]["confidence"] == "low"
    doc.disagreements = []
    doc.subtotal.value, doc.subtotal.validated_by = None, ["second_reader"]
    assert doc_json(doc, dec["GB-2688_scan"])["subtotal"]["confidence"] == "low"


def test_csv_files_have_a_bom(tmp_path, all_docs, m):
    from invoice_agent.pipeline import RunResult
    from invoice_agent.report import write_reports
    docs = list(all_docs.values())
    decisions = decide(docs, m, [], {})
    write_reports(RunResult(docs, decisions, {"billed": D(0), "pay_now": D(0), "hold": D(0)}, "off"), tmp_path)
    for n in ("payment_run.csv", "review_queue.csv"):
        assert (tmp_path / n).read_bytes().startswith(b"\xef\xbb\xbf"), n


def test_computed_total_is_the_ledgers(all_docs, dec):
    from invoice_agent.report import doc_json
    j = doc_json(all_docs["SGT-2026-118"], dec["SGT-2026-118"])
    assert j["grand_total_computed"] == "11009.25"


# ---- 8: supplier names in full ---------------------------------------------------------------------------

def test_supplier_named_in_full(dec):
    from invoice_agent.reasons import short_name
    from invoice_agent.report import whatsapp_messages
    assert short_name("Shree Ganesh Traders Pvt. Ltd.") == short_name("Shree Ganesh Traders") == "Shree Ganesh Traders"
    assert short_name("Raju & Co.") == "Raju" and short_name("") == "the supplier"
    assert "You pay Nandi Dairy Distributors" in dec["NDD-CN-212"].reason
    text = " ".join(t for _, t in whatsapp_messages(list(dec.values())))
    assert "Ask Shree Ganesh Traders for a credit note" in text and "Shree SGT" not in text


# ---- 9: default paths -------------------------------------------------------------------------------------

def test_default_paths_are_anchored_to_the_repo():
    from invoice_agent import __main__ as cli, pipeline
    from invoice_agent.web.app import create_app
    assert inspect.signature(pipeline.run).parameters["state_dir"].default == ROOT / "state"
    assert inspect.signature(create_app).parameters["state_dir"].default == ROOT / "state"
    src = inspect.getsource(cli.main)
    assert 'default=Path("outputs")' not in src and "ROOT" in src


# ---- 10: mapping -------------------------------------------------------------------------------------------

def test_po_match_uses_the_bills_order_and_supplier_key(m):
    from invoice_agent.mapping import map_item
    args = ("Tamatar (hybrid)", "green basket  vegetables", D("20"), "kg", D("40"), m)
    assert map_item(*args, po="PO-1101") == ("VEG-TOM", 0.9, "po_match")
    assert map_item(*args, po="PO-1106")[2] != "po_match"  # PO-1106 ordered 15 kg, not 20


def test_model_supplier_is_canonicalised(all_docs, m):
    from invoice_agent.gate import apply_gate
    from invoice_agent.second_reader import compare
    from tests.conftest import model_dict_from
    local = copy.deepcopy(all_docs["GB-2688_scan"])
    local.supplier.value = None
    apply_gate(local)
    md = model_dict_from(all_docs["GB-2688_scan"])
    md["supplier"] = "Green  Basket Vegetable"
    assert compare(local, md, master=m).supplier.value == "Green Basket Vegetables"


def test_mapping_is_named_even_when_the_bill_has_findings(all_docs, m):
    doc = copy.deepcopy(all_docs["GB-2611"])
    doc.lines[1].rate.value, doc.lines[1].amount.value = D("40.00"), D("1000.00")  # onion over the agreed rate
    doc.grand_total.value = D("2700.00")
    d = by_file(decide([doc], m, [], {}))["GB-2611"]
    assert finding(d, "RATE_ABOVE_PO")
    assert '"Tamatar", "Aloo" and "Kothmir" are tomato, potato and coriander.' in d.reason


def test_register_folder_is_created(tmp_path):
    p = tmp_path / "new-state" / "paid_register.csv"
    append_register(p, [_dec("a", "1")], date(2026, 12, 8))
    assert [r["file_sha256"] for r in load_register(p)] == ["a"]


# ---- 14: a yearless date with no hints of its own -----------------------------------------------------------

_CASH = ["Raju Fresh Greens - KR Market", "28/11", "Lemon 2 kg x 120 = 240", "Total 240/-", "paid cash"]


def test_yearless_date_takes_the_latest_year_in_the_order_files(m):
    from invoice_agent.parse import parse_rows
    m2 = copy.deepcopy(m)
    m2.grn_rows[0].received_on = date(2031, 1, 5)  # the latest year anywhere in the PO and GRN files
    d = parse_rows(_CASH, "ocr", Path("cash.jpg"), m2)
    assert (d.date.value, d.date_flag) == (date(2031, 11, 28), "year_inferred")
    assert parse_rows(_CASH, "ocr", Path("cash.jpg"), m).date.value == date(2026, 11, 28)


def test_yearless_date_with_no_year_anywhere_is_ambiguous(m):
    from invoice_agent.dates import parse_date
    from invoice_agent.parse import parse_rows
    m2 = copy.deepcopy(m)
    m2.po_lines, m2.grn_rows = [], []
    d = parse_rows(_CASH, "ocr", Path("cash.jpg"), m2)
    assert (d.date.value, d.date_flag) == (None, "ambiguous")
    assert parse_date("28/11", [], None, None) == (None, "ambiguous")


def test_needs_person_with_nothing_held_reads_as_a_note():
    from invoice_agent.models import Finding
    from invoice_agent.reasons import reason_for
    f = Finding("NEEDS_PERSON", D("0"), None, {"variant": "", "what": "bill number", "evidence": " (read as 'X1')",
                                                "field": "number"})
    assert reason_for(f) == "The bill number could not be read clearly (read as 'X1')."
    held = Finding("NEEDS_PERSON", D("10"), None, {**f.facts})
    assert reason_for(held).startswith("Could not read the bill number clearly")


def test_zero_tax_line_without_a_rate_passes_the_gate(all_docs):
    from invoice_agent.gate import apply_gate
    d = copy.deepcopy(all_docs["scan_fcm_0932"])
    d.tax_lines = list(d.tax_lines) + [("GST (exempt items)", Field(D("0.00"), "model"))]
    d.gate_failures = []
    assert not [g for g in apply_gate(d).gate_failures if g.startswith("tax")]


def test_model_gstin_keeps_only_the_id():
    from invoice_agent.second_reader import _gstin, _same
    assert _gstin("29AAPFS0000M1Z0 (sample)") == "29AAPFS0000M1Z0"
    assert _same("gstin", "29AAPFS0000M1Z0", "29aapfs0000m1z0 (sample)")


def test_bill_asking_less_than_its_lines_is_in_the_review_queue_without_a_hold(all_docs, m):
    from invoice_agent.report import review_rows
    ds = list(all_docs.values())
    decs = decide(ds, m, [], {})
    rows = [r for r in review_rows(ds, decs) if r[0] == "PR-INV-556.pdf" and r[3] == "TOTAL_UNDER"]
    assert len(rows) == 1 and rows[0][6] == "no" and "may come back for ₹100" in rows[0][5]
