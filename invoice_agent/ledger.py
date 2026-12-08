"""Running ledger and checks: what to pay now and what to hold (spec §5.4)."""
import re
from collections import defaultdict
import copy
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from invoice_agent import config
from invoice_agent.duplicates import find_duplicates, paid_before, supplier_key
from invoice_agent.gstin import gstin_norm, gstin_valid
from invoice_agent.mapping import map_item, to_base
from invoice_agent.master import Item, Master, UnknownUnit, norm_text
from invoice_agent.models import Decision, ExtractedDoc, Field, Finding, Line
from invoice_agent.money import r2
from invoice_agent.reasons import OWNER_CALL, decision_reason, reason_for, rs, short_name

ZERO = Decimal(0)
RE_REJECT = re.compile(r"reject|broken|damaged", re.I)
KEY_FIELDS = {"supplier": "supplier name", "number": "bill number", "po_ref": "order number",
              "grand_total": "grand total", "date": "date", "against_invoice": "invoice it refers to",
              "lines.count": "number of lines", "totals": "subtotal and tax lines"}
LINE_FIELDS = ("qty", "rate", "amount")
LINE_NAMES = ("description", "qty", "unit", "rate", "gst_pct", "amount")  # fields a person can answer on a line
ARITH = "qty, rate and amount"  # a line whose three figures were read but do not multiply out
_WORDS = {"qty": "quantity", "gst_pct": "GST rate"}
# a low Haiku read of these names the item or converts the quantity: a person checks it before the line is paid
MODEL_LINE_FIELDS = ("description", "unit")  # not gst_pct: pay uses the item list's GST rate, which the brief says is correct


@dataclass
class _Line:
    ln: Line
    item: Item | None = None
    qty: Decimal | None = None  # base units
    rate: Decimal | None = None  # per base unit
    billed: Decimal | None = None  # printed amount plus GST at the printed (else master) rate
    correct: Decimal = ZERO
    findings: list[Finding] = field(default_factory=list)


def _sup(d: ExtractedDoc) -> str:
    return str(d.supplier.value or "")


def _is_credit(d: ExtractedDoc) -> bool:
    return d.doc_type.value == "credit_note"


def _date_key(d: ExtractedDoc):
    return (d.date.value is None, d.date.value or date.min, d.source_file)


def _in_base(qty: Decimal, unit: str, rate: Decimal, item: Item) -> tuple[Decimal, Decimal]:
    try:
        return to_base(qty, unit, rate, "", item)
    except UnknownUnit:
        return qty, rate


def _tolerance(master: Master, supplier: str, code: str) -> tuple[Decimal, Decimal]:
    best, rank = (ZERO, ZERO), -1
    for t in master.tolerances:
        s_ok, i_ok = t.supplier in ("*", supplier), t.item_code in ("*", code)
        r = (t.supplier != "*") * 2 + (t.item_code != "*")
        if s_ok and i_ok and r > rank:
            best, rank = (t.price_over_pct, t.qty_over_pct), r
    return best


def _cleared(f) -> bool:
    """A low OCR score on a field the arithmetic check (or a person) confirmed needs no person."""
    return bool({"arithmetic", "person"} & set(f.validated_by))


def _field_of(doc: ExtractedDoc, path: str):
    if m := re.match(r"lines\[(\d+)\]\.(\w+)$", path):
        k = int(m[1])
        return getattr(doc.lines[k], m[2], None) if k < len(doc.lines) else None
    return getattr(doc, path, None)


def _key_person(doc: ExtractedDoc) -> list[str]:
    """Key fields a person must check: missing, unreadable, or disputed by the second reader."""
    out = []
    for g in doc.gate_failures:
        if g.startswith("missing:"):
            out.append(g.split(":", 1)[1])
        elif g.startswith("low_ocr_score:"):
            path = g.split(":", 1)[1]
            f = _field_of(doc, path)
            if path in KEY_FIELDS and f is not None and not _cleared(f):
                out.append(path)
        elif _totals_failure(g):
            out.append("totals")
    out += [p for p in doc.disagreements if p in KEY_FIELDS]
    if doc.date_flag == "ambiguous":
        out.append("date")
    if doc.grand_total.value is None:
        out.append("grand_total")
    if doc.supplier.value in (None, ""):
        out.append("supplier")
    return list(dict.fromkeys(out))


def _line_person(doc: ExtractedDoc, ln: Line) -> list[str]:
    k = ln.no - 1
    out = [p.split(".", 1)[1] for p in doc.disagreements if p.startswith(f"lines[{k}].")]
    for g in doc.gate_failures:
        if g.startswith(f"line:{ln.no}:"):
            out += [n for n in LINE_FIELDS if getattr(ln, n).value is None] or [ARITH]
        elif g.startswith(f"low_ocr_score:lines[{k}]."):
            n = g.rsplit(".", 1)[1]
            f = getattr(ln, n, None)
            if f is not None and not _cleared(f) and (
                    n in LINE_FIELDS or (n in MODEL_LINE_FIELDS and f.source == "model")):
                out.append(n)
    out += [n for n in LINE_FIELDS if getattr(ln, n).value is None]
    return list(dict.fromkeys(out))


def _totals_failure(g: str) -> bool:
    return g == "subtotal" or g.startswith("tax:")


def _line_path(doc: ExtractedDoc, ln: Line) -> str:
    """The question a held line asks: one field, or "lines[k]" when its three figures do not multiply out."""
    person = _line_person(doc, ln)
    if not person:
        return ""
    k = ln.no - 1
    if person[0] == ARITH:
        return f"lines[{k}]"
    return f"lines[{k}].{person[0]}" if person[0] in LINE_NAMES else ""


