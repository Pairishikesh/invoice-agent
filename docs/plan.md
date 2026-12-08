# Invoice-to-Procurement Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A one-command Python repo that reads Bean & Leaf Café's 10 supplier bills, checks them against orders, deliveries and the item master with a running ledger, and writes the Friday pay/hold table. It also ships a local demo app with on-screen approvals.

**Architecture:**
- **Free local readers:** pypdf for PDF text, and RapidOCR with deskew and row grouping for images. A PDF with no text layer is rendered and OCR'd.
- **One shared parser** produces per-field records carrying source, evidence and `validated_by`.
- **An optional Haiku second reader** reads every bill; plain code compares the two reads.
- **A read gate** checks the arithmetic.
- **A deterministic ledger** decides pay and hold, and fixed templates write the reasons.
- **FastAPI** serves a JSON API, plus server-rendered pages in the approved v5 look.

**Tech Stack:** Python 3.11, pypdf 7.3.0, rapidocr 3.10.0, onnxruntime 1.32.0, pypdfium2, rapidfuzz, anthropic (optional), FastAPI, uvicorn, Jinja2, python-multipart, pytest, httpx.

**Spec:** `C:\Users\pairi\Documents\Cosmoplex\docs\2026-12-08-invoice-agent-design.md`. Task 1 copies it to `docs/design.md`; read it before any task. UI reference: `C:\Users\pairi\Documents\Cosmoplex\.superpowers\brainstorm\526-1796697689\content\quiet-ledger-v5.html`, which Task 1 copies to `docs/ui-reference.html`.

## Global Constraints

**Repo and setup**
- Repo root: `C:\Users\pairi\Documents\Cosmoplex\invoice-agent`. It is a new git repo on branch `main`, and every commit goes to `main` (the candidate asked for this).
- Run command: `python -m invoice_agent data`. Further flags: `--ui`, `--commit-payments`, `--no-second-reader` and `--out outputs`.
- Pin every dependency exactly (`==`) in `requirements.txt`. No secrets in the repo: the key comes only from the `ANTHROPIC_API_KEY` environment variable. `.env` and `outputs/cache/` are git-ignored.

**Money and reading**
- All money uses `decimal.Decimal`, never float. GST is computed per line, rounded `ROUND_HALF_UP` to 0.01.
- Pay now = min(correct total, printed total), and `pay + hold == billed` for every payable row.
- No model decides pay or hold, maps an item, or does arithmetic. Haiku only reads.
- The model id is `claude-haiku-5-5`, set in `invoice_agent/config.py`.
- The model's self-reported confidence is never used.
- Haiku makes one call per document and is never retried with an error message.

**Code and copy**
- Reasons come only from templates in `reasons.py`. Write them in plain owner language, in sentence case. Rupee format is `₹1,234.50`, with Indian digit grouping above 99,999 (`₹1,25,000.00`).
- Before writing code that uses a library API, fetch its current docs with Context7: FastAPI, the anthropic SDK, rapidocr, pypdfium2. For the anthropic SDK, load the `claude-api` skill.
- Follow the `ponytail` skill (full): the smallest change that fully solves each task.

