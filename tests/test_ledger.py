import copy
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from tests.conftest import by_file, entry, finding
from invoice_agent.ledger import decide
from invoice_agent.master import GrnRow
from invoice_agent.parse import parse_rows
from invoice_agent.reasons import REASON_TEMPLATES
from tests.test_end_to_end_money import check_run


def test_rate_check_oil(dec): assert finding(dec["SGT-2026-118"], "RATE_ABOVE_PO").amount == D("157.50")
def test_gst_wrong_butter(dec): assert finding(dec["NDD-4471"], "GST_WRONG").amount == D("270.40")
def test_short_and_rejected(dec):
    assert finding(dec["scan_fcm_0932"], "QTY_SHORT").amount == D("360.00") and finding(dec["scan_fcm_0932"], "QTY_REJECTED").amount == D("78.00")
def test_credit_not_double_counted(dec): assert dec["NDD-4471"].hold == D("270.40") and dec["NDD-CN-212"].pay_now == D("-231.00")
def test_no_po_whole_hold_with_choices(dec):
    d = dec["FCM-0951"]; assert (d.pay_now, d.hold, d.group) == (D("0"), D("1250.00"), "needs_answer")
    assert [a["amount"] for a in d.owner_actions if "amount" in a] == [D("1250.00"), D("1200.00")]
def test_under_total_pays_printed(dec): assert (dec["PR-INV-556"].pay_now, dec["PR-INV-556"].hold) == (D("6272.00"), D("0")) and "₹100" in dec["PR-INV-556"].reason
def test_rule_order_cash_bill(dec): assert (dec["cash_bill_raju"].status, dec["cash_bill_raju"].pay_now, dec["cash_bill_raju"].hold) == ("paid", D("0"), D("0"))
def test_over_order(m, all_docs):
    m2 = copy.deepcopy(m); m2.grn_rows.append(GrnRow("GRN-999", date(2026,11,27), "Green Basket Vegetables", "PO-1106", "VEG-TOM", D("10"), "kg", ""))
    d = copy.deepcopy(all_docs["GB-2688_scan"]); d.lines[0].qty.value, d.lines[0].rate.value, d.lines[0].amount.value = D("25"), D("40.00"), D("1000.00")
    assert finding(by_file(decide([d], m2, [], {}))["GB-2688_scan"], "OVER_ORDER").amount == D("400.00")
def test_unseen_invoice_held_not_crash(m):
    doc = parse_rows(["Fresh Farm Co", "Invoice No. FF-77  Bill Date 30/11/2026", "Basil 2 kg 300.00 0 600.00", "Grand total 600.00"], "pdf_text", Path("ff.pdf"), m)
    d = decide([doc], m, [], {})[0]; assert d.pay_now == D("0") and d.hold == D("600.00") and d.reason
def test_gstin_checksum_never_holds(dec): assert all("GSTIN_UNREADABLE" not in [f.code for f in d.findings if f.amount] for d in dec.values())


def test_shape_mode_same_money_no_false_mismatch(docs_shape_mode, m):
    # decide() under --gstin-check shape: same 10 figures as spec §5.4, no SUPPLIER_GSTIN_MISMATCH (FCM scan '…L1ZO' vs PDF '…L1Z0')
    dec = by_file(decide(docs_shape_mode, m, [], {}))
    check_run(dec)
    assert not any(f.code in ("SUPPLIER_GSTIN_MISMATCH", "GSTIN_UNREADABLE") for d in dec.values() for f in d.findings)


def test_shape_mode_real_mismatch(dec_shape, all_docs):
    # a later Nandi bill whose tax ID passes the shape check but differs from NDD-4471's → whole bill held
    fake = copy.deepcopy(all_docs["NDD-4471"])
    fake.supplier_gstin.value = "29AAKFN0000Q1Z9"
    fake.source_file, fake.file_sha256 = "NDD-4490.pdf", "f" * 64
    fake.number.value, fake.date.value = "NDD-4490", date(2026, 11, 30)
    dec = dec_shape(list(all_docs.values()) + [fake])
    d = dec["NDD-4490"]
    assert finding(d, "SUPPLIER_GSTIN_MISMATCH") and (d.pay_now, d.hold) == (D("0"), D("10120.40"))
    assert finding(dec["NDD-4471"], "SUPPLIER_GSTIN_MISMATCH") is None and dec["NDD-4471"].pay_now == D("9850.00")


# --- beyond the brief's list ---

def test_every_code_has_a_template():
    codes = {"RATE_ABOVE_PO", "GST_WRONG", "QTY_SHORT", "QTY_REJECTED", "OVER_ORDER", "NOT_ON_PO", "UNMAPPED_ITEM",
             "UNKNOWN_GST", "UNKNOWN_UNIT", "NO_PO", "UNKNOWN_PO", "PO_SUPPLIER_MISMATCH", "NEW_SUPPLIER", "TOTAL_OVER",
             "TOTAL_UNDER", "DUPLICATE", "SUSPECTED_DUPLICATE", "ALREADY_PAID", "NEEDS_PERSON",
             "SUPPLIER_GSTIN_MISMATCH", "CREDIT_APPLIED", "GSTIN_UNREADABLE"}
    assert codes <= set(REASON_TEMPLATES)


