"""One command from a folder of bills to decisions and report files (spec §5.6), with a per-file cache."""
import hashlib
import json
import os
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from invoice_agent import config, read_pdf
from invoice_agent.approvals import load_approvals
from invoice_agent.gate import apply_gate
from invoice_agent.ledger import apply_corrections, decide, prepare_lines
from invoice_agent.master import load_master
from invoice_agent.models import Decision, ExtractedDoc, Field, Line
from invoice_agent.read_image import read_document
from invoice_agent.register import append_register, load_register
from invoice_agent.second_reader import apply_second_reader

CACHE_VERSION = 1  # bump when the shape of a cached read changes; entries with another version are ignored
SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
_TYPES = {"Field": Field, "Line": Line, "ExtractedDoc": ExtractedDoc}


class DataError(Exception):
    """The data folder cannot be used (a master file is missing); the message names the file."""


MASTER_FILES = ("item_master.csv", "purchase_orders.csv", "goods_received.csv", "tolerances.csv")


@dataclass
class RunResult:
    docs: list[ExtractedDoc]  # as reported: person corrections applied, lines mapped
    decisions: list[Decision]
    totals: dict[str, Decimal]  # billed / pay_now / hold / paid_before, duplicates and paid-cash bills left out
    second_reader: str  # "on" | "off" | "failed"
    unreadable: list[tuple[str, str]] = field(default_factory=list)
    committed: int = 0  # rows appended to the paid register
    review_count: int = 0  # rows in review_queue.csv


# ---- cache -----------------------------------------------------------------------------------------------

def _enc(o):
    if is_dataclass(o):
        return {"__dc": type(o).__name__, **{f.name: _enc(getattr(o, f.name)) for f in fields(o)}}
    if isinstance(o, Decimal):
        return {"__dec": str(o)}
    if isinstance(o, date):
        return {"__date": o.isoformat()}
    if isinstance(o, tuple):
        return {"__tuple": [_enc(x) for x in o]}
    if isinstance(o, list):
        return [_enc(x) for x in o]
    return o


def _dec(o):
    if isinstance(o, list):
        return [_dec(x) for x in o]
    if isinstance(o, dict):
        if "__dc" in o:
            return _TYPES[o["__dc"]](**{k: _dec(v) for k, v in o.items() if k != "__dc"})
        if "__dec" in o:
            return Decimal(o["__dec"])
        if "__date" in o:
            return date.fromisoformat(o["__date"])
        if "__tuple" in o:
            return tuple(_dec(x) for x in o["__tuple"])
    return o


def _master_fingerprint(data_dir: Path) -> str:
    """A read depends on the master files (supplier match, date hints): when they change the cache is stale."""
    h = hashlib.sha256()
    for n in ("item_master.csv", "purchase_orders.csv", "goods_received.csv"):
        h.update((data_dir / n).read_bytes())
    return h.hexdigest()


def _load(cache_dir: Path, sha: str, fp: str) -> dict | None:
    try:
        e = json.loads((cache_dir / f"{sha}.json").read_text(encoding="utf-8"))
        if e.get("version") != CACHE_VERSION or e.get("master") != fp:
            return None
        e["doc"] = _dec(e["doc"])
        e["compared"] = _dec(e["compared"]) if e.get("compared") else None
        return e
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _save(cache_dir: Path, sha: str, fp: str, e: dict) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    out = {"version": CACHE_VERSION, "master": fp, "sha256": sha, "pdf_text": e["pdf_text"],
           "doc": _enc(e["doc"]), "compared": _enc(e["compared"]) if e["compared"] else None}
    (cache_dir / f"{sha}.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")


def _read(path: Path, master, fp: str, cache_dir: Path, use_model: bool) -> ExtractedDoc:
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    e = _load(cache_dir, sha, fp)
    if e is None:
        doc = apply_gate(read_document(path, master))
        text = None
        if path.suffix.lower() == ".pdf":
            try:
                text = "\n".join(read_pdf.pdf_lines(path)) or None
            except Exception:
                text = None
        e = {"doc": doc, "compared": None, "pdf_text": text}
        _save(cache_dir, sha, fp, e)
    doc = e["doc"]
    if use_model:
        if e["compared"] is None:  # only the model read and the comparison; the local read is not repeated
            c = apply_second_reader(doc, path, e["pdf_text"], master=master)
            if c.second_reader != "on":  # a failed call is not cached: the next run tries again
                c.source_file = path.name
                return c
            e["compared"] = c
            _save(cache_dir, sha, fp, e)
        doc = e["compared"]
    doc.source_file = path.name
    return doc


# ---- the run ---------------------------------------------------------------------------------------------

def run(data_dir: Path, out_dir: Path, second_reader: bool, commit: bool, *,
        state_dir: Path = config.ROOT / "state") -> RunResult:
    from invoice_agent.report import write_reports  # report imports nothing from here at load time

    data_dir, out_dir, state_dir = Path(data_dir), Path(out_dir), Path(state_dir)
    missing = [n for n in MASTER_FILES if not (data_dir / n).is_file()]
    if missing:
        raise DataError(f"missing {', '.join(missing)} in {data_dir}")
    master = load_master(data_dir)
    fp = _master_fingerprint(data_dir)
    use_model = bool(second_reader and os.environ.get("ANTHROPIC_API_KEY"))
    docs, unreadable = [], []
    inv = data_dir / "invoices"  # a missing folder is an empty run
    files = sorted(inv.iterdir(), key=lambda p: (p.name.lower(), p.name)) if inv.is_dir() else []
    for p in files:
        if p.is_file() and p.suffix.lower() in SUFFIXES:
            try:
                docs.append(_read(p, master, fp, out_dir / "cache", use_model))
            except Exception as ex:  # one bad file must not hide the others, and is never dropped silently
                unreadable.append((p.name, f"{type(ex).__name__}: {ex}"))
    register = load_register(state_dir / "paid_register.csv")
    approvals = load_approvals(state_dir / "approvals.json")
    decisions = decide(docs, master, register, approvals)
    shown = []
    for d in docs:
        c = apply_corrections(d, approvals, master)
        prepare_lines(c, master)
        shown.append(c)
    counted = [d for d in decisions if d.status not in ("duplicate", "paid")]
    totals = {k: sum((getattr(d, k) for d in counted), Decimal(0)) for k in ("billed", "pay_now", "hold", "paid_before")}
    if not use_model:
        status = "off"
    else:
        status = "failed" if any(d.second_reader == "failed" for d in docs) else "on"
    res = RunResult(shown, decisions, totals, status, unreadable)
    write_reports(res, out_dir, master)
    if commit:
        append_register(state_dir / "paid_register.csv", decisions, date.today())
        res.committed = sum(1 for d in decisions if d.pay_now != 0)
    return res
