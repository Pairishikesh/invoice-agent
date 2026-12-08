import csv
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

UNIT_SYNONYMS = {"pcs": "piece", "pc": "piece", "nos": "piece", "ltr": "L", "l": "L", "kgs": "kg"}


class UnknownUnit(Exception):
    pass


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\([^)]*\)", "", s)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", s)).strip()


def norm_unit(u: str) -> str:
    u = u.strip()
    return UNIT_SYNONYMS.get(u.lower(), u)


@dataclass
class Item:
    code: str
    name: str
    base_unit: str
    gst_pct: Decimal
    aliases: list[str]


@dataclass
class PoLine:
    po_id: str
    po_date: date
    supplier: str
    item_code: str
    qty: Decimal
    unit: str
    rate: Decimal


@dataclass
class GrnRow:
    grn_id: str
    received_on: date
    supplier: str
    po_id: str | None
    item_code: str | None
    qty: Decimal
    unit: str
    remarks: str


@dataclass
class Tolerance:
    supplier: str
    item_code: str
    price_over_pct: Decimal
    qty_over_pct: Decimal


@dataclass
class Master:
    items: dict[str, Item]
    po_lines: list[PoLine]
    grn_rows: list[GrnRow]
    tolerances: list[Tolerance]
    suppliers: list[str]


def _rows(path: Path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_master(data_dir: Path) -> Master:
    items = {r["item_code"]: Item(r["item_code"], r["standard_name"], r["base_unit"],
                                  Decimal(r["gst_rate_pct"]), r["known_aliases"].split("|"))
             for r in _rows(data_dir / "item_master.csv")}
    pos = [PoLine(r["po_id"], date.fromisoformat(r["po_date"]), r["supplier"], r["item_code"],
                  Decimal(r["qty"]), r["unit"], Decimal(r["agreed_rate_inr"]))
           for r in _rows(data_dir / "purchase_orders.csv")]
    grns = [GrnRow(r["grn_id"], date.fromisoformat(r["received_on"]), r["supplier"], r["po_id"] or None,
                   r["item_code"] or None, Decimal(r["qty_received"]), r["unit"], r["remarks"])
            for r in _rows(data_dir / "goods_received.csv")]
    tols = [Tolerance(r["supplier"], r["item_code"], Decimal(r["price_over_pct"]), Decimal(r["qty_over_pct"]))
            for r in _rows(data_dir / "tolerances.csv")]
    return Master(items, pos, grns, tols, sorted({p.supplier for p in pos} | {g.supplier for g in grns}))
