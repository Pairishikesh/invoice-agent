import copy
from datetime import date
from pathlib import Path
import json
from decimal import Decimal as D

from invoice_agent.approvals import load_approvals, record_approval
from invoice_agent.ledger import decide
from tests.conftest import by_file


def _run(m, docs, p):
    return by_file(decide(list(docs.values()), m, [], load_approvals(p)))


def test_freshcut_approved_at_last_rate(tmp_path, all_docs, m):
    # all_docs (gated), not docs: the gated figures are the spec's
    p = tmp_path / "approvals.json"
    record_approval(p, all_docs["FCM-0951"].file_sha256, "pay_last_agreed", D("1200"), "owner")
    d = _run(m, all_docs, p)["FCM-0951"]
    assert (d.pay_now, d.hold, d.group) == (D("1200.00"), D("50.00"), "part") and "not owed" in d.reason


def test_approval_ignored_when_file_changes(tmp_path, all_docs, m):
    p = tmp_path / "approvals.json"
    record_approval(p, "deadbeef", "pay_billed", D("1250"), "owner")
    d = _run(m, all_docs, p)["FCM-0951"]
    assert d.pay_now == D("0") and d.group == "needs_answer"


def test_cardamom_approved(tmp_path, all_docs, m):
    p = tmp_path / "approvals.json"
    record_approval(p, all_docs["SGT-2026-118"].file_sha256, "approve_line", D("1260"), "owner", line_no=5)
    d = _run(m, all_docs, p)["SGT-2026-118"]
    assert (d.pay_now, d.hold, d.group) == (D("10851.75"), D("157.50"), "part")
    assert "never owed" in d.reason and "You approved" in d.reason


def test_freshcut_approval_changes_run_total(tmp_path, all_docs, m):
    p = tmp_path / "approvals.json"
    record_approval(p, all_docs["FCM-0951"].file_sha256, "pay_last_agreed", D("1200"), "owner")
    dec = _run(m, all_docs, p)
    total = sum((d.pay_now for d in dec.values() if d.status not in ("duplicate", "paid")), D(0))
    assert total == D("35089.75")


def test_pay_billed_releases_all(tmp_path, all_docs, m):
    p = tmp_path / "approvals.json"
    record_approval(p, all_docs["FCM-0951"].file_sha256, "pay_billed", D("1250"), "owner")
    d = _run(m, all_docs, p)["FCM-0951"]
    assert (d.pay_now, d.hold, d.group) == (D("1250.00"), D("0.00"), "full")


def test_approval_never_releases_more_than_waits_for_ok(tmp_path, all_docs, m):
    p = tmp_path / "approvals.json"
    record_approval(p, all_docs["FCM-0951"].file_sha256, "pay_billed", D("9999"), "owner")
    record_approval(p, all_docs["SGT-2026-118"].file_sha256, "approve_line", D("5000"), "owner", line_no=5)
    dec = _run(m, all_docs, p)
    assert dec["FCM-0951"].pay_now == D("1250.00")
    assert (dec["SGT-2026-118"].pay_now, dec["SGT-2026-118"].hold) == (D("10851.75"), D("157.50"))


def test_keep_holding_and_reject_clear_pending_without_money(tmp_path, all_docs, m):
    p = tmp_path / "approvals.json"
    record_approval(p, all_docs["FCM-0951"].file_sha256, "keep_holding", None, "owner")
    record_approval(p, all_docs["SGT-2026-118"].file_sha256, "reject_line", None, "owner", line_no=5)
    dec = _run(m, all_docs, p)
    assert (dec["FCM-0951"].pay_now, dec["FCM-0951"].hold, dec["FCM-0951"].group) == (D("0"), D("1250.00"), "nothing")
    assert dec["SGT-2026-118"].pay_now == D("9591.75") and dec["SGT-2026-118"].group == "part"
    assert "rejected" in dec["SGT-2026-118"].reason


