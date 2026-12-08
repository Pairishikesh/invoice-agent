import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

from invoice_agent.duplicates import clean_supplier, norm_number
from invoice_agent.models import Decision

FIELDS = ["supplier", "number_norm", "amount_paid", "file_sha256", "run_date"]


def load_register(path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def append_register(path, decisions: list[Decision], run_date: date) -> None:
    p = Path(path)
    rows = [d for d in decisions if d.pay_now > 0]
    if not rows:
        return
    new = not p.exists() or p.stat().st_size == 0
    with p.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(FIELDS)
        for d in rows:
            w.writerow([clean_supplier(d.supplier), norm_number(d.number or ""), f"{d.pay_now.quantize(Decimal('0.01'))}",
                        d.file_sha256, run_date.isoformat()])
