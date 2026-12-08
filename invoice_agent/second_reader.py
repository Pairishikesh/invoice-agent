"""Optional second reader: Claude Haiku reads every bill. Its values are primary; plain code checks each one against
the local read and the arithmetic, and that evidence (not Haiku's own rating) sets the confidence."""
import base64
import copy
import io
import json
import os
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from invoice_agent import config
from invoice_agent.dates import parse_date
from invoice_agent.duplicates import norm_number
from invoice_agent.gate import apply_gate
from invoice_agent.mapping import map_item, supplier_match
from invoice_agent.master import norm_unit
from invoice_agent.models import ExtractedDoc, Field, Line
from invoice_agent.money import parse_amount

TIMEOUT_S = 30.0
MAX_IMAGE_BYTES = 3_500_000  # the API takes 5 MB of base64; stay well below it
_MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

SYSTEM = (
    "You read one supplier bill (invoice, credit note or cash bill) for a cafe and return what is printed on it. "
    "Copy every printed value exactly as written, as a string, with the same digits, separators and spelling. "
    "Never correct the arithmetic and never make the numbers add up: if the bill's total is wrong, report the wrong total. "
    "Use null for any field you cannot read or that is not on the bill. "
    "Give every value a confidence: high = printed clearly and you are certain of every character; "
    "medium = readable, but at least one character or digit is uncertain; low = hard to read, partly guessed. "
    "You may guess a value you cannot read clearly, but then its confidence must say so. "
    "Output JSON only, matching the schema, with no commentary.")

_S = {"anyOf": [{"type": "string"}, {"type": "null"}]}
CONFS = ("high", "medium", "low")


def _obj(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_V = _obj(value=_S, confidence={"type": "string", "enum": list(CONFS)})
SCHEMA = _obj(
    supplier=_V, supplier_gstin=_V, number=_V, date=_V, po_ref=_V, against_invoice=_V, doc_type=_V,
    lines={"type": "array", "items": _obj(description=_V, qty=_V, unit=_V, rate=_V, gst_pct=_V, amount=_V)},
    tax_lines={"type": "array", "items": _obj(label=_S, amount=_V)},
    subtotal=_V, grand_total=_V)


# ---- the model call --------------------------------------------------------------------------------------

def _image_block(data: bytes, media: str) -> dict:
    if len(data) > MAX_IMAGE_BYTES:  # re-encode oversized photos as a smaller JPEG
        from PIL import Image
        im = Image.open(io.BytesIO(data)).convert("RGB")
        im.thumbnail((2400, 2400))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        data, media = buf.getvalue(), "image/jpeg"
    return {"type": "image", "source": {"type": "base64", "media_type": media,
                                        "data": base64.standard_b64encode(data).decode("ascii")}}


def _content(path: Path, pdf_text: str | None) -> list[dict]:
    path = Path(path)
    out: list[dict] = []
    if path.suffix.lower() == ".pdf":
        if pdf_text:
            out.append({"type": "text", "text": f"Text layer of the bill's PDF:\n{pdf_text}"})
        try:  # the rendered page is a bonus; the text layer alone is enough
            from PIL import Image

            from invoice_agent.read_image import _render_first_page
            buf = io.BytesIO()
            Image.fromarray(_render_first_page(path)).save(buf, "PNG")
            out.insert(0, _image_block(buf.getvalue(), "image/png"))
        except Exception:
            pass
    else:
        out.append(_image_block(path.read_bytes(), _MEDIA.get(path.suffix.lower(), "image/jpeg")))
    out.append({"type": "text", "text": "Read this bill and return the JSON."})
    return out


# some routers drop output_config, so the shape is in the prompt too
SCHEMA_NOTE = "\n\nReply with JSON only, matching this JSON schema exactly:\n" + json.dumps(SCHEMA)


def _flat(data: dict) -> dict:
    """The reply in the flat shape (plain strings) plus "_conf": Haiku's own rating per path, keyed like compare's
    paths. A plain string (no rating) is accepted, and a missing or unknown rating counts as "medium"."""
    conf = {}

    def val(v, path):
        c = None
        if isinstance(v, dict):
            v, c = v.get("value"), v.get("confidence")
        conf[path] = c if c in CONFS else "medium"
        return v
    out = {k: val(v, k) for k, v in data.items() if k not in ("lines", "tax_lines", "_conf")}
    out["lines"] = [{n: val(x, f"lines[{i}].{n}") for n, x in ln.items()} for i, ln in enumerate(data.get("lines") or [])]
    out["tax_lines"] = [{"label": t.get("label"), "amount": val(t.get("amount"), f"tax_lines[{i}]")}
                        for i, t in enumerate(data.get("tax_lines") or [])]
    out["_conf"] = conf
    return out


def haiku_read(path: Path, pdf_text: str | None, client=None) -> dict | None:
    """The bill in the flat schema shape with "_conf" (see _flat), or None on no key, a network error, a timeout or invalid JSON. Never raises.
    One call, never retried with the error fed back: a retry would push the model to make the numbers add up."""
    try:
        if client is None:
            if not os.environ.get("ANTHROPIC_API_KEY"):
                return None
            import anthropic
            import httpx2
            # shortcut: IPv4 only, because the demo machine's IPv6 hangs ~3 min per call; drop it on a normal network
            client = anthropic.Anthropic(timeout=TIMEOUT_S, max_retries=0, http_client=anthropic.DefaultHttpxClient(
                transport=httpx2.HTTPTransport(local_address="0.0.0.0")))
        resp = client.messages.create(
            model=config.MODEL_ID, max_tokens=8000, timeout=TIMEOUT_S, system=SYSTEM + SCHEMA_NOTE,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": _content(path, pdf_text)}])
        text = next(b.text for b in resp.content if b.type == "text")
        data = json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text))  # some routers wrap JSON in a code fence
        return _flat(data) if isinstance(data, dict) else None
    except Exception:
        return None


