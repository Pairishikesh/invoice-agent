from decimal import Decimal as D

# Spec §5.4 "Expected payment run for the 10 documents" (hand-checked by the user on 2026-12-08).
EXPECTED = {
    "GB-2611": ("2575.00", "2575.00", "0"),
    "IMG-20261124-WA0007": ("2575.00", "0", "0"),
    "NDD-4471": ("10120.40", "9850.00", "270.40"),
    "NDD-CN-212": ("-231.00", "-231.00", "0"),
    "scan_fcm_0932": ("4770.00", "4332.00", "438.00"),
    "FCM-0951": ("1250.00", "0", "1250.00"),
    "SGT-2026-118": ("11009.25", "9591.75", "1417.50"),
    "PR-INV-556": ("6272.00", "6272.00", "0"),
    "GB-2688_scan": ("1620.00", "1500.00", "120.00"),
    "cash_bill_raju": ("320.00", "0", "0"),
}


def check_run(dec):
    assert set(dec) == set(EXPECTED)
    for stem, (billed, pay, hold) in EXPECTED.items():
        d = dec[stem]
        assert (d.billed, d.pay_now, d.hold) == (D(billed), D(pay), D(hold)), stem
        assert d.reason, stem
    assert dec["IMG-20261124-WA0007"].status == "duplicate" and dec["cash_bill_raju"].status == "paid"
    payable = [d for d in dec.values() if d.status not in ("duplicate", "paid")]
    for d in payable:
        assert d.pay_now + d.hold == d.billed, d.source_file
    assert sum(d.billed for d in payable) == D("37385.65")
    assert sum(d.pay_now for d in payable) == D("33889.75")
    assert sum(d.hold for d in payable) == D("3495.90")


def test_expected_payment_run(dec):
    check_run(dec)
