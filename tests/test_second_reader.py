import copy
import json
from decimal import Decimal as D
from pathlib import Path

from invoice_agent import config
from invoice_agent.approvals import load_approvals, record_approval
from invoice_agent.gate import apply_gate
from invoice_agent.ledger import offered_fields, decide
from invoice_agent.second_reader import SCHEMA, SYSTEM, apply_second_reader, compare, haiku_read
from tests.conftest import by_file, finding, model_dict_from

INV = Path("data/invoices")


class RaisingClient:
    class messages:
        @staticmethod
        def create(**kw):
            raise RuntimeError("network down")


class _Block:
    type = "text"

    def __init__(self, text):
        self.text = text


class FakeClient:
    def __init__(self, text):
        self.text, self.calls = text, []
        outer = self

        class messages:
            @staticmethod
            def create(**kw):
                outer.calls.append(kw)
                return type("R", (), {"content": [_Block(outer.text)], "stop_reason": "end_turn"})()
        self.messages = messages


def test_agreement_marks_second_reader(docs):
    d = compare(docs["GB-2688_scan"], model_dict_from(docs["GB-2688_scan"]))
    assert "second_reader" in d.lines[0].rate.validated_by and d.disagreements == []
    assert d.second_reader == "on"


def test_disagreement_on_rate(docs):
    md = model_dict_from(docs["GB-2688_scan"])
    md["lines"][0]["rate"] = "40.00"
    d = compare(docs["GB-2688_scan"], md)
    assert d.disagreements == ["lines[0].rate"]
    assert d.lines[0].rate.evidence == "local read: '48.00' | second reader (medium): '40.00'"
    assert d.lines[0].rate.value == D("40.00") and d.lines[0].rate.source == "model"  # Haiku's value is primary


