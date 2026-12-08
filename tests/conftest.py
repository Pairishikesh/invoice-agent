from pathlib import Path

import pytest

from invoice_agent.master import load_master


@pytest.fixture(scope="session")
def m():
    return load_master(Path("data"))


@pytest.fixture(scope="session")
def docs(m):
    from invoice_agent.parse import parse_rows
    from invoice_agent.read_pdf import pdf_lines
    out = {}
    for p in sorted(Path("data/invoices").glob("*.pdf")):
        out[p.stem] = parse_rows(pdf_lines(p), "pdf_text", p, m)
    from invoice_agent.read_image import read_document
    for p in sorted(Path("data/invoices").glob("*.jpg")) + sorted(Path("data/invoices").glob("*.png")):
        out[p.stem] = read_document(p, m)
    return out


def make_image_only_pdf(png, tmp_path):
    from PIL import Image
    out = Path(tmp_path) / (Path(png).stem + "_image_only.pdf")
    Image.open(png).convert("RGB").save(out, "PDF")
    return out


def finding(decision, code):
    return next((f for f in decision.findings if f.code == code), None)


def by_file(decisions):
    return {Path(d.source_file).stem: d for d in decisions}


@pytest.fixture(scope="session")
def all_docs(m):
    from invoice_agent.gate import apply_gate
    from invoice_agent.read_image import read_document
    return {p.stem: apply_gate(read_document(p, m)) for p in sorted(Path("data/invoices").iterdir())}


@pytest.fixture(scope="session")
def dec(m, all_docs):
    from invoice_agent.ledger import decide
    return by_file(decide(list(all_docs.values()), m, [], {}))


@pytest.fixture
def docs_shape_mode(all_docs, monkeypatch):
    """All ten gated docs, with --gstin-check shape active for this test only."""
    from invoice_agent import config
    monkeypatch.setattr(config, "GSTIN_MODE", "shape")
    return list(all_docs.values())


@pytest.fixture
def dec_shape(m):
    """Runs decide() on a doc list under --gstin-check shape and restores the mode afterwards."""
    from invoice_agent import config
    from invoice_agent.ledger import decide

    def run(doc_list, approvals=None):
        old, config.GSTIN_MODE = config.GSTIN_MODE, "shape"
        try:
            return by_file(decide(doc_list, m, [], approvals or {}))
        finally:
            config.GSTIN_MODE = old
    return run


def entry(action_id, amount=None, who="owner", value=None, line_no=None, field=None):
    """One approvals.json entry, in the on-disk shape (parsed: amount as Decimal)."""
    e = {"action_id": action_id, "amount": amount, "who": who, "value": value, "at": "2026-12-08T00:00:00+00:00",
         "message_id": "test"}
    if line_no is not None:
        e["line_no"] = line_no
    if field is not None:
        e["field"] = field
    return e


def model_dict_from(doc):
    """The second reader's JSON shape (strings as printed, or None) for a doc: a model that read it perfectly."""
    def s(f):
        return None if f.value in (None, "") else str(f.value)

    def dt(f):
        return None if f.value is None else f.value.strftime("%d/%m/%Y")
    return {
        "supplier": s(doc.supplier), "supplier_gstin": s(doc.supplier_gstin), "number": s(doc.number),
        "date": dt(doc.date), "po_ref": s(doc.po_ref), "against_invoice": s(doc.against_invoice),
        "doc_type": s(doc.doc_type),
        "lines": [{"description": s(ln.description), "qty": s(ln.qty), "unit": s(ln.unit), "rate": s(ln.rate),
                   "gst_pct": s(ln.gst_pct), "amount": s(ln.amount)} for ln in doc.lines],
        "tax_lines": [{"label": label, "amount": s(f)} for label, f in doc.tax_lines],
        "subtotal": s(doc.subtotal), "grand_total": s(doc.grand_total),
    }