# ---- normalising both reads -------------------------------------------------------------------------------

def _blank(v) -> bool:
    return v is None or str(v).strip() == ""


def _amt(v) -> Decimal | None:
    if _blank(v):
        return None
    return v if isinstance(v, Decimal) else parse_amount(str(v))


def _date(raw, hint: date | None) -> date | None:
    if _blank(raw):
        return None
    if isinstance(raw, date):
        return raw
    s = str(raw).strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return date.fromisoformat(s)
        return parse_date(s, [hint] if hint else [], hint.year if hint else None, None)[0]
    except (ValueError, IndexError):
        return None


def _text(v) -> str:
    return re.sub(r"[^0-9a-z]", "", str(v).casefold())


def _supplier(v, master) -> str:
    s = " ".join(str(v).split())
    return (supplier_match(s, master) if master is not None else None) or s


def _gstin(raw) -> str:
    """The 15-character ID only: a model may copy a note printed after it, e.g. '29AAPFS0000M1Z0 (sample)',
    or print it with spaces inside, e.g. '29 AAPFS 0000 M1Z0'."""
    s = str(raw).upper()
    for t in (s, re.sub(r"\s+", "", s)):
        if m := re.search(r"\b\d{2}[0-9A-Z]{13}\b", t):
            return m[0]
    return " ".join(str(raw).split())


def _item(desc, master) -> str | None:
    return map_item(str(desc), None, None, None, None, master)[0] if master is not None else None


def _same(kind: str, a, b, master=None, hint=None) -> bool:
    """a: the local value, b: the model's raw string; both non-blank."""
    if kind == "money":
        x, y = _amt(a), _amt(b)
        return x is not None and x == y
    if kind == "number":
        return norm_number(str(a)) == norm_number(str(b))
    if kind == "date":
        x = _date(a, None)
        return x is not None and x == _date(b, x)
    if kind == "supplier":
        return _text(_supplier(a, master)) == _text(_supplier(b, master))
    if kind == "unit":
        return norm_unit(str(a)).casefold() == norm_unit(str(b)).casefold()
    if kind == "gstin":
        return _gstin(a) == _gstin(b)
    if kind == "item":  # two spellings of one item agree, e.g. OCR "Eggs (tray qf 30)" and "Eggs (tray of 30)"
        return _text(a) == _text(b) or (_item(a, master) or False) == _item(b, master)
    return _text(a) == _text(b)


_KEY = [("supplier", "supplier"), ("supplier_gstin", "gstin"), ("number", "number"), ("date", "date"),
        ("po_ref", "number"), ("against_invoice", "number"), ("subtotal", "money"), ("grand_total", "money")]
_LINE = [("description", "item"), ("qty", "money"), ("unit", "unit"), ("rate", "money"), ("gst_pct", "money"),
         ("amount", "money")]
