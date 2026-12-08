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

Run every command from the repo root. One command reads every bill in `data/invoices/` and writes `outputs/`:

```
python -m invoice_agent data --gstin-check shape
```

It prints the totals: pay now ₹33,889.75, hold ₹3,495.90. The committed `outputs/` were made with this command plus `--no-haiku`, with no approvals and an empty paid register.

The demo web app runs the same pipeline and shows it at http://127.0.0.1:8000 (Ctrl+C stops it):

```
python -m invoice_agent data --gstin-check shape --ui
```

Other flags:
- `--no-haiku` skips the Haiku read even when a key is set (`--no-second-reader` still works).
- `--commit-payments` records what this run pays in `state/paid_register.csv` (one row per bill, and a credit note taken as a negative row), so a later run will not pay it again. Without it every run is a dry run.
- `--out FOLDER` writes somewhere other than `outputs/`.

### Running again after a committed run

A bill in the paid register is checked again like any other bill, so its goods still count against its order and the same goods are never paid twice. Then:
- a bill paid in full, with nothing held and nothing asked, shows as already paid (pay ₹0, hold ₹0) and is left out of the totals;
- a bill paid in part keeps its hold open. Its reason starts with what was paid and what is still held (for example "₹9,591.75 paid on 2026-12-08; ₹1,417.50 still held."), and the owner can still approve the held rupees. Approving pays only that amount; with `--commit-payments` it goes into the register as a new row, and the rows for one bill add up;
- a credit note already taken is never taken again.

The payment run then reads billed = paid earlier + pay now + hold.

## Who answers what

The agent never guesses. What it cannot settle goes to a person, and the money waits:
- the owner decides on authority: a bill with no order (pay it, pay the last agreed price, or keep holding), an item that was not on the order, a suspected duplicate, a supplier whose tax ID changed, and confirming that a cash bill was paid;
- the store manager checks reads: a field read with low confidence, a field where Haiku and the local read disagree, a line whose figures do not multiply out, a subtotal or tax line that does not add up. Each question has a confirm and a correct answer, and either one changes the bill on the next run;
- never guessed: a missing or unreadable bill number, date, supplier or total; a date that could be day/month or month/day; an item that is not in the item list; a unit that cannot be converted. Each one holds the money it covers until someone answers.

`whatsapp_drafts.md` holds the questions as messages, split by who should answer them.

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

`data/tolerances.csv` sets how far a bill may go over the agreed rate or the ordered quantity before money is held: `supplier,item_code,price_over_pct,qty_over_pct`, with `*` for any. The shipped row `*,*,0,0` allows nothing over.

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

The suite takes about 2 minutes, mostly OCR. It covers unit conversion, the rate check, duplicate detection, the credit note, the comparison of Haiku's read with the local read, the web app, and an end-to-end check that the payment run for the 10 bills matches the expected figures.

## Accuracy

```
python eval/accuracy.py
```

This compares a fresh run with `eval/truth.json` (the true value of every field on the 10 documents) and with the expected payment run in the design. It prints the report and writes it to `outputs/accuracy.md`:
- money: rupees paid that should not have been, and rupees held that should have been paid (both ₹0 on the current run);
- field accuracy by document kind (PDF, scan, photo, handwritten);
- every wrong field, tagged `reader` (the OCR or model text was wrong) or `rule` (the text was right, and a parsing, mapping or conversion rule got the value wrong).

It runs the pipeline in a temporary folder with no approvals and never writes to `state/`. `--haiku off` skips Haiku.

## Design

Plain code does every calculation, match and pay/hold decision; a model only reads. When a key is set, Claude Haiku reads every bill first and gives a confidence per value; the local read (PDF text layer, or local OCR for images) cross-checks it, and the confidence used comes from that evidence, not from the model. With no key the local read is used alone. A read gate checks each bill's own arithmetic, and a field it cannot confirm goes to a person instead of being guessed. Items are mapped to the item master by alias, then by the order (a line on the order the bill names with the same supplier, quantity, unit and rate, which is how "Aloo" becomes potato), then by fuzzy match; the reason names every mapping that was not an exact alias. A running ledger keyed by supplier, order and item compares each line with what was ordered and what the store accepted, in base units, and applies the rate, GST, quantity, duplicate, credit-note and no-order rules in a fixed order. Each finding holds only its own rupees, so a bill with one overcharge is paid in part. All money is Decimal. The full design, including the rule order and the expected payment run, is in [docs/design.md](docs/design.md).

## Known limits

- None of the sample GSTINs pass the official GSTIN checksum, so the demo and the submission run use `--gstin-check shape`, which checks only the format. The money is the same in both modes; the default official mode adds a review note to each bill that prints a GSTIN.
- Shape mode can hide an O/0 misread in a GSTIN: where the format allows a letter or a digit, both pass, and the supplier check treats O and 0 as the same character. The official checksum would catch it.
- Handwriting is the weakest input. The one handwritten cash bill reads correctly because it is set in a clean handwriting-style font on a straight page; real handwriting will be misread more often, and such fields go to the review queue.
- `eval/truth.json` was built by Claude from the documents and hand-checked by the candidate, and the expected payment run in `docs/design.md` was also written by us. So "₹0 wrong" is checked against our own reading of the brief, not an independent answer key.
- The live Haiku runs were made through RapidRouter, a third-party API router, so these synthetic bills passed through a third party. A real deployment calls Anthropic's API directly under the company's own agreement; with no key, nothing leaves the machine. The tests use simulated model answers and need no key.
- One field is filled in rather than asked: a blank GST % cell takes the item master's rate, because the brief says the master is correct. It can lower what is paid, never raise it.
