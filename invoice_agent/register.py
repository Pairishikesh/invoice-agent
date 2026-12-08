import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

from invoice_agent.duplicates import clean_supplier, norm_number
from invoice_agent.models import Decision

FIELDS = ["supplier", "number_norm", "amount_paid", "file_sha256", "run_date", "kind"]


def load_register(path) -> list[dict]:
    """Rows of the paid register. A file from before the kind column holds paid invoices only."""
    p = Path(path)
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["kind"] = r.get("kind") or "invoice"
    return rows


def append_register(path, decisions: list[Decision], run_date: date) -> None:
    """One row per bill that moved money this run (a credit taken is a negative row). Earlier rows are kept;
    a file without the kind column is rewritten in the current shape first."""
    p = Path(path)
    new = [[clean_supplier(d.supplier), norm_number(d.number or ""), f"{d.pay_now.quantize(Decimal('0.01'))}",
            d.file_sha256, run_date.isoformat(), "credit" if d.status == "credit" else "invoice"]
           for d in decisions if d.pay_now != 0]
    if not new:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    text =p.read_text(encoding="utf-8") if p.exists() else ""
    header = next(csv.reader([text.splitlines()[0]])) if text.strip() else None
    if header is not None and header != FIELDS:
        old = [[r.get(k, "") for k in FIELDS] for r in load_register(p)]
        with p.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([FIELDS] + old + new)
        return
    with p.open("a", newline="", encoding="utf-8") as f:
        if text and not text.endswith(("\n", "\r")):
            f.write("\r\n")  # a last row without its line end would swallow the first new row
        w = csv.writer(f)
        if header is None:
            w.writerow(FIELDS)
        w.writerows(new)
