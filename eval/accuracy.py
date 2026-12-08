"""Accuracy of the reads against eval/truth.json, and of the money against spec §5.4's expected run.

    python eval/accuracy.py [--haiku on|off] [--gstin-check official|shape]

Runs the pipeline into a temporary folder with an empty state folder (no approvals, empty paid register),
so it never writes to state/ or touches the committed outputs except outputs/accuracy.md.
"""
import argparse
import functools
import json
import re
import sys
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from invoice_agent import config  # noqa: E402
from invoice_agent.money import fmt_inr, parse_amount  # noqa: E402
from invoice_agent.pipeline import RunResult, run  # noqa: E402
from invoice_agent.read_pdf import pdf_lines  # noqa: E402

KINDS = ("pdf", "scan", "photo", "handwritten")

# Spec §5.4 "Expected payment run for the 10 documents", with no approvals: file -> pay now.
EXPECTED_PAY = {
    "GB-2611.pdf": "2575.00", "IMG-20261124-WA0007.jpg": "0", "NDD-4471.pdf": "9850.00",
    "NDD-CN-212.pdf": "-231.00", "scan_fcm_0932.jpg": "4332.00", "FCM-0951.pdf": "0",
    "SGT-2026-118.pdf": "9591.75", "PR-INV-556.pdf": "6272.00", "GB-2688_scan.png": "1500.00",
    "cash_bill_raju.jpg": "0",
}


def load_truth() -> dict:
    return json.loads((ROOT / "eval" / "truth.json").read_text(encoding="utf-8"))


def run_result(tmp: Path, second_reader: bool) -> RunResult:
    tmp = Path(tmp)
    return run(ROOT / "data", tmp / "out", second_reader, False, state_dir=tmp / "state")


# ---- money -----------------------------------------------------------------------------------------------

def money_errors(res: RunResult) -> dict:
    """₹ paid that should not have been, and ₹ held that should have been paid, against spec §5.4."""
    paid = held = Decimal(0)
    rows = []
    got = {d.source_file: d for d in res.decisions}
    for name, exp in EXPECTED_PAY.items():
        d = got.get(name)
        pay = d.pay_now if d else Decimal(0)
        diff = pay - Decimal(exp)
        if diff > 0:
            paid += diff
        elif diff < 0:
            held -= diff
        if diff:
            rows.append((name, Decimal(exp), pay))
    return {"wrongly_paid": paid, "wrongly_held": held, "rows": rows}


# ---- fields ----------------------------------------------------------------------------------------------

def _num(v):
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v).replace(",", ""))
    except InvalidOperation:
        return str(v)


def _txt(v):
    return None if v in (None, "") else re.sub(r"\s+", " ", str(v)).strip().casefold()


def _val(f):
    return getattr(f, "value", f)


@functools.lru_cache(maxsize=None)
def raw_rows(path: Path) -> list[str]:
    """The text the local reader saw: the PDF text layer, or the OCR rows of an image (or image-only PDF)."""
    from invoice_agent.read_image import _render_first_page, ocr_rows
    rows = pdf_lines(path) if path.suffix.lower() == ".pdf" else []
    if not rows:
        img = _render_first_page(path) if path.suffix.lower() == ".pdf" else str(path)
        rows = [t for t, _ in ocr_rows(img)]
    return rows


def _row_has(row: str, truth) -> bool:
    """Does this raw row hold the true value? Numbers by value (so '1.170.00' counts as 1170), text as a substring."""
    if truth is None:
        return False
    if re.fullmatch(r"-?[\d.,]+", str(truth)):
        return any(parse_amount(tok) == Decimal(str(truth)) for tok in row.split() if re.search(r"\d", tok))
    return _txt(truth) in (_txt(row) or "")


def _row_of(f) -> int | None:
    m = re.match(r"row (\d+):", getattr(f, "evidence", "") or "")
    return int(m[1]) if m else None


