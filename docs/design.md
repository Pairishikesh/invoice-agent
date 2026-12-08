# Assignment 2 design: invoice-to-procurement agent for Bean & Leaf Café

Date: 2026-12-08. Status: revised after the research round and the candidate's interview decisions. Approved by the candidate on 2026-12-08. Brief: `Rishikesh_Pai_Assessment_Instructions.md`, Assignment 2.

## 1. Intent

The owner pays suppliers every Friday. He wants one table per bill showing what was billed, what to pay now, what to hold, and why, in plain words. He has been overcharged before and does not trust printed totals. He would rather hold a correct bill for a day than pay a wrong one.

The grader tests the money. Every rupee that should not be paid must be held, everything that should be paid must be paid, no bill may be paid twice, and every hold must carry a reason the owner understands.

The candidate will run the pipeline live in the interview on a new invoice they have not seen. It must therefore work on new bills, not on these 10 files only.

## 2. Goals, non-goals, anti-goals

**Goals**
- One command reads the 10 documents. It writes one JSON per document, a payment run table (Markdown and CSV), a review queue and draft WhatsApp messages.
- Plain code does every calculation, match and pay/hold decision.
- Tests cover unit conversion, the rate check, duplicate detection, the credit note and an end-to-end check of the payment run totals.
- The run is free by default and works with no API key.
- With `ANTHROPIC_API_KEY` set, Haiku reads every bill as a second, independent reader. Plain code compares the two reads field by field: every number and key field that pypdf (PDFs) or RapidOCR (images) read is checked against Haiku's value.
- A paid register remembers paid bills across runs, so a bill is never paid twice across Fridays.
- The headline accuracy figure is in money: ₹ paid that should not have been (target 0), and ₹ held that should have been paid.

**Non-goals**
- Sending WhatsApp messages. They are written as text drafts.
- A production UI. The live demo app (§5.8) is a local tool for the interview, not a hosted product.
- Supplier templates, e-invoice QR/IRN decoding and learning aliases from approvals. These are named in the design note as next steps.

**Anti-goals** (the run fails even if the code works)
- Asking an LLM whether a bill is correct, or letting a model decide pay or hold.
- Trusting a printed total.
- Paying a bill twice, or deducting a credit twice.
- Guessing a missing or doubtful field instead of sending it to a person.

## 3. Constraints

- **Time:** ~1.5 h budget. The submission deadline is 2026-12-08 23:00.
- **Repo:** one command from the README, pinned versions, no secrets.
- **Machine:** Windows 11, Python 3.11, laptop CPU. The GPU (RTX 3050 Laptop) has 4 GB, per `nvidia-smi`. That is too small for a useful local vision model, and none is used.
- **Data:** the item master's GST rates are correct by rule. All data is synthetic.
- **Deliverables:** a PDF of at most 3 pages covering accuracy by document type, the design note, the human-in-the-loop note and the AI-tool log.

## 4. Approaches considered

**Reading the bills** (decided by the candidate after the research round, interview question 1)
- **A. Local only, with a model fallback.**
  - Free and measured.
  - Blind spot: a misread that still adds up (wrong PO ref, swapped date, wrong supplier) passes the arithmetic gate.
- **B. Local + a second reader (chosen).**
  - Same as A, but when a key is set, Haiku reads every bill too, and disagreements go to a person.
  - This closes A's blind spot.
  - Without a key it runs exactly as A.
- **C. Haiku reads everything.** Rejected:
  - it needs network and a key on every run;
  - a model can silently "correct" a wrong printed amount and hide a planted overcharge.
- **Also rejected:**
  - a small local VLM: a 4 GB GPU, and published tests show 40–220 s per document or wrong output;
  - Docling: about 2 GB of downloads, and it uses RapidOCR underneath anyway;
  - an LLM agent writing the payment run: the brief marks this as weak, and its output is not testable to the rupee.

The 2026-12-08 spike showed:
- pypdf read all 6 PDFs perfectly, including the row that the `pdftotext -layout` route corrupts. Each took under 0.05 s.
- RapidOCR, after straightening the tilt, rebuilt every table row on all 3 scans/photos and read the handwritten-style bill. All qty × rate = amount checks held. Each image took ~2 s on CPU.
- The OCR's only misreads: "1.170.00" for 1,170.00, a dropped or "D"-for-0 GST cell, "qf" for "of", and garbled GSTINs.
- The spike scripts are in the session scratchpad. They are throwaway, and the logic is carried over below.

