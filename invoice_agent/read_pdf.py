from pathlib import Path

from pypdf import PdfReader


def pdf_lines(path: Path) -> list[str]:
    """Text layer in stream order, one string per line. [] when the PDF has no text."""
    text = "\n".join(pg.extract_text() or "" for pg in PdfReader(path).pages)
    return [ln.strip() for ln in text.split("\n") if ln.strip()]
