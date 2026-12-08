"""The live demo app (spec §5.8): a JSON API, and server-rendered pages built from the same dicts.

The app only displays and records. Every rupee figure comes from pipeline.run, which is re-run (from the
per-file cache, so in milliseconds) on every request and after every answer or upload.
"""
import hashlib
import io
import os
import re
import secrets
import threading
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from invoice_agent import config, pipeline
from invoice_agent.approvals import record_approval
from invoice_agent.ledger import KEY_FIELDS, confirm_snapshot, offered_fields, parse_field, person_answers
from invoice_agent.master import Master, load_master
from invoice_agent.models import Decision, ExtractedDoc, Field
from invoice_agent.money import fmt_inr, r2
from invoice_agent.reasons import NEVER_OWED, OWNER_CALL, reason_for
from invoice_agent.report import REVIEW_HEAD, field_at, is_credit_held, status_reason, doc_json, review_rows
from invoice_agent.second_reader import split_evidence

HERE = Path(__file__).parent
MAX_UPLOAD = 20 * 1024 * 1024
PERSON_ACTIONS = ("confirm_value", "correct_value")
GROUP_TITLES = {"needs_answer": "Needs your answer", "part": "Pay part, hold the rest", "full": "Pay in full",
                "nothing": "Nothing to pay"}
STATUS_SORT = {"credit": 0, "duplicate": 1, "paid": 2}


