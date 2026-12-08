import re
from decimal import Decimal

from rapidfuzz import fuzz, process

from invoice_agent.duplicates import supplier_key
from invoice_agent.master import Item, Master, UnknownUnit, norm_text, norm_unit

_SIZE_TO_BASE = {"g": ("kg", Decimal(1000)), "kg": ("kg", Decimal(1)),
                 "ml": ("L", Decimal(1000)), "l": ("L", Decimal(1))}


def _pack_size(unit: str, description: str, item: Item) -> Decimal | None:
    for a in item.aliases:  # alias like "Egg tray (= 30 pieces)": the number is already in base units
        m = re.search(r"\(=\s*(\d+(?:\.\d+)?)", a)
        if m and unit.lower() in norm_text(a).split():
            return Decimal(m[1])
    d = description.lower()
    if unit.lower() == "pack" and (m := re.search(r"(\d+(?:\.\d+)?)\s*(g|kg|ml|l)\s*pack", d)):
        base, div = _SIZE_TO_BASE[m[2]]
        if base.lower() == item.base_unit.lower():
            return Decimal(m[1]) / div
    if unit.lower() == "tray" and (m := re.search(r"tray\s*[oq]f\s*(\d+)", d)):
        return Decimal(m[1])
    return None


def to_base(qty: Decimal, unit: str, rate: Decimal, description: str, item: Item) -> tuple[Decimal, Decimal]:
    if norm_unit(unit).lower() == item.base_unit.lower():
        return qty, rate
    size = _pack_size(unit, description, item)
    if not size:
        raise UnknownUnit(f"{unit!r} for {item.code}")
    return qty * size, rate / size


def _digits(s: str) -> set[str]:
    return {t for t in s.split() if any(c.isdigit() for c in t)}


def map_item(description, supplier, qty, unit, rate, master: Master, po=None):
    n = norm_text(description)
    names = {norm_text(a): c for c, it in master.items.items() for a in [it.name, *it.aliases]}
    if n in names:
        return names[n], 1.0, "alias"
    if qty is not None and unit is not None and rate is not None:
        # an order line with this supplier, quantity, unit and rate; on the bill's own order when it names one
        codes = {p.item_code for p in master.po_lines
                 if supplier_key(p.supplier) == supplier_key(supplier) and (not po or p.po_id == po)
                 and p.qty == qty and p.rate == rate and norm_unit(p.unit).lower() == norm_unit(unit).lower()}
        if len(codes) == 1:  # shortcut: counts distinct items, so a repeated PO line still maps
            return codes.pop(), 0.9, "po_match"
    best = process.extractOne(n, list(names), scorer=fuzz.token_sort_ratio, score_cutoff=90)
    # digit tokens must match exactly, so "box 250ml" never maps to "box 500ml"
    if best and _digits(best[0]) == _digits(n):
        return names[best[0]], 0.8, "fuzzy"
    return None, 0.0, "unmapped"


def supplier_match(name: str, master: Master) -> str | None:
    best = process.extractOne(name, master.suppliers, scorer=fuzz.WRatio, score_cutoff=85)
    return best[0] if best else None
