"""Optional second reader: Claude Haiku reads every bill, plain code compares the two reads field by field."""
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
from invoice_agent.mapping import supplier_match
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
    "Output JSON only, matching the schema, with no commentary.")

_S = {"anyOf": [{"type": "string"}, {"type": "null"}]}


def _obj(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


SCHEMA = _obj(
    supplier=_S, supplier_gstin=_S, number=_S, date=_S, po_ref=_S, against_invoice=_S, doc_type=_S,
    lines={"type": "array", "items": _obj(description=_S, qty=_S, unit=_S, rate=_S, gst_pct=_S, amount=_S)},
    tax_lines={"type": "array", "items": _obj(label=_S, amount=_S)},
    subtotal=_S, grand_total=_S)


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


def haiku_read(path: Path, pdf_text: str | None, client=None) -> dict | None:
    """The bill as the schema dict, or None on no key, a network error, a timeout or invalid JSON. Never raises.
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
        return data if isinstance(data, dict) else None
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
    except ValueError:
        return None


def _text(v) -> str:
    return re.sub(r"[^0-9a-z]", "", str(v).casefold())


def _supplier(v, master) -> str:
    s = " ".join(str(v).split())
    return (supplier_match(s, master) if master is not None else None) or s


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
    return str(a).strip() == str(b).strip()


_KEY = [("supplier", "supplier"), ("number", "number"), ("date", "date"), ("po_ref", "number"),
        ("against_invoice", "number"), ("subtotal", "money"), ("grand_total", "money")]
_LINE = [("qty", "money"), ("unit", "unit"), ("rate", "money"), ("amount", "money")]


def _mark(f: Field, local_val, raw, path: str, kind: str, out: list[str], master=None) -> None:
    if _blank(raw):  # the model could not read it: nothing to compare, nothing validated
        return
    if _blank(local_val):  # never filled in silently: a person decides
        agree = False
    else:
        agree = _same(kind, local_val, raw, master)
    if agree:
        if f.source != "model" and "second_reader" not in f.validated_by:
            f.validated_by.append("second_reader")
    else:
        out.append(path)
        f.evidence += f" | second reader: '{raw}'"


def compare(local: ExtractedDoc, model: dict, master=None) -> ExtractedDoc:
    """A copy of the local read with the second reader's verdict on every field. The local value stays primary."""
    doc = copy.deepcopy(local)
    bad: list[str] = []
    for name, kind in _KEY:
        f = getattr(doc, name)
        _mark(f, f.value, model.get(name), name, kind, bad, master)
    ml = model.get("lines") or []
    if len(ml) != len(doc.lines):
        bad.append("lines.count")
    else:
        for k, (ln, m) in enumerate(zip(doc.lines, ml)):
            for name, kind in _LINE:
                f = getattr(ln, name)
                _mark(f, f.value, m.get(name), f"lines[{k}].{name}", kind, bad)
    mt = model.get("tax_lines") or []
    if len(mt) != len(doc.tax_lines):
        bad.append("tax_lines.count")
    else:
        for k, ((_, f), m) in enumerate(zip(doc.tax_lines, mt)):
            _mark(f, f.value, m.get("amount"), f"tax_lines[{k}]", "money", bad)
    doc.disagreements = list(dict.fromkeys(doc.disagreements + bad))
    doc.second_reader = "on"
    return doc


# ---- using the model's read when the local one failed the gate --------------------------------------------

def _mf(raw, conv=lambda x: x) -> Field:
    v = None if _blank(raw) else conv(raw)
    return Field(v, "model", f"second reader: '{raw}'" if v is not None else "")


def _model_doc(local: ExtractedDoc, model: dict, master=None) -> ExtractedDoc:
    """The model's read as a doc, run through the same gate as the local one. The supplier is matched to the
    supplier list the same way as the local read's."""
    d = copy.deepcopy(local)
    hint = local.date.value
    d.supplier = _mf(model.get("supplier"), lambda x: _supplier(x, master))
    d.number = _mf(model.get("number"), lambda x: str(x).strip())
    d.date = _mf(model.get("date"), lambda x: _date(x, hint))
    d.po_ref = _mf(model.get("po_ref"), lambda x: str(x).strip())
    d.subtotal, d.grand_total = _mf(model.get("subtotal"), _amt), _mf(model.get("grand_total"), _amt)
    d.lines = [Line(no=k + 1, description=_mf(m.get("description"), str), qty=_mf(m.get("qty"), _amt),
                    unit=_mf(m.get("unit"), lambda x: str(x).strip()), rate=_mf(m.get("rate"), _amt),
                    gst_pct=_mf(m.get("gst_pct"), _amt), amount=_mf(m.get("amount"), _amt))
               for k, m in enumerate(model.get("lines") or [])]
    d.tax_lines = [(str(m.get("label") or ""), _mf(m.get("amount"), _amt)) for m in model.get("tax_lines") or []]
    d.gate_failures = []
    return apply_gate(d)


def _failing(local: ExtractedDoc) -> tuple[set[str], set[int], bool]:
    """Key fields, line numbers and tax-block flag that the local gate failures point at."""
    keys, lines, tax = set(), set(), False
    for g in local.gate_failures:
        head, _, rest = g.partition(":")
        if head == "missing":
            keys.add(rest)
        elif head == "line":
            lines.add(int(rest.split(":")[0]))
        elif head == "low_ocr_score":
            if m := re.match(r"lines\[(\d+)\]", rest):
                lines.add(int(m[1]) + 1)
            elif rest.startswith("tax_lines"):
                tax = True
            else:
                keys.add(rest)
        elif g == "subtotal":
            keys.add("subtotal")
        elif head == "tax":
            tax = True
        elif g == "grand_total_inconsistent":
            keys.add("grand_total")
    return keys, lines, tax


def adopt_model_read(local: ExtractedDoc, model: dict, master=None) -> ExtractedDoc:
    """When the local read fails the gate and the model's read passes it, the model's values replace the failing
    fields (source="model"). Otherwise a plain copy of the local read comes back."""
    out = copy.deepcopy(local)
    if not local.gate_failures:
        return out
    md = _model_doc(local, model, master)
    if md.gate_failures:
        return out
    keys, line_nos, tax = _failing(local)
    for name in keys & {"supplier", "number", "date", "po_ref", "subtotal", "grand_total"}:
        setattr(out, name, getattr(md, name))
    if line_nos:
        if len(md.lines) != len(out.lines):
            out.lines = md.lines
        else:
            for no in line_nos:
                for n in ("qty", "unit", "rate", "amount"):
                    setattr(out.lines[no - 1], n, getattr(md.lines[no - 1], n))
    if tax or keys & {"subtotal", "grand_total"}:
        out.tax_lines = md.tax_lines
    replaced = keys | {f"lines[{n - 1}]" for n in line_nos}
    out.gate_failures = [g for g in out.gate_failures
                         if not (g.startswith("low_ocr_score:") and (
                             g.split(":", 1)[1] in keys or g.split(":", 1)[1].split(".")[0] in replaced
                             or (tax and g.split(":", 1)[1].startswith("tax_lines"))))]
    apply_gate(out)
    out.second_reader = "on"
    return out


def apply_second_reader(doc: ExtractedDoc, path: Path, pdf_text: str | None = None, client=None,
                        master=None) -> ExtractedDoc:
    """Run the second reader on one doc and fold its verdict in. Returns a copy; the money is never touched here.
    second_reader is "off" with no key, "failed" when the call failed, "on" otherwise."""
    if client is None and not os.environ.get("ANTHROPIC_API_KEY"):
        return copy.deepcopy(doc)
    model = haiku_read(path, pdf_text, client)
    if model is None:
        out = copy.deepcopy(doc)
        out.second_reader = "failed"
        return out
    base = adopt_model_read(doc, model, master) if doc.gate_failures else doc
    return compare(base, model, master)