**Commits**
- End each commit message with the line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. If a Sonnet implementer writes the commit, use `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

**Facts the tests depend on** (verified 2026-12-08):
- pypdf reads all 6 PDFs with correct rows.
- RapidOCR rebuilds every row on the 4 images after deskew. Its misreads are:
  - `1.170.00`, `4.770.00`;
  - GST cell `D`, or missing on 2 rows of GB-2688;
  - `qf 30`;
  - `paíd cash`;
  - `PO Réf`.
- **None of the 5 sample GSTINs on the bills pass the mod-36 checksum** (they are marked "(sample)"). So the GSTIN check is switchable, `--gstin-check official|shape` with default `official` (spec §5.2, approved by the candidate):
  - `shape` is for the demo and the submission run;
  - a GSTIN failing the active check only goes to the review queue and never holds a bill;
  - `SUPPLIER_GSTIN_MISMATCH` fires when two GSTINs that pass the active check differ after confusion-pair cleanup.
  - Known-valid test vector: `27AAPFU0939F1ZV`.
  - Known-invalid: `27AAPFU0939F1ZW`, `29AAJFF0000L1Z0`.

## Review Focus

1. **A scanned PDF with no text layer** (pypdf returns empty text) must be rendered with pypdfium2 and OCR'd, not treated as an empty bill. Test in Task 4.
2. **An unseen invoice with different labels or layout**, e.g. "Invoice No.", "Bill Date", no PO line, an unknown supplier: no crash. The bill is held whole with a plain reason (`NEEDS_PERSON`, `NO_PO` or `NEW_SUPPLIER`). Test in Task 7.
3. **No key, or no network:** the run completes, the second reader shows "off", and the figures are identical to the key-on run for the 10 bills. Test in Task 9.
4. **The same file run twice or uploaded twice:** no duplicate rows and no double pay. The register is untouched unless `--commit-payments` is given. Tests in Tasks 6 and 11.
5. **Amount formats:**
   - `320/-`, `Rs. 1,250`, `₹1,250.00`, `1,25,000.00` (lakh grouping) and `-231.00` all parse;
   - `1.170.00` parses as 1170.00;
   - an unparseable token gives `None` and never `0`.

   Test in Task 1.

---

## File structure

```
invoice-agent/
  README.md  requirements.txt  .gitignore
  data/                      # copy of assignment2_data + tolerances.csv
  state/paid_register.csv    # header only
  docs/design.md  docs/ui-reference.html  docs/plan.md
  invoice_agent/
    __init__.py  __main__.py  config.py
    money.py        # amount parsing, rounding, ₹ formatting
    models.py       # dataclasses shared by all modules
    master.py       # CSV loaders: items, POs, GRNs, tolerances, suppliers
    mapping.py      # item-code mapping and unit/pack conversion
    read_pdf.py     # pypdf text → lines; fallback render+OCR
    read_image.py   # RapidOCR → deskewed rows of text
    dates.py        # date parsing and disambiguation
    parse.py        # rows → ExtractedDoc
    gstin.py        # mod-36 checksum
    gate.py         # read gate
    second_reader.py# Haiku read + field comparison
    duplicates.py   # number normalisation, duplicate detection
    register.py     # paid register read/append
    ledger.py       # checks, findings, decisions
    reasons.py      # finding → sentence templates
    approvals.py    # approvals.json load/apply/save
    pipeline.py     # orchestration + cache
    report.py       # JSON, payment_run.md/.csv, review_queue.csv, whatsapp_drafts.md
    web/app.py  web/templates/*.html  web/static/style.css  web/static/fonts/*
  eval/truth.json  eval/accuracy.py
  tests/  (one test file per module, plus test_end_to_end.py and test_web.py)
```

**Shared types (`models.py`, Task 1).** Every later task uses these names exactly.

```python
@dataclass
class Field:            # one extracted value
    value: Any
    source: str          # "pdf_text" | "ocr" | "model" | "person"
    evidence: str = ""   # raw text + row index, e.g. "row 3: '1.170.00'"
    validated_by: list[str] = field(default_factory=list)
    @property
    def confidence(self) -> str: ...  # "high" if {"arithmetic","second_reader","person"} ∩ validated_by, "medium" if validated_by non-empty, else "low"

@dataclass
class Line:
    no: int
    description: Field
    qty: Field; unit: Field; rate: Field; gst_pct: Field; amount: Field
    item_code: str | None = None; map_method: str = ""; map_confidence: float = 0.0
    qty_base: Decimal | None = None; rate_base: Decimal | None = None

@dataclass
class ExtractedDoc:
    source_file: str; file_sha256: str; doc_kind: str   # "pdf" | "scan" | "photo" | "handwritten"
    doc_type: Field   # "invoice" | "credit_note" | "cash_bill" | "unknown"
    supplier: Field; supplier_gstin: Field; number: Field; date: Field; date_flag: str
    po_ref: Field; against_invoice: Field; paid_marker: bool
    lines: list[Line]; tax_lines: list[tuple[str, Field]]
    subtotal: Field; grand_total: Field
    gate_failures: list[str] = field(default_factory=list)
    second_reader: str = "off"           # "on" | "off" | "failed"
    disagreements: list[str] = field(default_factory=list)  # field paths, e.g. "lines[2].rate"

@dataclass
class Finding:
    code: str; amount: Decimal; line_no: int | None; facts: dict

@dataclass
class Decision:
    source_file: str; file_sha256: str; supplier: str; number: str | None
    billed: Decimal; pay_now: Decimal; hold: Decimal
    status: str   # "pay" | "part" | "hold" | "ask" | "duplicate" | "paid" | "credit"
    group: str    # "needs_answer" | "part" | "full" | "nothing"
    findings: list[Finding]; reason: str; owner_actions: list[dict]
```

`doc_kind` comes from the file name and extension: `.pdf` → pdf; a `.jpg` whose name starts `IMG-` or `WA` → photo; `cash_bill*` → handwritten; any other image → scan. This is a labelling rule for the accuracy report only.

---

### Task 1: Repo scaffold, data, money parsing, shared models

**Files:**
- Create: `README.md` (stub), `requirements.txt`, `.gitignore`, `invoice_agent/__init__.py`, `invoice_agent/config.py`, `invoice_agent/money.py`, `invoice_agent/models.py`, `data/**` (copied), `data/tolerances.csv`, `state/paid_register.csv`, `docs/design.md`, `docs/ui-reference.html`, `docs/plan.md`
- Test: `tests/test_money.py`

**Interfaces:**
- Produces:
  - `parse_amount(text: str) -> Decimal | None`
  - `r2(x: Decimal) -> Decimal` (ROUND_HALF_UP to 0.01)
  - `fmt_inr(x: Decimal) -> str`
  - the dataclasses above
  - `config.MODEL_ID = "claude-haiku-5-5"`, `config.OCR_MIN_SCORE = 0.85`, `config.TOTAL_TOLERANCE = Decimal("1.00")`, `config.TAX_TOLERANCE = Decimal("0.05")`, `config.LINE_TOLERANCE = Decimal("0.01")`

- [ ] **Step 1: Create the repo.**
  - `git init -b main` in `C:\Users\pairi\Documents\Cosmoplex\invoice-agent`.
  - Copy `C:\Users\pairi\AppData\Local\Temp\claude\s\733138850128\scratchpad\a2data\Rishikesh_Pai_Assessment_Data\assignment2_data\*` to `data/`. If that scratch copy is gone, unzip `C:\Users\pairi\Documents\Cosmoplex\Rishikesh_Pai_Assessment_Data.zip` again.
  - Copy the spec to `docs/design.md`, the v5 mockup to `docs/ui-reference.html`, and this plan to `docs/plan.md`.
  - Write `data/tolerances.csv` as `supplier,item_code,price_over_pct,qty_over_pct` / `*,*,0,0`.
  - Write `state/paid_register.csv` as the header line `supplier,number_norm,amount_paid,file_sha256,run_date`.
  - `.gitignore`: `.venv/`, `outputs/cache/`, `.env`, `__pycache__/`, `.superpowers/`.
- [ ] **Step 2: Install the packages.** Create `.venv` and `pip install` the Tech Stack packages, then write `requirements.txt` with `==` pins for the top-level packages at the installed versions. Keep `pypdf==7.3.0`, `rapidocr==3.10.0` and `onnxruntime==1.32.0` exactly.
- [ ] **Step 3: Write the failing tests** in `tests/test_money.py`:

```python
@pytest.mark.parametrize("raw,expected", [
    ("2,575.00", "2575.00"), ("1.170.00", "1170.00"), ("4.770.00", "4770.00"),
    ("320/-", "320"), ("Rs. 1,250", "1250"), ("₹1,250.00", "1250.00"),
    ("1,25,000.00", "125000.00"), ("-231.00", "-231.00"), ("0.5", "0.5"), ("6.5", "6.5"),
])
def test_parse_amount(raw, expected): assert parse_amount(raw) == Decimal(expected)

@pytest.mark.parametrize("raw", ["", "D", "kg", "abc", "--"])
def test_parse_amount_unreadable_is_none(raw): assert parse_amount(raw) is None

def test_r2_half_up(): assert r2(Decimal("262.125")) == Decimal("262.13")
def test_fmt_inr(): assert fmt_inr(Decimal("125000")) == "₹1,25,000.00" and fmt_inr(Decimal("-231")) == "−₹231.00"
def test_field_confidence():
    assert Field(1, "ocr", validated_by=["arithmetic"]).confidence == "high"
    assert Field(1, "ocr", validated_by=["item_master"]).confidence == "medium"
    assert Field(1, "ocr").confidence == "low"
```

- [ ] **Step 4:** Run `pytest tests/test_money.py -v`. Expected: FAIL (module not found).
- [ ] **Step 5: Implement `money.py`, `models.py` and `config.py`.**
  - **`parse_amount` rule:** strip `₹`, `Rs.`, `Rs`, `/-` and spaces. If several `.` or `,` remain and the last group has 2 digits, that last mark is the decimal and the others are thousands separators. Otherwise `,` is a thousands separator. Return `None` when no digit is left.
  - **`fmt_inr`** uses the Unicode minus `−`.
- [ ] **Step 6:** Run `pytest -v`. Expected: PASS.
- [ ] **Step 7: Commit** with the message "Scaffold repo, data, money parsing and shared models".

---

### Task 2: Master data loaders, unit conversion and item mapping

**Files:**
- Create: `invoice_agent/master.py`, `invoice_agent/mapping.py`
- Test: `tests/test_mapping.py`

**Interfaces:**
- Consumes: `Decimal` and `models.Line` (Task 1).
- Produces:
  - `load_master(data_dir: Path) -> Master`. `Master` has:
    - `items: dict[str, Item]`, where `Item` has `code`, `name`, `base_unit`, `gst_pct: Decimal` and `aliases: list[str]`;
    - `po_lines: list[PoLine]`, with `po_id`, `po_date`, `supplier`, `item_code`, `qty`, `unit`, `rate`;
    - `grn_rows: list[GrnRow]`, with `grn_id`, `received_on`, `supplier`, `po_id | None`, `item_code | None`, `qty`, `unit`, `remarks`;
    - `tolerances: list[Tolerance]` and `suppliers: list[str]`.
  - `norm_text(s: str) -> str` lowercases, strips accents, drops parenthetical text, and drops everything except `[a-z0-9 ]`. Keep the parenthetical size text separately for `pack_size`.
  - `UNIT_SYNONYMS = {"pcs": "piece", "pc": "piece", "nos": "piece", "ltr": "L", "l": "L", "kgs": "kg"}`
  - `class UnknownUnit(Exception)`
  - `to_base(qty: Decimal, unit: str, rate: Decimal, description: str, item: Item) -> tuple[Decimal, Decimal]` returns `(qty_base, rate_base)`.
    - If the unit is not the base unit, the pack size comes from an alias `(= N unit)` or from description text matching `(\d+(?:\.\d+)?)\s*(g|kg|ml|l)\s*pack` or `tray\s*[oq]f\s*(\d+)`.
    - Otherwise it raises `UnknownUnit`.
  - `map_item(description: str, supplier: str, qty: Decimal | None, unit: str | None, rate: Decimal | None, master: Master) -> tuple[str | None, float, str]` returns `(code, confidence, method)`:
    - an exact normalised alias or name gives 1.0 `"alias"`;
    - exactly one PO line of that supplier with the same qty, unit (after synonyms) and rate gives 0.9 `"po_match"`;
    - a rapidfuzz `token_set_ratio` ≥ 90 against the aliases gives 0.8 `"fuzzy"`;
    - otherwise `(None, 0.0, "unmapped")`.
  - `supplier_match(name: str, master: Master) -> str | None` is rapidfuzz ≥ 85 against known suppliers.

- [ ] **Step 1: Write the failing tests:**

```python
def test_butter_pack_to_kg(m):  # 8 packs × ₹260 → 4 kg × ₹520
    assert to_base(D("8"), "pack", D("260"), "Butter 500g pack", m.items["DAI-BTR"]) == (D("4.0"), D("520"))
def test_egg_tray_ocr_qf(m):     # OCR reads "tray qf 30"
    assert to_base(D("6"), "tray", D("195"), "Eggs (tray qf 30)", m.items["EGG-EGG"]) == (D("180"), D("6.5"))
def test_pcs_synonym(m):
    assert to_base(D("500"), "pcs", D("6"), "Takeaway box 500ml", m.items["PKG-BOX"]) == (D("500"), D("6"))
def test_unknown_unit_raises(m):
    with pytest.raises(UnknownUnit): to_base(D("10"), "kattu", D("8"), "Pudina", m.items["VEG-COR"])
def test_alias_map(m): assert map_item("Onion (Nashik)", "Green Basket Vegetables", None, None, None, m)[:2] == ("VEG-ONI", 1.0)
def test_po_corroboration_maps_hindi_names(m):
    for desc, qty, unit, rate, code in [("Tamatar (hybrid)", "20", "kg", "40", "VEG-TOM"), ("Aloo", "20", "kg", "30", "VEG-POT"), ("Kothmir", "30", "bunch", "10", "VEG-COR")]:
        assert map_item(desc, "Green Basket Vegetables", D(qty), unit, D(rate), m) == (code, 0.9, "po_match")
def test_unmapped_items(m):
    assert map_item("Cardamom (green)", "Shree Ganesh Traders", D("0.5"), "kg", D("2400"), m)[0] is None
    assert map_item("Pudina", "Raju Fresh Greens", D("10"), "kattu", D("8"), m)[0] is None
def test_supplier_match(m): assert supplier_match("GreenBasket Vegetables", m) == "Green Basket Vegetables"
```

- [ ] **Step 2:** Run `pytest tests/test_mapping.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `master.py` and `mapping.py`** to the interfaces above. CSV quantities and rates are `Decimal`, and dates are `datetime.date`.
- [ ] **Step 4:** Run `pytest -v`. Expected: PASS.
- [ ] **Step 5: Commit** with the message "Load master data; add unit conversion and item mapping".

---

### Task 3: PDF reader, date parsing, shared parser (PDFs)

**Files:**
- Create: `invoice_agent/read_pdf.py`, `invoice_agent/dates.py`, `invoice_agent/parse.py`
- Test: `tests/test_parse_pdf.py`, `tests/test_dates.py`

**Interfaces:**
- Consumes: `parse_amount`, `Field`, `Line`, `ExtractedDoc` (Task 1); `Master` and `supplier_match` (Task 2).
- Produces:
  - `pdf_lines(path: Path) -> list[str]` returns the pypdf text split into lines. It returns `[]` if there is no text layer.
  - `parse_date(raw: str, hint_dates: list[date], run_year: int, stated_format: str | None) -> tuple[date | None, str]`. The flag is one of `""`, `"year_inferred"` or `"ambiguous"`.
  - `parse_rows(rows: list[str], source: str, source_file: Path, master: Master) -> ExtractedDoc`. `rows` is one string per visual row, and `source` is `"pdf_text"` or `"ocr"`.
    - `file_sha256` is the SHA-256 of the file's bytes, or of the joined rows when the file does not exist (as in tests).
  - `tests/conftest.py` fixtures:
    - `m` is `load_master(Path("data"))`;
    - `docs` is the 6 PDFs parsed by stem (Task 3), and from Task 4 also the 4 images;
    - `all_docs` is all 10 through `read_document`, gated (Task 5 on);
    - `dec` is `by_file(decide(...))` (Task 7 on);
    - helpers `finding(decision, code)` and `by_file(decisions)`, keyed by file stem.
- **Parser rules (spec §5.1):**
  - **Doc type:** keywords `TAX INVOICE`/`BILL OF SUPPLY` → invoice, `CREDIT NOTE` → credit_note. A free-form `x … =` line with no table header → cash_bill. Anything else → unknown.
  - **Header regexes, case-insensitive, accent-stripped:**
    - number: `\b(?:No|Invoice No|Bill No)\.?\s*[:#]?\s*([A-Z0-9][A-Z0-9/\-]+)`;
    - date: `Date:?\s*([0-9]{1,2}[/-][0-9A-Za-z]{1,3}(?:[/-][0-9]{2,4})?)` — this must cope with `29/11/2026Bill to:`;
    - PO: `\b(?:PO\s*R[ée]f|PO|Order)\s*:?\s*(PO-\d+)` or a bare `\bPO-\d+\b`;
    - against invoice: `Against invoice\s+(\S+)`;
    - GSTIN: `GSTIN\s+([0-9A-Z]{15})`;
    - paid marker: `\bpaid\s+(?:in\s+)?cash\b`.
  - **Supplier:** the bill is addressed to `Bean & Leaf`, so the supplier is the first row that doesn't contain "Bean & Leaf". It is matched with `supplier_match` and kept as printed when there is no match.
  - **Table row:** `^(?:\d+\s+)?(?P<desc>.+?)\s+(?P<qty>-?\d+(?:\.\d+)?)\s+(?P<unit>[A-Za-z]+)\s+(?P<rate>[\d,\.]+)\s+(?:(?P<gst>\S{1,3})\s+)?(?P<amount>-?[\d,\.]+)$`. A GST token that is not an integer from 0 to 28 → `gst_pct=Field(None, …)`.
  - **Cash line:** `^(?P<desc>[A-Za-z][A-Za-z ]+?)\s+(?P<qty>\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-z]+)\s*[x×]\s*(?P<rate>[\d.]+)\s*=\s*(?P<amount>[\d.]+)`.
  - **Totals:** `Sub-total`, `Grand total`, `Total` and `(C|S|I)GST ... amount`. Tax lines may contain `on 1,320.00`.
  - **Rows to ignore:** footer rows (`Payment within`, `Synthetic document`, `Subject to`) and header rows (`Description`, `Qty`).
  - **Evidence:** every `Field.evidence = f"row {i}: '{raw_token}'"`.

- [ ] **Step 1: Write the failing tests** (`m` = the master fixture; `docs` = parsed PDFs by stem):

```python
def test_dates():
    assert parse_date("11/25/2026", [], 2026, "MM/DD/YYYY") == (date(2026,11,25), "")
    assert parse_date("25-Nov-2026", [], 2026, None) == (date(2026,11,25), "")
    assert parse_date("23-11-2026", [], 2026, None) == (date(2026,11,23), "")
    assert parse_date("28/11", [], 2026, None) == (date(2026,11,28), "year_inferred")
    assert parse_date("05/06/2026", [], 2026, None)[1] == "ambiguous"
    assert parse_date("05/11/2026", [date(2026,11,4)], 2026, None) == (date(2026,11,5), "")  # PO/GRN window picks DD/MM

def test_sgt_header_and_lines(docs):
    d = docs["SGT-2026-118"]
    assert (d.supplier.value, d.number.value, d.date.value, d.po_ref.value) == ("Shree Ganesh Traders", "SGT/2026/118", date(2026,11,25), "PO-1104")
    assert [(l.description.value, l.qty.value, l.unit.value, l.rate.value, l.amount.value) for l in d.lines][1] == ("Sunflower oil (refined)", D("15"), "L", D("165.00"), D("2475.00"))
    assert d.grand_total.value == D("11009.25") and len(d.lines) == 5
def test_fcm0951_glued_date(docs): assert docs["FCM-0951"].date.value == date(2026,11,29) and docs["FCM-0951"].po_ref.value is None
def test_credit_note(docs):
    d = docs["NDD-CN-212"]; assert d.doc_type.value == "credit_note" and d.against_invoice.value == "NDD-4471" and d.lines[0].amount.value == D("-220.00")
def test_bare_po_ref(docs): assert docs["PR-INV-556"].po_ref.value == "PO-1105"
def test_all_six_pdfs_parse(docs): assert all(d.lines and d.grand_total.value is not None for d in docs.values())
```

- [ ] **Step 2:** Run `pytest tests/test_parse_pdf.py tests/test_dates.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `pdf_lines`, `parse_date` and `parse_rows`.
  - The date hint window is ±14 days around the PO/GRN dates for the bill's PO ref, or around the supplier's GRN dates.
  - A bill that states `Date format MM/DD/YYYY` passes `stated_format`.
- [ ] **Step 4:** Run `pytest -v`. Expected: PASS.
- [ ] **Step 5: Commit** with the message "Read PDF text and parse bills".

---

### Task 4: Image reader (deskew + rows) and scanned-PDF fallback

**Files:**
- Create: `invoice_agent/read_image.py`
- Modify: `invoice_agent/read_pdf.py` (fallback)
- Test: `tests/test_parse_images.py`

**Interfaces:**
- Consumes: `parse_rows` (Task 3).
- Produces:
  - `ocr_rows(path_or_array) -> list[tuple[str, float]]` returns one row string (tokens joined by single spaces, left to right) and the minimum OCR score of that row.
  - `read_document(path: Path, master: Master) -> ExtractedDoc` routes:
    - `.pdf` with text → `parse_rows(pdf_lines, "pdf_text")`;
    - `.pdf` without text → render page 1 with pypdfium2 at scale 200/72, then `ocr_rows` → `"ocr"`;
    - image → `ocr_rows` → `"ocr"`.
  - Numeric fields read from a token whose score is below `OCR_MIN_SCORE` get `evidence` suffixed with ` (score 0.xx)`, and `read_document` adds `"low_ocr_score:<path>"` to `gate_failures`.
- **The deskew algorithm** is the one the spike proved. Keep it exactly:

```python
angles = [atan2(y1-y0, x1-x0) for box in boxes if (x1-x0) > 40]   # box[0], box[1] = top-left, top-right
a = median(angles); rotate each box centre by -a
sort by rotated y; tolerance = 0.5 * median box height
start a new row when (y - mean_y_of_current_row) > tolerance; sort tokens in a row by rotated x
```

- [ ] **Step 1: Write the failing tests:**

```python
def test_fcm_scan_rows(m):
    d = read_document(INV/"scan_fcm_0932.jpg", m)
    assert (d.number.value, d.po_ref.value, d.date.value) == ("FCM/0932", "PO-1103", date(2026,11,24))
    assert [(l.qty.value, l.unit.value, l.rate.value, l.amount.value) for l in d.lines] == [(D("15"),"kg",D("240.00"),D("3600.00")), (D("6"),"tray",D("195.00"),D("1170.00"))]
    assert d.lines[0].gst_pct.value is None     # OCR read "D"
def test_whatsapp_photo_rows(m):
    d = read_document(INV/"IMG-20261124-WA0007.jpg", m)
    assert d.number.value == "GB/2611" and [l.amount.value for l in d.lines] == [D("800.00"), D("875.00"), D("600.00"), D("300.00")]
def test_gb2688_missing_gst_cells(m):
    d = read_document(INV/"GB-2688_scan.png", m); assert [l.rate.value for l in d.lines] == [D("48.00"), D("35.00"), D("10.00")]
def test_cash_bill(m):
    d = read_document(INV/"cash_bill_raju.jpg", m)
    assert d.doc_type.value == "cash_bill" and d.paid_marker and d.date_flag == "year_inferred" and d.grand_total.value == D("320")
    assert [(l.description.value, l.unit.value) for l in d.lines] == [("Lemon", "kg"), ("Pudina", "kattu")]
def test_scanned_pdf_without_text_layer(tmp_path, m):
    pdf = make_image_only_pdf(INV/"GB-2688_scan.png", tmp_path)   # helper in conftest: Pillow img.save(path, "PDF")
    assert read_document(pdf, m).grand_total.value == D("1620.00")
```

- [ ] **Step 2:** Run `pytest tests/test_parse_images.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `ocr_rows`, `read_document` and the PDF fallback. Create a single module-level `RapidOCR()` engine, built lazily.
- [ ] **Step 4:** Run `pytest -v`. Expected: PASS. If a test fails on a real OCR quirk, fix the parser, not the test. Report any quirk you had to handle.
- [ ] **Step 5: Commit** with the message "Read scans and photos with RapidOCR; OCR scanned PDFs".

---

### Task 5: Read gate and GSTIN checksum

**Files:**
- Create: `invoice_agent/gate.py`, `invoice_agent/gstin.py`
- Test: `tests/test_gate.py`

**Interfaces:**
- Consumes: `ExtractedDoc` and `config` tolerances.
- Produces:
  - `gstin_valid(g: str, mode: str = "official") -> bool`.
    - `official` is mod-36: digit value, weights alternating 1 and 2, sum of `v//36 + v%36`, check char `(36 - s%36) % 36`.
    - `shape` is the regex `^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$`.
  - `gstin_norm(g: str) -> str` applies the same confusion-pair map as `norm_number`.
  - `config.GSTIN_MODE` defaults to `"official"`, and the CLI flag `--gstin-check` sets it.
  - `apply_gate(doc: ExtractedDoc) -> ExtractedDoc` appends to `doc.gate_failures` and adds `"arithmetic"` to `validated_by` on the fields that pass:
    - `missing:number|date|supplier`;
    - `line:<n>:qty_x_rate` when |qty × rate − amount| > 0.01;
    - `subtotal` when the sum of amounts is off the subtotal by more than ₹1;
    - `tax:<label>` when a printed tax line is off by more than ₹0.05 against base × rate;
    - `grand_total_inconsistent` — recorded, but not a read failure (a bill error per spec §5.2).

  Cash bills skip the subtotal and tax checks. Their total must equal the sum of the lines.

- [ ] **Step 1: Write the failing tests:**

```python
def test_gstin_official(): assert gstin_valid("27AAPFU0939F1ZV") and not gstin_valid("27AAPFU0939F1ZW") and not gstin_valid("29AAJFF0000L1Z0")
def test_gstin_shape(): assert all(gstin_valid(g, "shape") for g in ["29AAJFF0000L1Z0","29AAKFN0000Q1Z0","29AAGFP0000R1Z0","29AAPFS0000M1Z0"]) and not gstin_valid("29AAHFB000X1Z0", "shape")
def test_gstin_norm_ocr_o(): assert gstin_norm("29AAJFF0000L1ZO") == gstin_norm("29AAJFF0000L1Z0")
def test_gate_passes_all_ten(all_docs):
    for k, d in all_docs.items():
        real = [f for f in d.gate_failures if f != "grand_total_inconsistent" and not f.startswith("low_ocr")]
        assert real == [] or (k == "cash_bill_raju" and real == ["missing:number"]), (k, real)
def test_packright_total_inconsistent_is_not_read_failure(all_docs): assert "grand_total_inconsistent" in all_docs["PR-INV-556"].gate_failures
def test_sgt_paisa_rounding_passes(all_docs): assert not [f for f in all_docs["SGT-2026-118"].gate_failures if f.startswith("tax")]
def test_corrupted_line_fails(all_docs):
    d = copy.deepcopy(all_docs["GB-2688_scan"]); d.lines[0].rate.value = D("84.00"); d.gate_failures = []
    assert "line:1:qty_x_rate" in apply_gate(d).gate_failures
```

- [ ] **Step 2:** Run `pytest tests/test_gate.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** both modules.
- [ ] **Step 4:** Run `pytest -v`. Expected: PASS.
- [ ] **Step 5: Commit** with the message "Add the read gate and GSTIN checksum".

---

### Task 6: Duplicates and paid register

**Files:**
- Create: `invoice_agent/duplicates.py`, `invoice_agent/register.py`
- Test: `tests/test_duplicates.py`

**Interfaces:**
- Consumes: `ExtractedDoc`.
- Produces:
  - `norm_number(n: str) -> str`: keep alphanumerics, uppercase, map `O→0 I→1 L→1 S→5 B→8 Z→2 G→6`, strip leading zeros.
  - `find_duplicates(docs: list[ExtractedDoc], register: list[dict]) -> dict[str, tuple[str, str]]` maps a sha256 to `(kind, other)`:
    - `kind` is `"duplicate"`, `"suspected"` or `"paid_earlier"`;
    - `other` is the kept copy's file name, or the register run date.
    - **Rules (spec §5.4):** same sha256 → duplicate; same supplier and the same normalised number → duplicate; numbers one edit apart (Levenshtein, from rapidfuzz) with exactly the same total → suspected; same supplier, date and total (±₹1) but a different number → suspected.
    - The copy kept is the one with the higher source rank (`pdf_text` > `ocr` > `model`), then the one with fewer `gate_failures`.
    - Credit notes are only compared with credit notes.
  - `load_register(path) -> list[dict]`
  - `append_register(path, decisions: list[Decision], run_date: date) -> None` appends only rows with `pay_now > 0`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_norm(): assert norm_number("GB/2611") == norm_number("GB-2611") == "682611"  # G→6, B→8
def test_photo_is_duplicate_of_pdf(all_docs):
    dups = find_duplicates(list(all_docs.values()), [])
    assert dups[all_docs["IMG-20261124-WA0007"].file_sha256] == ("duplicate", "GB-2611.pdf") and len(dups) == 1
def test_ocr_confusion_pair_is_duplicate(all_docs):
    d = copy.deepcopy(all_docs["GB-2611"]); d.number.value = "GB/26I1"; d.file_sha256 = "x"
    assert find_duplicates([all_docs["GB-2611"], d], [])["x"][0] == "duplicate"
def test_one_char_off_same_total_is_suspected(all_docs):
    d = copy.deepcopy(all_docs["GB-2611"]); d.number.value = "GB/2617"; d.file_sha256 = "y"
    assert find_duplicates([all_docs["GB-2611"], d], [])["y"][0] == "suspected"
def test_register_catches_earlier_run(all_docs, tmp_path):
    reg = [{"supplier": "Green Basket Vegetables", "number_norm": norm_number("GB/2611"), "amount_paid": "2575.00", "file_sha256": "old", "run_date": "2026-11-28"}]
    assert find_duplicates([all_docs["GB-2611"]], reg)[all_docs["GB-2611"].file_sha256] == ("paid_earlier", "2026-11-28")
```

- [ ] **Step 2:** Run `pytest tests/test_duplicates.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Run `pytest -v`. Expected: PASS.
- [ ] **Step 5: Commit** with the message "Detect duplicates within a run and against the paid register".

---

### Task 7: Ledger, findings, reasons — the money

**Files:**
- Create: `invoice_agent/ledger.py`, `invoice_agent/reasons.py`
- Test: `tests/test_ledger.py`, `tests/test_end_to_end_money.py`

**Interfaces:**
- Consumes: Tasks 1–6.
- Produces:
  - `decide(docs: list[ExtractedDoc], master: Master, register: list[dict], approvals: dict) -> list[Decision]`
  - `reason_for(f: Finding, doc: ExtractedDoc) -> str`
  - `decision_reason(d: Decision) -> str` joins the finding sentences, saying which held rupees are "never owed" and which "wait for your OK".
  - `REASON_TEMPLATES: dict[str, str]`, one entry per finding code in spec §5.4:
    - `RATE_ABOVE_PO`, `GST_WRONG`, `QTY_SHORT`, `QTY_REJECTED`, `OVER_ORDER`, `NOT_ON_PO`, `UNMAPPED_ITEM`, `UNKNOWN_GST`, `UNKNOWN_UNIT`;
    - `NO_PO`, `UNKNOWN_PO`, `PO_SUPPLIER_MISMATCH`, `NEW_SUPPLIER`;
    - `TOTAL_OVER`, `TOTAL_UNDER`;
    - `DUPLICATE`, `SUSPECTED_DUPLICATE`, `ALREADY_PAID`, `NEEDS_PERSON`, `SUPPLIER_GSTIN_MISMATCH`, `CREDIT_APPLIED`, `GSTIN_UNREADABLE` (review queue only).
- **Rules** — implement them exactly as in spec §5.4:
  - Rule order: duplicate → already paid → whole-bill holds → line findings.
  - `qty_ok = min(billed, received − billed so far, ordered − billed so far)`. Received qty counts every positive GRN row for that key, whatever its date.
  - `rate_ok = min(billed rate, agreed × (1 + tolerance))`.
  - Returns pair only with credit notes.
  - Invoices are processed in date order, then credit notes.
  - `QTY_REJECTED` is used instead of `QTY_SHORT` when the GRN remark matches `reject|broken|damaged`.
  - `NOT_ON_PO` applies when an unmapped or off-PO line matches a GRN row with an empty `po_id`, by a remark word. Its held amount is the billed line including the printed GST.
  - The last agreed rate for `NO_PO` is the latest PO line for that supplier and item.
  - Line-level `NEEDS_PERSON` comes from any `doc.disagreements` entry or gate failure on that line.
  - Owner actions:
    - `NO_PO` → `[{"id": "pay_billed", "label": "Pay ₹1,250", "amount": billed}, {"id": "pay_last_agreed", "label": "Pay ₹1,200", "amount": qty×last_rate}, {"id": "keep_holding", "label": "Keep holding"}]`
    - `NOT_ON_PO` line → approve or reject;
    - `ALREADY_PAID` → confirm;
    - `SUSPECTED_DUPLICATE` → "Same bill, skip it" or "Different bill, check it";
    - `NEEDS_PERSON` field → confirm or correct the value.
- **Group mapping:**
  - any owner action that is pending → `needs_answer`;
  - pay > 0 and hold > 0 → `part`;
  - hold == 0 and pay > 0 → `full`;
  - otherwise → `nothing`. That covers duplicate, paid, credit and pay 0.

- [ ] **Step 1: Write the failing unit tests:**

```python
def test_rate_check_oil(dec): assert finding(dec["SGT-2026-118"], "RATE_ABOVE_PO").amount == D("157.50")
def test_gst_wrong_butter(dec): assert finding(dec["NDD-4471"], "GST_WRONG").amount == D("270.40")
def test_short_and_rejected(dec):
    assert finding(dec["scan_fcm_0932"], "QTY_SHORT").amount == D("360.00") and finding(dec["scan_fcm_0932"], "QTY_REJECTED").amount == D("78.00")
def test_credit_not_double_counted(dec): assert dec["NDD-4471"].hold == D("270.40") and dec["NDD-CN-212"].pay_now == D("-231.00")
def test_no_po_whole_hold_with_choices(dec):
    d = dec["FCM-0951"]; assert (d.pay_now, d.hold, d.group) == (D("0"), D("1250.00"), "needs_answer")
    assert [a["amount"] for a in d.owner_actions if "amount" in a] == [D("1250.00"), D("1200.00")]
def test_under_total_pays_printed(dec): assert (dec["PR-INV-556"].pay_now, dec["PR-INV-556"].hold) == (D("6272.00"), D("0")) and "₹100" in dec["PR-INV-556"].reason
def test_rule_order_cash_bill(dec): assert (dec["cash_bill_raju"].status, dec["cash_bill_raju"].pay_now, dec["cash_bill_raju"].hold) == ("paid", D("0"), D("0"))
def test_over_order(m, all_docs):
    m2 = copy.deepcopy(m); m2.grn_rows.append(GrnRow("GRN-999", date(2026,11,27), "Green Basket Vegetables", "PO-1106", "VEG-TOM", D("10"), "kg", ""))
    d = copy.deepcopy(all_docs["GB-2688_scan"]); d.lines[0].qty.value, d.lines[0].rate.value, d.lines[0].amount.value = D("25"), D("40.00"), D("1000.00")
    assert finding(by_file(decide([d], m2, [], {}))["GB-2688_scan"], "OVER_ORDER").amount == D("400.00")
def test_unseen_invoice_held_not_crash(m):
    doc = parse_rows(["Fresh Farm Co", "Invoice No. FF-77  Bill Date 30/11/2026", "Basil 2 kg 300.00 0 600.00", "Grand total 600.00"], "pdf_text", Path("ff.pdf"), m)
    d = decide([doc], m, [], {})[0]; assert d.pay_now == D("0") and d.hold == D("600.00") and d.reason
def test_gstin_checksum_never_holds(dec): assert all("GSTIN_UNREADABLE" not in [f.code for f in d.findings if f.amount] for d in dec.values())
def test_shape_mode_same_money_no_false_mismatch(docs_shape_mode): ...  # decide() under --gstin-check shape: same 10 figures as spec §5.4, no SUPPLIER_GSTIN_MISMATCH (FCM scan '…L1ZO' vs PDF '…L1Z0')
def test_shape_mode_real_mismatch(dec_shape): ...  # copy of NDD-4471 with GSTIN 29AAKFN0000Q1Z9 → SUPPLIER_GSTIN_MISMATCH, whole bill held
```

- [ ] **Step 2: Write the end-to-end money test**, `tests/test_end_to_end_money.py`. Assert the expected payment run from spec §5.4: all ten rows with (billed, pay_now, hold) exactly, and the totals **billed 37,385.65 = pay now 33,889.75 + hold 3,495.90**, excluding the duplicate and paid rows. Also assert `pay_now + hold == billed` on every payable row.
- [ ] **Step 3:** Run `pytest tests/test_ledger.py tests/test_end_to_end_money.py -v`. Expected: FAIL.
- [ ] **Step 4: Implement** `ledger.py` and `reasons.py`. Each reason sentence must match the wording style of the Reason column in spec §5.4.
- [ ] **Step 5:** Run `pytest -v`. Expected: PASS.
- [ ] **Step 6: Commit** with the message "Running ledger, findings and owner reasons", then `git push origin main` if a remote exists (Task 12 adds it).

---

### Task 8: Approvals

**Files:**
- Create: `invoice_agent/approvals.py`
- Modify: `invoice_agent/ledger.py` (apply approvals inside `decide`)
- Test: `tests/test_approvals.py`

**Interfaces:**
- Produces:
  - `load_approvals(path) -> dict[str, list[dict]]`, keyed by `file_sha256`.
  - `record_approval(path, file_sha256: str, action_id: str, amount: Decimal | None, who: str, value: str | None = None) -> None` stores `at` (ISO timestamp) and `message_id` (uuid4).
- An approval for a sha256 that no longer exists in the run is ignored.
- `pay_last_agreed` → pay = amount, and the rest is held as "not owed". `keep_holding` → no change, and the action is no longer pending.
- A `NEEDS_PERSON` correction replaces the field with `Field(value, "person", validated_by=["person"])` before the checks run.

- [ ] **Step 1: Write the failing tests:**

```python
def test_freshcut_approved_at_last_rate(tmp_path, docs, m):
    p = tmp_path/"approvals.json"; record_approval(p, docs["FCM-0951"].file_sha256, "pay_last_agreed", D("1200"), "owner")
    d = by_file(decide(list(docs.values()), m, [], load_approvals(p)))["FCM-0951"]
    assert (d.pay_now, d.hold, d.group) == (D("1200.00"), D("50.00"), "part") and "not owed" in d.reason
def test_approval_ignored_when_file_changes(tmp_path, docs, m):
    p = tmp_path/"approvals.json"; record_approval(p, "deadbeef", "pay_billed", D("1250"), "owner")
    assert by_file(decide(list(docs.values()), m, [], load_approvals(p)))["FCM-0951"].pay_now == D("0")
def test_cardamom_approved(tmp_path, docs, m): ...  # approve NOT_ON_PO line → SGT pay 10,851.75, hold 157.50
```

- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Run `pytest -v`. Expected: PASS.
- [ ] **Step 5: Commit** with the message "Owner approvals change the payment run".

---

### Task 9: Haiku second reader and comparison

**Files:**
- Create: `invoice_agent/second_reader.py`
- Test: `tests/test_second_reader.py`

**Interfaces:**
- Produces:
  - `haiku_read(path: Path, pdf_text: str | None, client=None) -> dict | None`. It returns the schema dict, or `None` on no key, a network error, a timeout (30 s) or invalid JSON. It never raises.
    - Images are sent as base64 image blocks. PDFs are sent as text, plus the rendered page image when that is easy.
    - The prompt must say: copy printed values exactly as written; never correct the arithmetic; null for unreadable fields; output JSON only.
    - Use the anthropic SDK's structured-output or JSON approach as current docs describe (load the `claude-api` skill).
  - `compare(local: ExtractedDoc, model: dict) -> ExtractedDoc` normalises both reads:
    - amounts via `parse_amount`, dates via `parse_date`, numbers via `norm_number`, supplier via `supplier_match`;
    - agreeing fields get `"second_reader"` added to `validated_by`;
    - disagreeing money or key fields are appended to `doc.disagreements`, and their evidence gets ` | second reader: '<value>'`;
    - `doc.second_reader = "on"`.
  - `adopt_model_read(local, model) -> ExtractedDoc` is used when the local read fails the gate and the model read passes. The model values replace the failing fields with `source="model"`.
- **Line alignment:** compare lines by index. A different line count counts as one disagreement, `"lines.count"`.

- [ ] **Step 1: Write the failing tests.** Use a fake client and never the network.

```python
def test_agreement_marks_second_reader(docs):
    d = compare(docs["GB-2688_scan"], model_dict_from(docs["GB-2688_scan"]))  # model_dict_from: conftest helper turning a doc into the model's JSON shape
    assert "second_reader" in d.lines[0].rate.validated_by and d.disagreements == []
def test_disagreement_on_rate(docs):
    md = model_dict_from(docs["GB-2688_scan"]); md["lines"][0]["rate"] = "40.00"
    d = compare(docs["GB-2688_scan"], md); assert d.disagreements == ["lines[0].rate"]
def test_no_key_returns_none(monkeypatch): monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False); assert haiku_read(INV/"GB-2611.pdf", "x") is None
def test_client_error_returns_none(): assert haiku_read(INV/"GB-2611.pdf", "x", client=RaisingClient()) is None
def test_key_on_and_off_same_money(docs, m): ...  # all-agreeing fake model → decide() totals identical to model-off run
```

- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3: Implement.** In `ledger.decide`, a key-field disagreement holds the whole bill and a line disagreement holds that line (spec §5.4, rule 3).
- [ ] **Step 4:** Run `pytest -v`. Expected: PASS.
- [ ] **Step 5: Live check.** Only if `ANTHROPIC_API_KEY` is set in your shell, run `python -c "from invoice_agent.second_reader import haiku_read; ..."` on `scan_fcm_0932.jpg` and report whether it agrees with the local read. Skip this if there is no key, and say you skipped it.
- [ ] **Step 6: Commit** with the message "Add the Haiku second reader and field comparison".

---

### Task 10: Pipeline, cache, CLI and report files

**Files:**
- Create: `invoice_agent/pipeline.py`, `invoice_agent/report.py`, `invoice_agent/__main__.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Produces:
  - `run(data_dir: Path, out_dir: Path, second_reader: bool, commit: bool) -> RunResult`. `RunResult` has `docs: list[ExtractedDoc]`, `decisions: list[Decision]`, `totals: dict[str, Decimal]` and `second_reader: str`.
  - **Cache:** `out_dir/cache/<sha256>.json` holds the extracted doc, local plus the comparison. A file whose hash is in the cache is not read again.
  - **Report files:**
    - `out_dir/json/<file stem>.json` — the spec §5.6 schema; every field `{value, source, validated_by, evidence, confidence}`; Decimals as strings;
    - `payment_run.md` and `payment_run.csv` — columns `document, supplier, number, billed, pay_now, hold, status, reason`, plus a totals row;
    - `review_queue.csv` — every `NEEDS_PERSON`, disagreement, `GSTIN_UNREADABLE`, `year_inferred` or ambiguous date;
    - `whatsapp_drafts.md` — one message per owner action, using the FreshCut example format from spec §5.5.
  - **CLI:** `python -m invoice_agent DATA [--out outputs] [--ui] [--commit-payments] [--no-second-reader] [--gstin-check official|shape] [--port 8000]`. It prints a one-screen summary: pay now, hold, number needing an answer, second reader on or off.

- [ ] **Step 1: Write the failing tests:**

```python
def test_cli_writes_outputs(tmp_path):
    r = subprocess.run([sys.executable, "-m", "invoice_agent", "data", "--out", str(tmp_path), "--no-second-reader"], capture_output=True, text=True)
    assert r.returncode == 0 and "33,889.75" in r.stdout
    assert len(list((tmp_path/"json").glob("*.json"))) == 10
    assert "FreshCut" in (tmp_path/"whatsapp_drafts.md").read_text(encoding="utf-8")
def test_rerun_uses_cache_and_same_result(tmp_path): ...  # second run: no OCR call (monkeypatch ocr_rows to raise), same totals
def test_register_untouched_without_commit(tmp_path): ...  # paid_register.csv unchanged after a normal run; 6 rows appended with --commit-payments (bills with pay_now > 0)
```

- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Run `pytest -v`. Expected: PASS. Then run `python -m invoice_agent data` and commit the generated `outputs/` (excluding the cache). The brief requires the JSON and the table to be in the repo.
- [ ] **Step 5: Commit** with the message "One-command pipeline with JSON, payment run and review outputs".

---

### Task 11: Demo app — JSON API and v5 pages

**Files:**
- Create: `invoice_agent/web/app.py`, `invoice_agent/web/templates/{base,run,bill,upload}.html`, `invoice_agent/web/static/style.css`, `invoice_agent/web/static/fonts/` (Geist and Geist Mono woff2, OFL licence file included)
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `pipeline.run`, `record_approval`.
- Produces:
  - `create_app(data_dir: Path, out_dir: Path, second_reader: bool) -> FastAPI`
  - **Endpoints:**
    - `GET /api/run`
    - `GET /api/bills/{sha256}`
    - `POST /api/bills` (multipart file → saved to `data/invoices/`, run, returns `{sha256}`)
    - `POST /api/approvals` (JSON `{sha256, action_id, amount?, value?}` → record, run, return the decision)
    - `GET /` (the run page)
    - `GET /bills/{sha256}` (the detail page)
    - `GET /bills/{sha256}/image` (PNG of the bill, with PDFs rendered by pypdfium2)
    - `GET /upload`
  - Pages are server-rendered from the same dicts the API returns. Approval buttons are plain `<form method="post">` with a small fetch upgrade. A redirect shows a one-line note such as "Approved: pay ₹1,200 to FreshCut".
- **Look:**
  - Port `docs/ui-reference.html` (v5) exactly for the run page: palette tokens, Geist and Geist Mono, 24 px cards, coloured summary tags, peach `Needs your answer` card, cobalt headline amount.
  - The bill page uses the same tokens: two columns, the bill image on the left in a white card, and on the right a field table (Field · Local read · Second reader · Status) with `agree` in mint, `differ` in rose and `only one reader` in grey. Then findings with rupees, and the decision card.
  - A second-reader banner shows on every page.
  - Use the `frontend-design` skill.
  - **Quality floor:** responsive to 375 px, visible keyboard focus, `prefers-reduced-motion` respected, no external font or CDN requests.

- [ ] **Step 1: Write the failing tests** with FastAPI `TestClient`:

```python
def test_api_run_totals(client): j = client.get("/api/run").json(); assert j["totals"]["pay_now"] == "33889.75" and j["totals"]["hold"] == "3495.90"
def test_home_matches_csv(client, out): assert "₹33,889.75" in client.get("/").text
def test_approval_moves_freshcut(client):
    sha = sha_of("FCM-0951.pdf"); r = client.post("/api/approvals", json={"sha256": sha, "action_id": "pay_last_agreed", "amount": "1200"})
    assert r.json()["pay_now"] == "1200.00" and client.get("/api/run").json()["totals"]["pay_now"] == "35089.75"
def test_upload_same_file_twice_no_double_pay(client): ...  # upload GB-2611.pdf copy → duplicate, totals unchanged
def test_bill_page_shows_both_reads(client): assert "Second reader" in client.get(f"/bills/{sha_of('GB-2688_scan.png')}").text
def test_no_external_requests(client): assert "googleapis" not in client.get("/").text
```

Each web test runs against a temporary copy of `data/` and `outputs/`, so approvals and uploads never touch the repo's own data.

- [ ] **Step 2:** Run `pytest tests/test_web.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the API and the pages.
- [ ] **Step 4:** Run `pytest -v`. Expected: PASS.
- [ ] **Step 5: Visual check.** Start `python -m invoice_agent data --ui` and open it in the built-in browser.
  - Screenshot the run page at 1280 px and at 375 px, and a bill page with a disagreement. If none occurs naturally, simulate one in a temp data copy.
  - Compare against `docs/ui-reference.html` and fix any differences.
  - Report the screenshots to the controller.
- [ ] **Step 6: Commit** with the message "Demo app: JSON API and server-rendered pages in the v5 look".

---

### Task 12: Accuracy evaluation, README, GitHub push

**Files:**
- Create: `eval/truth.json`, `eval/accuracy.py`, `README.md` (full)
- Test: `tests/test_accuracy.py`

**Interfaces:**
- **`eval/truth.json`:** for each of the 10 files, the true value of every schema field (doc type, supplier, number, ISO date, PO ref, against invoice, each line's description/qty/unit/rate/gst/amount/item code, subtotal, tax lines, grand total).
  - Build it from the documents themselves, not from parser output.
  - Mark it `"checked_by": "built by Claude from the documents; to be hand-checked by the candidate"`. Do not claim it was hand-checked.
- **`python eval/accuracy.py [--second-reader on|off]`** prints:
  1. **The money headline:** ₹ paid that should not have been, and ₹ held that should have been paid, compared with spec §5.4.
  2. **Field accuracy by `doc_kind`:** correct/total and %.
  3. **Every wrong field,** tagged `reader` (the extracted value is wrong) or `rule` (the extraction was right but mapping or conversion was wrong).

  It also writes `outputs/accuracy.md`.

- [ ] **Step 1: Write the failing test:**

```python
def test_money_headline_is_zero(): assert accuracy.money_errors(run_result())["wrongly_paid"] == D("0")
def test_accuracy_report_has_all_kinds(): assert set(accuracy.by_kind(run_result())) == {"pdf", "scan", "photo", "handwritten"}
```

- [ ] **Step 2:** Run the test. Expected: FAIL.
- [ ] **Step 3: Implement**, run `python eval/accuracy.py`, and commit `outputs/accuracy.md`.
- [ ] **Step 4: Write the README.**
  - What it does, with the one command and the `--ui` command.
  - How to set the optional key without committing it.
  - How to add PO/GRN rows for a new bill.
  - The output files.
  - How to run the tests.
  - Design summary: one paragraph plus a link to `docs/design.md`.
  - The known limits:
    - none of the sample GSTINs pass the checksum, so the demo and submission run use `--gstin-check shape`;
    - handwriting is the weakest input;
    - the truth file is awaiting the candidate's hand-check.
- [ ] **Step 5: Final check.** Run `pytest -v` and `python -m invoice_agent data --no-second-reader` from a fresh clone of the local repo into a temp folder, after `pip install -r requirements.txt` in a new venv. Expected: the tests pass and the CLI prints `33,889.75`.
- [ ] **Step 6: Push.**
  - Commit with the message "Accuracy report and README".
  - **Stop and ask the controller before creating the GitHub repo.** The plan's default is `gh repo create invoice-agent --private --source . --push`, which pushes `main`.
  - Making the repo public, or sharing it with the hiring contact, is the candidate's decision and is not part of this task.

---

## Not in this plan

The 3-page A2 PDF (accuracy, design note, human-in-the-loop note, AI-tool log) is the next plan. It needs the candidate's hand-check of `eval/truth.json` and their own AI-tool log entries first.
