# Decisions

Who decided what while this was built. Rishikesh B Pai made the design decisions in the first list and reviewed every code change and every decision in the second list as the build ran. The second list was proposed by the AI (Claude Code) where the design left a gap; each line says what it costs if it is wrong.

## Design decisions (Rishikesh)

- Read bills locally and for free: the PDF text layer (pypdf) and local OCR for images (RapidOCR on onnxruntime). An LLM only reads a second time to catch misreads; it never decides money. All dependencies use permissive licences.
- Plain code does every check and every rupee: pay = min(what the lines earn, what the bill asks for); the rest is held with a reason.
- A live web demo with on-screen approvals (server-rendered pages, no front-end framework), in light pastel colours.
- The GSTIN check is switchable: the official check character for real use, a shape-only check for the synthetic demo data.
- Re-runs keep a hold open: a partly-paid bill keeps its held amount and can still be approved; approving pays only the difference; paid bills keep counting against their order.
- A line rate a person confirms is rounded to paise.
- The truth file for the accuracy report was hand-checked.
- For the demo machine only: the second reader goes through a router and connects over IPv4.
- **Haiku's reading is primary (identified by Rishikesh while testing, 2026-12-08).** Testing his own grocery bill, a layout the local reader had never seen, he found that the local reader took the page header as the supplier and found no lines, while Haiku read the bill well. He changed the design: when a key is set, Haiku's values come first and the local read is the cross-check. Haiku gives a confidence for every value and may guess, but the confidence used comes from evidence, not from the model's say-so: high when both readers agree or the arithmetic confirms it; medium when only Haiku read it and is sure; low otherwise. Haiku's own rating can only lower a field. Low-confidence fields and disagreements go to a person, and money is still paid only on lines that add up. With no key, the local reader stays primary.
- **Evidence beats the model on totals (Rishikesh, 2026-12-08).** When Haiku's subtotal or a tax amount does not add up and the local reader's value does, the local value is used and the difference goes to the review queue as a note; no money is held for it. A wrong grand total still holds the bill for a person, since it is the figure paid.

## Build decisions (proposed by the AI, reviewed by Rishikesh)

| Decision | Cost if wrong |
|---|---|
| Item names match on `token_sort_ratio` ≥ 90 against the aliases, and every number in the name must match ("box 250ml" never becomes "box 500ml"). | Some genuine near-misses go to a person instead of being paid. |
| A bare "No" is a bill-number label only when followed by ":" or "#"; the café's own bill-to block never supplies number, date or PO. | A bill printed as "No. ABC-1" loses its number and waits for a person. |
| The supplier GSTIN comes from the header only; Bean & Leaf's own GSTIN is never taken as the supplier's. | A supplier GSTIN printed next to the bill-to block reads as missing; no money is held for that alone. |
| A bare date (no label) is used only on a cash bill, and only when exactly one appears above the items. | A cash bill with two bare dates waits for a person. |
| A low OCR score on number, date, PO or GSTIN sends the bill to a person. | More scans go to a person. |
| GST lines with no tax line for their rate fail as "tax missing"; the gate re-checks after each answer. | A bill with genuinely untaxed GST lines waits for a person. |
| Supplier names are cleaned for display but compared on a normalised key. | None. |
| A credit note with a missing or positive total is not applied; it waits for a person. | A real credit is taken one run later. |
| The reason text matches the money held; when the printed total is already lower, it says so. | Wording only. |
| A short delivery on a later bill names the bill that already used the delivered quantity. | Wording only. |
| Only answers the app offered count; an amount above the offered one is capped; "pay last agreed" needs an amount. | An unusual answer is ignored rather than paid. |
| "Different bill" and "confirm supplier" run the normal checks; "same bill" marks a duplicate. | A confirmed bill can still be held by a later check. |
| A person can correct only a field the app flagged. | An unflagged typo needs a re-scan. |
| A second-reader disagreement on subtotal or tax is a note, not a hold (the arithmetic gate checks totals); line-count disagreements hold the bill until confirmed. | A tax misread that still adds up could pass. |
| Field confidence follows the design (high / medium / low from how the field was checked). | None. |
| No invoices folder means an empty run; a missing master file is a one-line error. | None. |
| The web app offers confirm/correct only for flagged fields and shares the ledger's helpers. | None. |
| A date printed without a year takes the latest year in the order and delivery files, never today's date. | One date on one cash bill is off by a year; no money changes. |
| Confirming an unknown order number clears the question but keeps the bill held. | One answer that changes nothing on that bill. |
| The scanned-PDF test helper pins Pillow. | One extra pinned line. |
| A line's GST rate is not held when Haiku reads it differently: pay uses the item list's rate, which the brief says is correct. | A misread rate on the bill is not raised; it never changes the amount paid. |
| A bill that asks for less than its lines add up to is paid at the lower figure and listed in the review queue, with no money held (reviewer feedback, 2026-12-08). | One extra review row per such bill. |
| Haiku is called "Haiku" everywhere a person reads it: `--no-haiku` and `eval --haiku`, with the old `second-reader` flags kept as aliases. Internal names and the JSON key stay `second_reader`. | None. |
