import copy
from decimal import Decimal as D

from invoice_agent.gate import apply_gate
from invoice_agent.gstin import gstin_norm, gstin_valid
from invoice_agent.models import Field


def test_gstin_official(): assert gstin_valid("27AAPFU0939F1ZV") and not gstin_valid("27AAPFU0939F1ZW") and not gstin_valid("29AAJFF0000L1Z0")
def test_gstin_shape(): assert all(gstin_valid(g, "shape") for g in ["29AAJFF0000L1Z0","29AAKFN0000Q1Z0","29AAGFP0000R1Z0","29AAPFS0000M1Z0"]) and not gstin_valid("29AAHFB000X1Z0", "shape")
def test_gstin_norm_ocr_o(): assert gstin_norm("29AAJFF0000L1ZO") == gstin_norm("29AAJFF0000L1Z0")
def test_gate_passes_all_ten(all_docs):
    for k, d in all_docs.items():
        real = [f for f in d.gate_failures if f != "grand_total_inconsistent" and not f.startswith("low_ocr")]
        assert real == [] or (k == "cash_bill_raju" and real == ["missing:number"]), (k, real)
def test_packright_total_inconsistent_is_not_read_failure(all_docs): assert "grand_total_inconsistent" in all_docs["PR-INV-556"].gate_failures
def test_sgt_paisa_rounding_passes(all_docs): assert not [f for f in all_docs["SGT-2026-118"].gate_failures if f.startswith("tax")]
def test_corrupted_line_fails(all_docs):
    d = copy.deepcopy(all_docs["GB-2688_scan"]); d.lines[0].rate.value = D("84.00"); d.gate_failures = []
    assert "line:1:qty_x_rate" in apply_gate(d).gate_failures


def test_own_gstin_dropped_as_supplier(all_docs):
    d = copy.deepcopy(all_docs["FCM-0951"]); d.supplier_gstin = Field("29AAHFB0000X1ZO", "pdf_text", "row 2")
    g = apply_gate(d).supplier_gstin
    assert g.value is None and "own GSTIN" in g.evidence


def test_none_values_do_not_raise_or_pass(all_docs):
    d = copy.deepcopy(all_docs["GB-2688_scan"]); d.gate_failures = []
    d.lines[1].qty.value = None; d.grand_total.value = None; d.subtotal.value = None
    out = apply_gate(d)
    assert "line:2:qty_x_rate" in out.gate_failures
    assert "arithmetic" not in out.lines[1].amount.validated_by
    assert "arithmetic" not in out.grand_total.validated_by


def test_passing_fields_get_arithmetic(all_docs):
    d = all_docs["NDD-4471"]
    assert "arithmetic" in d.lines[0].amount.validated_by and "arithmetic" in d.subtotal.validated_by
    assert all("arithmetic" in f.validated_by for _, f in d.tax_lines)


def test_dropped_tax_rows_are_a_read_failure(all_docs):
    d = copy.deepcopy(all_docs["SGT-2026-118"]); d.tax_lines = []; d.gate_failures = []
    out = apply_gate(d).gate_failures
    assert "tax:missing:5%" in out and "grand_total_inconsistent" not in out


def test_rerun_clears_own_failures_keeps_low_ocr(all_docs):
    d = copy.deepcopy(all_docs["scan_fcm_0932"])
    assert any(f.startswith("low_ocr") for f in d.gate_failures)
    good = d.lines[1].rate.value
    d.lines[1].rate.value = D("999.00")
    apply_gate(d); apply_gate(d)
    assert d.gate_failures.count("line:2:qty_x_rate") == 1
    d.lines[1].rate.value = good
    apply_gate(d)
    assert "line:2:qty_x_rate" not in d.gate_failures
    assert any(f.startswith("low_ocr") for f in d.gate_failures)
