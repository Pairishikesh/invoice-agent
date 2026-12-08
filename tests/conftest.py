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
    return out


def finding(decision, code):
    return next((f for f in decision.findings if f.code == code), None)


def by_file(decisions):
    return {Path(d.source_file).stem: d for d in decisions}
