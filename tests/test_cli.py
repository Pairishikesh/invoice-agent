import csv
import json
import shutil
import subprocess
import sys
from decimal import Decimal as D
from pathlib import Path

import pytest

from invoice_agent import pipeline, read_image, read_pdf

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def first(tmp_path_factory):
    """One real run (OCR included) into a temp folder, with a private copy of state/."""
    base = tmp_path_factory.mktemp("first")
    shutil.copytree(ROOT / "state", base / "state")
    res = pipeline.run(Path("data"), base / "out", False, False, state_dir=base / "state")
    return res, base


def test_cli_writes_outputs(first, tmp_path):
    _, base = first
    shutil.copytree(base / "out" / "cache", tmp_path / "cache")  # the CLI run reuses the cache: no second OCR pass
    r = subprocess.run([sys.executable, "-m", "invoice_agent", "data", "--out", str(tmp_path), "--no-second-reader"],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    assert "33,889.75" in r.stdout and "37,385.65" in r.stdout
    assert "second reader" in r.stdout.lower() and "off" in r.stdout
    assert len(list((tmp_path / "json").glob("*.json"))) == 10
    assert "FreshCut" in (tmp_path / "whatsapp_drafts.md").read_text(encoding="utf-8")


def test_summary_is_ascii_safe_on_a_cp1252_pipe(first, tmp_path):
    _, base = first
    shutil.copytree(base / "out" / "cache", tmp_path / "cache")
    r = subprocess.run([sys.executable, "-m", "invoice_agent", "data", "--out", str(tmp_path), "--no-second-reader"],
                       capture_output=True, env={**__import__("os").environ, "PYTHONIOENCODING": "cp1252"}, cwd=ROOT)
    assert r.returncode == 0 and b"33,889.75" in r.stdout


def test_ui_flag_starts_the_app(first, tmp_path, monkeypatch):
    import uvicorn
    from fastapi import FastAPI
    from invoice_agent.__main__ import main
    shutil.copytree(first[1] / "out" / "cache", tmp_path / "cache")  # the start-up run reuses the cache
    got = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: got.update(app=app, **kw))
    assert main(["data", "--out", str(tmp_path), "--ui", "--port", "8123", "--no-second-reader"]) == 0
    assert isinstance(got["app"], FastAPI) and got["port"] == 8123 and got["host"] == "127.0.0.1"


def test_rerun_uses_cache_and_same_result(first, monkeypatch):
    res, base = first

    def boom(*a, **k):
        raise AssertionError("a cached file was read again")
    for mod, name in ((read_image, "ocr_rows"), (read_image, "pdf_lines"), (read_pdf, "pdf_lines"),
                      (read_image, "read_document"), (pipeline, "read_document")):
        monkeypatch.setattr(mod, name, boom, raising=False)
    again = pipeline.run(Path("data"), base / "out", False, False, state_dir=base / "state")
    assert again.totals == res.totals
    assert [(d.source_file, d.pay_now, d.hold, d.status) for d in again.decisions] == \
           [(d.source_file, d.pay_now, d.hold, d.status) for d in res.decisions]


def test_totals_match_the_spec(first):
    res, _ = first
    assert res.totals == {"billed": D("37385.65"), "pay_now": D("33889.75"), "hold": D("3495.90"), "paid_before": D("0")}
    assert res.second_reader == "off"


def test_cache_entry_with_another_version_is_ignored(first, monkeypatch):
    res, base = first
    cache = base / "out" / "cache"
    files = sorted(cache.glob("*.json"))
    assert len(files) == 10
    f = files[0]
    saved = f.read_text(encoding="utf-8")
    entry = json.loads(saved)
    entry["version"] = entry["version"] + 99
    f.write_text(json.dumps(entry), encoding="utf-8")
    calls = []
    real = pipeline.read_document
    monkeypatch.setattr(pipeline, "read_document", lambda p, m: (calls.append(Path(p).name), real(p, m))[1])
    try:
        pipeline.run(Path("data"), base / "out", False, False, state_dir=base / "state")
    finally:
        f.write_text(saved, encoding="utf-8")
    assert len(calls) == 1  # only the file whose entry had another version


def test_register_untouched_without_commit(first, tmp_path):
    _, base = first
    st = tmp_path / "state"
    shutil.copytree(ROOT / "state", st)
    reg = st / "paid_register.csv"
    before = reg.read_bytes()
    shutil.copytree(base / "out" / "cache", tmp_path / "out" / "cache")
    pipeline.run(Path("data"), tmp_path / "out", False, False, state_dir=st)
    assert reg.read_bytes() == before
    res = pipeline.run(Path("data"), tmp_path / "out", False, True, state_dir=st)
    rows = list(csv.DictReader(reg.open(newline="", encoding="utf-8")))
    assert len(rows) == 7 == sum(1 for d in res.decisions if d.pay_now != 0)  # six bills paid and the credit taken
    assert sum(D(r["amount_paid"]) for r in rows) == D("33889.75")
    # the real register in the repo is still the one that ships
    assert (ROOT / "state" / "paid_register.csv").read_bytes() == before
    # a second committed run pays nothing again: fully paid bills and the credit are left out, and the
    # partly-paid bills keep only their held rupees
    again = pipeline.run(Path("data"), tmp_path / "out", False, True, state_dir=st)
    assert sum(1 for d in again.decisions if d.status == "duplicate") == 4  # GB-2611, its photo, PR-INV-556, the credit
    assert not any(d.pay_now != 0 for d in again.decisions)
    t = again.totals  # billed = paid earlier + pay now + hold still holds
    assert (t["paid_before"], t["pay_now"], t["hold"], t["billed"]) == (D("25273.75"), D("0"), D("3495.90"), D("28769.65"))
    assert len(list(csv.DictReader(reg.open(newline="", encoding="utf-8")))) == 7