def test_confirm_paid_clears_pending(tmp_path, all_docs, m):
    p = tmp_path / "approvals.json"
    assert _run(m, all_docs, p)["cash_bill_raju"].group == "needs_answer"
    record_approval(p, all_docs["cash_bill_raju"].file_sha256, "confirm_paid", None, "owner")
    d = _run(m, all_docs, p)["cash_bill_raju"]
    assert d.group != "needs_answer" and d.pay_now == D("0")


def test_empty_approvals_change_nothing(tmp_path, all_docs, m, dec):
    assert load_approvals(tmp_path / "missing.json") == {}
    again = by_file(decide(list(all_docs.values()), m, [], {}))
    assert {k: (d.pay_now, d.hold, d.group) for k, d in again.items()} == {k: (d.pay_now, d.hold, d.group) for k, d in dec.items()}


def test_correction_replaces_field_on_a_copy(tmp_path, all_docs, m):
    doc = copy.deepcopy(all_docs["GB-2688_scan"])
    doc.grand_total.value = None
    p = tmp_path / "approvals.json"
    before = by_file(decide([doc], m, [], {}))["GB-2688_scan"]
    assert any(f.code == "NEEDS_PERSON" for f in before.findings)
    assert before.group == "needs_answer" and before.pay_now == D("0")
    record_approval(p, doc.file_sha256, "correct_value", None, "manager", value="1620.00", field="grand_total")
    after = by_file(decide([doc], m, [], load_approvals(p)))["GB-2688_scan"]
    assert (after.pay_now, after.hold) == (D("1500.00"), D("120.00")) and after.group == "part"
    assert doc.grand_total.value is None  # the caller's doc is untouched


def test_record_approval_appends_and_roundtrips(tmp_path):
    p = tmp_path / "state" / "approvals.json"
    record_approval(p, "abc", "pay_last_agreed", D("1200.00"), "owner")
    record_approval(p, "abc", "approve_line", D("1260"), "owner", line_no=5)
    first = json.loads(p.read_text())["abc"][0]
    record_approval(p, "abc", "keep_holding", None, "owner", value="later")
    got = load_approvals(p)["abc"]
    assert [e["action_id"] for e in got] == ["pay_last_agreed", "approve_line", "keep_holding"]
    assert got[0] == {**first, "amount": D("1200.00")} and got[1]["line_no"] == 5 and got[2]["amount"] is None
    assert first["amount"] == "1200.00" and "at" in first and len(first["message_id"]) == 36


# --- fix round 1 ---
from tests.conftest import entry  # noqa: E402
from tests.conftest import finding  # noqa: E402
import pytest  # noqa: E402


def test_pay_last_agreed_without_amount_is_ignored(all_docs, m):
    a = {all_docs["FCM-0951"].file_sha256: [entry("pay_last_agreed", None)]}
    d = by_file(decide(list(all_docs.values()), m, [], a))["FCM-0951"]
    assert (d.pay_now, d.hold, d.group) == (D("0"), D("1250.00"), "needs_answer")


def test_unoffered_or_misaddressed_answers_change_nothing(all_docs, m):
    sha = all_docs["SGT-2026-118"].file_sha256
    for e in (entry("pay_billed", D("1260")), entry("approve_line", D("1260")), entry("approve_line", D("1260"), line_no=2)):
        d = by_file(decide(list(all_docs.values()), m, [], {sha: [e]}))["SGT-2026-118"]
        assert (d.pay_now, d.hold, d.group) == (D("9591.75"), D("1417.50"), "needs_answer"), e


def test_amount_above_offered_is_capped(all_docs, m):
    a = {all_docs["FCM-0951"].file_sha256: [entry("pay_last_agreed", D("1250"))]}
    d = by_file(decide(list(all_docs.values()), m, [], a))["FCM-0951"]
    assert (d.pay_now, d.hold) == (D("1200.00"), D("50.00"))


def test_pay_billed_without_amount_defaults_to_offered(all_docs, m):
    a = {all_docs["FCM-0951"].file_sha256: [entry("pay_billed", None)]}
    d = by_file(decide(list(all_docs.values()), m, [], a))["FCM-0951"]
    assert (d.pay_now, d.hold) == (D("1250.00"), D("0.00"))
    assert "not owed" not in d.reason