**Checking the bills** (decided by the candidate)
- **A. Check each bill alone against its PO/GRN.** Fastest to write, but every bill can draw on the same delivery again.
- **B. Running ledger (chosen).** Deliveries are used up by bills, so nothing is counted twice, and every held rupee traces to one finding.
- **C. Rules + a model that judges anomalies.** Rejected. Every anomaly here is a plain comparison, a model could give a different answer on each live run, and the brief marks this as weak.

## 5. Design

### 5.1 Reading (per document)

1. **PDF:** take the text layer with pypdf. Lines arrive in stream order.
2. **Image:** run RapidOCR. Take the median angle of the wide text boxes, rotate every box centre by minus that angle, and group boxes into rows by straightened y (tolerance: half the median box height). Within a row, sort the tokens left to right.
3. **Common parser on the row text:**
   - **Document type** comes from keywords: `TAX INVOICE` → invoice, `BILL OF SUPPLY` → invoice (exempt), `CREDIT NOTE` → credit note. A bill with none of these and a free-form "x … =" line is a cash bill.
   - **Header fields** come from label patterns: number (`No:`), date, PO reference (`PO Ref:`, `PO:`, `Order:`, or a bare `PO-\d+`), and the invoice a credit note refers to (`Against invoice`). The supplier is the first line, matched to known suppliers with rapidfuzz.
   - **Table rows:** a description, then numbers from the right — amount, GST %, rate, unit, qty.
   - **Free-form cash-bill lines:** `desc qty unit x rate = amount`.
   - Subtotal, tax lines and grand total.
   - **Number cleanup:** when a number has several `.` or `,` and the last group has 2 digits, that last mark is the decimal point and the others are thousands separators.
4. **Dates:** dates may be DD/MM/YYYY, DD-MM-YYYY, DD-Mon-YYYY or MM/DD/YYYY.
   - If one part is greater than 12, the order is clear.
   - A bill that states its own format (the SGT footer) is used as stated.
   - If the date is still unclear, check which reading falls within ±14 days of the PO or GRN dates. If neither or both do, mark it `ambiguous` and send it to a person.
   - A missing year is filled from the run window and flagged.

### 5.1b Second reader (when `ANTHROPIC_API_KEY` is set)

- Haiku (`claude-haiku-5-5`, set in config) reads every document. Images are sent as images. For PDFs it gets the text layer, plus the rendered page if that is easy; this is the builder's call.
  - It returns JSON in the same schema.
  - The prompt says: copy every printed value exactly as written, never correct the arithmetic, and leave a field null when it is unreadable.
  - Haiku makes one call per document and is never retried with an error message. A retry would push it towards making the numbers add up, and that could hide an overcharge.
- **Comparison, in plain code after normalising both reads.** It covers supplier, number, date, PO ref, the invoice a credit note refers to, the line count, each line's qty, unit, rate and amount, the subtotal, the tax lines and the grand total.
  - **Both agree:** the field gets `validated_by` += `second_reader`.
  - **They disagree on a money or key field:** the field becomes `needs_person`, and both values go into the review queue with their evidence.
  - **Changed 2026-12-08 by the candidate after testing a new bill layout:** Haiku's value is the primary value (`source = model`) and the local read is the cross-check, kept in the evidence. Haiku returns a confidence (high/medium/low) for every value; guessing is allowed if the confidence says so. The confidence used comes from evidence: high when both readers agree or the arithmetic gate validates it, medium when only Haiku read it and rated it high, low otherwise. Haiku's own rating can only lower a field. A low value that is not already a disagreement goes to a person. The gate runs on the merged values, so money is paid only on lines that add up. See docs/decisions.md.
- **No key, or the network fails:** the run behaves like approach A, and the payment run notes "second reader off".

### 5.2 How confident we are in a read (computed from evidence; a model's own rating can only lower it)

A document passes the read gate when all of these hold:
- number, date and supplier are found;
- every row satisfies qty × rate = amount (±₹0.01);
- the rows add up to the subtotal (±₹1);
- the printed tax lines match the printed rates (±₹0.05);
- for images, every numeric token has an OCR score of at least 0.85.

