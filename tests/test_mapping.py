from decimal import Decimal as D

import pytest

from invoice_agent.mapping import map_item, supplier_match, to_base
from invoice_agent.master import UnknownUnit


def test_butter_pack_to_kg(m):  # 8 packs × ₹260 → 4 kg × ₹520
    assert to_base(D("8"), "pack", D("260"), "Butter 500g pack", m.items["DAI-BTR"]) == (D("4.0"), D("520"))
def test_egg_tray_ocr_qf(m):     # OCR reads "tray qf 30"
    assert to_base(D("6"), "tray", D("195"), "Eggs (tray qf 30)", m.items["EGG-EGG"]) == (D("180"), D("6.5"))
def test_pcs_synonym(m):
    assert to_base(D("500"), "pcs", D("6"), "Takeaway box 500ml", m.items["PKG-BOX"]) == (D("500"), D("6"))
def test_unknown_unit_raises(m):
    with pytest.raises(UnknownUnit): to_base(D("10"), "kattu", D("8"), "Pudina", m.items["VEG-COR"])
def test_alias_map(m): assert map_item("Onion (Nashik)", "Green Basket Vegetables", None, None, None, m)[:2] == ("VEG-ONI", 1.0)
def test_po_corroboration_maps_hindi_names(m):
    for desc, qty, unit, rate, code in [("Tamatar (hybrid)", "20", "kg", "40", "VEG-TOM"), ("Aloo", "20", "kg", "30", "VEG-POT"), ("Kothmir", "30", "bunch", "10", "VEG-COR")]:
        assert map_item(desc, "Green Basket Vegetables", D(qty), unit, D(rate), m) == (code, 0.9, "po_match")
def test_unmapped_items(m):
    assert map_item("Cardamom (green)", "Shree Ganesh Traders", D("0.5"), "kg", D("2400"), m)[0] is None
    assert map_item("Pudina", "Raju Fresh Greens", D("10"), "kattu", D("8"), m)[0] is None
def test_supplier_match(m): assert supplier_match("GreenBasket Vegetables", m) == "Green Basket Vegetables"
def test_master_loading(m):
    assert m.items["DAI-BTR"].gst_pct == D("5") and len(m.items["VEG-ONI"].aliases) == 3
    assert len(m.grn_rows) == 23 and len(m.po_lines) == 20
    assert any(g.po_id is None and g.item_code is None for g in m.grn_rows)
    assert any(g.qty == D("-1") for g in m.grn_rows)
    assert "Nandi Dairy Distributors" in m.suppliers
def test_fuzzy_near_miss(m):
    assert map_item("Sunflowr oil", "Shree Ganesh Traders", None, None, None, m) == ("DRY-OIL", 0.8, "fuzzy")
def test_fuzzy_no_subset_or_digit_false_positives(m):
    assert map_item("Peanut butter", "Nandi Dairy Distributors", None, None, None, m)[0] is None
    assert map_item("Takeaway box 250ml", "PackRight Supplies", None, None, None, m)[0] is None