def _person_finding(doc: ExtractedDoc, what: str, path: str, amount: Decimal, variant: str = "",
                    line_no: int | None = None) -> Finding:
    f = _field_of(doc, path) if path else None
    ev = f" (read as '{f.value}')" if f is not None and f.value not in (None, "") else ""
    return Finding("NEEDS_PERSON", amount, line_no, {"variant": variant, "what": what, "evidence": ev, "field": path})


def _person_actions(doc: ExtractedDoc, f: Finding) -> list[dict]:
    return person_answers(doc, f.facts.get("field", ""), f.facts.get("what", ""))


def person_answers(doc: ExtractedDoc, path: str, what: str = "") -> list[dict]:
    """The answers offered for one field question. Each one changes the bill when given (apply_corrections);
    answers sharing a "question" settle the same question, so one of them is enough."""
    if path == "lines.count":  # the only answer is to accept the line list in use: Haiku's when it read any
        haiku = any(ln.qty.source == "model" or ln.description.source == "model" for ln in doc.lines)
        label = f"Accept the second reader's {len(doc.lines)} lines" if haiku else "Accept the lines as read"
        return [{"id": "confirm_value", "label": label, "field": path}]
    if path == "totals":
        return [{"id": "confirm_value", "label": "The subtotal and tax lines are right as read", "field": path,
                 "question": path},
                {"id": "correct_value", "label": "Correct the grand total", "field": "grand_total", "question": path}]
    if m := re.fullmatch(r"lines\[(\d+)\]", path):
        no = int(m[1]) + 1
        return [{"id": "confirm_value", "label": f"The figures on line {no} are right as read", "field": path,
                 "question": path}] + [
                {"id": "correct_value", "label": f"Correct the {_WORDS.get(n, n)} on line {no}", "field": f"{path}.{n}",
                 "question": path} for n in LINE_FIELDS]
    if not path:
        return []
    fv = _field_of(doc, path)
    if fv is None or fv.value in (None, ""):  # nothing was read, so there is nothing to confirm
        return [{"id": "correct_value", "label": "Correct it", "field": path}]
    return [{"id": "confirm_value", "label": f"Confirm {what or KEY_FIELDS.get(path, path)} {fv.value}", "field": path},
            {"id": "correct_value", "label": "Correct it", "field": path}]


def _off_po_grns(master: Master, supplier: str, code: str | None, desc: str):
    words = [w for w in norm_text(desc).split() if len(w) >= 4]
    return [g for g in master.grn_rows
            if g.po_id is None and g.qty > 0 and supplier_key(g.supplier) == supplier_key(supplier)
            and ((code and g.item_code == code) or any(w in norm_text(g.remarks).split() for w in words))]


class _Ledger:
    def __init__(self, master: Master):
        self.m = master
        self.billed_so_far: dict[tuple, Decimal] = defaultdict(Decimal)
        self.billed_on: dict[tuple, list[str]] = defaultdict(list)

    def po_lines(self, po: str, code: str):
        return [p for p in self.m.po_lines if p.po_id == po and p.item_code == code]

    def grns(self, supplier: str, po: str, code: str):
        return [g for g in self.m.grn_rows if g.po_id == po and g.item_code == code
                and supplier_key(g.supplier) == supplier_key(supplier) and g.qty > 0]

    def check(self, doc: ExtractedDoc, supplier: str, po: str, x: _Line) -> None:
        """Line findings for a mapped line on a known PO; sets x.correct."""
        it, ln = x.item, x.ln
        pls = self.po_lines(po, it.code)
        if not pls:
            grns = _off_po_grns(self.m, supplier, it.code, ln.description.value or "")
            self._not_on_po(x, grns)
            return
        conv = [_in_base(p.qty, p.unit, p.rate, it) for p in pls]
        ordered, agreed = sum((q for q, _ in conv), ZERO), conv[-1][1]
        grns = self.grns(supplier, po, it.code)
        received = sum((_in_base(g.qty, g.unit, ZERO, it)[0] for g in grns), ZERO)
        key = (supplier_key(supplier), po, it.code)
        so_far = self.billed_so_far[key]
        price_tol, qty_tol = _tolerance(self.m, supplier, it.code)
        avail_recv = received - so_far
        avail_ord = ordered * (1 + qty_tol / 100) - so_far
        qty, rate = x.qty, x.rate
        took = max(ZERO, min(qty, avail_recv))  # received part of what is billed
        q_ok = max(ZERO, min(took, avail_ord))
        r_ok = min(rate, agreed * (1 + price_tol / 100))
        earlier = list(self.billed_on[key])
        self.billed_so_far[key] += qty
        self.billed_on[key].append(str(doc.number.value or Path(doc.source_file).name))
        gm = it.gst_pct
        gp = ln.gst_pct.value if ln.gst_pct.value is not None else gm
        unit = it.base_unit
        name = it.name.lower()
        short = qty - took
        if short > 0:
            amt = r2(short * rate * (1 + gp / 100))
            rej = next((g for g in grns if RE_REJECT.search(g.remarks)), None)
            if rej:
                word = RE_REJECT.search(rej.remarks)[0].lower()
                how = "rejected" if word.startswith("reject") else f"{word} and rejected"
                x.findings.append(Finding("QTY_REJECTED", amt, ln.no, {"short": short, "item": name, "how": how,
                                                                       "grn": rej.grn_id}))
            else:
                verb = "weighed" if any("weigh" in g.remarks.lower() for g in grns) else "received"
                facts = {"item": name, "qty": qty, "unit": unit, "received": received, "verb": verb}
                if so_far > 0:
                    facts |= {"variant": "earlier", "already": so_far, "earlier": _names(earlier)}
                x.findings.append(Finding("QTY_SHORT", amt, ln.no, facts))
        over = took - q_ok
        if over > 0:
            x.findings.append(Finding("OVER_ORDER", r2(over * rate * (1 + gp / 100)), ln.no,
                                      {"item": name, "extra": over, "unit": unit, "po": po}))
        if rate > r_ok and q_ok > 0:
            x.findings.append(Finding("RATE_ABOVE_PO", r2(q_ok * (rate - r_ok) * (1 + gp / 100)), ln.no,
                                      {"item": name, "rate_rs": rate, "agreed_rs": agreed, "unit": unit}))
        if gp > gm and q_ok > 0:
            x.findings.append(Finding("GST_WRONG", r2(q_ok * r_ok * (gp - gm) / 100), ln.no,
                                      {"item": name, "printed_gst": gp, "master_gst": gm}))
        elif gp < gm and q_ok > 0:  # under-charged: the correct amount is higher, nothing to hold
            x.findings.append(Finding("GST_WRONG", ZERO, ln.no,
                                      {"variant": "under", "item": name, "printed_gst": gp, "master_gst": gm}))
        x.correct = r2(q_ok * r_ok * (1 + gm / 100))

    @staticmethod
    def _not_on_po(x: _Line, grns) -> None:
        ln = x.ln
        name = x.item.name.lower() if x.item else _bare(ln.description.value)
        facts = {"item": name, "qty": ln.qty.value, "unit": ln.unit.value}
        if grns:
            g = grns[0]
            facts |= {"grn": g.grn_id, "who": "the chef" if "chef" in g.remarks.lower() else "the store"}
        else:
            facts["variant"] = "no_grn"
        x.findings.append(Finding("NOT_ON_PO", x.billed or ZERO, ln.no, facts))


