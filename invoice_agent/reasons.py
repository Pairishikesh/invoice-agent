"""Owner-facing reasons: filled-in sentence templates, never model text (spec §5.4)."""
import re
from decimal import Decimal

from invoice_agent.models import Decision, ExtractedDoc, Finding
from invoice_agent.money import fmt_inr

# held rupees the supplier must credit back: never owed
NEVER_OWED = {"RATE_ABOVE_PO", "GST_WRONG", "QTY_SHORT", "QTY_REJECTED", "TOTAL_OVER"}
# held line rupees that only the owner can release
WAIT_FOR_OK = {"NOT_ON_PO", "OVER_ORDER", "UNMAPPED_ITEM", "UNKNOWN_UNIT"}
# owner decisions whose held amount an approval may release (spec §5.5)
OWNER_CALL = WAIT_FOR_OK | {"NO_PO"}
REVIEW_ONLY = {"GSTIN_UNREADABLE"}

REASON_TEMPLATES: dict[str, str] = {
    "RATE_ABOVE_PO": "{Item} billed at {rate_rs}/{unit} against an agreed {agreed_rs}/{unit}: {amount} extra",
    "GST_WRONG": "{Item} charged {printed_gst}% GST, but the item list says {master_gst}%: {amount} extra",
    "GST_WRONG:under": "{Item} is charged at {printed_gst}% GST; the item list says {master_gst}%. No money held for this.",
    "QTY_SHORT": "{Item} billed {qty} {unit}, but the store {verb} {received} {unit}: {amount}",
    "QTY_SHORT:earlier": "{Item} billed {qty} {unit}, but the store {verb} {received} {unit}, and {already} {unit} was already billed on {earlier}: {amount}",
    "QTY_REJECTED": "{short} {item} {how} at the door were still billed: {amount}",
    "OVER_ORDER": "{Item} {extra} {unit} more than ordered on {po}; the store accepted it ({amount})",
    "NOT_ON_PO": "{Item} {qty} {unit} ({amount}) was not on the order; {who} accepted it ({grn})",
    "NOT_ON_PO:no_grn": "{Item} {qty} {unit} ({amount}) was not on the order, and no delivery of it is recorded",
    "UNMAPPED_ITEM": "\"{desc}\" is not in the item list, so its line ({amount}) cannot be checked and waits for your OK.",
    "UNKNOWN_GST": "No GST rate is known for \"{desc}\".",
    "UNKNOWN_UNIT": "\"{desc}\" is billed in \"{unit}\", a unit we cannot convert ({amount})",
    "NO_PO": "No order was raised{delivery}.{price} Your call: {choices}.",
    "NO_PO:note": "There is no order or delivery record for it.",
    "UNKNOWN_PO": "The bill names order {po}, which is not in the order file, so all {amount} is held until it is checked.",
    "PO_SUPPLIER_MISMATCH": "The bill names order {po}, but that order is with {po_supplier}, so all {amount} is held until it is checked.",
    "NEW_SUPPLIER": "{supplier} is a new supplier, not seen in any order or delivery.",
    "TOTAL_OVER": "The bill asks for {printed_rs} but its lines add up to {computed_rs}: {amount} extra",
    "TOTAL_UNDER:no_gap": "The bill adds up to {computed_rs} but asks for only {printed_rs}, so we pay {printed_rs}.",
    "TOTAL_UNDER": "The bill adds up to {computed_rs} but asks for only {printed_rs}, so we pay {printed_rs}; {short_name} may come back for {gap_rs}.",
    "DUPLICATE": "Same bill as {other}, sent again as {as_kind}. Pay once.",
    "DUPLICATE:paid_earlier": "Same bill as one paid on {paid_on} in an earlier run. Nothing to pay.",
    "DUPLICATE:credit_taken": "This credit was already taken on {paid_on} in an earlier run, so it is not taken again.",
    "SUSPECTED_DUPLICATE": "Looks like {other} again (same supplier and amount, different number). Confirm before paying.",
    "ALREADY_PAID": "Already paid {how}, so there is nothing to pay.",
    "NEEDS_PERSON": "Could not read the {what} clearly{evidence}, so all {amount} is held until someone checks it.",
    "NEEDS_PERSON:line": "Could not read the {what} clearly{evidence}; that line ({amount}) is held until someone checks it.",
    "NEEDS_PERSON:line_noamt": "Could not read the {what} clearly{evidence}; that line is held until someone checks it.",
    "NEEDS_PERSON:credit": "Could not read the {what} clearly{evidence}, so {amount} is held and not applied until someone checks it.",
    "NEEDS_PERSON:note": "The {what} could not be read clearly{evidence}.",
    "SUPPLIER_GSTIN_MISMATCH": "Tax ID on this bill differs from {short_name}'s earlier bills. Check it is really {short_name}.",
    "CREDIT_APPLIED": "Credit for {qty} {unit} of {item} returned ({grn}), taken off {against}. {total}",
    "CREDIT_APPLIED:no_return": "Credit of {neg_rs} against {against}; no return is recorded for it, but a supplier's own credit is always taken. {total}",
    "GSTIN_UNREADABLE": "The supplier's tax ID {gstin} did not pass the {mode} check; noted for review only.",
}


