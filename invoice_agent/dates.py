import re
from datetime import date, timedelta

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
WINDOW = timedelta(days=14)


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def parse_date(raw: str, hint_dates: list[date], run_year: int | None,
               stated_format: str | None) -> tuple[date | None, str]:
    """run_year is used only for a date printed without a year; None means no year is known (ambiguous)."""
    parts = re.split(r"[/-]", raw.strip())
    if len(parts) not in (2, 3):
        return None, "ambiguous"
    inferred = len(parts) == 2
    if inferred:
        if run_year is None:
            return None, "ambiguous"
        year = run_year
    else:
        year = int(parts[2])
        if year < 100:
            year += 2000
    flag = "year_inferred" if inferred else ""
    a, b = parts[0], parts[1]
    if b.isalpha():  # 25-Nov-2026
        mon = _MONTHS.get(b[:3].lower())
        d = _mk(year, mon, int(a)) if mon and a.isdigit() else None
        return (d, flag) if d else (None, "ambiguous")
    if not (a.isdigit() and b.isdigit()):
        return None, "ambiguous"
    x, y = int(a), int(b)
    if stated_format and stated_format.upper().startswith("MM"):
        d = _mk(year, x, y)
        return (d, flag) if d else (None, "ambiguous")
    if stated_format and stated_format.upper().startswith("DD"):
        d = _mk(year, y, x)
        return (d, flag) if d else (None, "ambiguous")
    dmy, mdy = _mk(year, y, x), _mk(year, x, y)
    if dmy and mdy and dmy != mdy:
        ok = [c for c in (dmy, mdy) if any(abs(c - h) <= WINDOW for h in hint_dates)]
        if len(ok) == 1:
            return ok[0], flag
        return None, "ambiguous"
    d = dmy or mdy
    return (d, flag) if d else (None, "ambiguous")