def _billed_line(ln: Line, gm: Decimal | None) -> Decimal | None:
    if ln.amount.value is None:
        return None
    g = ln.gst_pct.value if ln.gst_pct.value is not None else (gm or ZERO)
    return r2(ln.amount.value * (1 + g / 100))


def _prepare(doc: ExtractedDoc, master: Master) -> list[_Line]:
    """Maps every line and converts it to base units; never raises."""
    out = []
    sup = _sup(doc)
    for ln in doc.lines:
        desc = ln.description.value or ""
        code, conf, method = map_item(desc, sup, ln.qty.value, ln.unit.value, ln.rate.value, master,
                                      po=doc.po_ref.value) if desc else (None, 0.0, "unmapped")
        ln.item_code, ln.map_confidence, ln.map_method = code, conf, method
        x = _Line(ln, master.items.get(code) if code else None)
        x.billed = _billed_line(ln, x.item.gst_pct if x.item else None)
        if x.item and ln.qty.value is not None and ln.rate.value is not None:
            try:
                x.qty, x.rate = to_base(ln.qty.value, ln.unit.value or "", ln.rate.value, desc, x.item)
                ln.qty_base, ln.rate_base = x.qty, x.rate
            except UnknownUnit:
                pass
        out.append(x)
    return out


def prepare_lines(doc: ExtractedDoc, master: Master) -> None:
    """Fills item_code, map_method, map_confidence and the base-unit quantities on the doc's lines (idempotent)."""
    _prepare(doc, master)


def _static_line_findings(doc: ExtractedDoc, x: _Line, master: Master, as_note: bool) -> bool:
    """Findings a line gets without the ledger. Returns True when the line is held (or noted) by them."""
    ln = x.ln
    amt = ZERO if as_note else (x.billed or ZERO)
    person = _line_person(doc, ln)
    if person:
        what = f"{_names([_WORDS.get(p, p) for p in person])} on line {ln.no}"
        x.findings.append(_person_finding(doc, what, _line_path(doc, ln), amt, "note" if as_note else "line", ln.no))
        return True
    desc = ln.description.value or ""
    if x.item is None:
        grns = _off_po_grns(master, _sup(doc), None, desc)
        if grns and not as_note:
            _Ledger._not_on_po(x, grns)
        else:
            x.findings.append(Finding("UNMAPPED_ITEM", amt, ln.no, {"desc": desc}))
        if ln.gst_pct.value is None:
            x.findings.append(Finding("UNKNOWN_GST", ZERO, ln.no, {"desc": desc}))
        return True
    if x.qty is None:
        x.findings.append(Finding("UNKNOWN_UNIT", amt, ln.no, {"desc": desc, "unit": ln.unit.value}))
        return True
    return False


def _as_kind(doc: ExtractedDoc) -> str:
    name = Path(doc.source_file).name
    if doc.doc_kind == "photo":
        return "a WhatsApp photo" if "-WA" in name.upper() else "a photo"
    return {"scan": "a scan", "pdf": "a PDF", "handwritten": "a handwritten copy"}.get(doc.doc_kind, "another copy")


