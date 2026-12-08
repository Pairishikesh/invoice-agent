from datetime import date

from invoice_agent.dates import parse_date


def test_dates():
    assert parse_date("11/25/2026", [], 2026, "MM/DD/YYYY") == (date(2026,11,25), "")
    assert parse_date("25-Nov-2026", [], 2026, None) == (date(2026,11,25), "")
    assert parse_date("23-11-2026", [], 2026, None) == (date(2026,11,23), "")
    assert parse_date("28/11", [], 2026, None) == (date(2026,11,28), "year_inferred")
    assert parse_date("05/06/2026", [], 2026, None)[1] == "ambiguous"
    assert parse_date("05/11/2026", [date(2026,11,4)], 2026, None) == (date(2026,11,5), "")  # PO/GRN window picks DD/MM