_EVIDENCE = re.compile(r"local read: '(.*)' \| second reader \((\w+)\): '(.*)'$", re.S)


def split_evidence(ev: str) -> tuple[str, str, str] | None:
    """(local value, Haiku's own rating, Haiku's raw text) from the evidence of a Field whose source is "model"."""
    m = _EVIDENCE.fullmatch(ev or "")
    return (m[1], m[2], m[3]) if m else None


def _conv(kind: str, raw, master, hint):
    """Haiku's raw string as the doc's value, converted the way the local reader's values are."""
    if kind == "money":
        return _amt(raw)
    if kind == "date":
        return _date(raw, hint)
    if kind == "supplier":
        return _supplier(raw, master)
    if kind == "gstin":
        return _gstin(raw)
    return " ".join(str(raw).split())


def _take(lf: Field | None, raw, conf: str, path: str, kind: str, bad: list[str], master=None, hint=None) -> Field:
    """The doc's Field for one value: Haiku's when it gave one (the local value goes in the evidence), else the
    local Field. Evidence sets the confidence (Field.confidence): agreement -> "second_reader" (high); a value only
    Haiku read and rated high -> "model_high" (medium); anything else stays low. The arithmetic gate may add
    "arithmetic" later."""
    if _blank(raw):
        return lf if lf is not None else Field(None, "model")
    v = _conv(kind, raw, master, hint)
    local = "" if lf is None or _blank(lf.value) else str(lf.value)
    ev = f"local read: '{local}' | second reader ({conf}): '{raw}'"
    if v in (None, ""):  # Haiku read text that is not a value: never dropped silently
        if local:  # the local value stays in use, and the two reads differ
            bad.append(path)
            return Field(lf.value, lf.source, ev, list(lf.validated_by))
        return Field(None, "model", ev)  # nothing usable: compare sends it to a person
    f = Field(v, "model", ev)
    if local and _same(kind, lf.value, raw, master):
        f.validated_by.append("second_reader")
    elif local:
        bad.append(path)
    elif conf == "high":
        f.validated_by.append("model_high")
    return f


def _line(no: int, ln: Line | None, m: dict, conf: dict, bad: list[str], master=None) -> Line:
    k = no - 1
    out = copy.deepcopy(ln) if ln is not None else Line(no, *(Field(None, "model") for _ in _LINE))
    for name, kind in _LINE:
        path = f"lines[{k}].{name}"
        setattr(out, name, _take(getattr(ln, name) if ln else None, m.get(name), conf.get(path, "medium"), path,
                                 kind, bad, master))
    return out


def _paths(doc: ExtractedDoc):
    for name, _ in _KEY:
        yield name, getattr(doc, name)
    for k, ln in enumerate(doc.lines):
        for name, _ in _LINE:
            yield f"lines[{k}].{name}", getattr(ln, name)
    for k, (_, f) in enumerate(doc.tax_lines):
        yield f"tax_lines[{k}]", f


def _contradicted(doc: ExtractedDoc, path: str) -> bool:
    """The arithmetic gate failed the check that covers this value."""
    fails = set(doc.gate_failures)
    if m := re.fullmatch(r"lines\[(\d+)\]\.(qty|rate|amount)", path):
        return f"line:{int(m[1]) + 1}:qty_x_rate" in fails
    if m := re.fullmatch(r"tax_lines\[(\d+)\]", path):
        return f"tax:{doc.tax_lines[int(m[1])][0]}" in fails
    return {"subtotal": "subtotal", "grand_total": "grand_total_inconsistent"}.get(path) in fails


def _prefer_proven_local(doc: ExtractedDoc, local: ExtractedDoc) -> None:
    """The user's rule (2026-12-08): evidence beats the model. Where Haiku's subtotal or a tax line fails the
    arithmetic and the local value passes it, the local value is used; the disagreement stays, as a review note."""
    swaps = []
    if "subtotal" in doc.gate_failures and doc.subtotal.source == "model" and local.subtotal.value is not None:
        swaps.append(("subtotal", None))
    if len(doc.tax_lines) == len(local.tax_lines):
        swaps += [("tax", k) for k, (lab, f) in enumerate(doc.tax_lines)
                  if f"tax:{lab}" in doc.gate_failures and f.source == "model" and local.tax_lines[k][1].value is not None]
    for kind, k in swaps:
        if kind == "subtotal":
            code, old = "subtotal", doc.subtotal
            doc.subtotal = Field(local.subtotal.value, local.subtotal.source, old.evidence)
        else:
            lab, old = doc.tax_lines[k]
            code = f"tax:{lab}"
            doc.tax_lines[k] = (lab, Field(local.tax_lines[k][1].value, local.tax_lines[k][1].source, old.evidence))
        apply_gate(doc)
        if code in doc.gate_failures:  # the local value is no better: put Haiku's back
            if kind == "subtotal":
                doc.subtotal = old
            else:
                doc.tax_lines[k] = (lab, old)
            apply_gate(doc)


