import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_NOISE = re.compile(r"₹|Rs\.?|/-|\s", re.I)


def parse_amount(text: str) -> Decimal | None:
    s = _NOISE.sub("", text)
    if not re.search(r"\d", s):
        return None
    neg = s.startswith("-")
    s = re.sub(r"[^\d.,]", "", s)
    marks = re.findall(r"[.,]", s)
    last = re.split(r"[.,]", s)[-1]
    if len(marks) > 1 and len(last) == 2:  # last mark is the decimal point, the rest group thousands
        i = max(s.rfind("."), s.rfind(","))
        s = re.sub(r"[.,]", "", s[:i]) + "." + s[i + 1:]
    else:
        s = s.replace(",", "")
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


def r2(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def fmt_inr(x: Decimal) -> str:
    x = r2(x)
    whole, frac = f"{abs(x):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head)
        whole = f"{head},{tail}"
    return f"{'−' if x < 0 else ''}₹{whole}.{frac}"