def test_reasons_say_never_owed_and_wait(dec):
    r = dec["SGT-2026-118"].reason
    assert "₹157.50 extra, never owed" in r and "waits for your OK" in r and "₹1,260" in r
    assert dec["SGT-2026-118"].group == "needs_answer" and dec["scan_fcm_0932"].group == "part"
    assert dec["GB-2611"].group == "full" and dec["NDD-CN-212"].group == "nothing" and dec["IMG-20261124-WA0007"].group == "nothing"


def test_unknown_unit_and_po_never_raise(m, all_docs):
    d = copy.deepcopy(all_docs["GB-2688_scan"]); d.lines[0].unit.value = "kattu"
    x = by_file(decide([d], m, [], {}))["GB-2688_scan"]
    assert finding(x, "UNKNOWN_UNIT").amount == D("720.00") and x.pay_now == D("900.00")
    d = copy.deepcopy(all_docs["GB-2688_scan"]); d.po_ref.value = "PO-9999"
    x = by_file(decide([d], m, [], {}))["GB-2688_scan"]
    assert finding(x, "UNKNOWN_PO") and (x.pay_now, x.hold) == (D("0"), D("1620.00"))
    d = copy.deepcopy(all_docs["GB-2688_scan"]); d.po_ref.value = "PO-1103"
    assert finding(by_file(decide([d], m, [], {}))["GB-2688_scan"], "PO_SUPPLIER_MISMATCH")
    d = copy.deepcopy(all_docs["GB-2688_scan"]); d.lines[1].rate.value = None; d.grand_total.value = None
    x = by_file(decide([d], m, [], {}))["GB-2688_scan"]
    assert x.pay_now == D("0") and finding(x, "NEEDS_PERSON")


def test_approvals_move_hold_to_pay(m, all_docs):
    docs = list(all_docs.values())
    fcm, sgt = all_docs["FCM-0951"].file_sha256, all_docs["SGT-2026-118"].file_sha256
    dec = by_file(decide(docs, m, [], {fcm: [entry("pay_last_agreed", D("1200.00"))], sgt: [entry("approve_line", D("1260.00"), line_no=5)]}))
    assert (dec["FCM-0951"].pay_now, dec["FCM-0951"].hold) == (D("1200.00"), D("50.00"))
    assert (dec["SGT-2026-118"].pay_now, dec["SGT-2026-118"].hold) == (D("10851.75"), D("157.50"))
    assert dec["SGT-2026-118"].group == "part"


# --- fix round 1 ---

def _one(m, doc, master=None):
    return by_file(decide([doc], master or m, [], {}))[Path(doc.source_file).stem]


def _persons(d): return [f for f in d.findings if f.code == "NEEDS_PERSON"]


def test_credit_dropped_sign_not_applied(m, all_docs):
    cn = copy.deepcopy(all_docs["NDD-CN-212"]); cn.grand_total.value = D("231.00")
    d = _one(m, cn)
    assert (d.billed, d.pay_now, d.hold, d.status) == (D("231.00"), D("0"), D("231.00"), "ask")
    assert d.pay_now + d.hold == d.billed and len(_persons(d)) == 1 and "₹231" in d.reason and "₹0" not in d.reason


def test_credit_total_none_not_applied(m, all_docs):
    cn = copy.deepcopy(all_docs["NDD-CN-212"]); cn.grand_total.value = None
    d = _one(m, cn)
    assert (d.billed, d.pay_now, d.hold, d.status) == (D("-231.00"), D("0"), D("-231.00"), "ask")
    assert d.pay_now + d.hold == d.billed and len(_persons(d)) == 1 and "₹231" in d.reason and "₹0" not in d.reason


def test_gst_undercharge_is_a_note_and_total_absorbs(m, all_docs):
    m2 = copy.deepcopy(m); m2.items["DAI-PNR"].gst_pct = D("12")
    d = _one(m, all_docs["NDD-4471"], m2)
    assert (d.pay_now, d.hold, d.group) == (D("10120.40"), D("0"), "full")
    gst = [f for f in d.findings if f.code == "GST_WRONG"]
    assert sorted(f.amount for f in gst) == [D("0"), D("270.40")]
    assert "No money held for this" in d.reason and "nothing is held" in d.reason


def test_under_totalled_bill_absorbs_held_findings(m, all_docs):
    doc = copy.deepcopy(all_docs["GB-2688_scan"]); doc.grand_total.value = D("1500.00")
    d = _one(m, doc)
    assert (d.pay_now, d.hold) == (D("1500.00"), D("0"))
    assert "nothing is held" in d.reason and "may come back" not in d.reason


def test_short_on_second_bill_names_earlier_bill(m, all_docs):
    again = copy.deepcopy(all_docs["GB-2688_scan"])
    again.source_file, again.file_sha256, again.number.value, again.date.value = "GB-2699.png", "a" * 64, "GB/2699", date(2026, 11, 28)
    d = by_file(decide([all_docs["GB-2688_scan"], again], m, [], {}))["GB-2699"]
    assert d.pay_now == D("0") and "received 15 kg, and 15 kg was already billed on GB/2688" in d.reason
    assert "received 0" not in d.reason


def test_unreadable_line_states_amount_held(m, all_docs):
    doc = copy.deepcopy(all_docs["GB-2688_scan"]); doc.lines[1].qty.value = doc.lines[1].amount.value = None
    d = _one(m, doc)
    assert (d.pay_now, d.hold) == (D("800.00"), D("820.00"))
    assert "quantity and amount on line 2" in d.reason and "(₹700)" in d.reason and "₹0" not in d.reason
