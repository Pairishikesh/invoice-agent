import re
from decimal import Decimal
from pathlib import Path

from rapidfuzz.distance import Levenshtein

from invoice_agent.config import TOTAL_TOLERANCE
from invoice_agent.gstin import apply_confusion
from invoice_agent.models import ExtractedDoc

_RANK = {"pdf_text": 3, "ocr": 2, "model": 1}
_STRENGTH = {"duplicate": 3, "paid_earlier": 2, "suspected": 1}


def norm_number(n: str) -> str:
    """Alphanumerics only, OCR confusions mapped, leading zeros stripped."""
    return apply_confusion(re.sub(r"[^0-9A-Za-z]", "", n)).lstrip("0")


def clean_supplier(s) -> str:
    return " ".join(str(s or "").split())


def supplier_key(s) -> str:
    return clean_supplier(s).casefold()


def _supplier(d: ExtractedDoc) -> str:
    return supplier_key(d.supplier.value)


def _num(d: ExtractedDoc) -> str | None:
    v = d.number.value
    return norm_number(str(v)) if v else None


def _total(d: ExtractedDoc) -> Decimal | None:
    v = d.grand_total.value
    return None if v is None else Decimal(str(v))


def _is_credit(d: ExtractedDoc) -> bool:
    return d.doc_type.value == "credit_note"


def _keep_key(d: ExtractedDoc):
    f = d.number if d.number.value else d.grand_total
    return (_RANK.get(f.source, 0), -len(d.gate_failures))


def _pair_kind(a: ExtractedDoc, b: ExtractedDoc) -> str | None:
    if a.file_sha256 == b.file_sha256:
        return "duplicate"
    if _is_credit(a) != _is_credit(b) or _supplier(a) != _supplier(b):
        return None
    na, nb = _num(a), _num(b)
    ta, tb = _total(a), _total(b)
    if na and nb:
        if na == nb:
            return "duplicate"
        if ta is not None and ta == tb and Levenshtein.distance(na, nb) == 1:
            return "suspected"
    if (ta is not None and tb is not None and a.date.value is not None
            and a.date.value == b.date.value and abs(ta - tb) <= TOTAL_TOLERANCE):
        return "suspected"
    return None


def find_duplicates(docs: list[ExtractedDoc], register: list[dict]) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}

    def put(sha: str, kind: str, other: str) -> None:
        if sha not in out or _STRENGTH[kind] > _STRENGTH[out[sha][0]]:
            out[sha] = (kind, other)

    for i, a in enumerate(docs):
        for b in docs[i + 1:]:
            kind = _pair_kind(a, b)
            if kind is None:
                continue
            keep, drop = (b, a) if _keep_key(b) > _keep_key(a) else (a, b)
            put(drop.file_sha256, kind, Path(keep.source_file).name)

    by_sha = {r["file_sha256"]: r["run_date"] for r in register}
    by_key = {(supplier_key(r["supplier"]), r["number_norm"]): r["run_date"] for r in register}
    for d in docs:
        n = None if _is_credit(d) else _num(d)  # register holds paid invoices only
        hit = by_sha.get(d.file_sha256) or (by_key.get((_supplier(d), n)) if n else None)
        if hit:
            put(d.file_sha256, "paid_earlier", hit)
    return out