def _gstin_checks(docs: list[ExtractedDoc], skip: set[str], master: Master) -> dict[int, list[Finding]]:
    """GSTIN_UNREADABLE notes and SUPPLIER_GSTIN_MISMATCH, first passing GSTIN per supplier is the known one."""
    out: dict[int, list[Finding]] = defaultdict(list)
    known: dict[str, str] = {}
    mode = config.GSTIN_MODE
    for d in sorted(docs, key=_date_key):
        g = d.supplier_gstin.value
        if not g or d.file_sha256 in skip:
            continue
        raw = "".join(str(g).split()).upper()
        if not gstin_valid(raw, mode):
            out[id(d)].append(Finding("GSTIN_UNREADABLE", ZERO, None, {"gstin": raw, "mode": mode}))
            continue
        k = supplier_key(_sup(d))
        if k not in known:
            known[k] = gstin_norm(raw)
        elif known[k] != gstin_norm(raw):
            out[id(d)].append(Finding("SUPPLIER_GSTIN_MISMATCH", ZERO, None,
                                      {"short_name": short_name(_sup(d)), "gstin": raw}))
    return out


def _group(status: str, pay: Decimal, hold: Decimal, pending: bool) -> str:
    if pending:
        return "needs_answer"
    if pay > 0 and hold > 0:
        return "part"
    if pay > 0 and hold == 0:
        return "full"
    return "nothing"


RELEASE = ("pay_billed", "pay_last_agreed", "approve_line")  # answers that move held rupees to pay
MONEY_FIELDS = ("grand_total", "subtotal", "qty", "rate", "amount", "gst_pct")


def _entries(approvals: dict, sha: str) -> list[dict]:
    e = (approvals or {}).get(sha)
    return e if isinstance(e, list) else []


def _entry_path(e: dict) -> str | None:
    f = e.get("field")
    if f and not f.startswith("lines[") and e.get("line_no"):
        return f"lines[{e['line_no'] - 1}].{f}"
    return f or None


def _latest(entries: list[dict]) -> list[dict]:
    """The last answer per (line, field): a later answer replaces an earlier one."""
    last: dict[tuple, dict] = {}
    for e in entries:
        last[(e.get("line_no"), _entry_path(e))] = e
    return list(last.values())


def _matches(e: dict, a: dict) -> bool:
    return (e.get("action_id") == a["id"] and a.get("line_no") in (None, e.get("line_no"))
            and (not a.get("field") or _entry_path(e) in (None, a["field"])))


def _usable(actions: list[dict], entries: list[dict]) -> list[dict]:
    """Only answers to an offered action count; pay_last_agreed needs an amount."""
    return [e for e in entries if any(_matches(e, a) for a in actions)
            and not (e.get("action_id") == "pay_last_agreed" and e.get("amount") is None)]


def _pending(actions: list[dict], entries: list[dict]) -> bool:
    """Pending until each question (a line or a field, else the bill) has one of its answers."""
    entries = _usable(actions, entries)
    asked: dict[tuple, bool] = {}
    for a in actions:
        k = a.get("question") or (a.get("line_no"), a.get("field") or None)
        asked[k] = asked.get(k, False) or any(_matches(e, a) for e in entries)
    return not all(asked.values())


def parse_field(path: str, text, old):
    name = path.rsplit(".", 1)[-1]
    if text is None:
        return old
    if isinstance(old, Decimal) or (old is None and name in MONEY_FIELDS):
        return Decimal(str(text).replace(",", "").strip())
    if isinstance(old, date) or (old is None and name == "date"):
        return date.fromisoformat(str(text).strip())
    return str(text).strip()


def _offered(doc: ExtractedDoc, master: Master) -> dict[str, set[str]]:
    """{field path: answer ids} the bill offers a person (the same answers _person_actions builds)."""
    acts = [a for p in _key_person(doc) if p in KEY_FIELDS for a in person_answers(doc, p)]
    acts += [a for ln in doc.lines for a in person_answers(doc, _line_path(doc, ln))]
    po = doc.po_ref.value
    if po and not _is_credit(doc):
        pls = [x for x in master.po_lines if x.po_id == po]
        if not pls or supplier_key(pls[0].supplier) != supplier_key(_sup(doc)):
            acts += person_answers(doc, "po_ref")
    if _is_credit(doc) and (doc.grand_total.value is None or doc.grand_total.value >= 0):
        acts += person_answers(doc, "grand_total")
    out: dict[str, set[str]] = {}
    for a in acts:
        out.setdefault(a["field"], set()).add(a["id"])
    return out


def offered_fields(doc: ExtractedDoc, master: Master) -> set[str]:
    """Fields the bill asks a person to confirm or correct (the ones _person_actions would offer)."""
    return set(_offered(doc, master))


def confirm_snapshot(doc: ExtractedDoc, path: str) -> str | None:
    """The value a "confirm" answer is about, as shown to the person; it is stored with the answer, so the next
    run applies what the person saw and not whatever the bill holds then. None for "totals"."""
    if path == "lines.count":
        return str(len(doc.lines))
    if m := re.fullmatch(r"lines\[(\d+)\]", path):
        k = int(m[1])
        return ";".join(str(getattr(doc.lines[k], n).value) for n in LINE_FIELDS) if k < len(doc.lines) else None
    f = _field_of(doc, path) if path != "totals" else None
    return None if f is None or f.value in (None, "") else (
        f.value.isoformat() if isinstance(f.value, date) else str(f.value))


def _person_field(value) -> Field:
    return Field(value, "person", validated_by=["person"])