def test_no_key_returns_none(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert haiku_read(INV / "GB-2611.pdf", "x") is None


def test_client_error_returns_none():
    assert haiku_read(INV / "GB-2611.pdf", "x", client=RaisingClient()) is None


def test_invalid_json_returns_none():
    assert haiku_read(INV / "GB-2611.pdf", "x", client=FakeClient("not json")) is None


def test_haiku_read_request_shape(docs):
    md = model_dict_from(docs["GB-2688_scan"])
    c = FakeClient(json.dumps(md))
    out = haiku_read(INV / "GB-2688_scan.png", None, client=c)
    assert {k: v for k, v in out.items() if k != "_conf"} == md  # today's flat shape is still accepted
    assert set(out["_conf"].values()) == {"medium"}  # with no confidence given, every value is "medium"
    kw = c.calls[0]
    assert kw["model"] == config.MODEL_ID and kw["timeout"] == 30.0
    content = kw["messages"][0]["content"]
    img = next(b for b in content if b["type"] == "image")
    assert img["source"]["type"] == "base64" and img["source"]["media_type"] == "image/png"
    assert kw["output_config"]["format"]["type"] == "json_schema"
    prompt = kw["system"] + " ".join(b.get("text", "") for b in content)
    assert "exactly as" in prompt and "never correct" in prompt.lower() and "null" in prompt


def test_pdf_sends_text_layer():
    c = FakeClient("{}")
    haiku_read(INV / "GB-2611.pdf", "LAYER-TEXT", client=c)
    assert any("LAYER-TEXT" in b.get("text", "") for b in c.calls[0]["messages"][0]["content"])


def test_key_on_and_off_same_money(all_docs, m, dec):
    docs_on = [compare(d, model_dict_from(d)) for d in all_docs.values()]
    assert all(d.second_reader == "on" and d.disagreements == [] for d in docs_on)
    on = by_file(decide(docs_on, m, [], {}))
    assert {k: (d.pay_now, d.hold, d.status) for k, d in on.items()} == \
           {k: (d.pay_now, d.hold, d.status) for k, d in dec.items()}


def test_compare_does_not_mutate_input(docs):
    before = copy.deepcopy(docs["GB-2688_scan"])
    md = model_dict_from(docs["GB-2688_scan"])
    md["lines"][0]["rate"] = "40.00"
    compare(docs["GB-2688_scan"], md)
    assert docs["GB-2688_scan"] == before


def test_line_count_disagreement(docs):
    md = model_dict_from(docs["GB-2611"])
    md["lines"].pop()
    assert compare(docs["GB-2611"], md).disagreements == ["lines.count"]


def test_local_blank_is_filled_by_haiku_not_a_disagreement(docs):
    doc = copy.deepcopy(docs["GB-2688_scan"])
    doc.number.value = None
    md = _conf(model_dict_from(docs["GB-2688_scan"]), number="high")
    d = compare(doc, md)
    assert d.disagreements == [] and d.number.value == docs["GB-2688_scan"].number.value
    assert d.number.source == "model"
    assert d.number.validated_by == ["model_high"] and d.number.confidence == "medium"
    assert not any(g.endswith(":number") for g in d.gate_failures)


def test_haiku_only_value_rated_medium_is_low_and_goes_to_a_person(all_docs, m):
    doc = copy.deepcopy(all_docs["GB-2688_scan"])
    doc.number.value = None
    d = compare(doc, _conf(model_dict_from(all_docs["GB-2688_scan"]), number="medium"))
    assert d.number.confidence == "low" and "low_ocr_score:number" in d.gate_failures and d.disagreements == []
    held = by_file(decide([d], m, [], {}))["GB-2688_scan"]
    assert held.pay_now == D("0") and finding(held, "NEEDS_PERSON").facts["field"] == "number"


def test_key_field_formats_agree(docs):
    md = model_dict_from(docs["GB-2688_scan"])
    md["number"], md["date"], md["po_ref"] = "GB-2688", "27-Nov-2026", "po 1106"
    md["grand_total"] = "Rs. 1,620.00"
    assert compare(docs["GB-2688_scan"], md).disagreements == []


def test_key_disagreement_holds_whole_bill(all_docs, m):
    doc = all_docs["GB-2688_scan"]
    md = model_dict_from(doc)
    md["number"] = "GB/9999"
    d = by_file(decide([compare(doc, md)], m, [], {}))["GB-2688_scan"]
    assert d.pay_now == D("0") and d.hold == d.billed and finding(d, "NEEDS_PERSON")


def test_line_disagreement_holds_only_that_line(all_docs, m):
    doc = all_docs["GB-2688_scan"]
    md = model_dict_from(doc)
    md["lines"][0]["rate"] = "40.00"
    d = by_file(decide([compare(doc, md)], m, [], {}))["GB-2688_scan"]
    assert D("0") < d.hold < d.billed and finding(d, "NEEDS_PERSON").line_no == 1


def test_lines_count_disagreement_holds_whole_bill(all_docs, m):
    doc = all_docs["GB-2611"]
    md = model_dict_from(doc)
    md["lines"].pop()
    d = by_file(decide([compare(doc, md)], m, [], {}))["GB-2611"]
    assert d.pay_now == D("0") and d.hold == d.billed


def test_disagreeing_field_is_offered_and_resolvable(tmp_path, all_docs, m):
    doc = all_docs["GB-2688_scan"]
    md = model_dict_from(doc)
    md["number"] = "GB/9999"
    md["lines"][0]["rate"] = "40.00"
    held = compare(doc, md)
    assert {"number", "lines[0].rate"} <= offered_fields(held, m)
    p = tmp_path / "approvals.json"
    record_approval(p, doc.file_sha256, "confirm_value", None, "manager", field="number")
    record_approval(p, doc.file_sha256, "confirm_value", None, "manager", field="lines[0].rate")
    after = by_file(decide([held], m, [], load_approvals(p)))["GB-2688_scan"]
    base = by_file(decide([doc], m, [], {}))["GB-2688_scan"]
    assert (after.pay_now, after.hold) == (base.pay_now, base.hold)


def _conf(md, **conf):
    """The model dict with Haiku's own rating on some paths (others missing, so "medium")."""
    return {**md, "_conf": conf}


def test_schema_asks_for_a_confidence_on_every_value():
    p = SCHEMA["properties"]
    conf = {"type": "string", "enum": ["high", "medium", "low"]}
    for v in [p["supplier"], p["grand_total"], p["lines"]["items"]["properties"]["qty"],
              p["lines"]["items"]["properties"]["description"], p["tax_lines"]["items"]["properties"]["amount"]]:
        assert v["properties"]["confidence"] == conf and v["required"] == ["value", "confidence"]
    assert p["tax_lines"]["items"]["properties"]["label"] == {"anyOf": [{"type": "string"}, {"type": "null"}]}
    low = SYSTEM.lower()
    assert "never correct the arithmetic" in low and "guess" in low
    assert all(w in low for w in ("high", "medium", "low"))


def test_haiku_read_flattens_values_and_keeps_confidence():
    reply = {"supplier": {"value": "Fresh Mart", "confidence": "high"}, "number": {"value": None, "confidence": "low"},
             "lines": [{"description": {"value": "Milk", "confidence": "high"}, "qty": {"value": "2", "confidence": "medium"},
                        "unit": {"value": "L", "confidence": "low"}}],
             "tax_lines": [{"label": "CGST 2.5%", "amount": {"value": "5.00", "confidence": "high"}}],
             "grand_total": {"value": "105.00", "confidence": "bogus"}}
    out = haiku_read(INV / "GB-2611.pdf", "x", client=FakeClient(json.dumps(reply)))
    assert out["supplier"] == "Fresh Mart" and out["number"] is None and out["grand_total"] == "105.00"
    assert out["lines"] == [{"description": "Milk", "qty": "2", "unit": "L"}]
    assert out["tax_lines"] == [{"label": "CGST 2.5%", "amount": "5.00"}]
    assert out["_conf"] == {"supplier": "high", "number": "low", "grand_total": "medium",
                            "lines[0].description": "high", "lines[0].qty": "medium", "lines[0].unit": "low",
                            "tax_lines[0]": "high"}


def test_agreement_is_high_and_haiku_value_is_used(docs):
    d = compare(docs["GB-2688_scan"], _conf(model_dict_from(docs["GB-2688_scan"]), grand_total="low"))
    g = d.grand_total
    assert g.source == "model" and "second_reader" in g.validated_by and g.confidence == "high"
    assert g.evidence == "local read: '1620.00' | second reader (low): '1620.00'"  # agreement outranks Haiku's doubt


def test_blank_haiku_value_keeps_the_local_field(docs):
    md = model_dict_from(docs["GB-2688_scan"])
    md["po_ref"] = None
    d = compare(docs["GB-2688_scan"], md)
    assert d.po_ref == docs["GB-2688_scan"].po_ref


def test_arithmetic_raises_a_haiku_only_value_to_high(all_docs):
    doc = copy.deepcopy(all_docs["GB-2688_scan"])
    doc.lines[0].amount.value = None
    apply_gate(doc)
    d = compare(doc, model_dict_from(all_docs["GB-2688_scan"]))  # Haiku rates it medium (no rating given)
    a = d.lines[0].amount
    assert a.source == "model" and "arithmetic" in a.validated_by and a.confidence == "high"
    assert not any("lines[0]" in g or g.startswith("line:1") for g in d.gate_failures)


def test_arithmetic_contradiction_makes_a_sure_haiku_value_low(all_docs):
    doc = copy.deepcopy(all_docs["GB-2688_scan"])
    doc.lines[0].amount.value = None
    apply_gate(doc)
    md = model_dict_from(all_docs["GB-2688_scan"])
    md["lines"][0]["amount"] = "999.00"
    d = compare(doc, _conf(md, **{"lines[0].amount": "high"}))
    assert d.lines[0].amount.confidence == "low" and d.disagreements == []
    # the line's arithmetic question already goes to a person: no second code, so the question is asked once
    assert "line:1:qty_x_rate" in d.gate_failures and "low_ocr_score:lines[0].amount" not in d.gate_failures


def test_local_low_score_is_dropped_when_haiku_confirms_it(all_docs):
    doc = copy.deepcopy(all_docs["GB-2688_scan"])
    doc.gate_failures.append("low_ocr_score:number")
    d = compare(doc, model_dict_from(all_docs["GB-2688_scan"]))
    assert "low_ocr_score:number" not in d.gate_failures and d.number.confidence == "high"


def test_gate_runs_on_the_merged_values(all_docs):
    local = copy.deepcopy(all_docs["GB-2688_scan"])
    local.lines[0].rate.value = D("40.00")  # misread: qty x rate no longer equals amount
    apply_gate(local)
    assert "line:1:qty_x_rate" in local.gate_failures
    d = compare(local, model_dict_from(all_docs["GB-2688_scan"]))
    assert d.lines[0].rate.value == D("48.00") and "arithmetic" in d.lines[0].rate.validated_by
    assert "line:1:qty_x_rate" not in d.gate_failures and d.disagreements == ["lines[0].rate"]
    assert local.lines[0].rate.value == D("40.00")  # the input is not touched


def test_supplier_is_matched_and_date_uses_the_local_hint(all_docs, m):
    md = model_dict_from(all_docs["GB-2688_scan"])
    md["supplier"] = "Green  Basket Vegetable"
    d = compare(all_docs["GB-2688_scan"], md, master=m)
    assert d.supplier.value == "Green Basket Vegetables" and d.date.value == all_docs["GB-2688_scan"].date.value


def test_haiku_lines_replace_local_lines_when_the_counts_differ(docs):
    md = model_dict_from(docs["GB-2611"])
    md["lines"].pop()
    d = compare(docs["GB-2611"], md)
    assert d.disagreements == ["lines.count"] and len(d.lines) == len(docs["GB-2611"].lines) - 1
    assert all(ln.qty.source == "model" for ln in d.lines)


def test_no_haiku_lines_keeps_the_local_lines(all_docs):
    md = model_dict_from(all_docs["SGT-2026-118"])
    md["lines"], md["tax_lines"] = [], []
    d = compare(all_docs["SGT-2026-118"], md)
    assert d.lines == all_docs["SGT-2026-118"].lines and d.tax_lines == all_docs["SGT-2026-118"].tax_lines
    assert set(d.disagreements) == {"lines.count", "tax_lines.count"}


def test_haiku_tax_lines_replace_local_ones(docs):
    md = model_dict_from(docs["SGT-2026-118"])
    d = compare(docs["SGT-2026-118"], md)
    assert all(f.source == "model" and f.confidence == "high" for _, f in d.tax_lines)


def test_apply_second_reader_states(all_docs, monkeypatch):
    doc = all_docs["GB-2688_scan"]
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert apply_second_reader(doc, INV / "GB-2688_scan.png", None).second_reader == "off"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-real")
    failed = apply_second_reader(doc, INV / "GB-2688_scan.png", None, client=RaisingClient())
    assert failed.second_reader == "failed" and failed.disagreements == []
    ok = apply_second_reader(doc, INV / "GB-2688_scan.png", None,
                             client=FakeClient(json.dumps(model_dict_from(doc))))
    assert ok.second_reader == "on" and doc.second_reader == "off"


def _money(d):
    return (d.billed, d.pay_now, d.hold, d.status)


def test_tax_lines_count_disagreement_is_a_note_only(all_docs, m, dec):
    doc = all_docs["SGT-2026-118"]
    md = model_dict_from(doc)
    md["tax_lines"] = md["tax_lines"][:1]
    held = compare(doc, md)
    assert "tax_lines.count" in held.disagreements
    assert _money(by_file(decide([held], m, [], {}))["SGT-2026-118"]) == _money(dec["SGT-2026-118"])


def test_subtotal_disagreement_is_a_note_but_the_gate_checks_haikus_value(all_docs, m):
    doc = all_docs["SGT-2026-118"]
    md = model_dict_from(doc)
    md["subtotal"] = "1.00"
    held = compare(doc, md)
    assert "subtotal" in held.disagreements and held.subtotal.value == D("1.00")
    assert "subtotal" in held.gate_failures  # Haiku's value is the one in use, and it does not add up
    d = by_file(decide([held], m, [], {}))["SGT-2026-118"]
    assert d.pay_now == D("0") and any(a["field"] == "totals" for a in d.owner_actions)


def test_lines_count_confirm_clears_the_hold(tmp_path, all_docs, m, dec):
    doc = all_docs["GB-2611"]
    md = model_dict_from(doc)
    md["lines"] = []  # Haiku found no lines: the local ones stay, and the count is a question
    held = compare(doc, md)
    first = by_file(decide([held], m, [], {}))["GB-2611"]
    assert first.pay_now == D("0") and first.hold == first.billed
    assert [a["id"] for a in first.owner_actions] == ["confirm_value"]
    assert first.owner_actions[0]["field"] == "lines.count"
    p = tmp_path / "approvals.json"
    record_approval(p, doc.file_sha256, "correct_value", None, "manager", value="1", field="lines.count")
    still = by_file(decide([held], m, [], load_approvals(p)))["GB-2611"]
    assert still.pay_now == D("0")  # a correction is not offered, so it changes nothing
    record_approval(p, doc.file_sha256, "confirm_value", None, "manager", field="lines.count")
    after = by_file(decide([held], m, [], load_approvals(p)))["GB-2611"]
    assert _money(after) == _money(dec["GB-2611"]) and held.disagreements == ["lines.count"]


def test_review_rows_word_the_second_readers_doubt_and_both_reads(all_docs, m):
    from invoice_agent.report import review_rows
    doc = copy.deepcopy(all_docs["SGT-2026-118"])
    doc.supplier_gstin.value = None
    md = model_dict_from(all_docs["SGT-2026-118"])
    md["supplier_gstin"] = "29AAPFS0000M1Z0"
    md["subtotal"] = "1.00"
    d = compare(doc, md)
    rows = {(r[3], r[4]): r[5] for r in review_rows([d], decide([d], m, [], {}), [])}
    assert rows[("low_ocr_score", "supplier_gstin")] == \
        "The second reader was not sure of this value, and nothing confirms it."
    assert rows[("second_reader_disagreement", "subtotal")] == \
        "The two reads differ: local read '10485.00', second reader '1.00'; noted for review."


def test_haiku_only_line_that_does_not_multiply_out_is_asked_once(all_docs, m):
    doc = copy.deepcopy(all_docs["GB-2688_scan"])
    for n in ("qty", "rate", "amount"):
        getattr(doc.lines[0], n).value = None
    apply_gate(doc)
    md = model_dict_from(all_docs["GB-2688_scan"])
    md["lines"][0]["amount"] = "999.00"  # rated medium (no rating): low, and the line does not add up
    d = compare(doc, md)
    dd = by_file(decide([d], m, [], {}))["GB-2688_scan"]
    f = next(x for x in dd.findings if x.code == "NEEDS_PERSON" and x.line_no == 1)
    assert f.facts["field"] == "lines[0]" and f.facts["what"] == "qty, rate and amount on line 1"