def _compare(doc, t: dict, rows: list[str]) -> list[dict]:
    """One entry per truth field: {field, truth, read, ok, tag}.

    tag: 'rule' when the raw text the local reader produced holds the true value (so a parsing, mapping or
    conversion rule lost it), 'reader' when it does not (the OCR or the model got it wrong). PDFs read from
    the text layer have a perfect raw text, so every PDF error is a rule error."""
    out = []
    text = "\n".join(rows)

    def tag(found: bool, f=None) -> str:
        return "rule" if found and getattr(f, "source", "") != "model" else "reader"

    def add(name, truth, read, same, tg="reader"):
        out.append({"field": name, "truth": truth, "read": read, "ok": same, "tag": tg})

    def in_text(v) -> bool:
        return v is not None and _txt(v) in (_txt(text) or "")

    add("doc_type", t["doc_type"], _val(doc.doc_type), _val(doc.doc_type) == t["doc_type"],
        tag(in_text(t["printed_title"]) or (t["doc_type"] == "cash_bill" and in_text("paid cash")), doc.doc_type))
    for k in ("supplier", "supplier_gstin", "number", "po_ref", "against_invoice"):
        f, tv = getattr(doc, k), t[k]
        add(k, tv, _val(f), _txt(_val(f)) == _txt(tv), tag(in_text(tv) if tv is not None else in_text(_val(f)), f))
    dv = _val(doc.date)
    dv = dv.isoformat() if hasattr(dv, "isoformat") else dv
    add("date", t["date"], dv, dv == t["date"], tag(in_text(t["date_printed"]), doc.date))
    add("paid_marker", t["paid_marker"], doc.paid_marker, bool(doc.paid_marker) == t["paid_marker"],
        tag(in_text("paid cash") == t["paid_marker"]))

    for i, tl in enumerate(t["lines"]):
        ln = doc.lines[i] if i < len(doc.lines) else None
        p = f"lines[{i + 1}]."
        if ln is None:
            seen = in_text(tl["description"])
            for k in ("description", "qty", "unit", "rate", "gst_pct", "amount", "item_code"):
                add(p + k, tl[k], "(line not read)", False, tag(seen))
            continue
        r = _row_of(ln.description)
        row = rows[r] if r is not None and r < len(rows) else ""
        desc_ok = _txt(_val(ln.description)) == _txt(tl["description"])
        add(p + "description", tl["description"], _val(ln.description), desc_ok,
            tag(_row_has(row, tl["description"]), ln.description))
        for k in ("qty", "rate", "gst_pct", "amount"):
            f = getattr(ln, k)
            v = _val(f)
            add(p + k, tl[k], None if v is None else str(v), _num(v) == _num(tl[k]), tag(_row_has(row, tl[k]), f))
        add(p + "unit", tl["unit"], _val(ln.unit), _txt(_val(ln.unit)) == _txt(tl["unit"]),
            tag(_row_has(row, tl["unit"]), ln.unit))
        add(p + "item_code", tl["item_code"], ln.item_code, ln.item_code == tl["item_code"],
            "rule" if desc_ok else "reader")
    for j in range(len(t["lines"]), len(doc.lines)):  # a line read that is not on the bill
        add(f"lines[{j + 1}]", "(no such line)", _val(doc.lines[j].description), False, "rule")

    for i, tt in enumerate(t["tax_lines"]):
        got = doc.tax_lines[i] if i < len(doc.tax_lines) else None
        label, amt = (got[0], _val(got[1])) if got else ("(not read)", "(not read)")
        seen = any(_row_has(r, tt["label"]) and _row_has(r, tt["amount"]) for r in rows)
        add(f"tax_lines[{i + 1}].label", tt["label"], label, got is not None and _txt(label) == _txt(tt["label"]),
            tag(seen, got[1] if got else None))
        add(f"tax_lines[{i + 1}].amount", tt["amount"], None if amt is None else str(amt),
            got is not None and _num(amt) == _num(tt["amount"]), tag(seen, got[1] if got else None))
    for j in range(len(t["tax_lines"]), len(doc.tax_lines)):
        add(f"tax_lines[{j + 1}]", "(no such tax line)", doc.tax_lines[j][0], False, "rule")
    for k, kw in (("subtotal", "sub"), ("grand_total", "total")):
        f, tv = getattr(doc, k), t[k]
        seen = any(kw in r.lower() and _row_has(r, tv) for r in rows)
        add(k, tv, None if _val(f) is None else str(_val(f)), _num(_val(f)) == _num(tv), tag(seen, f))
    return out