def apply_corrections(doc: ExtractedDoc, approvals: dict, master: Master) -> ExtractedDoc:
    """A copy of the doc with the person's corrections in place (source "person"); the caller's doc is never touched.
    Only an answer the bill actually offered counts. Without corrections the same doc comes back."""
    es = [e for e in _latest(_entries(approvals, doc.file_sha256))
          if e.get("action_id") in ("correct_value", "confirm_value") and _entry_path(e)]
    offered = _offered(doc, master) if es else {}
    fixes = [e for e in es if e["action_id"] in offered.get(_entry_path(e), ())]
    if not fixes:
        return doc
    d = copy.deepcopy(doc)
    touched: set[int] = set()  # lines a person answered for
    for e in fixes:
        path = _entry_path(e)
        seen = e.get("value") if e["action_id"] == "confirm_value" else None
        if path == "lines.count" or re.fullmatch(r"lines\[(\d+)\]", path):
            if seen is not None and seen != confirm_snapshot(d, path):
                continue  # the person confirmed other figures: this read is still unchecked
        if path == "lines.count":
            d.disagreements = [p for p in d.disagreements if p != path]
            continue
        if path == "totals" or (path == "grand_total" and "totals" in offered):
            # the person checked the subtotal and tax lines (or typed the true total): the bill follows its lines
            d.gate_failures = [g for g in d.gate_failures if not _totals_failure(g)]
            if path == "totals":
                continue
        if m := re.fullmatch(r"lines\[(\d+)\]", path):  # the printed figures are right as read
            k = int(m[1])
            ln = d.lines[k]
            for n in LINE_FIELDS:
                setattr(ln, n, _person_field(getattr(ln, n).value))
            if ln.qty.value:  # checked on its printed amount: the rate is what the amount says
                ln.rate = Field(r2(ln.amount.value / ln.qty.value), "person",
                                f"amount {ln.amount.value} / quantity {ln.qty.value}; rate printed as {ln.rate.value}",
                                ["person"])
            done = {f"lines[{k}].{n}" for n in LINE_FIELDS}
            d.gate_failures = [g for g in d.gate_failures if g.split(":", 1)[-1] not in done]
            d.disagreements = [p for p in d.disagreements if p not in done]
            touched.add(k)
            continue
        old = _field_of(d, path)
        if old is None:
            continue
        try:
            if e["action_id"] == "correct_value":
                value = parse_field(path, e.get("value"), old.value)
            else:  # a confirm applies the value the person saw (stored with it), else the value read now
                value = old.value if seen is None else parse_field(path, seen, old.value)
        except (ArithmeticError, ValueError):
            continue
        if value is None:
            continue
        if m := re.match(r"lines\[(\d+)\]\.(\w+)$", path):
            setattr(d.lines[int(m[1])], m[2], _person_field(value))
            touched.add(int(m[1]))
        else:
            setattr(d, path, _person_field(value))
        d.gate_failures = [g for g in d.gate_failures if not (
            g.split(":", 1)[0] in ("missing", "low_ocr_score") and g.split(":", 1)[-1] == path)]
        d.disagreements = [p for p in d.disagreements if p != path]
        if path == "date" and d.date_flag == "ambiguous":
            d.date_flag = ""
    for ln in d.lines:  # a line a person answered for is cleared once all three figures are present
        if ln.no - 1 in touched and all(getattr(ln, n).value is not None for n in LINE_FIELDS):
            d.gate_failures = [g for g in d.gate_failures if not g.startswith(f"line:{ln.no}:")]
    return d


def decide(docs: list[ExtractedDoc], master: Master, register: list[dict], approvals: dict) -> list[Decision]:
    docs = [apply_corrections(d, approvals, master) for d in docs]
    dups = find_duplicates(docs, register)
    paid = paid_before(docs, register)
    by_name = {Path(d.source_file).name: d for d in docs}
    skip = {sha for sha, (kind, _) in dups.items() if kind == "duplicate"}
    gst = _gstin_checks(docs, skip, master)
    ledger = _Ledger(master)
    out: dict[int, Decision] = {}
    invoices = sorted((d for d in docs if not _is_credit(d)), key=_date_key)
    credits = sorted((d for d in docs if _is_credit(d)), key=_date_key)
    for d in invoices + credits:
        dec = _decide_one(d, master, ledger, dups, by_name, gst.get(id(d), []), approvals, out)
        if d.file_sha256 in paid and dec.status not in ("duplicate", "paid"):
            dec = _paid_earlier(d, dec, *paid[d.file_sha256])
        dec.computed = _computed(_prepare(d, master))
        out[id(d)] = dec
    return [out[id(d)] for d in docs]


def _computed(lines: list[_Line]) -> Decimal | None:
    """The bill's lines with GST at the printed (else the item list's) rate; None when a line amount is unread."""
    billed = [x.billed for x in lines]
    return None if not lines or None in billed else sum(billed, ZERO)


def _paid_earlier(doc: ExtractedDoc, dec: Decision, paid: Decimal, dates: list[str]) -> Decision:
    """A bill in the paid register keeps its hold open: this run pays only what it earns over what was paid.
    A credit already taken, or a bill paid in full with nothing held or asked, is not counted again."""
    on = _names(dates)
    pending = dec.group == "needs_answer"
    if _is_credit(doc) or (dec.pay_now <= paid and dec.hold == 0 and not pending):
        f = Finding("DUPLICATE", ZERO, None, {"variant": "credit_taken" if _is_credit(doc) else "paid_earlier",
                                              "paid_on": on})
        return Decision(dec.source_file, dec.file_sha256, dec.supplier, dec.number, dec.billed, ZERO, ZERO,
                        "duplicate", "nothing", [f], reason_for(f), [], r2(paid))
    pay = r2(max(ZERO, dec.pay_now - paid))
    if pay > 0:
        status = "part" if dec.hold > 0 else "pay"
    else:
        status = dec.status if dec.status in ("ask", "hold") else "hold"
    held = f"; {rs(dec.hold)} still held" if dec.hold else ""
    dec.pay_now, dec.status, dec.paid_before = pay, status, r2(paid)
    dec.group = _group(status, pay, dec.hold, pending)
    dec.reason = f"{rs(paid)} paid on {on}{held}. {dec.reason}"
    return dec