def test_payment_run_files(first):
    _, base = first
    out = base / "out"
    rows = list(csv.DictReader((out / "payment_run.csv").open(newline="", encoding="utf-8-sig")))
    assert list(rows[0]) == ["document", "supplier", "number", "billed", "pay_now", "hold", "status", "reason"]
    assert len(rows) == 11
    tot = rows[-1]
    assert (tot["billed"], tot["pay_now"], tot["hold"]) == ("37385.65", "33889.75", "3495.90")
    md = (out / "payment_run.md").read_text(encoding="utf-8")
    assert "37,385.65" in md and "33,889.75" in md and "3,495.90" in md


def test_json_schema_per_bill(first):
    _, base = first
    j = json.loads((base / "out" / "json" / "NDD-4471.json").read_text(encoding="utf-8"))
    for k in ("source_file", "doc_type", "supplier", "number", "date", "date_flag", "po_ref", "against_invoice",
              "currency", "supplier_gstin", "gstin_valid", "lines", "tax_lines", "subtotal",
              "grand_total_printed", "grand_total_computed", "read_gate", "second_reader", "file_sha256", "decision"):
        assert k in j, k
    for k in ("supplier", "number", "date", "grand_total_printed", "subtotal"):
        assert set(j[k]) == {"value", "source", "validated_by", "evidence", "confidence"}, k
    ln = j["lines"][0]
    for k in ("description", "qty", "unit", "rate", "gst_pct_printed", "amount_printed"):
        assert set(ln[k]) == {"value", "source", "validated_by", "evidence", "confidence"}, k
    for k in ("item_code", "map_confidence", "map_method", "qty_base"):
        assert k in ln
    assert isinstance(j["grand_total_printed"]["value"], str) and j["date"]["value"].count("-") == 2
    assert j["decision"]["pay_now"] == "9850.00" and j["decision"]["hold"] == "270.40"
    assert j["decision"]["findings"] and j["decision"]["reason"]
    assert j["second_reader"]["status"] == "off"
    assert ln["amount_printed"]["confidence"] == "high" and "arithmetic" in ln["amount_printed"]["validated_by"]
    assert ln["amount_printed"]["source"] == "pdf_text"


def test_review_queue_and_whatsapp(first):
    _, base = first
    out = base / "out"
    rows = list(csv.DictReader((out / "review_queue.csv").open(newline="", encoding="utf-8-sig")))
    assert rows and "money_held" in rows[0]
    assert {r["money_held"] for r in rows} <= {"yes", "no"}
    wa = (out / "whatsapp_drafts.md").read_text(encoding="utf-8")
    assert "FCM/0951" in wa and "Reply" in wa and "1,250" in wa


def test_held_credit_note_says_credit_not_yet_taken(tmp_path):
    from invoice_agent.models import Decision, Finding
    from invoice_agent.report import write_payment_run

    class R:
        decisions = [Decision("cn.pdf", "x", "Nandi Dairy", "CN-1", D("-231"), D("0"), D("-231"), "ask", "needs_answer",
                              [Finding("NEEDS_PERSON", D("-231"), None, {"variant": "credit"})], "Held.", [])]
        totals = {"billed": D("-231"), "pay_now": D("0"), "hold": D("-231")}
    write_payment_run(R, tmp_path)
    row = list(csv.DictReader((tmp_path / "payment_run.csv").open(newline="", encoding="utf-8-sig")))[0]
    assert row["status"] == "credit not yet taken" and "Credit not yet taken" in row["reason"]


def test_person_correction_shows_in_json_as_person(tmp_path):
    from invoice_agent.report import doc_json
    from invoice_agent.models import Decision
    from invoice_agent.ledger import apply_corrections
    from invoice_agent.master import load_master
    from tests.conftest import entry
    m = load_master(Path("data"))
    shutil.copytree(ROOT / "state", tmp_path / "state")
    res = pipeline.run(Path("data"), tmp_path / "out", False, False, state_dir=tmp_path / "state")
    doc = next(d for d in res.docs if d.source_file == "cash_bill_raju.jpg")
    appr = {doc.file_sha256: [entry("correct_value", value="CB-7", field="number")]}
    fixed = apply_corrections(doc, appr, m)
    assert fixed.number.value == "CB-7" and fixed.number.source == "person"
    d = res.decisions[res.docs.index(doc)]
    j = doc_json(fixed, d)
    assert j["number"]["value"] == "CB-7" and j["number"]["source"] == "person" and j["number"]["confidence"] == "high"