def compared(res: RunResult) -> dict[str, tuple[str, list[dict]]]:
    """file -> (doc_kind from truth, field comparisons). A file the run did not read counts every field wrong."""
    docs = {d.source_file: d for d in res.docs}
    out = {}
    for name, t in load_truth()["documents"].items():
        if name in docs:
            out[name] = (t["doc_kind"], _compare(docs[name], t, raw_rows(ROOT / "data" / "invoices" / name)))
        else:
            out[name] = (t["doc_kind"], [{"field": "(whole document)", "truth": "read", "read": "not read",
                                          "ok": False, "tag": "reader"}])
    return out


def by_kind(res: RunResult) -> dict[str, dict]:
    c = compared(res)
    out = {}
    for k in KINDS:
        rows = [r for kind, rs in c.values() if kind == k for r in rs]
        ok = sum(r["ok"] for r in rows)
        out[k] = {"correct": ok, "total": len(rows), "pct": round(100 * ok / len(rows), 1) if rows else None,
                  "files": sum(1 for kind, _ in c.values() if kind == k)}
    return out


def wrong_fields(res: RunResult) -> list[dict]:
    return [{"file": name, "kind": kind, **r} for name, (kind, rs) in compared(res).items() for r in rs if not r["ok"]]


# ---- report ----------------------------------------------------------------------------------------------

def report(res: RunResult, gstin_mode: str) -> str:
    m = money_errors(res)
    bk = by_kind(res)
    wrong = wrong_fields(res)
    total_ok = sum(v["correct"] for v in bk.values())
    total = sum(v["total"] for v in bk.values())
    L = ["# Accuracy report", "",
         f"Haiku read: {res.second_reader}. GSTIN check: {gstin_mode}. No approvals, empty paid register.",
         "Truth file: eval/truth.json, " + load_truth()["checked_by"] + ".", "",
         "## Money (against the expected run in the design, §5.4)", "",
         f"- Paid that should not have been: {fmt_inr(m['wrongly_paid'])}",
         f"- Held that should have been paid: {fmt_inr(m['wrongly_held'])}"]
    for name, exp, got in m["rows"]:
        L.append(f"  - {name}: expected pay {fmt_inr(exp)}, run pays {fmt_inr(got)}")
    L += ["", "## Field accuracy by document kind", "",
          "| Kind | Files | Correct | Total | Accuracy |", "|---|---|---|---|---|"]
    for k, v in bk.items():
        L.append(f"| {k} | {v['files']} | {v['correct']} | {v['total']} | {v['pct']}% |")
    L.append(f"| all | {sum(v['files'] for v in bk.values())} | {total_ok} | {total} | "
             f"{round(100 * total_ok / total, 1)}% |")
    L += ["", "## Wrong fields", "",
          "`reader`: the text the reader produced (OCR, or Haiku when it is on) is wrong. "
          "`rule`: that text was right, but a parsing, mapping or conversion rule lost or changed the value. "
          "PDFs are read from their text layer, which is exact, so every PDF error is a rule error.", ""]
    if not wrong:
        L.append("None.")
    else:
        L += ["| File | Kind | Field | Truth | Read | Tag |", "|---|---|---|---|---|---|"]
        for w in wrong:
            L.append(f"| {w['file']} | {w['kind']} | {w['field']} | {w['truth']} | {w['read']} | {w['tag']} |")
        n_reader = sum(w["tag"] == "reader" for w in wrong)
        L += ["", f"{n_reader} reader errors, {len(wrong) - n_reader} rule errors."]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Accuracy of the invoice agent against eval/truth.json")
    ap.add_argument("--haiku", "--second-reader", dest="second_reader", choices=["on", "off"], default="on")
    ap.add_argument("--gstin-check", choices=["official", "shape"], default="shape")
    a = ap.parse_args(argv)
    config.GSTIN_MODE = a.gstin_check
    with tempfile.TemporaryDirectory() as tmp:
        res = run_result(Path(tmp), a.second_reader == "on")
    text = report(res, a.gstin_check)
    (ROOT / "outputs").mkdir(exist_ok=True)
    (ROOT / "outputs" / "accuracy.md").write_text(text, encoding="utf-8")
    try:
        print(text)
    except UnicodeEncodeError:  # Windows consoles without UTF-8
        print(text.replace("₹", "Rs ").replace("−", "-").encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
