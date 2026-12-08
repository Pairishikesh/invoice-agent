# Invoice agent

Reads a café's supplier bills (PDFs, scans, phone photos, a handwritten cash bill), checks each one against the purchase orders and goods-received records, and writes a payment run: per bill, the amount billed, the amount to pay now, the amount to hold, and the reason in plain words.

Built for Assignment 2 of a hiring assessment. All documents in `data/` are synthetic.

## Setup

Python 3.11. All versions are pinned in `requirements.txt`.

Windows (PowerShell):

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

macOS / Linux:

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run it

One command reads every bill in `data/invoices/` and writes `outputs/`:

```
python -m invoice_agent data --gstin-check shape
```

It prints the totals: pay now ₹33,889.75, hold ₹3,495.90. The committed `outputs/` were made with this command.

The demo web app runs the same pipeline and shows it at http://127.0.0.1:8000 (Ctrl+C stops it):

```
python -m invoice_agent data --gstin-check shape --ui
```

Other flags:
- `--no-second-reader` skips the model read even when a key is set.
- `--commit-payments` records the bills paid in this run in `state/paid_register.csv`, so a later run will not pay them again. Without it every run is a dry run.
- `--out FOLDER` writes somewhere other than `outputs/`.

## The optional API key

Without a key the run is free and fully local: pypdf reads PDFs, RapidOCR reads images, and plain code does every check. With `ANTHROPIC_API_KEY` set, Claude Haiku reads each bill a second time and plain code compares the two reads field by field. A disagreement sends that field to a person. The model never decides pay or hold.

Set the key in your shell for the current session. Do not put it in any file in this repo.

Windows (PowerShell):

```
$env:ANTHROPIC_API_KEY = "<your key>"
```

macOS / Linux:

```
export ANTHROPIC_API_KEY="<your key>"
```

## Adding a new bill

Drop the file (PDF, JPG or PNG) into `data/invoices/` and run the command again. Only new or changed files are read again; earlier reads are cached in `outputs/cache/`.

If the bill comes with its own order and delivery, first add rows to the CSVs in the same format as the existing rows:
- `data/purchase_orders.csv`, one row per ordered item: `po_id,po_date,supplier,item_code,qty,unit,agreed_rate_inr`
- `data/goods_received.csv`, one row per item the store accepted: `grn_id,received_on,supplier,po_id,item_code,qty_received,unit,remarks`

Use supplier names as in the existing rows and item codes from `data/item_master.csv`. Without matching rows the new bill is held whole with a reason (no order, unknown order or new supplier). That is the intended behaviour.

A whole new data folder also works: `python -m invoice_agent path/to/folder`, where the folder holds the four CSVs and an `invoices/` folder.

## Output files

In `outputs/`:
- `json/<file>.json`: one per document. Every field has its value, its source, what checked it, the evidence text and a confidence. The file also holds the findings and the pay/hold decision.
- `payment_run.md` and `payment_run.csv`: the owner's table, one row per bill with billed, pay now, hold and reason, plus totals.
- `review_queue.csv`: fields a person should confirm or correct.
- `whatsapp_drafts.md`: one draft message per decision the owner must make, with numbered replies. Nothing is sent.
- `accuracy.md`: the accuracy report (see below).

The owner's answers go in `state/approvals.json` (the web app writes it). The next run applies them.

## Tests

```
python -m pytest -q
```

The suite takes about 75 seconds, mostly OCR. It covers unit conversion, the rate check, duplicate detection, the credit note, the second reader's comparison, the web app, and an end-to-end check that the payment run for the 10 bills matches the expected figures.

## Accuracy

```
python eval/accuracy.py
```

This compares a fresh run with `eval/truth.json` (the true value of every field on the 10 documents) and with the expected payment run in the design. It prints the report and writes it to `outputs/accuracy.md`:
- money: rupees paid that should not have been, and rupees held that should have been paid (both ₹0 on the current run);
- field accuracy by document kind (PDF, scan, photo, handwritten);
- every wrong field, tagged `reader` (the OCR or model text was wrong) or `rule` (the text was right, and a parsing, mapping or conversion rule got the value wrong).

It runs the pipeline in a temporary folder with no approvals and never writes to `state/`. `--second-reader off` skips the model.

## Design

Plain code does every calculation, match and pay/hold decision; a model is only ever a second reader. PDFs are read from their text layer and images with local OCR, then parsed into one schema. A read gate checks each bill's own arithmetic, and a field it cannot confirm goes to a person instead of being guessed. Items are mapped to the item master by alias, then fuzzy match. A running ledger keyed by supplier, order and item compares each line with what was ordered and what the store accepted, in base units, and applies the rate, GST, quantity, duplicate, credit-note and no-order rules in a fixed order. Each finding holds only its own rupees, so a bill with one overcharge is paid in part. All money is Decimal. The full design, including the rule order and the expected payment run, is in [docs/design.md](docs/design.md).

## Known limits

- None of the sample GSTINs pass the official GSTIN checksum, so the demo and the submission run use `--gstin-check shape`, which checks only the format. The money is the same in both modes; the default official mode adds a review note to each bill that prints a GSTIN.
- Handwriting is the weakest input. The one handwritten cash bill reads correctly, but local OCR will misread other handwriting more often than print; such fields go to the review queue.
- `eval/truth.json` was built by Claude from the documents and is waiting for the candidate's hand-check.
- The second reader's live API call has not been exercised in this environment (no key was set). Its comparison logic is tested with simulated model answers.