class Refused(Exception):
    """A request the app turns down with a one-line message (400, or 404 for an unknown bill)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message, self.status = message, status


class Answer(BaseModel):
    sha256: str
    action_id: str
    amount: str | None = None
    value: str | None = None
    line_no: int | None = None
    field: str | None = None


# ---- views: plain dicts, shared by the API and the pages -------------------------------------------------

def money(x: Decimal) -> str:
    return f"{r2(x):.2f}"


def field_label(path: str) -> str:
    if m := re.match(r"lines\[(\d+)\]\.(\w+)$", path):
        return f"line {int(m[1]) + 1} {dict(qty='quantity', amount='amount', gst_pct='GST %').get(m[2], m[2])}"
    if m := re.fullmatch(r"lines\[(\d+)\]", path):
        return f"line {int(m[1]) + 1} figures"
    if m := re.match(r"tax_lines\[(\d+)\]$", path):
        return f"tax line {int(m[1]) + 1}"
    return {"supplier_gstin": "supplier tax ID", "subtotal": "subtotal", "tax_lines.count": "number of tax lines",
            **KEY_FIELDS}.get(path, path.replace("_", " "))


def _actions(d: Decision) -> list[dict]:
    return [{**{k: (str(v) if isinstance(v, Decimal) else v) for k, v in a.items()},
             "who": "store manager" if a["id"] in PERSON_ACTIONS else "owner"} for a in d.owner_actions]


def bill_summary(doc: ExtractedDoc, d: Decision) -> dict:
    status_text, reason = status_reason(d)
    return {"sha256": d.file_sha256, "source_file": d.source_file, "supplier": d.supplier, "number": d.number,
            "billed": money(d.billed), "pay_now": money(d.pay_now), "hold": money(d.hold), "status": d.status,
            "status_text": status_text, "group": d.group, "reason": reason, "credit_held": is_credit_held(d),
            "owner_actions": _actions(d), "url": f"/bills/{d.file_sha256}"}


NEEDS_CHECK = "Needs a check; re-scan or fix the bill."


def _person_fields(doc: ExtractedDoc, d: Decision, master: Master) -> dict[str, dict]:
    """Fields named by a NEEDS_PERSON finding. Only a field in the ledger's offered set gets confirm/correct;
    any other is information only (no actions), because the ledger would ignore an answer for it."""
    out = {}
    can_answer = offered_fields(doc, master)
    for f in d.findings:
        path = f.facts.get("field") if f.code == "NEEDS_PERSON" else None
        if not path:
            continue
        fobj = field_at(doc, path)
        value = None if fobj is None else fobj.value
        if path not in can_answer:
            out[path] = {"value": None if value is None else str(value), "actions": [], "offered": False,
                         "field_label": field_label(path)}
            continue
        offered = [a for a in _actions(d) if path in (a.get("field"), a.get("question"))]
        if not offered:  # a note on a bill held or settled for another reason: the same answers, from the ledger
            offered = [{**a, "who": "store manager"} for a in person_answers(doc, path, f.facts.get("what", ""))]
        offered = [{**x, "field_label": field_label(x.get("field") or path)} for x in offered]
        out[path] = {"value": None if value is None else str(value), "actions": offered, "offered": True,
                     "field_label": field_label(path)}
    return out


def _display_order(b: dict) -> tuple:
    """Group order, then the biggest figure first; in "nothing to pay": credits, duplicates, cash bills."""
    g = list(GROUP_TITLES).index(b["group"]) if b["group"] in GROUP_TITLES else 9
    if b["group"] == "nothing":
        return g, STATUS_SORT.get(b["status"], 9), 0
    key = b["billed"] if b["group"] == "needs_answer" else b["pay_now"]
    return g, 0, -Decimal(key)


def run_view(res: pipeline.RunResult, master: Master) -> dict:
    pairs = list(zip(res.docs, res.decisions))
    bills = sorted((bill_summary(doc, d) for doc, d in pairs), key=_display_order)
    by_file = {Path(d.source_file).name: (doc, d) for doc, d in pairs}
    review = []
    for row in review_rows(res.docs, res.decisions, res.unreadable):
        r = dict(zip(REVIEW_HEAD, row))
        doc, d = by_file.get(r["document"], (None, None))
        person = _person_fields(doc, d, master).get(r["field"]) if r["kind"] == "NEEDS_PERSON" and doc else None
        review.append({**r, "sha256": d.file_sha256 if d else None, "field_label": field_label(r["field"]),
                       "info_only": r["money_held"] == "no", "actions": person["actions"] if person else [],
                       "value": person["value"] if person else None,
                       "needs_check": NEEDS_CHECK if person and not person["offered"] else None})
    return {"totals": {k: money(v) for k, v in res.totals.items()}, "second_reader": res.second_reader,
            "bill_count": len(bills), "needs_answer": sum(1 for b in bills if b["group"] == "needs_answer"),
            "bills": bills, "review": review,
            "unreadable": [{"file": n, "error": e} for n, e in res.unreadable]}


def _shown(v) -> str:
    return "" if v in (None, "") else str(v)


def _field_row(path: str, f: Field, doc: ExtractedDoc) -> dict | None:
    """One row: the value in use (Haiku's when the second reader is on and read it), its confidence, and the local
    read as fine print when the value came from Haiku."""
    differ = path in doc.disagreements
    value = _shown(f.value)
    if not (value or differ):
        return None
    local = second = conf = ""
    if doc.second_reader == "on":
        conf = "low" if differ or f.value is None else f.confidence  # as in report._fobj
        if f.source == "model" and (e := split_evidence(f.evidence)):
            local, second = e[0], f"{value} ({e[1]})"
    if f.source == "person":
        status = "checked by a person"
    elif differ:
        status = "differ"
    elif "second_reader" in f.validated_by:
        status = "agree"
    else:
        status = "only one reader"
    return {"field": field_label(path), "path": path, "value": value, "conf": conf, "local": local,
            "second": second, "status": status, "source": f.source}


def field_rows(doc: ExtractedDoc) -> list[dict]:
    items = [(n, getattr(doc, n)) for n in ("supplier", "supplier_gstin", "number", "date", "po_ref",
                                             "against_invoice")]
    for k, ln in enumerate(doc.lines):  # the description is not compared: it names the line instead
        items += [(f"lines[{k}].{n}", getattr(ln, n)) for n in ("qty", "unit", "rate", "amount")]
    items += [(f"tax_lines[{k}]", f) for k, (_, f) in enumerate(doc.tax_lines)]
    items += [("subtotal", doc.subtotal), ("grand_total", doc.grand_total)]
    rows = [r for p, f in items if (r := _field_row(p, f, doc))]
    for r in rows:
        if (m := re.match(r"lines\[(\d+)\]", r["path"])) and (desc := doc.lines[int(m[1])].description.value):
            r["field"] += f" ({desc})"
    for k, (lab, _) in enumerate(doc.tax_lines):
        rows = [{**r, "field": lab} if r["path"] == f"tax_lines[{k}]" and lab else r for r in rows]
    for path, what in (("lines.count", len(doc.lines)), ("tax_lines.count", len(doc.tax_lines))):
        if path in doc.disagreements:
            local = doc.local_counts.get(path)
            rows.append({"field": field_label(path), "path": path, "value": str(what), "conf": "low",
                         "local": "" if local is None else str(local), "second": str(what), "status": "differ",
                         "source": "model"})
    return [{**r, "field": r["field"][:1].upper() + r["field"][1:]} for r in rows]


def _finding_kind(code: str, amount: Decimal) -> str:
    if amount <= 0:
        return "note"
    if code in NEVER_OWED:
        return "never owed"
    if code in OWNER_CALL:
        return "waits for your OK"
    return "held until checked"


def bill_view(doc: ExtractedDoc, d: Decision, master: Master) -> dict:
    j = doc_json(doc, d)
    findings = []
    for f in d.findings:
        try:
            text = reason_for(f)
        except (KeyError, IndexError, ValueError):
            text = f.code.replace("_", " ").capitalize() + "."
        findings.append({"code": f.code, "amount": money(f.amount), "text": text,
                         "kind": _finding_kind(f.code, f.amount)})
    return {**j, "summary": bill_summary(doc, d), "fields": field_rows(doc), "findings_text": findings,
            "person_fields": _person_fields(doc, d, master), "image_url": f"/bills/{d.file_sha256}/image"}


# ---- notes after an answer -------------------------------------------------------------------------------

_PAST = {"Approve": "Approved", "Reject": "Rejected", "Confirm": "Confirmed", "Accept": "Accepted"}


def answer_note(action: dict, supplier: str, number: str | None, value: str | None = None) -> str:
    """One line in the action's own words: the note reuses the verb on the button."""
    label, aid = action["label"], action["id"]
    who = f"{supplier} {number or ''}".strip()
    first, _, rest = label.partition(" ")
    if first == "Pay":
        return f"Approved: {label[0].lower()}{label[1:]} to {supplier}"
    if aid == "keep_holding":
        return f"Kept holding: {who}"
    if aid == "correct_value":
        return f"Corrected: the {field_label(action.get('field') or '')} is now {value} ({who})"
    if aid == "same_bill":
        return f"Skipped: {who} is the same bill"
    if aid == "different_bill":
        return f"Checking: {who} as a different bill"
    if aid == "confirm_supplier":
        return f"Confirmed: {label[0].lower()}{label[1:]}"
    if first in _PAST:
        return f"{_PAST[first]}: {rest} ({who})"
    return f"Saved: {label} ({who})"


# ---- uploads ---------------------------------------------------------------------------------------------

def clean_name(filename: str | None) -> str:
    """The last path part only, with plain characters; never empty, never hidden."""
    name = re.split(r"[\\/]", filename or "")[-1].strip()
    name = re.sub(r"[^\w.\- ()]+", "_", name).lstrip(". ")
    return name if Path(name).stem else f"bill{Path(name).suffix}"


def save_upload(inv: Path, filename: str | None, data: bytes) -> dict:
    """Saves into data/invoices/. A file already there byte for byte is not saved twice, and a different file
    with a name that is taken gets a -2, -3 ... suffix instead of overwriting."""
    name = clean_name(filename)
    ext = Path(name).suffix.lower()
    if ext not in pipeline.SUFFIXES:
        kinds = ", ".join(sorted(pipeline.SUFFIXES))
        raise Refused(f"{name} is not a bill file. Choose a PDF or a photo ({kinds}).")
    if not data:
        raise Refused(f"{name} is empty. Choose the bill file again.")
    if len(data) > MAX_UPLOAD:
        raise Refused(f"{name} is larger than 20 MB. Send a smaller scan or photo.")
    sha = hashlib.sha256(data).hexdigest()
    inv.mkdir(parents=True, exist_ok=True)
    for p in sorted(inv.iterdir()):
        if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == sha:
            return {"sha256": sha, "file": p.name, "added": False, "same_as": p.name}
    target, n = inv / name, 1
    while target.exists():
        n += 1
        target = inv / f"{Path(name).stem}-{n}{Path(name).suffix}"
    target.write_bytes(data)
    return {"sha256": sha, "file": target.name, "added": True, "same_as": None}


# ---- the app ---------------------------------------------------------------------------------------------

def _next_friday(today: date) -> date:
    return today + timedelta(days=(4 - today.weekday()) % 7)


def create_app(data_dir: Path, out_dir: Path, second_reader: bool, *, state_dir: Path = config.ROOT / "state") -> FastAPI:
    data_dir, out_dir, state_dir = Path(data_dir), Path(out_dir), Path(state_dir)
    approvals_path = state_dir / "approvals.json"
    lock = threading.Lock()
    notes: dict[str, tuple[str, str]] = {}  # one-time notes after a redirect, keyed by a random token
    images: dict[str, bytes] = {}

    app = FastAPI(title="Bill check", description="Bean & Leaf Café invoice agent: payment run, bills, answers.")
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters["inr"] = lambda s: fmt_inr(Decimal(str(s)))
    templates.env.filters["inr_abs"] = lambda s: fmt_inr(abs(Decimal(str(s))))
    templates.env.filters["dec"] = lambda s: Decimal(str(s))
    templates.env.filters["whole"] = lambda s: fmt_inr(Decimal(str(s)))[:-3] if str(s).endswith(".00") else fmt_inr(
        Decimal(str(s)))

    def current() -> pipeline.RunResult:
        with lock:
            return pipeline.run(data_dir, out_dir, second_reader, False, state_dir=state_dir)

    def find(res: pipeline.RunResult, sha: str) -> tuple[ExtractedDoc, Decision]:
        for doc, d in zip(res.docs, res.decisions):
            if d.file_sha256 == sha:
                return doc, d
        raise Refused("No bill with that file hash in this run.", 404)

    def flash(kind: str, text: str) -> str:
        if len(notes) > 200:
            notes.clear()
        token = secrets.token_urlsafe(8)
        notes[token] = (kind, text)
        return token

    def banner(status: str) -> str:
        if status == "on":
            return ("Second reader on: Claude Haiku reads every bill first, and the local read checks each value; "
                    "values they disagree on go to a person.")
        if status == "failed":
            return ("Second reader failed: the model call did not work, so only the local reads are used. "
                    "It is tried again on the next run.")
        if second_reader is False and os.environ.get("ANTHROPIC_API_KEY"):
            return "Second reader off: the app was started with --no-second-reader"
        return "Second reader off: set ANTHROPIC_API_KEY to turn it on"

    def render(request: Request, name: str, res: pipeline.RunResult, status_code: int = 200, **ctx):
        note = notes.pop(request.query_params.get("note", ""), None)
        friday = _next_friday(date.today())
        ctx = {"run": run_view(res, load_master(data_dir)), "banner": banner(res.second_reader), "sr": res.second_reader,
               "note": note, "friday": f"{friday:%A} {friday.day} {friday:%b}", "groups": GROUP_TITLES, **ctx}
        return templates.TemplateResponse(request=request, name=name, context=ctx, status_code=status_code)

    def answer(a: Answer) -> tuple[dict, str]:
        """Checks the answer is one the bill offers, records it (owner or store manager), re-runs."""
        res = current()
        doc, d = find(res, a.sha256)
        master = load_master(data_dir)
        can_answer = offered_fields(doc, master)
        offered = [x for x in _actions(d) if x["id"] not in PERSON_ACTIONS or x.get("field") in can_answer]
        offered += [x for pf in _person_fields(doc, d, master).values() for x in pf["actions"]]
        match = [x for x in offered if x["id"] == a.action_id
                 and (a.line_no is None or x.get("line_no") in (None, a.line_no))
                 and (a.field is None or x.get("field") in (None, a.field))]
        if not match:
            raise Refused(f"'{a.action_id}' is not offered for {d.supplier} {d.number or d.source_file}.")
        act = match[0]
        amount = a.amount if a.amount not in (None, "") else act.get("amount")
        value = (a.value or "").strip() or None
        path = act.get("field")
        if a.action_id == "confirm_value":  # stored with the answer: the next run applies what the person saw
            value = confirm_snapshot(doc, path)
        if a.action_id == "correct_value":
            if value is None:
                raise Refused(f"Type the correct {field_label(path)} first.")
            old = field_at(doc, path)
            try:
                parse_field(path, value, None if old is None else old.value)
            except (ArithmeticError, ValueError):
                hint = " Write dates as 2026-11-24." if path == "date" else " Use digits, like 1200.50."
                raise Refused(f"'{value}' cannot be read as the {field_label(path)}.{hint}") from None
        who = "store manager" if a.action_id in PERSON_ACTIONS else "owner"
        with lock:
            try:
                record_approval(approvals_path, d.file_sha256, a.action_id, amount, who, value=value,
                                line_no=act.get("line_no"), field=path)
            except ValueError:
                raise Refused(f"'{amount}' is not a rupee amount. Use digits only, like 1200 or 1200.50.") from None
        res = current()
        doc, d = find(res, a.sha256)
        return {**doc_json(doc, d)["decision"]}, answer_note(act, d.supplier, d.number, value)

    def upload(f: UploadFile) -> dict:
        data = f.file.read(MAX_UPLOAD + 1)
        with lock:
            saved = save_upload(data_dir / "invoices", f.filename, data)
        res = current()
        bad = dict(res.unreadable).get(saved["file"])
        return {**saved, "read": bad is None, "error": bad}

    @app.exception_handler(Refused)
    async def refused(request: Request, ex: Refused):
        return JSONResponse({"error": ex.message}, status_code=ex.status)

    # ---- API ----

    @app.get("/api/run")
    def api_run() -> dict:
        return run_view(current(), load_master(data_dir))

    @app.get("/api/bills/{sha256}")
    def api_bill(sha256: str) -> dict:
        return bill_view(*find(current(), sha256), load_master(data_dir))

    @app.post("/api/bills")
    def api_upload(file: UploadFile = File(...)) -> dict:
        return upload(file)

    @app.post("/api/approvals")
    def api_approve(a: Answer) -> dict:
        decision, note = answer(a)
        return {**decision, "note": note}

    # ---- pages ----

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        return render(request, "run.html", current())

    @app.get("/bills/{sha256}", response_class=HTMLResponse)
    def bill(request: Request, sha256: str):
        res = current()
        try:
            b = bill_view(*find(res, sha256), load_master(data_dir))
        except Refused as ex:
            return render(request, "run.html", res, 404, missing=ex.message)
        return render(request, "bill.html", res, bill=b, needs_check=NEEDS_CHECK)

    @app.get("/bills/{sha256}/image")
    def bill_image(sha256: str):
        if sha256 not in images:
            doc, _ = find(current(), sha256)
            images[sha256] = render_png(data_dir / "invoices" / doc.source_file)
        return Response(images[sha256], media_type="image/png", headers={"Cache-Control": "max-age=3600"})

    @app.get("/upload", response_class=HTMLResponse)
    def upload_page(request: Request):
        return render(request, "upload.html", current())

    @app.post("/upload")
    def upload_form(request: Request, file: UploadFile = File(...)):
        try:
            got = upload(file)
        except Refused as ex:
            return render(request, "upload.html", current(), 400, error=ex.message)
        if not got["read"]:
            token = flash("error", f"{got['file']} was saved but could not be read: {got['error']}")
            return RedirectResponse(f"/?note={token}", status_code=303)
        text = (f"Already here as {got['same_as']}, so it was not added again." if not got["added"]
                else f"Checked: {got['file']}")
        return RedirectResponse(f"/bills/{got['sha256']}?note={flash('ok', text)}", status_code=303)

    @app.post("/answers")
    def answer_form(sha256: str = Form(...), action_id: str = Form(...), amount: str = Form(""),
                    value: str = Form(""), line_no: str = Form(""), field: str = Form(""), page: str = Form("run")):
        back = f"/bills/{sha256}" if page == "bill" and re.fullmatch(r"[0-9a-f]{64}", sha256) else "/"
        try:
            a = Answer(sha256=sha256, action_id=action_id, amount=amount or None, value=value or None,
                       line_no=int(line_no) if line_no.strip().isdigit() else None, field=field or None)
            _, text = answer(a)
            token = flash("ok", text)
        except Refused as ex:
            token = flash("error", ex.message)
        return RedirectResponse(f"{back}?note={token}", status_code=303)

    return app


def render_png(path: Path, max_width: int = 1400) -> bytes:
    """The bill as a PNG: the first page of a PDF (pypdfium2), or the picture itself."""
    from PIL import Image
    if path.suffix.lower() == ".pdf":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(path))
        try:
            img = pdf[0].render(scale=150 / 72).to_pil()
        finally:
            pdf.close()
    else:
        img = Image.open(path)
        img.load()
    img = img.convert("RGB")
    if img.width > max_width:
        img = img.resize((max_width, round(img.height * max_width / img.width)))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
