import re

# OCR confusion pairs, shared with norm_number (a later task imports these).
CONFUSION = {"O": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2", "G": "6"}
_TABLE = str.maketrans(CONFUSION)
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_SHAPE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


def apply_confusion(s: str) -> str:
    return s.upper().translate(_TABLE)


def gstin_norm(g: str) -> str:
    return apply_confusion("".join(g.split()))


def gstin_valid(g: str, mode: str = "official") -> bool:
    g = "".join(g.split()).upper()
    if not _SHAPE.match(g):
        return False
    if mode == "shape":
        return True
    s = 0
    for i, c in enumerate(g[:14]):
        v = _CHARS.index(c) * (1 if i % 2 == 0 else 2)
        s += v // 36 + v % 36
    return g[14] == _CHARS[(36 - s % 36) % 36]
