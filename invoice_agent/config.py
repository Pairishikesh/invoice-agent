from decimal import Decimal

MODEL_ID = "claude-haiku-5-5"
OCR_MIN_SCORE = 0.85
TOTAL_TOLERANCE = Decimal("1.00")
TAX_TOLERANCE = Decimal("0.05")
LINE_TOLERANCE = Decimal("0.01")
GSTIN_MODE = "official"  # "official" (mod-36 check character) | "shape"; the CLI flag --gstin-check sets it
OWN_GSTIN = "29AAHFB0000X1Z0"  # Bean & Leaf's own ID; never a supplier's