The arithmetic checks only test whether the read is consistent. A printed total that disagrees with correctly read lines is a bill error (§5.4), not a read failure.

When the local read fails the gate:
- if the second reader is on, its values are already the primary ones (§5.1b), and the gate checks them;
- otherwise the failing fields are marked `needs_person`, and the bill or line is held under the rule order in §5.4, with the reason "could not read X clearly".

Every JSON field carries:
- `source` (`pdf_text`, `ocr` or `model`);
- `validated_by` — the list of checks that confirmed it: `arithmetic`, `pdf_text`, `second_reader`, `item_master`, `po_match`, `gstin_checksum` or `person`;
- `evidence` — the raw text the value came from, plus the row index;
- `confidence` (`high` / `medium` / `low`), derived from `validated_by`.

The model's own confidence is never used. The PDF calls these check-based confidence levels, not calibrated probabilities, because 10 documents cannot calibrate anything.

**GSTIN** (changed 2026-12-08, approved by the candidate). The check is switchable with `--gstin-check official|shape`, and the default is `official`.
- **`official`** is the mod-36 check character, about 10 lines of standard-library code. Use it for real bills.
- **`shape`** is for the demo and the submission run on this synthetic data. It checks for:
  - 15 characters;
  - a 2-digit state code;
  - a PAN-shaped middle (5 letters, 4 digits, 1 letter);
  - an entity character;
  - `Z` in position 14;
  - a final check character.
- **Why `shape` exists:** the brief says all data is synthetic, and none of the five sample GSTINs pass the official checksum. The PDF states this assumption in one line.
- **In either mode:**
  - A GSTIN that fails the active check is only a review-queue note (`GSTIN_UNREADABLE`). It is not a key field and never holds money.
  - A GSTIN that passes becomes the supplier's identity. The first one seen for a supplier, from this run or the register, is the known one. A later bill whose passing GSTIN differs raises `SUPPLIER_GSTIN_MISMATCH` and holds the whole bill.
  - GSTINs are compared after the OCR confusion cleanup used for invoice numbers (O→0, I/L→1, S→5, B→8, Z→2, G→6). The OCR reads FreshCut's `…L1Z0` as `…L1ZO`, and that must not count as a different supplier.
- The README's demo command and the app's banner show which mode is on.
- A passing checksum does not prove the GSTIN is registered, and the PDF says so.

### 5.3 Item mapping

Item names are matched to item codes in this order:

| Step | Rule | Confidence |
|---|---|---|
| 1 | Exact match to an alias in the item master, after lowercasing and stripping brackets and punctuation | 1.0 |
| 2 | Corroborated by the PO: exactly one open PO line of that supplier has the same qty, unit (after conversion) and rate | 0.9 |
| 3 | rapidfuzz match ≥ 90 to an alias | 0.8 |
| 4 | None of the above: `unmapped`, the line is held, and a person is asked | — |

- Step 2 is how "Tamatar", "Aloo" and "Kothmir" map without a model.
- No model is used for mapping. Pudina and cardamom are not in the master and stay unmapped.

**Units:**
- Synonyms: `pcs` = `piece`, `ltr` = `L`.
- Pack sizes come only from the master's `(= N unit)` aliases or explicit bill text such as "500g pack" or "tray of 30". The OCR's "qf" is accepted as "of" in that pattern.
- An unknown unit ("kattu") raises an error, and the line goes to a person.

### 5.4 Running ledger and checks

**Ledger key:** (supplier, PO id or GRN id when there is no PO, item code). Each key holds:
- ordered qty and agreed rate, from the PO;
- received qty, from all positive GRN rows for that key, whatever their date (a bill may be printed before the goods arrive);
- billed qty so far.

**Which rule wins** (my call, after the builder check). One bill can trigger several rules. They are applied in this order, and the first rule that sets the outcome decides pay and hold. Everything later is still listed as a note.
1. `DUPLICATE` → pay 0, hold 0.
2. `ALREADY_PAID` (the bill itself says paid) → pay 0, hold 0. The owner is asked to confirm it for his books, and any other issues go into that message.
3. Hold whole when any of these applies:
   - `NEEDS_PERSON` on a key field (supplier, number, PO ref, grand total), including a second-reader disagreement;
   - an ambiguous date;
   - `SUSPECTED_DUPLICATE`;
   - `SUPPLIER_GSTIN_MISMATCH`.

   A disagreement on a single line's qty, rate or amount holds only that line (`NEEDS_PERSON`, line level).