def _decision(doc, billed, pay, hold, status, findings, actions, approvals, matched="", correct=None) -> Decision:
    pending = bool(actions) and _pending(actions, _entries(approvals, doc.file_sha256))
    billed, pay, hold = r2(billed), r2(pay), r2(hold)
    d = Decision(doc.source_file, doc.file_sha256, _sup(doc), doc.number.value, billed, pay, hold, status,
                 _group(status, pay, hold, pending), findings, "", actions)
    d.reason = decision_reason(d, matched, correct)
    return d


def _decide_one(doc, master, ledger, dups, by_name, gst_findings, approvals, done) -> Decision:
    sup = _sup(doc)
    lines = _prepare(doc, master)
    printed = doc.grand_total.value
    computed = _computed(lines)
    billed = printed if printed is not None else (computed if computed is not None else ZERO)
    findings: list[Finding] = []

    # 1. duplicate in this run (a bill paid in an earlier run runs the checks; decide() takes off what was paid)
    dup = dups.get(doc.file_sha256)
    if dup and dup[0] == "duplicate":
        o = by_name.get(dup[1])
        label = f"{o.number.value} ({dup[1]})" if o is not None and o.number.value else dup[1]
        f = Finding("DUPLICATE", ZERO, None, {"other": label, "as_kind": _as_kind(doc)})
        return _decision(doc, billed, ZERO, ZERO, "duplicate", [f], [], approvals)

    # whole-bill findings, in rule order
    whole: list[Finding] = []
    for path in _key_person(doc):
        whole.append(_person_finding(doc, KEY_FIELDS.get(path, path), path if path in KEY_FIELDS else "", billed))
    if dup and dup[0] == "suspected":
        o = by_name.get(dup[1])
        whole.append(Finding("SUSPECTED_DUPLICATE", billed, None,
                             {"other": f"{o.number.value} ({dup[1]})" if o is not None and o.number.value else dup[1]}))
    whole += [f for f in gst_findings if f.code == "SUPPLIER_GSTIN_MISMATCH"]
    known_sup = any(supplier_key(s) == supplier_key(sup) for s in master.suppliers)
    po = doc.po_ref.value
    po_lines = [p for p in master.po_lines if p.po_id == po] if po else []
    actions: list[dict] = []
    if not _is_credit(doc):
        if not po:
            whole.append(_no_po(doc, lines, master, billed, actions))
        elif not po_lines:
            whole.append(Finding("UNKNOWN_PO", billed, None, {"po": po}))
        elif supplier_key(po_lines[0].supplier) != supplier_key(sup):
            whole.append(Finding("PO_SUPPLIER_MISMATCH", billed, None, {"po": po, "po_supplier": po_lines[0].supplier}))
    notes = [f for f in gst_findings if f.code != "SUPPLIER_GSTIN_MISMATCH"]
    if sup and not known_sup:
        notes.insert(0, Finding("NEW_SUPPLIER", ZERO, None, {"supplier": sup}))

    if not doc.paid_marker and not _is_credit(doc):
        said = _bill_answer(doc, approvals, whole)
        if said == "same_bill":
            o = by_name.get(dup[1])
            label = f"{o.number.value} ({dup[1]})" if o is not None and o.number.value else dup[1]
            f = Finding("DUPLICATE", ZERO, None, {"other": label, "as_kind": _as_kind(doc)})
            return _decision(doc, billed, ZERO, ZERO, "duplicate", [f], [], approvals)
        if said:  # different_bill / confirm_supplier: that hold is lifted and the normal checks run
            whole.pop(0)

    # 2. the bill itself says paid
    if doc.paid_marker:
        for f in whole:
            f.amount = ZERO
        for x in lines:
            _static_line_findings(doc, x, master, as_note=True)
        line_notes = [f for x in lines for f in x.findings]
        paid = Finding("ALREADY_PAID", ZERO, None, {"how": "in cash"})  # the parser's paid marker is "paid (in) cash"
        no_po = next((f for f in whole if f.code == "NO_PO"), None)
        if no_po is not None:
            no_po.facts["variant"] = "note"
        return _decision(doc, billed, ZERO, ZERO, "paid", [paid] + whole + notes + line_notes,
                         [{"id": "confirm_paid", "label": "Confirm it was paid in cash"}], approvals)

    if _is_credit(doc):
        return _credit(doc, lines, master, billed, whole, notes, done, approvals)

    # 3 and 4. whole-bill holds: the first one decides, the rest are notes
    if whole:
        first = whole[0]
        for f in whole[1:]:
            f.amount = ZERO
        if first.code == "NEEDS_PERSON":
            actions = _person_actions(doc, first)
        elif first.code == "SUSPECTED_DUPLICATE":
            actions = [{"id": "same_bill", "label": "Same bill, skip it"},
                       {"id": "different_bill", "label": "Different bill, check it"}]
        elif first.code == "SUPPLIER_GSTIN_MISMATCH":
            actions = [{"id": "confirm_supplier", "label": f"It is really {short_name(sup)}"},
                       {"id": "keep_holding", "label": "Keep holding"}]
        elif first.code in ("UNKNOWN_PO", "PO_SUPPLIER_MISMATCH"):
            actions = _person_actions(doc, Finding(first.code, ZERO, None, {"what": "order number", "field": "po_ref"}))
        for x in lines:
            _static_line_findings(doc, x, master, as_note=True)
        pay, hold = ZERO, billed
        pay, hold = _apply_approval(doc, approvals, [first], pay, hold, actions)
        fs = whole + notes + [f for x in lines for f in x.findings]
        status = "part" if pay > 0 and hold > 0 else ("pay" if hold == 0 else ("ask" if actions else "hold"))
        return _decision(doc, billed, pay, hold, status, fs, actions, approvals, _mapped(lines))

    # 5. line findings, each holding its own rupees
    clean: list[_Line] = []
    for x in lines:
        if _static_line_findings(doc, x, master, as_note=False):
            continue
        ledger.check(doc, sup, po, x)
        if not x.findings:
            clean.append(x)
    line_fs = [f for x in lines for f in x.findings]
    for f in line_fs:
        if f.code in ("NOT_ON_PO", "OVER_ORDER", "UNMAPPED_ITEM", "UNKNOWN_UNIT"):
            what = f.facts.get("item") or f.facts.get("desc") or f"line {f.line_no}"
            actions += [{"id": "approve_line", "label": f"Approve {what} {rs(f.amount)}", "amount": f.amount,
                         "line_no": f.line_no},
                        {"id": "reject_line", "label": f"Reject {what}", "line_no": f.line_no}]
        elif f.code == "NEEDS_PERSON":
            actions += _person_actions(doc, f)
    correct = sum((x.correct for x in lines), ZERO)
    total_fs = []
    if printed is not None and computed is not None:
        if printed - computed > config.TOTAL_TOLERANCE:
            total_fs.append(Finding("TOTAL_OVER", printed - computed, None,
                                    {"printed_rs": printed, "computed_rs": computed}))
        elif computed - printed > config.TOTAL_TOLERANCE:
            total_fs.append(Finding("TOTAL_UNDER", ZERO, None, {"printed_rs": printed, "computed_rs": computed,
                                                                "gap_rs": max(correct - printed, ZERO),
                                                                "variant": "" if correct > printed else "no_gap",
                                                                "short_name": short_name(sup)}))
    pay = min(correct, billed)
    hold = billed - pay
    # a held line whose own amount could not be read holds what is left of the hold
    unknown = [f for f in line_fs if f.code == "NEEDS_PERSON" and f.amount == 0]
    if len(unknown) == 1:
        rest = hold - sum((f.amount for f in line_fs if f.amount > 0), ZERO)
        if rest > 0:
            unknown[0].amount = rest
    for f in unknown:
        if f.amount == 0:
            f.facts["variant"] = "line_noamt"

    owner = [f for f in line_fs if f.code in OWNER_CALL]
    pay, hold = _apply_approval(doc, approvals, owner, pay, hold, actions)
    status = "part" if pay > 0 and hold > 0 else ("pay" if hold == 0 else "hold")
    return _decision(doc, billed, pay, hold, status, line_fs + total_fs + notes, actions, approvals,
                     _matched(lines, clean, line_fs, po, master, sup), correct)


