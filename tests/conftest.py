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
