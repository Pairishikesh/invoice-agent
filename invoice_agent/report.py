"""Report files: per-bill JSON (spec §5.6), payment run, review queue and WhatsApp drafts."""
import csv
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from invoice_agent import config
from invoice_agent.gstin import gstin_valid
from invoice_agent.models import Decision, ExtractedDoc, Field, Finding
from invoice_agent.money import fmt_inr, r2
from invoice_agent.reasons import NEVER_OWED, reason_for, rs, short_name
from invoice_agent.second_reader import split_evidence

STATUS_TEXT = {"pay": "pay", "part": "pay part, hold rest", "hold": "hold", "ask": "held, waiting for an answer",
               "duplicate": "duplicate, not paid", "paid": "paid in cash, nothing to pay", "credit": "credit taken"}


def _plain(v):
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)


def _fobj(f: Field, path: str = "", bad=()) -> dict:
    # models.Field.confidence, except that a field the second reader disputed, or that has no value, is low
    conf = "low" if path in bad or f.value is None else f.confidence
    return {"value": _plain(f.value), "source": f.source, "validated_by": list(f.validated_by),
            "evidence": f.evidence, "confidence": conf}


def is_credit_held(d: Decision) -> bool:
    return any(f.code == "NEEDS_PERSON" and f.facts.get("variant") == "credit" for f in d.findings)


def doc_json(doc: ExtractedDoc, d: Decision) -> dict:
    bad = set(doc.disagreements)
    fo = lambda f, p: _fobj(f, p, bad)  # noqa: E731
    g = doc.supplier_gstin.value
    passed = [f"line:{ln.no}:qty_x_rate" for ln in doc.lines if "arithmetic" in ln.amount.validated_by]
    passed += [f"tax:{lab}" for lab, f in doc.tax_lines if "arithmetic" in f.validated_by]
    passed += [n for n in ("subtotal", "grand_total") if "arithmetic" in getattr(doc, n).validated_by]
    return {
        "source_file": doc.source_file, "file_sha256": doc.file_sha256, "doc_kind": doc.doc_kind,
        "doc_type": fo(doc.doc_type, "doc_type"), "supplier": fo(doc.supplier, "supplier"),
        "number": fo(doc.number, "number"), "date": fo(doc.date, "date"), "date_flag": doc.date_flag,
        "po_ref": fo(doc.po_ref, "po_ref"), "against_invoice": fo(doc.against_invoice, "against_invoice"),
        "currency": "INR", "paid_marker": doc.paid_marker,
        "supplier_gstin": fo(doc.supplier_gstin, "supplier_gstin"),
        "gstin_valid": gstin_valid(g, config.GSTIN_MODE) if g else None,
        "lines": [{
            "no": ln.no, "description": fo(ln.description, f"lines[{k}].description"), "item_code": ln.item_code,
            "map_confidence": ln.map_confidence, "map_method": ln.map_method,
            "qty": fo(ln.qty, f"lines[{k}].qty"), "unit": fo(ln.unit, f"lines[{k}].unit"),
            "qty_base": _plain(ln.qty_base), "rate": fo(ln.rate, f"lines[{k}].rate"),
            "rate_base": _plain(ln.rate_base), "gst_pct_printed": fo(ln.gst_pct, f"lines[{k}].gst_pct"),
            "amount_printed": fo(ln.amount, f"lines[{k}].amount")} for k, ln in enumerate(doc.lines)],
        "tax_lines": [{"label": lab, "amount": fo(f, f"tax_lines[{k}]")} for k, (lab, f) in enumerate(doc.tax_lines)],
        "subtotal": fo(doc.subtotal, "subtotal"),
        "grand_total_printed": fo(doc.grand_total, "grand_total"),
        "grand_total_computed": _plain(d.computed),  # the ledger's figure: each line with its GST
        "read_gate": {"passed": not doc.gate_failures, "failed": list(doc.gate_failures), "passed_checks": passed},
        "second_reader": {"status": doc.second_reader, "disagreements": list(doc.disagreements)},
        "decision": {
            "billed": str(d.billed), "pay_now": str(d.pay_now), "hold": str(d.hold),
            "paid_before": str(d.paid_before), "status": d.status,
            "group": d.group, "reason": d.reason,
            "findings": [{"code": f.code, "amount": str(f.amount), "line_no": f.line_no,
                          "facts": {k: _plain(v) for k, v in f.facts.items()}} for f in d.findings],
            "owner_actions": [{k: _plain(v) for k, v in a.items()} for a in d.owner_actions]}}


