"""The demo app (spec §5.8). Every test runs on a private copy of data/, outputs/ and state/."""
import csv
import hashlib
import re
import shutil
from decimal import Decimal as D
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from invoice_agent import pipeline
from invoice_agent.money import fmt_inr
from invoice_agent.web.app import create_app

ROOT = Path(__file__).resolve().parent.parent


def sha_of(name: str) -> str:
    return hashlib.sha256((ROOT / "data" / "invoices" / name).read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def warm(tmp_path_factory):
    """One copy of data/, outputs/ and state/ with a warm read cache; each test copies it again."""
    base = tmp_path_factory.mktemp("web")
    for n in ("data", "outputs", "state"):
        shutil.copytree(ROOT / n, base / n)
    pipeline.run(base / "data", base / "outputs", False, False, state_dir=base / "state")
    return base


@pytest.fixture
def paths(warm, tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for n in ("data", "outputs", "state"):
        shutil.copytree(warm / n, tmp_path / n)
    return tmp_path


@pytest.fixture
def client(paths):
    app = create_app(paths / "data", paths / "outputs", False, state_dir=paths / "state")
    with TestClient(app) as c:
        yield c


@pytest.fixture
def out(paths):
    return paths / "outputs"


def totals(client):
    return client.get("/api/run").json()["totals"]


# ---- the brief's tests -----------------------------------------------------------------------------------

def test_api_run_totals(client):
    j = client.get("/api/run").json()
    assert j["totals"]["pay_now"] == "33889.75" and j["totals"]["hold"] == "3495.90"


def test_home_matches_csv(client, out):
    page = client.get("/").text
    rows = list(csv.reader((out / "payment_run.csv").open(encoding="utf-8-sig")))
    total = next(r for r in rows if r[0] == "TOTAL")
    for cell in total[3:6]:
        assert fmt_inr(D(cell)) in page
    assert "₹33,889.75" in page


def test_approval_moves_freshcut(client):
    sha = sha_of("FCM-0951.pdf")
    r = client.post("/api/approvals", json={"sha256": sha, "action_id": "pay_last_agreed", "amount": "1200"})
    assert r.status_code == 200
    assert r.json()["pay_now"] == "1200.00" and totals(client)["pay_now"] == "35089.75"


def test_upload_same_file_twice_no_double_pay(client, paths):
    before = totals(client)
    data = (paths / "data" / "invoices" / "GB-2611.pdf").read_bytes()
    for name in ("GB-2611.pdf", "GB-2611 copy.pdf"):
        r = client.post("/api/bills", files={"file": (name, data, "application/pdf")})
        assert r.status_code == 200 and r.json()["sha256"] == sha_of("GB-2611.pdf")
        assert r.json()["added"] is False and r.json()["same_as"] == "GB-2611.pdf"
    assert totals(client) == before
    assert len(list((paths / "data" / "invoices").iterdir())) == 10


def test_bill_page_shows_both_reads(client):
    page = client.get(f"/bills/{sha_of('GB-2688_scan.png')}").text
    assert "What each reader saw" in page and "only one reader" in page


def test_no_external_requests(client):
    sha = sha_of("GB-2688_scan.png")
    pages = [client.get(u).text for u in ("/", "/upload", f"/bills/{sha}", "/static/style.css")]
    for text in pages:
        assert "googleapis" not in text
        assert not re.search(r"""(?:src|href)\s*=\s*["']?(?:https?:)?//""", text)
        assert not re.search(r"url\(\s*['\"]?(?:https?:)?//", text)
        assert not re.search(r"@import", text)


# ---- approvals -------------------------------------------------------------------------------------------

def test_bad_amount_is_a_clear_400(client):
    sha = sha_of("FCM-0951.pdf")
    for bad in ("abc", "-5", "NaN"):
        r = client.post("/api/approvals", json={"sha256": sha, "action_id": "pay_last_agreed", "amount": bad})
        assert r.status_code == 400
        msg = r.json()["error"]
        assert "amount" in msg and "\n" not in msg
    assert totals(client)["pay_now"] == "33889.75"


def test_answer_not_offered_is_refused(client):
    r = client.post("/api/approvals", json={"sha256": sha_of("GB-2611.pdf"), "action_id": "pay_billed"})
    assert r.status_code == 400 and "not offered" in r.json()["error"]
    r = client.post("/api/approvals", json={"sha256": "0" * 64, "action_id": "pay_billed"})
    assert r.status_code == 404


def test_form_approval_redirects_with_a_note_in_the_buttons_words(client, paths):
    sha = sha_of("FCM-0951.pdf")
    home = client.get("/").text
    assert "Pay ₹1,200</button>" in home
    r = client.post("/answers", data={"sha256": sha, "action_id": "pay_last_agreed", "amount": "1200.00",
                                      "page": "run"})
    assert r.status_code == 200 and str(r.url).startswith("http://testserver/")
    assert "Approved: pay ₹1,200 to FreshCut Meats" in r.text
    assert "₹35,089.75" in r.text
    entry = __import__("json").loads((paths / "state" / "approvals.json").read_text(encoding="utf-8"))[sha][0]
    assert entry["who"] == "owner" and entry["amount"] == "1200.00"
    assert "Approved: pay" not in client.get("/").text  # the note shows once


def test_form_bad_amount_shows_one_line_not_500(client):
    r = client.post("/answers", data={"sha256": sha_of("FCM-0951.pdf"), "action_id": "pay_last_agreed",
                                      "amount": "12,00x", "page": "run"})
    assert r.status_code == 200 and "is not a rupee amount" in r.text


def test_store_manager_correction_is_recorded_as_store_manager(client, paths):
    sha = sha_of("cash_bill_raju.jpg")
    r = client.post("/api/approvals", json={"sha256": sha, "action_id": "correct_value", "field": "number",
                                            "value": "R-17"})
    assert r.status_code == 200, r.text
    entry = __import__("json").loads((paths / "state" / "approvals.json").read_text(encoding="utf-8"))[sha][0]
    assert entry["who"] == "store manager" and entry["value"] == "R-17"


def test_owner_answer_is_recorded_as_owner(client, paths):
    sha = sha_of("SGT-2026-118.pdf")
    r = client.post("/api/approvals", json={"sha256": sha, "action_id": "approve_line", "line_no": 5})
    assert r.status_code == 200 and r.json()["pay_now"] == "10851.75"
    entry = __import__("json").loads((paths / "state" / "approvals.json").read_text(encoding="utf-8"))[sha][0]
    assert entry["who"] == "owner"


# ---- upload ----------------------------------------------------------------------------------------------

def test_upload_rejects_other_file_types(client, paths):
    r = client.post("/api/bills", files={"file": ("notes.exe", b"MZ", "application/octet-stream")})
    assert r.status_code == 400 and ".exe" in r.json()["error"]
    assert not (paths / "data" / "invoices" / "notes.exe").exists()


def test_upload_name_is_sanitised_and_never_overwrites(client, paths):
    inv = paths / "data" / "invoices"
    png = (inv / "GB-2688_scan.png").read_bytes()
    other = png + b"\0"  # a different file, still a readable picture
    r = client.post("/api/bills", files={"file": ("..\\..\\GB-2611.pdf", b"%PDF-1.4 not really", "application/pdf")})
    assert r.status_code == 200 and r.json()["file"] == "GB-2611-2.pdf"
    assert (inv / "GB-2611.pdf").read_bytes()[:5] == b"%PDF-" and sha_of("GB-2611.pdf") == hashlib.sha256(
        (inv / "GB-2611.pdf").read_bytes()).hexdigest()
    r = client.post("/api/bills", files={"file": ("../../evil/scan.png", other, "image/png")})
    assert r.status_code == 200 and r.json()["file"] == "scan.png"
    assert (inv / "scan.png").exists() and not (paths / "data" / "evil").exists()
    assert sorted(p.parent for p in inv.iterdir()) == [inv] * len(list(inv.iterdir()))


def test_upload_page_form_goes_to_the_bill(client, paths):
    png = (paths / "data" / "invoices" / "GB-2688_scan.png").read_bytes()
    r = client.post("/upload", files={"file": ("GB-2688_scan.png", png, "image/png")})
    assert r.status_code == 200 and f"/bills/{sha_of('GB-2688_scan.png')}" in str(r.url)
    assert "Already here as GB-2688_scan.png, so it was not added again." in r.text


# ---- pages and API ---------------------------------------------------------------------------------------

def test_second_reader_banner_on_every_page(client):
    sha = sha_of("NDD-4471.pdf")
    for u in ("/", "/upload", f"/bills/{sha}"):
        assert "Second reader off: set ANTHROPIC_API_KEY to turn it on" in client.get(u).text


def test_run_page_groups_and_review_list(client):
    page = client.get("/").text
    for h in ("Needs your answer", "Pay part, hold the rest", "Pay in full", "Nothing to pay"):
        assert h in page
    assert "Green Basket Vegetables" in page and "Nandi Dairy Distributors" in page  # names in full
    assert "Information only" in page and "arithmetic check confirms" in page
    assert "<th" not in page or "scope=" in page


def test_api_bill_has_reads_and_decision(client):
    sha = sha_of("NDD-4471.pdf")
    j = client.get(f"/api/bills/{sha}").json()
    assert j["file_sha256"] == sha and j["decision"]["hold"] == "270.40"
    assert j["fields"] and {"field", "local", "second", "status"} <= set(j["fields"][0])
    assert client.get("/api/bills/" + "0" * 64).status_code == 404


def test_bill_image_is_png(client):
    for name in ("NDD-4471.pdf", "GB-2688_scan.png", "cash_bill_raju.jpg"):
        r = client.get(f"/bills/{sha_of(name)}/image")
        assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"


def test_held_credit_note_is_never_a_bare_negative(client, paths, monkeypatch):
    from invoice_agent.web import app as web
    real = web.run_view

    def held(res, *a, **k):
        v = real(res, *a, **k)
        for b in v["bills"]:
            if b["source_file"] == "NDD-CN-212.pdf":
                b["credit_held"] = True
        return v
    monkeypatch.setattr(web, "run_view", held)
    page = client.get("/").text
    i = page.index("NDD-CN-212")
    row = page[i:i + 1500]
    assert "credit not yet taken" in row and "−₹231.00" not in row


def test_person_field_the_ledger_does_not_offer_has_no_button_and_is_refused(client, paths, monkeypatch):
    """A NEEDS_PERSON field outside ledger.offered_fields would be ignored by apply_corrections: no button, 400."""
    from invoice_agent.web import app as web
    monkeypatch.setattr(web, "offered_fields", lambda doc, master: set())
    sha = sha_of("cash_bill_raju.jpg")
    page = client.get("/").text
    i = page.index('id="g-review"')
    assert 'name="action_id" value="correct_value"' not in page[i:]
    assert "Needs a check; re-scan or fix the bill." in page[i:]
    bill = client.get(f"/bills/{sha}").text
    assert 'value="correct_value"' not in bill and "Needs a check; re-scan or fix the bill." in bill
    for aid in ("correct_value", "confirm_value"):
        r = client.post("/api/approvals", json={"sha256": sha, "action_id": aid, "field": "number", "value": "R-17"})
        assert r.status_code == 400 and "not offered" in r.json()["error"]
    r = client.post("/answers", data={"sha256": sha, "action_id": "correct_value", "field": "number",
                                      "value": "R-17", "page": "run"})
    assert "not offered" in r.text and "Corrected" not in r.text
    assert not (paths / "state" / "approvals.json").exists()


def test_offered_person_field_still_has_its_buttons(client):
    page = client.get("/").text
    assert 'name="action_id" value="correct_value"' in page  # Raju's bill number, which the ledger offers


def test_field_row_shows_the_value_in_use_with_the_local_read_as_fine_print(all_docs):
    import copy as _copy
    from invoice_agent.models import Field
    from invoice_agent.web.app import _field_row
    doc = _copy.deepcopy(all_docs["GB-2688_scan"])
    doc.second_reader = "on"
    f = Field(D("13250.65"), "model", "local read: '13250.00' | second reader (high): '13,250.65'")
    doc.disagreements = ["grand_total"]
    r = _field_row("grand_total", f, doc)
    assert (r["value"], r["conf"], r["local"], r["status"]) == ("13250.65", "low", "13250.00", "differ")
    assert r["second"] == "13250.65 (high)"
    doc.disagreements = []
    f = Field(D("5"), "model", "local read: '' | second reader (high): '5'", ["model_high"])
    r = _field_row("grand_total", f, doc)
    assert (r["value"], r["conf"], r["local"], r["status"]) == ("5", "medium", "", "only one reader")
    doc.second_reader = "off"
    r = _field_row("grand_total", Field(D("7"), "ocr"), doc)
    assert (r["value"], r["conf"], r["local"]) == ("7", "", "")


def test_bill_page_shows_value_and_fine_print(client):
    page = client.get(f"/bills/{sha_of('GB-2688_scan.png')}").text
    assert '<th scope="col">Value</th>' in page and "Local read</th>" not in page and "only one reader" in page


@pytest.fixture
def haiku_client(paths, monkeypatch):
    """The app with the second reader on: Haiku (faked) reads bill GB-2688 as GB-2689 and drops line 3."""
    from invoice_agent.second_reader import compare
    from tests.conftest import model_dict_from

    def fake(doc, path, pdf_text=None, client=None, master=None):
        md = model_dict_from(doc)
        if doc.source_file.startswith("GB-2688"):
            md["number"] = "GB-2689"
            md["lines"].pop()
        return compare(doc, md, master)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-real")
    monkeypatch.setattr(pipeline, "apply_second_reader", fake)
    app = create_app(paths / "data", paths / "outputs", True, state_dir=paths / "state")
    with TestClient(app) as c:
        yield c


def test_haiku_on_banner_says_haiku_reads_first(haiku_client):
    page = haiku_client.get("/").text
    assert "Claude Haiku reads every bill first" in page


def test_lines_count_row_shows_both_counts(haiku_client):
    rows = haiku_client.get(f"/api/bills/{sha_of('GB-2688_scan.png')}").json()["fields"]
    r = next(x for x in rows if x["path"] == "lines.count")
    assert (r["value"], r["local"], r["status"]) == ("2", "3", "differ")


def test_confirm_records_the_value_shown(haiku_client, paths):
    import json
    sha = sha_of("GB-2688_scan.png")
    r = haiku_client.post("/api/approvals", json={"sha256": sha, "action_id": "confirm_value", "field": "number"})
    assert r.status_code == 200, r.text
    e = json.loads((paths / "state" / "approvals.json").read_text(encoding="utf-8"))[sha][-1]
    assert (e["field"], e["value"]) == ("number", "GB-2689")