def _bill_answer(doc, approvals, whole) -> str | None:
    """The owner's latest answer to the first whole-bill hold, when that hold is one they were offered."""
    first = whole[0].code if whole else ""
    ids = {"SUSPECTED_DUPLICATE": ("same_bill", "different_bill"),
           "SUPPLIER_GSTIN_MISMATCH": ("confirm_supplier", "keep_holding")}.get(first, ())
    got = [e["action_id"] for e in _entries(approvals, doc.file_sha256) if e.get("action_id") in ids]
    return got[-1] if got and got[-1] != "keep_holding" else None


def _apply_approval(doc, approvals, owner_fs, pay, hold, actions):
    """Moves approved rupees from hold to pay, never more than the rupees that wait for the owner's OK
    (never-owed rupees stay held). Notes what was said on the finding, for the reason."""
    owner = [f for f in owner_fs if f.code in OWNER_CALL]
    whole = sum((f.amount for f in owner), ZERO)
    move = not_owed = ZERO
    for e in _latest(_usable(actions, _entries(approvals, doc.file_sha256))):
        aid = e.get("action_id")
        off = next(a for a in actions if _matches(e, a))
        ln = off.get("line_no")
        mine = [f for f in owner if ln is None or f.line_no == ln]
        cap = sum((f.amount for f in mine), ZERO)
        if aid in RELEASE and mine:
            want = e.get("amount")
            want = off.get("amount") if want is None else want
            if off.get("amount") is not None:
                want = min(want, off["amount"])
            got = max(ZERO, min(want, cap))
            move += got
            if aid == "pay_last_agreed" and got < cap:
                not_owed += cap - got
        elif aid == "reject_line" and mine:
            mine[0].facts["said"] = f"You rejected the {mine[0].facts.get('item') or 'line'}; its {rs(cap)} stays held."
        elif aid == "keep_holding" and owner_fs:
            (owner[0] if owner else owner_fs[0]).facts["said"] = "You chose to keep holding it."
    move = max(ZERO, min(move, whole, hold))
    if owner and move > 0:
        owner[0].facts["approved_rs"] = move
        if not_owed > 0:
            owner[0].facts["not_owed_rs"] = not_owed
    return pay + move, hold - move