4. Whole-bill holds:
   - `NO_PO`;
   - `UNKNOWN_PO` (the bill names a PO that is not in the file);
   - `PO_SUPPLIER_MISMATCH` (the PO belongs to another supplier).
5. Line findings, each holding only its own rupees.

**Unknown supplier:** a supplier that matches nothing known is not a read failure. It is kept as printed, flagged `NEW_SUPPLIER`, and handled by the rules above.

**Over-delivery or over-billing:** quantity above what is still open on the PO is held as `OVER_ORDER` ("more than ordered; store accepted it; your call"):

`qty_ok = min(billed, received − billed so far, ordered − billed so far)`

**Run order:**
1. **Remove duplicates**, within this run and against `state/paid_register.csv`.
   - **Exact duplicate**, any one of:
     - the same file bytes (SHA-256);
     - the same supplier and the same normalised invoice number. To normalise: strip non-alphanumerics, uppercase, strip leading zeros, and map the OCR confusion pairs O→0, I/L→1, S→5, B→8, Z→2, G→6. So "GB/2611" = "GB-2611".
   - **Suspected duplicate** (hold whole and ask; never dropped silently), any one of:
     - the same supplier and normalised numbers one character apart, with exactly the same total;
     - the same supplier, the same date and the same total (±₹1) under a different number.
   - The copy kept is the one that passed the read gate with the higher source rank (pdf_text > ocr > model). The other gets status `duplicate`, pay 0, hold 0.
   - A match against the paid register means the bill was already paid in an earlier run: `DUPLICATE` "paid on <date> in an earlier run".
   - **Writing the register:** at the end of a run, each bill with pay now > 0 is appended with supplier, normalised number, amount paid, file hash and run date.
     - Rows are only appended when the run is executed with `--commit-payments`.
     - A normal run is a dry run, so re-running in the demo never marks bills as paid.
     - The register ships empty.
2. Process invoices in date order. Each line produces findings, and each finding carries its own rupee amount. For each line, the system works out:
   - `qty_ok = min(billed qty, received qty − already billed)` in base units;
   - `rate_ok = min(billed rate, agreed rate × (1 + price tolerance))` per base unit. Tolerances live in `data/tolerances.csv` (supplier, item code, price over %, qty over %, with `*` wildcards).
     - Default: `*,*,0,0`, meaning nothing over the agreed rate or the received qty is allowed, and anything under is fine. This matches Dynamics 365's default 0% price tolerance with under-PO prices allowed; the source is cited in the PDF.
     - The owner can loosen it per supplier without code changes.
   - the GST rate from the item master;
   - the line's correct amount: `qty_ok × rate_ok × (1 + gst)`.
3. Process credit notes after invoices.
   - A credit note is applied to the invoice it names when a return backs it: a negative GRN row for the same supplier, item and qty.
   - It appears as its own row with a negative pay amount.
   - If its invoice is not in this run, or no return is recorded, it is still deducted from this Friday's payment to that supplier, with a note. A supplier's own credit is always in the owner's favour, so taking it is never a risky guess.
   - **Returns rule:** negative GRN rows never reduce received qty for invoices. They only pair with credit notes. This stops the spoiled cream being deducted twice.
4. **Pay now** = min(correct total, printed total).
   - Hold = billed − pay now, broken down by finding.
   - The invariant `pay + hold = billed` holds for every payable row.
   - Whole-bill holds pay 0: no PO, suspected duplicate, `needs_person` on a key field, or an ambiguous date.
5. **Arithmetic:** Decimal throughout, GST per line, rounded half-up to paise. A ₹1 tolerance applies to flags only; the amount paid is always the computed one.

**Payment policies** (confirmed by the candidate in interview question 3):
- **Partial payment.** Pay the lines that check out now, and hold only the disputed rupees.
  - The brief's table has both pay-now and hold per bill, and it grades "pay what should be paid".
  - Most held amounts are overcharges that are never owed, so this is still one payment per bill.
  - A second payment can only follow an owner approval, here only the cardamom.
  - The reason text says which held rupees are never owed and which wait for the owner.