def compare(local: ExtractedDoc, model: dict, master=None) -> ExtractedDoc:
    """The merged read: Haiku's value wherever it gave one, the local one elsewhere, checked against each other
    and then by the arithmetic gate. Never touches `local`. model is haiku_read's flat dict ("_conf" optional)."""
    doc = copy.deepcopy(local)
    conf = model.get("_conf") or {}
    bad: list[str] = []
    hint = local.date.value
    for name, kind in _KEY:
        setattr(doc, name, _take(getattr(doc, name), model.get(name), conf.get(name, "medium"), name, kind, bad,
                                 master, hint))
    ml = model.get("lines") or []
    if len(ml) != len(doc.lines):
        bad.append("lines.count")
        doc.local_counts["lines.count"] = len(doc.lines)
    if ml:  # Haiku's lines are the doc's lines; matched to the local ones only when the counts agree
        same = len(ml) == len(doc.lines)
        doc.lines = [_line(k + 1, doc.lines[k] if same else None, m, conf, bad, master) for k, m in enumerate(ml)]
    mt = model.get("tax_lines") or []
    if len(mt) != len(doc.tax_lines):
        bad.append("tax_lines.count")
        doc.local_counts["tax_lines.count"] = len(doc.tax_lines)
    if mt:
        same = len(mt) == len(doc.tax_lines)
        tl = []
        for k, m in enumerate(mt):
            lab, lf = doc.tax_lines[k] if same else ("", None)
            path = f"tax_lines[{k}]"
            label = "" if _blank(m.get("label")) else " ".join(str(m["label"]).split())
            tl.append((label or lab, _take(lf, m.get("amount"), conf.get(path, "medium"), path, "money", bad)))
        doc.tax_lines = tl
    doc.disagreements = list(dict.fromkeys(doc.disagreements + bad))
    apply_gate(doc)
    _prefer_proven_local(doc, local)
    low = []
    for path, f in _paths(doc):
        if f.source == "model" and f.value is None and f.evidence and path not in doc.disagreements:
            low.append(path)  # Haiku read something that is not a value, and the local read had nothing
        if f.source != "model" or f.value is None:
            continue
        asked = _contradicted(doc, path)
        if "model_high" in f.validated_by and asked:
            f.validated_by.remove("model_high")
        # a failed line, subtotal or tax check already asks a person about this value: do not ask twice
        if f.confidence == "low" and path not in doc.disagreements and (path == "grand_total" or not asked):
            low.append(path)
    fields = dict(_paths(doc))
    # the local read's low scan scores no longer matter where Haiku's value is used and is high or medium
    doc.gate_failures = [g for g in doc.gate_failures if not (
        g.startswith("low_ocr_score:") and (f := fields.get(g.split(":", 1)[1])) is not None
        and f.source == "model" and f.confidence != "low")]
    # the code name is reused for the second reader: the ledger already asks a person to confirm or correct it
    doc.gate_failures += [c for p in low if (c := f"low_ocr_score:{p}") not in doc.gate_failures]
    doc.second_reader = "on"
    return doc


def apply_second_reader(doc: ExtractedDoc, path: Path, pdf_text: str | None = None, client=None,
                        master=None) -> ExtractedDoc:
    """Run the second reader on one doc and merge its read in (see compare). Returns a copy.
    second_reader is "off" with no key, "failed" when the call failed, "on" otherwise."""
    if client is None and not os.environ.get("ANTHROPIC_API_KEY"):
        return copy.deepcopy(doc)
    model = haiku_read(path, pdf_text, client)
    if model is None:
        out = copy.deepcopy(doc)
        out.second_reader = "failed"
        return out
    return compare(doc, model, master)
