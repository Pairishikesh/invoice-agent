import os
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # the repo root: default state/ and outputs/ live here

MODEL_ID = os.environ.get("HAIKU_MODEL", "claude-haiku-5-5")  # a router may name it differently
OCR_MIN_SCORE = 0.85
TOTAL_TOLERANCE = Decimal("1.00")
TAX_TOLERANCE = Decimal("0.05")
LINE_TOLERANCE = Decimal("0.01")
GSTIN_MODE = "official"  # "official" (mod-36 check character) | "shape"; the CLI flag --gstin-check sets it
OWN_GSTIN = "29AAHFB0000X1Z0"  # Bean & Leaf's own ID; never a supplier's