def test_bad_amounts_rejected_and_bad_entries_skipped(tmp_path):
    p = tmp_path / "approvals.json"
    for bad in (D("-5"), D("NaN"), "abc"):
        with pytest.raises(ValueError):
            record_approval(p, "abc", "pay_billed", bad, "owner")
    assert not p.exists()
    p.write_text(json.dumps({"s": [{"action_id": "pay_billed", "amount": "abc"}, {"action_id": "pay_billed", "amount": "-1"},
                                   {"action_id": "keep_holding", "amount": None}]}))
    assert [e["action_id"] for e in load_approvals(p)["s"]] == ["keep_holding"]


def _suspect(all_docs):
    d = copy.deepcopy(all_docs["GB-2611"])
    d.source_file, d.file_sha256, d.number.value = "GB-2612.pdf", "e" * 64, d.number.value[:-1] + "9"
    return d


def test_suspected_duplicate_answers(m, all_docs):
    base = list(all_docs.values()) + [_suspect(all_docs)]
    first = by_file(decide(base, m, [], {}))
    s = first["GB-2612"] if finding(first["GB-2612"], "SUSPECTED_DUPLICATE") else first["GB-2611"]
    assert s.group == "needs_answer" and s.pay_now == D("0")
    sha = s.file_sha256
    diff = by_file(decide(base, m, [], {sha: [entry("different_bill")]}))[Path(s.source_file).stem]
    assert finding(diff, "SUSPECTED_DUPLICATE") is None and diff.status != "ask" and diff.group != "needs_answer"
    assert diff.pay_now + diff.hold == diff.billed
    # the money now follows the line checks: the first copy already used up the delivery, so these lines are short
    assert any(f.code in ("QTY_SHORT", "OVER_ORDER") for f in diff.findings) and diff.hold > 0
    alone = by_file(decide([_suspect(all_docs)], m, [], {}))["GB-2612"]
    assert (alone.pay_now, alone.hold) == (D("2575.00"), D("0.00"))  # without the first copy the line checks pay it
    same = by_file(decide(base, m, [], {sha: [entry("same_bill")]}))[Path(s.source_file).stem]
    assert (same.status, same.pay_now, same.hold, same.group) == ("duplicate", D("0"), D("0"), "nothing")


def test_confirm_supplier_drops_gstin_hold(dec_shape, all_docs):
    fake = copy.deepcopy(all_docs["NDD-4471"])
    fake.supplier_gstin.value = "29AAKFN0000Q1Z9"
    fake.source_file, fake.file_sha256 = "NDD-4490.pdf", "f" * 64
    fake.number.value, fake.date.value = "NDD-4490", date(2026, 11, 30)
    docs = list(all_docs.values()) + [fake]
    assert dec_shape(docs)["NDD-4490"].pay_now == D("0")
    d = dec_shape(docs, {"f" * 64: [entry("confirm_supplier")]})["NDD-4490"]
    assert finding(d, "SUPPLIER_GSTIN_MISMATCH") is None and d.group != "needs_answer"
    assert d.pay_now + d.hold == d.billed
    d = dec_shape(docs, {"f" * 64: [entry("keep_holding")]})["NDD-4490"]
    assert d.pay_now == D("0") and d.group == "nothing"


# --- fix round 2 ---
def test_correction_of_unflagged_field_is_ignored(all_docs, m, dec):
    pr, gb = all_docs["PR-INV-556"], all_docs["GB-2611"]
    a = {pr.file_sha256: [entry("correct_value", value="99999", field="grand_total")],
         gb.file_sha256: [entry("correct_value", value="1", field="rate", line_no=1),
                          entry("confirm_value", field="lines[0].qty")]}
    got = by_file(decide(list(all_docs.values()), m, [], a))
    for k in ("PR-INV-556", "GB-2611"):
        assert (got[k].billed, got[k].pay_now, got[k].hold, got[k].group) == (dec[k].billed, dec[k].pay_now, dec[k].hold, dec[k].group)