- **Under-totalled bill.** Pay the printed amount and note the gap (PackRight: pay ₹6,272, may owe ₹100).
- **No-PO bill with a delivery.** Hold it whole, and let the owner choose on WhatsApp: pay the billed amount, pay at the last agreed rate, or keep holding. The system never picks a price itself.

**Findings and their reasons** (filled-in sentence templates, never model text):

| Code | Action | Example reason |
|---|---|---|
| `RATE_ABOVE_PO` | hold line excess | "Oil billed at ₹165/L, agreed ₹155/L: ₹157.50 extra." |
| `GST_WRONG` | hold difference | "Butter charged 18% GST, should be 5%: ₹270.40 extra." |
| `QTY_SHORT` | hold short qty | "Chicken billed 15 kg, store weighed 13.5 kg: ₹360." |
| `QTY_REJECTED` | hold rejected qty | "12 eggs broken and rejected at the door still billed: ₹78." |
| `NOT_ON_PO` | hold line | "Cardamom 0.5 kg (₹1,260) not on the order; chef accepted it. Your call." |
| `UNMAPPED_ITEM` / `UNKNOWN_GST` | hold line | (covers items not in the master) |
| `NO_PO` | hold whole | "No order raised; delivery received (GRN-508). ₹250/kg vs last agreed ₹240/kg. Your call." |
| `TOTAL_OVER` | hold difference | (printed total above computed) |
| `TOTAL_UNDER` | pay printed, note | "Bill adds up to ₹6,372 but asks ₹6,272. Paying ₹6,272; PackRight may ask for ₹100 more." |
| `DUPLICATE` | pay 0 | "Same bill as GB/2611 (PDF), sent again as a WhatsApp photo." |
| `ALREADY_PAID` | pay 0 | "Marked paid cash. Nothing to pay; confirm for your books." |
| `NEEDS_PERSON` | hold whole (key field) or line | "Could not read the rate on line 2 clearly: scan says '1.170.00', second reader says 1,170.00." |
| `SUSPECTED_DUPLICATE` | hold whole | "Looks like FCM/0932 again (same amount, number differs by one character). Confirm before paying." |
| `SUPPLIER_GSTIN_MISMATCH` | hold whole | "Tax ID on this bill differs from FreshCut's earlier bills. Check it is really FreshCut." |
| `OVER_ORDER` | hold excess | "More than ordered; store accepted it. Your call." |
| `CREDIT_APPLIED` | negative pay | "Credit for 1 L spoiled cream returned: −₹231." |

**Expected payment run for the 10 documents.** Claude and two research agents worked these figures out independently and they agree. On 2026-12-08 the candidate checked every invoice against them and found them correct, with no issue beyond those listed. The end-to-end test asserts these figures.

