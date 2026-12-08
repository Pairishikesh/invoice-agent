# Accuracy report

Second reader: off. GSTIN check: shape. No approvals, empty paid register.
Truth file: eval/truth.json, built by Claude from the documents; hand-checked by Rishikesh B Pai on 2026-12-08.

## Money (against the expected run in the design, §5.4)

- Paid that should not have been: ₹0.00
- Held that should have been paid: ₹0.00

## Field accuracy by document kind

| Kind | Files | Correct | Total | Accuracy |
|---|---|---|---|---|
| pdf | 6 | 202 | 208 | 97.1% |
| scan | 2 | 50 | 57 | 87.7% |
| photo | 1 | 38 | 38 | 100.0% |
| handwritten | 1 | 24 | 24 | 100.0% |
| all | 10 | 314 | 327 | 96.0% |

## Wrong fields

`reader`: the text the reader produced (OCR, or the model when the second reader is on) is wrong. `rule`: that text was right, but a parsing, mapping or conversion rule lost or changed the value. PDFs are read from their text layer, which is exact, so every PDF error is a rule error.

| File | Kind | Field | Truth | Read | Tag |
|---|---|---|---|---|---|
| FCM-0951.pdf | pdf | tax_lines[1].label | GST (exempt items) | (not read) | rule |
| FCM-0951.pdf | pdf | tax_lines[1].amount | 0.00 | (not read) | rule |
| GB-2688_scan.png | scan | lines[2].gst_pct | 0 | None | reader |
| GB-2688_scan.png | scan | lines[3].gst_pct | 0 | None | reader |
| NDD-4471.pdf | pdf | tax_lines[1].label | CGST 2.5% on 1,320.00 | CGST 2.5% | rule |
| NDD-4471.pdf | pdf | tax_lines[2].label | SGST 2.5% on 1,320.00 | SGST 2.5% | rule |
| NDD-4471.pdf | pdf | tax_lines[3].label | CGST 9% on 2,080.00 | CGST 9% | rule |
| NDD-4471.pdf | pdf | tax_lines[4].label | SGST 9% on 2,080.00 | SGST 9% | rule |
| scan_fcm_0932.jpg | scan | supplier_gstin | 29AAJFF0000L1Z0 | 29AAJFF0000L1ZO | reader |
| scan_fcm_0932.jpg | scan | lines[1].gst_pct | 0 | None | reader |
| scan_fcm_0932.jpg | scan | lines[2].description | Eggs (tray of 30) | Eggs (tray qf 30) | reader |
| scan_fcm_0932.jpg | scan | tax_lines[1].label | GST (exempt items) | (not read) | rule |
| scan_fcm_0932.jpg | scan | tax_lines[1].amount | 0.00 | (not read) | rule |

5 reader errors, 8 rule errors.
