import copy
import json
from decimal import Decimal as D
from pathlib import Path

from invoice_agent import config
from invoice_agent.approvals import load_approvals, record_approval
from invoice_agent.gate import apply_gate
from invoice_agent.ledger import _offered_fields, decide
from invoice_agent.second_reader import adopt_model_read, apply_second_reader, compare, haiku_read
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
    assert d.lines[0].rate.evidence.endswith(" | second reader: '40.00'")
    assert d.lines[0].rate.value == D("48.00")  # the local read stays primary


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
    assert haiku_read(INV / "GB-2688_scan.png", None, client=c) == md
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


def test_local_none_model_value_is_a_disagreement_not_a_fill(docs):
    doc = copy.deepcopy(docs["GB-2688_scan"])
    doc.grand_total.value = None
    d = compare(doc, model_dict_from(docs["GB-2688_scan"]))
    assert d.disagreements == ["grand_total"] and d.grand_total.value is None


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
    assert {"number", "lines[0].rate"} <= _offered_fields(held, m)
    p = tmp_path / "approvals.json"
    record_approval(p, doc.file_sha256, "confirm_value", None, "manager", field="number")
    record_approval(p, doc.file_sha256, "confirm_value", None, "manager", field="lines[0].rate")
    after = by_file(decide([held], m, [], load_approvals(p)))["GB-2688_scan"]
    base = by_file(decide([doc], m, [], {}))["GB-2688_scan"]
    assert (after.pay_now, after.hold) == (base.pay_now, base.hold)


def test_adopt_model_read_replaces_failing_fields(all_docs):
    local = copy.deepcopy(all_docs["GB-2688_scan"])
    local.lines[0].rate.value = D("40.00")  # misread: qty x rate no longer equals amount
    apply_gate(local)
    assert local.gate_failures
    out = adopt_model_read(local, model_dict_from(all_docs["GB-2688_scan"]))
    assert out.lines[0].rate.value == D("48.00") and out.lines[0].rate.source == "model"
    assert out.gate_failures == [] and out is not local
    assert local.lines[0].rate.value == D("40.00") and local.lines[0].rate.source == "ocr"


def test_adopt_ignores_a_model_read_that_fails_the_gate(all_docs):
    local = copy.deepcopy(all_docs["GB-2688_scan"])
    local.lines[0].rate.value = D("40.00")
    apply_gate(local)
    md = model_dict_from(local)  # the model repeats the same bad numbers
    out = adopt_model_read(local, md)
    assert out.lines[0].rate.value == D("40.00") and out.lines[0].rate.source == "ocr"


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


def test_subtotal_disagreement_leaves_money_unchanged(all_docs, m, dec):
    doc = all_docs["SGT-2026-118"]
    md = model_dict_from(doc)
    md["subtotal"] = "1.00"
    held = compare(doc, md)
    assert "subtotal" in held.disagreements
    assert _money(by_file(decide([held], m, [], {}))["SGT-2026-118"]) == _money(dec["SGT-2026-118"])


def test_lines_count_confirm_clears_the_hold(tmp_path, all_docs, m, dec):
    doc = all_docs["GB-2611"]
    md = model_dict_from(doc)
    md["lines"].pop()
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
