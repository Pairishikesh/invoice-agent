from decimal import Decimal

import pytest

from invoice_agent.models import Field
from invoice_agent.money import fmt_inr, parse_amount, r2


@pytest.mark.parametrize("raw,expected", [
    ("2,575.00", "2575.00"), ("1.170.00", "1170.00"), ("4.770.00", "4770.00"),
    ("320/-", "320"), ("Rs. 1,250", "1250"), ("₹1,250.00", "1250.00"),
    ("1,25,000.00", "125000.00"), ("-231.00", "-231.00"), ("0.5", "0.5"), ("6.5", "6.5"),
])
def test_parse_amount(raw, expected): assert parse_amount(raw) == Decimal(expected)

@pytest.mark.parametrize("raw", ["", "D", "kg", "abc", "--"])
def test_parse_amount_unreadable_is_none(raw): assert parse_amount(raw) is None

def test_r2_half_up(): assert r2(Decimal("262.125")) == Decimal("262.13")
def test_fmt_inr(): assert fmt_inr(Decimal("125000")) == "₹1,25,000.00" and fmt_inr(Decimal("-231")) == "−₹231.00"
def test_field_confidence():
    assert Field(1, "ocr", validated_by=["arithmetic"]).confidence == "high"
    assert Field(1, "ocr", validated_by=["item_master"]).confidence == "medium"
    assert Field(1, "ocr").confidence == "low"
