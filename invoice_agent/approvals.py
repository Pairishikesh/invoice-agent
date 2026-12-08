"""The owner's answers, kept in a JSON file keyed by the bill's file hash (spec §5.5)."""
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path


def _amount(x) -> Decimal | None:
    """None stays None; anything else must be a finite, non-negative number or this raises ValueError."""
    if x in (None, ""):
        return None
    try:
        d = Decimal(str(x))
    except ArithmeticError:
        raise ValueError(f"bad amount: {x!r}") from None
    if not d.is_finite() or d < 0:
        raise ValueError(f"bad amount: {x!r}")
    return d


def load_approvals(path) -> dict[str, list[dict]]:
    """{file_sha256: [entry, ...]}; amounts come back as Decimal. A missing file is an empty dict."""
    p = Path(path)
    if not p.exists():
        return {}
    raw = json.loads(p.read_text(encoding="utf-8") or "{}")
    out = {}
    for sha, entries in raw.items():
        good = []
        for e in entries if isinstance(entries, list) else []:
            try:
                good.append({**e, "amount": _amount(e.get("amount"))})
            except (ValueError, AttributeError):
                continue  # a bad entry is skipped, not fatal
        out[sha] = good
    return out


def record_approval(path, file_sha256: str, action_id: str, amount: Decimal | None, who: str,
                    value: str | None = None, line_no: int | None = None, field: str | None = None) -> None:
    """Appends one answer; earlier entries are never rewritten. `field` names the field a correction is for."""
    amount = _amount(amount)
    p = Path(path)
    raw = json.loads(p.read_text(encoding="utf-8") or "{}") if p.exists() else {}
    entry = {"action_id": action_id, "amount": None if amount is None else str(amount), "who": who,
             "value": value, "at": datetime.now(timezone.utc).isoformat(), "message_id": str(uuid.uuid4())}
    if line_no is not None:
        entry["line_no"] = line_no
    if field is not None:
        entry["field"] = field
    raw.setdefault(file_sha256, []).append(entry)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
