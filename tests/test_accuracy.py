import importlib.util
from decimal import Decimal as D
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("accuracy", Path("eval/accuracy.py"))
accuracy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(accuracy)


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    return accuracy.run_result(tmp_path_factory.mktemp("acc"), second_reader=False)


def test_money_headline_is_zero(result):
    m = accuracy.money_errors(result)
    assert m["wrongly_paid"] == D("0")
    assert m["wrongly_held"] == D("0")


def test_accuracy_report_has_all_kinds(result):
    assert set(accuracy.by_kind(result)) == {"pdf", "scan", "photo", "handwritten"}


def test_wrong_fields_are_tagged_reader_or_rule(result):
    assert all(w["tag"] in ("reader", "rule") for w in accuracy.wrong_fields(result))


def test_truth_is_marked_hand_checked_by_the_candidate():
    t = accuracy.load_truth()
    assert t["checked_by"] == "built by Claude from the documents; hand-checked by Rishikesh B Pai on 2026-12-08"
    assert len(t["documents"]) == 10