def _no_po(doc, lines, master, billed, actions) -> Finding:
    sup = _sup(doc)
    grns = list(dict.fromkeys(g.grn_id for x in lines
                              for g in _off_po_grns(master, sup, x.item.code if x.item else None,
                                                    x.ln.description.value or "")))
    facts = {"grns": grns, "delivery": "", "price": ""}
    if not grns:
        facts["delivery"] = ", and no delivery of it is recorded"
    last_total, last_rate = ZERO, {}
    for x in lines:
        pls = sorted((p for p in master.po_lines if x.item and p.item_code == x.item.code
                      and supplier_key(p.supplier) == supplier_key(sup)), key=lambda p: p.po_date)
        if not pls or x.qty is None:
            last_total = None
            break
        q, last = _in_base(pls[-1].qty, pls[-1].unit, pls[-1].rate, x.item)
        last_total += r2(x.qty * last * (1 + x.item.gst_pct / 100))
        last_rate[id(x)] = last
    if len(lines) == 1 and lines[0].qty is not None and lines[0].item is not None:
        x = lines[0]
        unit = x.item.base_unit
        if grns:
            facts["delivery"] = f", but {x.qty.normalize():f} {unit} arrived ({', '.join(grns)})"
        if last_total is not None:
            facts["price"] = f" Billed {rs(x.rate)}/{unit}; your last agreed price is {rs(last_rate[id(x)])}/{unit}."
    elif grns:
        facts["delivery"] = f", but the goods arrived ({', '.join(grns)})"
    choices = [f"pay {rs(billed)}"]
    actions.append({"id": "pay_billed", "label": f"Pay {rs(billed)}", "amount": billed})
    if last_total is not None:
        choices.append(f"pay {rs(last_total)}")
        actions.append({"id": "pay_last_agreed", "label": f"Pay {rs(last_total)}", "amount": last_total})
    actions.append({"id": "keep_holding", "label": "Keep holding"})
    facts["choices"] = ", ".join(choices) + ", or keep holding"
    return Finding("NO_PO", billed, None, facts)


def _credit(doc, lines, master, billed, whole, notes, done, approvals) -> Decision:
    sup = _sup(doc)
    against = doc.against_invoice.value or "an earlier bill"
    if doc.grand_total.value is None or doc.grand_total.value >= 0:
        # not applied: the whole figure as read (or as computed) waits for a person
        f = _person_finding(doc, "grand total of this credit note", "grand_total", billed, "credit")
        rest = [w for w in whole if not (w.code == "NEEDS_PERSON" and w.facts.get("field") == "grand_total")]
        for w in rest:
            w.amount = ZERO
            if w.code == "NEEDS_PERSON":
                w.facts["variant"] = "note"
        return _decision(doc, billed, ZERO, billed, "ask", [f] + rest + notes, _person_actions(doc, f), approvals)
    for f in whole:
        f.amount = ZERO  # a supplier's own credit is in the owner's favour: never held
    credit = doc.grand_total.value
    ret = None
    x = lines[0] if len(lines) == 1 else None
    if x is not None and x.item is not None and x.qty is not None:
        ret = next((g for g in master.grn_rows if g.qty < 0 and g.item_code == x.item.code
                    and supplier_key(g.supplier) == supplier_key(sup) and -g.qty == abs(x.qty)), None)
    supplier_total = sum((d.pay_now for d in done.values() if supplier_key(d.supplier) == supplier_key(sup)), ZERO) + credit
    total = f"You pay {short_name(sup)} {rs(supplier_total)} in total."
    if ret is not None:
        m = re.search(r"returned,?\s*(\w+)", ret.remarks, re.I)
        name = x.item.name.lower()
        facts = {"qty": abs(x.qty), "unit": x.item.base_unit, "item": f"{m[1].lower()} {name}" if m else name,
                 "grn": ret.grn_id, "against": against, "total": total}
    else:
        facts = {"variant": "no_return", "neg_rs": -credit, "against": against, "total": total}
    f = Finding("CREDIT_APPLIED", credit, None, facts)
    return _decision(doc, billed, credit, ZERO, "credit", [f] + whole + notes, [], approvals)


def _bare(desc) -> str:
    """Description without its bracketed part: 'Tamatar (hybrid)' -> 'Tamatar'."""
    return re.sub(r"\s*\([^)]*\)", "", desc or "").strip()


def _names(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _mapped(lines) -> str:
    """Names every line mapped by its order line or by a near spelling: '"Aloo" is potato.'"""
    alias = [x for x in lines if x.item is not None and x.ln.map_method in ("po_match", "fuzzy")]
    if not alias:
        return ""
    said = [f'"{_bare(x.ln.description.value)}"' for x in alias]
    meant = [x.item.name.lower() for x in alias]
    return f"{_names(said)} {'is' if len(alias) == 1 else 'are'} {_names(meant)}."


def _matched(lines, clean, line_fs, po, master, sup) -> str:
    alias = _mapped(lines)
    if not clean:
        return alias
    if not line_fs:
        grns = list(dict.fromkeys(g.grn_id for x in clean for g in master.grn_rows
                                  if g.po_id == po and g.item_code == x.item.code and g.qty > 0))
        n = f"All {len(clean)} items match" if len(clean) > 1 else "The one item matches"
        s = f"{n} order {po} and what arrived ({', '.join(grns)})."
    else:
        names = [x.item.name.lower() for x in clean]
        if len(names) > 3:
            s = f"Everything else matches order {po}."
        else:
            names[0] = names[0][:1].upper() + names[0][1:]
            s = f"{_names(names)} {'matches' if len(names) == 1 else 'match'} order {po}."
    return f"{s} {alias}".strip()