| Document | Billed | Pay now | Hold | Reason (owner's words) |
|---|---|---|---|---|
| GB-2611.pdf | 2,575.00 | 2,575.00 | 0 | All 4 items match order PO-1101 and what arrived (GRN-501). "Tamatar", "Aloo" and "Kothmir" are tomato, potato and coriander. |
| IMG-20261124-WA0007.jpg | 2,575.00 | 0 (duplicate) | 0 | Same bill as GB/2611 above, sent again as a WhatsApp photo. Pay once. |
| NDD-4471.pdf | 10,120.40 | 9,850.00 | 270.40 | Butter charged 18% GST, but the item list says 5%: ₹270.40 extra, never owed. Everything else matches order PO-1102. |
| NDD-CN-212.pdf | −231.00 | −231.00 | 0 | Credit for 1 L of spoiled cream returned (GRN-507), taken off NDD-4471. You pay Nandi ₹9,619 in total. |
| scan_fcm_0932.jpg | 4,770.00 | 4,332.00 | 438.00 | Two deductions, neither owed: chicken billed 15 kg but the store weighed 13.5 kg (₹360), and 12 broken eggs rejected at the door were still billed (₹78). |
| FCM-0951.pdf | 1,250.00 | 0 | 1,250.00 | No order was raised: the chef asked for 5 kg by phone and it arrived (GRN-508). Billed ₹250/kg; your last agreed price is ₹240/kg. Your call: pay ₹1,250, pay ₹1,200, or keep holding. |
| SGT-2026-118.pdf | 11,009.25 | 9,591.75 | 1,417.50 | Oil billed at ₹165/L against an agreed ₹155/L: ₹157.50 extra, never owed. Cardamom 0.5 kg (₹1,260) was not on the order; the chef accepted it, so it waits for your OK. Rice, sugar and coffee match order PO-1104. |
| PR-INV-556.pdf | 6,272.00 | 6,272.00 | 0 | Items, rates and GST match order PO-1105. The bill adds up to ₹6,372 but asks for only ₹6,272, so we pay ₹6,272; PackRight may come back for ₹100. |
| GB-2688_scan.png | 1,620.00 | 1,500.00 | 120.00 | Tomatoes billed at ₹48/kg against an agreed ₹40/kg: ₹120 extra, never owed. Onion and coriander match order PO-1106. |
| cash_bill_raju.jpg | 320.00 | 0 (paid cash) | 0 | Already paid in cash, so there is nothing to pay. There is no order or delivery record for it; please confirm it for your books. |

Totals, leaving out the duplicate and paid-cash rows: billed 37,385.65 = pay now 33,889.75 + hold 3,495.90.

### 5.5 Human in the loop

- **Owner:** gets authority decisions (no PO, not on the PO, confirming a cash bill) and supplier-fault holds. A supplier-fault hold needs no decision and comes with a line like "ask for a credit note of ₹X".
- **Store manager:** gets low-confidence fields from the read gate, to confirm or correct.
- The run writes one draft WhatsApp message per decision to `outputs/whatsapp_drafts.md`, with numbered replies. Example:

  > FreshCut FCM/0951, ₹1,250: 5 kg chicken on 29 Nov with no order. Reply 1 pay ₹1,250 · 2 pay ₹1,200 (₹240/kg) · 3 keep holding.

- Answers go in `approvals.json`, keyed by the document's file hash, with amount, who, when and message id. A re-run moves the approved amount from hold to pay. If the bill changes, its hash changes and the approval no longer applies.
- **Never guessed:** an item code without step 1–3 evidence, a pack size, GST for an item not in the master, a PO link the bill does not state, received quantities, "already paid", and an ambiguous date.

### 5.6 Repo and outputs

- **Location:** a new standalone repo, `invoice-agent/`. Its contents:
  - `data/` — a copy of `assignment2_data`;
  - `src/invoice_agent/` — the reader, parser, mapping, ledger, report and second-reader modules;
  - `tests/`;
  - `outputs/`;
  - `eval/truth.json` with `eval/accuracy.py`;
  - `data/tolerances.csv` and `state/paid_register.csv` (which ships empty);
  - `requirements.txt` pinned: `pypdf==7.3.0`, `rapidocr==3.10.0`, `onnxruntime==1.32.0`, rapidfuzz, pytest, anthropic (only for the second reader). All versions are exact.
- **One command:** `python -m invoice_agent data` writes:
  - `outputs/json/<file>.json`;
  - `outputs/payment_run.md` and `.csv`;
  - `outputs/review_queue.csv`;
  - `outputs/whatsapp_drafts.md`.
- **Live demo:** drop a new file into `data/invoices/` and re-run.
  - If the interviewers also bring order or delivery rows, they are appended to the CSVs, which the README explains in one line. The folder argument means a whole new data folder works too.
  - Without matching rows, the new bill is held whole with a clear reason (`UNKNOWN_PO`, `NO_PO` or `NEW_SUPPLIER`). That is the correct behaviour, and the demo script says so.
  - The run works with or without an API key.

**JSON schema per document:**
- document fields: `source_file`, `doc_type`, `supplier`, `number`, `date` (ISO), `date_flag`, `po_ref`, `against_invoice`, `currency`;
- `supplier_gstin` with `gstin_valid`;
- `lines[]`, each with `description`, `item_code`, `map_confidence`, `map_method`, `qty`, `unit`, `qty_base`, `rate`, `gst_pct_printed`, `amount_printed`;
- `tax_lines[]`, `subtotal`, `grand_total_printed`, `grand_total_computed`;
- `read_gate` (passed / failed checks), `second_reader` (`on` / `off`, plus the list of disagreements) and `file_sha256`.

Every extracted field is an object: `{value, source, validated_by[], evidence, confidence}`.

### 5.8 Live demo app (added and approved by the candidate on 2026-12-08)

**API:** the pages sit on a JSON API, and the pages themselves read the same data the API returns.
- `GET /api/run` returns the payment run.
- `GET /api/bills/{file_hash}` returns one bill's reads, comparison, findings and decision.
- `POST /api/bills` uploads a bill.
- `POST /api/approvals` records an answer and re-runs.

**Why server-rendered and not React** (the candidate's choice): the brief grades the pipeline, and React would break the one-command, no-Node setup. Any frontend, React or WiseOrder's own, can be added on top of this API. The scaling work lives in the pipeline (a queue and workers, the register in a database), not in the screen.

The candidate asked for an app to use in the interview's 5-minute live run, with on-screen approvals and a professional, light pastel look.

**What it is**
- A local web app: FastAPI with Jinja2 templates and hand-written CSS. No CSS framework, no Streamlit.
- It starts with `python -m invoice_agent data --ui` and opens at `http://127.0.0.1:8000`.
- The Geist and Geist Mono fonts (SIL Open Font Licence) are bundled in the repo, so the app works offline.
- The app only displays and records. Every rupee figure comes from the same pipeline code the tests cover.

**Look:** the v5 mockup the candidate chose. Its file is copied to `docs/ui-reference.html` and is the reference for every screen.
- **Palette:**
  - pale blue background `#E8F0FB`;
  - white cards with 24 px rounded corners and `#D6E2F2` edges;
  - navy text `#14203B`, with muted text `#5A6782`;
  - cobalt `#2D5BD0` for the headline amount and section labels;
  - warm peach `#FFE7C4` with an orange dot, only for items that need the owner;
  - one soft colour per summary figure: mint for pay, pink for held, lavender for billed, peach for "needs your answer";
  - muted rose `#C04A6A` for held amounts.
- **Type:** Geist, with heavy, tight headlines; Geist Mono with tabular figures for every rupee amount.
- **Layout:** every group sits in its own rounded white box. Copy is plain and in sentence case, from the owner's side ("Butter was taxed at 18% instead of 5%.").

**Screens**
1. **Payment run (home).** It contains:
   - the headline "Pay ₹X this Friday";
   - a summary box with four coloured tags;
   - one box each for *Needs your answer*, *Pay part, hold the rest*, *Pay in full* and *Nothing to pay*, with one plain sentence and one main amount per bill;
   - a banner saying whether the second reader is on or off.
2. **Check a new bill.** You drop or choose a file. It is saved into `data/invoices/`, the pipeline re-runs, and the page goes to that bill's detail screen.
3. **Bill detail.**
   - Left: the bill image, or the PDF page rendered with `pypdfium2`, which is now pinned.
   - Right: one row per field, showing the local read, Haiku's read, and a status of *agree*, *differ* or *only one reader*. Disagreements are highlighted.
   - Below: the findings, each with its rupee amount, then the decision and the reason.
4. **Approvals.** Buttons sit on every owner item:
   - no-PO bills;
   - lines not on the PO;
   - suspected duplicates;
   - confirming a cash bill;
   - fields marked `needs_person`, which can be confirmed or corrected.

   Each click writes `approvals.json`, keyed by the file hash, then re-runs, and the bill moves to its new group. A short note confirms what happened, e.g. "Approved: pay ₹1,200 to FreshCut".
   - **Approving below the billed amount:** the rest stays in hold as "not owed". For example, FreshCut approved at ₹1,200 becomes pay ₹1,200, hold ₹50 "₹10/kg above the agreed price, not owed". So `pay + hold = billed` still holds.

**Speed:** reads are cached per file hash in `outputs/cache/`. Only a new or changed file is read again, so a re-run after an approval takes about a second in the demo.

**Tests:**
- An approval changes the payment run as expected (the FreshCut ₹1,200 case).
- The app's home page renders the same totals as `payment_run.csv`.

### 5.7 Accuracy, design note, logs

- **Truth file:** `eval/truth.json` holds the true value of every field on the 10 documents.
  - Claude builds it from reading the documents.
  - The candidate then hand-checks it before submission (decided in interview question 4).
  - The PDF may say "hand-checked" only after that check is done.
- **`accuracy.py`:**
  - **Headline money metric:** ₹ paid that should not have been (target 0) and ₹ held that should have been paid, compared with the expected run above. It is reported with the second reader on and with it off.
  - **Field-level accuracy** by doc type (PDF, scan, photo, handwritten). Each error is tagged as a reader/model error or a rule error.
- **Design note:**
  - where code and where a model is used, and why;
  - measured time per document (~0.05 s PDF, ~2 s image, plus the second-reader time when it is on);
  - cost: ₹0 without a key. Haiku 5.5 is $0.10 / $0.50 per MTok in/out according to Anthropic's pricing page, as read by a research agent on 2026-12-08. The builder re-opens that page and quotes it with its date before writing the figure.
  - scaling to 1,000 outlets × 50 bills/week = 50k bills/week: a queue + workers, the paid register in a database, alias learning from approvals, supplier templates, and e-invoice QR decoding.
- **Research the design rests on** (cite in the PDF with links and read dates; listed in §7).
- **AI-tool log:** where an AI suggestion was wrong. Examples so far:
  - `pdftotext -layout` corrupting rows;
  - a Haiku price first given unverified;
  - the GPU first assumed to be 6 GB, later found to be 4 GB with `nvidia-smi`;
  - the first design missing the cross-run paid register.

## 7. Sources from the 2026-12-08 research round

Research agents read these through search on 2026-12-08, most of them from the abstract or retrieved passages only.

The candidate says they went through most of these sources themselves, some found without any AI tool. Before the PDF is written:
- the candidate marks each source below **[read myself]** and/or **[found without AI]**;
- the PDF's learning log and source list then state, per source, who read it and how it was found.

The builder must not fill in these marks or reword the claim.
- **Model self-confidence is weak; adding validation signals helps.** It reports an AUROC of 0.54–0.74 from the model's own confidence, rising to 0.90–0.99 with validation signals: https://aclanthology.org/2026.docinsights-1.17.pdf
- **Rules plus a VLM as a "denoiser" on 11,253 invoices:** 73% auto-validated at 0.96% field error: https://dl.acm.org/doi/pdf/10.1145/3820755.3821480
- **Disagreement between two reads as a signal** (AUROC 0.928 on DocILE): https://arxiv.org/abs/2606.24420 [read]
- **IBM's accounts-payable work (AAAI 2022):** tolerance-based line matching and fuzzy duplicate scoring: https://doi.org/10.1609/aaai.v36i11.21506 [read]
- **OCR beats a whole-page VLM on exact transcription; VLMs belong inside hybrid setups:** https://escholarship.org/content/qt28j4w273/qt28j4w273.pdf [read]
- **Dynamics 365's 0% default price tolerance:** https://github.com/MicrosoftDocs/Dynamics-365-Unified-Operations-Public/blob/main/articles/finance/accounts-payable/tasks/set-up-accounts-payable-invoice-matching-validation.md
- **Oracle Payables tolerances and holds:** https://docs.oracle.com/en/cloud/saas/financials/25d/fappp/invoice-tolerances.html[read]
- **Duplicate rules with OCR confusion pairs:** https://inlet-ap.com/docs/duplicate-detection [read]
- **Rossum's validation sources and 0.8 threshold:** https://rossum.app/api/docs/openapi/guides/automation/
- **The GSTIN checksum algorithm:** https://gstinapi.com/blog/gstin-checksum-algorithm [read]
- **invoice2data:** the same "free reader, LLM only as fallback" shape: https://github.com/invoice-x/invoice2data[read]
- **Local VLM tests** (qwen2.5vl:7b at 5.2 GB and 40–48 s per document): webscraft.org, 2026-11-24. The research agent did not give the exact URL; the builder finds it again or drops the claim.

## 6. Left to the builder

- Whether Haiku also gets the rendered PDF page. `pypdfium2` is pinned for the app's bill preview either way.

- Module boundaries, function names, regex details and the exact Haiku prompt.
- The test file layout.
- Rendering the 3-page A2 PDF. Reuse the A1 approach (`docs/render_a1.py`) where it helps.
