"""Owner-facing reasons: filled-in sentence templates, never model text (spec §5.4)."""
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
    "QTY_SHORT": "{Item} billed {qty} {unit}, but the store {verb} {received} {unit}: {amount}",
    "QTY_REJECTED": "{short} {item} {how} at the door were still billed: {amount}",
    "OVER_ORDER": "{Item} {extra} {unit} more than ordered on {po}; the store accepted it ({amount})",
    "NOT_ON_PO": "{Item} {qty} {unit} ({amount}) was not on the order; {who} accepted it ({grn})",
    "NOT_ON_PO:no_grn": "{Item} {qty} {unit} ({amount}) was not on the order, and no delivery of it is recorded",
    "UNMAPPED_ITEM": "\"{desc}\" is not in the item list, so its line ({amount}) cannot be checked",
    "UNKNOWN_GST": "No GST rate is known for \"{desc}\".",
    "UNKNOWN_UNIT": "\"{desc}\" is billed in \"{unit}\", a unit we cannot convert ({amount})",
    "NO_PO": "No order was raised{delivery}.{price} Your call: {choices}.",
    "NO_PO:note": "There is no order or delivery record for it.",
    "UNKNOWN_PO": "The bill names order {po}, which is not in the order file, so all {amount} is held until it is checked.",
    "PO_SUPPLIER_MISMATCH": "The bill names order {po}, but that order is with {po_supplier}, so all {amount} is held until it is checked.",
    "NEW_SUPPLIER": "{supplier} is a new supplier, not seen in any order or delivery.",
    "TOTAL_OVER": "The bill asks for {printed_rs} but its lines add up to {computed_rs}: {amount} extra",
    "TOTAL_UNDER": "The bill adds up to {computed_rs} but asks for only {printed_rs}, so we pay {printed_rs}; {short_name} may come back for {gap_rs}.",
    "DUPLICATE": "Same bill as {other}, sent again as {as_kind}. Pay once.",
    "DUPLICATE:paid_earlier": "Same bill as one paid on {paid_on} in an earlier run. Nothing to pay.",
    "SUSPECTED_DUPLICATE": "Looks like {other} again (same supplier and amount, different number). Confirm before paying.",
    "ALREADY_PAID": "Already paid {how}, so there is nothing to pay.",
    "NEEDS_PERSON": "Could not read the {what} clearly{evidence}, so all {amount} is held until someone checks it.",
    "NEEDS_PERSON:line": "Could not read the {what} clearly{evidence}; that line ({amount}) is held until someone checks it.",
    "NEEDS_PERSON:note": "The {what} could not be read clearly{evidence}.",
    "SUPPLIER_GSTIN_MISMATCH": "Tax ID on this bill differs from {short_name}'s earlier bills. Check it is really {short_name}.",
    "CREDIT_APPLIED": "Credit for {qty} {unit} of {item} returned ({grn}), taken off {against}. {total}",
    "CREDIT_APPLIED:no_return": "Credit of {neg_rs} against {against}; no return is recorded for it, but a supplier's own credit is always taken. {total}",
    "GSTIN_UNREADABLE": "The supplier's tax ID {gstin} did not pass the {mode} check; noted for review only.",
}


def rs(x: Decimal) -> str:
    """₹1,260 for whole rupees, ₹157.50 otherwise."""
    s = fmt_inr(x)
    return s[:-3] if s.endswith(".00") else s


def qfmt(x: Decimal) -> str:
    return f"{x.normalize():f}"


def reason_for(f: Finding, doc: ExtractedDoc | None = None) -> str:
    key = f"{f.code}:{f.facts['variant']}" if f.facts.get("variant") else f.code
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
    elif f.amount > 0 and f.code in WAIT_FOR_OK:
        text += ", so it waits for your OK."
    elif not text.endswith("."):
        text += "."
    return text


def decision_reason(d: Decision, matched: str = "") -> str:
    """Joins the finding sentences. `matched` is the sentence about the lines that check out."""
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
    notes = [f for f in fs if f.amount <= 0]
    parts = [reason_for(f) for f in held]
    if held:
        parts += [reason_for(f) for f in notes]
        if matched:
            parts.append(matched)
    else:
        parts = ([matched] if matched else []) + [reason_for(f) for f in notes]
    approved = next((f.facts.get("approved_rs") for f in fs if "approved_rs" in f.facts), None)
    if approved is not None:
        parts.append(f"You approved {rs(approved)}; {rs(d.hold)} stays held." if d.hold else f"You approved {rs(approved)}.")
    return " ".join(p for p in parts if p)
