from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any


@dataclass
class Field:
    value: Any
    source: str  # "pdf_text" | "ocr" | "model" | "person"
    evidence: str = ""  # raw text + row index, e.g. "row 3: '1.170.00'"
    validated_by: list[str] = field(default_factory=list)

    @property
    def confidence(self) -> str:
        if {"arithmetic", "second_reader", "person"} & set(self.validated_by):
            return "high"
        return "medium" if self.validated_by else "low"


@dataclass
class Line:
    no: int
    description: Field
    qty: Field
    unit: Field
    rate: Field
    gst_pct: Field
    amount: Field
    item_code: str | None = None
    map_method: str = ""
    map_confidence: float = 0.0
    qty_base: Decimal | None = None
    rate_base: Decimal | None = None


@dataclass
class ExtractedDoc:
    source_file: str
    file_sha256: str
    doc_kind: str  # "pdf" | "scan" | "photo" | "handwritten"
    doc_type: Field  # "invoice" | "credit_note" | "cash_bill" | "unknown"
    supplier: Field
    supplier_gstin: Field
    number: Field
    date: Field
    date_flag: str
    po_ref: Field
    against_invoice: Field
    paid_marker: bool
    lines: list[Line]
    tax_lines: list[tuple[str, Field]]
    subtotal: Field
    grand_total: Field
    gate_failures: list[str] = field(default_factory=list)
    second_reader: str = "off"  # "on" | "off" | "failed"
    disagreements: list[str] = field(default_factory=list)  # field paths, e.g. "lines[2].rate"
    local_counts: dict = field(default_factory=dict)  # the local read's count where Haiku's differs, e.g. {"lines.count": 3}


@dataclass
class Finding:
    code: str
    amount: Decimal
    line_no: int | None
    facts: dict


@dataclass
class Decision:
    source_file: str
    file_sha256: str
    supplier: str
    number: str | None
    billed: Decimal
    pay_now: Decimal
    hold: Decimal
    status: str  # "pay" | "part" | "hold" | "ask" | "duplicate" | "paid" | "credit"
    group: str  # "needs_answer" | "part" | "full" | "nothing"
    findings: list[Finding]
    reason: str
    owner_actions: list[dict]
    paid_before: Decimal = Decimal(0)  # paid for this bill in earlier runs (paid register)
    computed: Decimal | None = None  # the bill's lines with GST, as the ledger adds them up