_LEGAL = re.compile(r"[\s,]+(?:&\s*co|pvt|private|ltd|limited|llp)\.?$", re.I)


def short_name(name) -> str:
    """The supplier's name without legal suffixes: 'Shree Ganesh Traders Pvt. Ltd.' -> 'Shree Ganesh Traders'."""
    s = " ".join(str(name or "").split())
    while (t := _LEGAL.sub("", s)) != s:
        s = t
    return s or "the supplier"


def rs(x: Decimal) -> str:
    """₹1,260 for whole rupees, ₹157.50 otherwise."""
    s = fmt_inr(x)
    return s[:-3] if s.endswith(".00") else s


def qfmt(x: Decimal) -> str:
    return f"{x.normalize():f}"


def reason_for(f: Finding, doc: ExtractedDoc | None = None) -> str:
    key = f"{f.code}:{f.facts['variant']}" if f.facts.get("variant") else f.code
    if key == "NEEDS_PERSON" and f.amount == 0:  # nothing held for it: the money is held (or settled) by another finding
        key = "NEEDS_PERSON:note"
    ctx = {}
    for k, v in f.facts.items():
        if isinstance(v, Decimal):
            ctx[k] = rs(v) if k.endswith("_rs") else qfmt(v)
        else:
            ctx[k] = v
    ctx["amount"] = rs(abs(f.amount))
    if "item" in ctx:
        ctx["Item"] = ctx["item"][:1].upper() + ctx["item"][1:]
    text = REASON_TEMPLATES.get(key, REASON_TEMPLATES[f.code]).format(**ctx)
    if f.amount > 0 and f.code in NEVER_OWED:
        text += ", never owed."
    elif f.amount > 0 and f.code in WAIT_FOR_OK and "waits" not in text:
        text += ", so it waits for your OK."
    elif not text.endswith("."):
        text += "."
    return text


def _absorbed(d: Decision, held: list[Finding], fs: list[Finding], correct: Decimal | None) -> str:
    """When the bill's own total already took off some of the held rupees, say what is really held."""
    approved = sum((f.facts.get("approved_rs") or Decimal(0) for f in fs), Decimal(0))
    if not held or d.hold + approved >= sum(f.amount for f in held):
        return ""
    held_text = "nothing" if d.hold == 0 else rs(d.hold)
    tu = next((f for f in fs if f.code == "TOTAL_UNDER"), None)
    if tu is not None:
        c, p = tu.facts["computed_rs"], tu.facts["printed_rs"]
        s = (f"The bill adds up to {rs(c)} but asks for only {rs(p)}, {rs(c - p)} lower, "
             f"so we pay {rs(d.pay_now)} and {held_text} is held.")
        if tu.facts["gap_rs"] > 0:
            s += f" {tu.facts['short_name']} may come back for {rs(tu.facts['gap_rs'])}."
        return s
    c = rs(correct) if correct is not None else "more"
    return f"Checked line by line, the bill comes to {c}; it asks for {rs(d.billed)}, so we pay {rs(d.pay_now)} and {held_text} is held."


def decision_reason(d: Decision, matched: str = "", correct: Decimal | None = None) -> str:
    """Joins the finding sentences. `matched` is the sentence about the lines that check out;
    `correct` is the line-by-line checked total, used when the printed total absorbed held rupees."""
    fs = [f for f in d.findings if f.code not in REVIEW_ONLY]
    if d.status == "duplicate":
        return " ".join(reason_for(f) for f in fs if f.code == "DUPLICATE")
    if d.status == "paid":
        parts = [reason_for(f) for f in fs if f.code == "ALREADY_PAID"]
        if any(f.code == "NO_PO" for f in fs):
            parts.append("There is no order or delivery record for it; please confirm it for your books.")
        else:
            parts.append("Please confirm it for your books.")
        return " ".join(parts)
    held = [f for f in fs if f.amount > 0]
    absorbed = _absorbed(d, held, fs, correct)
    notes = [f for f in fs if f.amount <= 0 and not (absorbed and f.code == "TOTAL_UNDER")]
    parts = [reason_for(f) for f in held]
    if held:
        parts += [reason_for(f) for f in notes] + ([absorbed] if absorbed else [])
        if matched:
            parts.append(matched)
    else:
        parts = ([matched] if matched else []) + [reason_for(f) for f in notes]
    approved = next((f.facts.get("approved_rs") for f in fs if "approved_rs" in f.facts), None)
    not_owed = next((f.facts.get("not_owed_rs") for f in fs if "not_owed_rs" in f.facts), None)
    if approved is not None:
        if not_owed:
            parts.append(f"You approved {rs(approved)}; the other {rs(not_owed)} is not owed.")
        else:
            parts.append(f"You approved {rs(approved)}; {rs(d.hold)} stays held." if d.hold else f"You approved {rs(approved)}.")
    parts += [f.facts["said"] for f in fs if "said" in f.facts]
    return " ".join(p for p in parts if p)
