"""The owner's answers, kept in a JSON file keyed by the bill's file hash (spec §5.5)."""
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path


def load_approvals(path) -> dict[str, list[dict]]:
    """{file_sha256: [entry, ...]}; amounts come back as Decimal. A missing file is an empty dict."""
    p = Path(path)
    if not p.exists():
        return {}
    raw = json.loads(p.read_text(encoding="utf-8") or "{}")
    return {sha: [{**e, "amount": None if e.get("amount") in (None, "") else Decimal(str(e["amount"]))}
                  for e in entries] for sha, entries in raw.items()}


def record_approval(path, file_sha256: str, action_id: str, amount: Decimal | None, who: str,
                    value: str | None = None, line_no: int | None = None, field: str | None = None) -> None:
    """Appends one answer; earlier entries are never rewritten. `field` names the field a correction is for."""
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