# ---- payment run -----------------------------------------------------------------------------------------

def status_reason(d: Decision) -> tuple[str, str]:
    if is_credit_held(d):
        return "credit not yet taken", f"Credit not yet taken. {d.reason}"
    return STATUS_TEXT.get(d.status, d.status), d.reason


def _money(x: Decimal) -> str:
    return f"{r2(x):.2f}"


def write_payment_run(res, out_dir: Path) -> None:
    rows = []
    for d in res.decisions:
        status, reason = status_reason(d)
        rows.append([Path(d.source_file).name, d.supplier, d.number or "", d.billed, d.pay_now, d.hold, status, reason])
    t = res.totals
    head = ["document", "supplier", "number", "billed", "pay_now", "hold", "status", "reason"]
    note = "Totals leave out duplicate and paid-cash bills."
    earlier = t.get("paid_before") or Decimal(0)
    if earlier:
        note += f" {fmt_inr(earlier)} of the billed total was paid in earlier runs."
    with (out_dir / "payment_run.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(head)
        for r in rows:
            w.writerow(r[:3] + [_money(x) for x in r[3:6]] + r[6:])
        w.writerow(["TOTAL", "", "", _money(t["billed"]), _money(t["pay_now"]), _money(t["hold"]), "", note])
    cell = lambda s: str(s).replace("|", "/").replace("\n", " ")  # noqa: E731
    lines = ["# Payment run", "", "| " + " | ".join(h.capitalize().replace("_", " ") for h in head) + " |",
             "|" + "---|" * len(head)]
    for r in rows:
        lines.append("| " + " | ".join(cell(x) for x in r[:3] + [fmt_inr(x) for x in r[3:6]] + r[6:]) + " |")
    lines.append(f"| **Total** | | | **{fmt_inr(t['billed'])}** | **{fmt_inr(t['pay_now'])}** | "
                 f"**{fmt_inr(t['hold'])}** | | {note} |")
    paid = f"paid earlier {fmt_inr(earlier)} + " if earlier else ""
    lines += ["", f"Billed {fmt_inr(t['billed'])} = {paid}pay now {fmt_inr(t['pay_now'])} + hold {fmt_inr(t['hold'])}.", ""]
    (out_dir / "payment_run.md").write_text("\n".join(lines), encoding="utf-8")


# ---- review queue ----------------------------------------------------------------------------------------

REVIEW_HEAD = ["document", "supplier", "number", "kind", "field", "detail", "money_held", "bill_hold"]


def review_rows(docs: list[ExtractedDoc], decisions: list[Decision], unreadable=()) -> list[list]:
    rows = []
    for doc, d in zip(docs, decisions):
        base = [Path(d.source_file).name, d.supplier, d.number or ""]
        add = lambda kind, fld, detail, held: rows.append(  # noqa: E731
            base + [kind, fld, detail, "yes" if held else "no", _money(d.hold)])
        covered = set()
        for f in d.findings:
            if f.code == "NEEDS_PERSON":
                path = f.facts.get("field") or ""
                covered.add(path)
                held = f.facts.get("variant") != "note" and (d.hold != 0 or is_credit_held(d))
                if f.amount == 0 and f.facts.get("variant") in (None, ""):  # a note on a bill held or settled for another reason
                    f = Finding(f.code, f.amount, f.line_no, {**f.facts, "variant": "note"})
                add("NEEDS_PERSON", path, reason_for(f), held)
        for path in doc.disagreements:
            if path not in covered:
                covered.add(path)
                ev = _evidence_of(doc, path)
                add("reader_disagreement", path, f"The two reads differ{ev}; noted for review.", False)
        for f in d.findings:
            if f.code == "GSTIN_UNREADABLE":
                add("GSTIN_UNREADABLE", "supplier_gstin", reason_for(f), False)
            elif f.code == "TOTAL_UNDER":  # nothing held, but the owner should know the bill does not add up
                add("TOTAL_UNDER", "grand_total", reason_for(f), False)
        if doc.date_flag in ("year_inferred", "ambiguous"):
            add(doc.date_flag, "date", {
                "year_inferred": "The bill has no year; the year was taken from the order and delivery dates.",
                "ambiguous": "The date could be day/month or month/day; it is not guessed."}[doc.date_flag],
                doc.date_flag == "ambiguous" and d.hold != 0)
        for g in doc.gate_failures:
            if g.startswith("low_ocr_score:"):
                path = g.split(":", 1)[1]
                if path in covered:
                    continue
                fobj = field_at(doc, path)
                if fobj is not None and fobj.source == "model":  # the code is reused for the second reader's doubt
                    add("low_ocr_score", path, "Haiku was not sure of this value, and nothing confirms it.",
                        False)
                    continue
                ok = fobj is not None and "arithmetic" in fobj.validated_by
                add("low_ocr_score", path, "Scan score below the minimum, " + (
                    "but the arithmetic check confirms the value." if ok else "and the value is not confirmed."), False)
    for name, err in unreadable:
        rows.append([name, "", "", "FILE_NOT_READ", "", err, "no", "0.00"])
    return rows


def field_at(doc: ExtractedDoc, path: str):
    if m := re.match(r"lines\[(\d+)\]\.(\w+)$", path):
        k = int(m[1])
        return getattr(doc.lines[k], m[2], None) if k < len(doc.lines) else None
    if m := re.match(r"tax_lines\[(\d+)\]$", path):
        k = int(m[1])
        return doc.tax_lines[k][1] if k < len(doc.tax_lines) else None
    return getattr(doc, path, None) if re.fullmatch(r"\w+", path) else None


def _evidence_of(doc: ExtractedDoc, path: str) -> str:
    f = field_at(doc, path)
    e = split_evidence(f.evidence) if isinstance(f, Field) else None
    return f": local read '{e[0]}', Haiku '{e[2]}'" if e else ""


def write_review_queue(res, out_dir: Path) -> int:
    rows = review_rows(res.docs, res.decisions, res.unreadable)
    with (out_dir / "review_queue.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(REVIEW_HEAD)
        w.writerows(rows)
    return len(rows)


# ---- WhatsApp drafts -------------------------------------------------------------------------------------

def _to(d: Decision) -> str:
    ids = {a["id"] for a in d.owner_actions}
    return "store manager" if ids & {"confirm_value", "correct_value"} else "owner"


def whatsapp_messages(decisions: list[Decision]) -> list[tuple[str, str]]:
    out = []
    for d in decisions:
        if d.group == "needs_answer" and d.owner_actions:
            ctx = re.sub(r"\s*Your call:.*$", "", d.reason)
            opts = " · ".join(f"{i} {a['label']}" for i, a in enumerate(d.owner_actions, 1))
            out.append((_to(d), f"{short_name(d.supplier)} {d.number or Path(d.source_file).name}, {rs(d.billed)}: {ctx} "
                                f"Reply {opts}."))
    for d in decisions:  # supplier-fault holds: nothing to decide, only something to ask for
        fault = sum((f.amount for f in d.findings if f.code in NEVER_OWED and f.amount > 0), Decimal(0))
        if fault > 0 and d.status in ("part", "hold", "ask", "pay"):
            out.append(("owner", f"{short_name(d.supplier)} {d.number or Path(d.source_file).name}: no reply needed. "
                                 f"Ask {short_name(d.supplier)} for a credit note of {rs(fault)}."))
    return out


def write_whatsapp(res, out_dir: Path) -> None:
    msgs = whatsapp_messages(res.decisions)
    lines = ["# WhatsApp drafts", "", "Drafts only; nothing is sent. Answers go in approvals.json.", ""]
    for who in ("owner", "store manager"):
        mine = [m for w, m in msgs if w == who]
        if mine:
            lines += [f"## To the {who}", ""] + [f"> {m}\n" for m in mine]
    if not msgs:
        lines.append("No messages: nothing needs an answer.")
    (out_dir / "whatsapp_drafts.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---- all of it -------------------------------------------------------------------------------------------

def write_reports(res, out_dir: Path, master=None) -> None:
    out_dir = Path(out_dir)
    (out_dir / "json").mkdir(parents=True, exist_ok=True)
    for old in (out_dir / "json").glob("*.json"):  # a bill removed from the folder leaves no stale file
        old.unlink()
    stems = [Path(d.source_file).stem for d in res.decisions]
    for doc, d in zip(res.docs, res.decisions):
        stem = Path(d.source_file).stem
        name = stem if stems.count(stem) == 1 else Path(d.source_file).name
        (out_dir / "json" / f"{name}.json").write_text(
            json.dumps(doc_json(doc, d), indent=2, ensure_ascii=False), encoding="utf-8")
    write_payment_run(res, out_dir)
    res.review_count = write_review_queue(res, out_dir)
    write_whatsapp(res, out_dir)