def test_json_confidence_is_field_confidence():
    from invoice_agent.models import Field
    from invoice_agent.report import _fobj
    for f, want in ((Field(1, "ocr", validated_by=["arithmetic"]), "high"),
                    (Field(1, "ocr", validated_by=["second_reader"]), "high"),
                    (Field("a", "person", validated_by=["person"]), "high"),
                    (Field(1, "ocr", validated_by=["item_master"]), "medium"),
                    (Field(1, "ocr"), "low")):
        assert _fobj(f)["confidence"] == want == f.confidence


# ---- second reader and cache ---------------------------------------------------------------------------

def _data_with(tmp_path, names):
    """A data folder (master files copied) holding only the named bills."""
    d = tmp_path / "data"
    shutil.copytree(ROOT / "data", d, ignore=shutil.ignore_patterns("invoices"))
    (d / "invoices").mkdir()
    for n in names:
        shutil.copy(ROOT / "data" / "invoices" / n, d / "invoices" / n)
    return d


def test_second_reader_on_cached_run_calls_only_the_model(first, tmp_path, monkeypatch):
    _, base = first
    shutil.copytree(base / "out" / "cache", tmp_path / "out" / "cache")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    calls = []

    def fake(doc, path, pdf_text=None, client=None, master=None):
        import copy
        calls.append(Path(path).name)
        c = copy.deepcopy(doc)
        c.second_reader = "on"
        return c

    def boom(*a, **k):
        raise AssertionError("local read repeated")
    monkeypatch.setattr(pipeline, "apply_second_reader", fake)
    monkeypatch.setattr(pipeline, "read_document", boom)
    res = pipeline.run(Path("data"), tmp_path / "out", True, False, state_dir=base / "state")
    assert len(calls) == 10 and res.second_reader == "on"
    calls.clear()  # compared entries are now cached: no model call at all
    res = pipeline.run(Path("data"), tmp_path / "out", True, False, state_dir=base / "state")
    assert calls == [] and res.second_reader == "on"
    # --no-second-reader after a compared run returns the local doc
    res = pipeline.run(Path("data"), tmp_path / "out", False, False, state_dir=base / "state")
    assert res.second_reader == "off" and all(d.second_reader == "off" for d in res.docs)


def test_failed_second_reader_call_is_not_cached(first, tmp_path, monkeypatch):
    _, base = first
    shutil.copytree(base / "out" / "cache", tmp_path / "out" / "cache")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    mode = {"ok": False}

    def fake(doc, path, pdf_text=None, client=None, master=None):
        import copy
        c = copy.deepcopy(doc)
        c.second_reader = "on" if mode["ok"] else "failed"
        return c
    monkeypatch.setattr(pipeline, "apply_second_reader", fake)
    res = pipeline.run(Path("data"), tmp_path / "out", True, False, state_dir=base / "state")
    assert res.second_reader == "failed"
    assert all(json.loads(f.read_text(encoding="utf-8"))["compared"] is None
               for f in (tmp_path / "out" / "cache").glob("*.json"))
    mode["ok"] = True  # the next run tries again
    assert pipeline.run(Path("data"), tmp_path / "out", True, False, state_dir=base / "state").second_reader == "on"


# ---- unexpected input must not crash -------------------------------------------------------------------

def test_bad_files_are_reported_not_fatal(tmp_path):
    d = _data_with(tmp_path, ["GB-2611.pdf"])
    (d / "invoices" / "broken.pdf").write_bytes(b"not a pdf")
    (d / "invoices" / "broken.png").write_bytes(b"not an image")
    (d / "invoices" / "notes.txt").write_text("hello")
    res = pipeline.run(d, tmp_path / "out", False, False, state_dir=tmp_path / "state")
    assert [x.source_file for x in res.decisions] == ["GB-2611.pdf"]
    assert sorted(n for n, _ in res.unreadable) == ["broken.pdf", "broken.png"]
    rq = (tmp_path / "out" / "review_queue.csv").read_text(encoding="utf-8-sig")
    assert "FILE_NOT_READ" in rq and "broken.png" in rq and "notes.txt" not in rq


@pytest.mark.parametrize("make", [True, False])
def test_empty_or_missing_invoices_folder(tmp_path, make):
    d = _data_with(tmp_path, [])
    if not make:
        (d / "invoices").rmdir()
    res = pipeline.run(d, tmp_path / "out", False, False, state_dir=tmp_path / "state")
    assert res.decisions == [] and res.totals["pay_now"] == 0
    assert list((tmp_path / "out" / "json").glob("*.json")) == []


def test_missing_master_files_give_one_line_error(tmp_path):
    (tmp_path / "data").mkdir()
    r = subprocess.run([sys.executable, "-m", "invoice_agent", str(tmp_path / "data"), "--out", str(tmp_path / "o")],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 2 and "Traceback" not in r.stderr
    assert "item_master.csv" in r.stderr and len(r.stderr.strip().splitlines()) == 1

