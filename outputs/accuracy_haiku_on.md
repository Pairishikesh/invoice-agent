# Accuracy report

Second reader: on. GSTIN check: shape. No approvals, empty paid register.
Truth file: eval/truth.json, built by Claude from the documents; hand-checked by Rishikesh B Pai on 2026-12-08.

## Money (against the expected run in the design, §5.4)

- Paid that should not have been: ₹0.00
- Held that should have been paid: ₹0.00

## Field accuracy by document kind

| Kind | Files | Correct | Total | Accuracy |
|---|---|---|---|---|
| pdf | 6 | 208 | 208 | 100.0% |
| scan | 2 | 57 | 57 | 100.0% |
| photo | 1 | 38 | 38 | 100.0% |
| handwritten | 1 | 24 | 24 | 100.0% |
| all | 10 | 327 | 327 | 100.0% |

## Wrong fields

`reader`: the text the reader produced (OCR, or the model when the second reader is on) is wrong. `rule`: that text was right, but a parsing, mapping or conversion rule lost or changed the value. PDFs are read from their text layer, which is exact, so every PDF error is a rule error.

None.
