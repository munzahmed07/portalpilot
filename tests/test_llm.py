import pytest
from pydantic import BaseModel

from pilot.harness.budget import Budget, BudgetExceeded
from pilot.llm import tasks  # noqa: F401  (registers offline handlers)
from pilot.llm.client import LLMClient, LLMError, offline_handler
from pilot.llm.tasks import RepairProposal, ResultClassification

SNAP = [
    {"index": 0, "role": "textbox", "tag": "input", "id": "sku", "name": "SKU"},
    {"index": 1, "role": "button", "tag": "button", "id": "file-btn", "name": "Confirm & File"},
    {"index": 2, "role": "link", "tag": "a", "id": None, "name": "Search orders"},
]


def repair(snapshot):
    return LLMClient("offline").structured(
        "repair_step", "", "", RepairProposal,
        hints={"intent": "the button that submits the new order form", "expected_role": "button", "snapshot": snapshot},
    ).value


def test_offline_repair_picks_renamed_submit():
    assert repair(SNAP).element_index == 1


def test_offline_repair_refuses_to_guess_between_two():
    snap = SNAP + [{"index": 3, "role": "button", "tag": "button", "id": "x", "name": "Submit draft"}]
    assert repair(snap).element_index is None


def test_offline_repair_ignores_search_button():
    snap = [{"index": 0, "role": "button", "tag": "button", "id": "search-btn", "name": "Search"}]
    assert repair(snap).element_index is None


@pytest.mark.parametrize("text,kind", [
    ("Dispatch not possible on the chosen day. Kindly choose another date.", "rejected_validation"),
    ("Service temporarily unavailable, try again", "transient_error"),
    ("Welcome back!", "unclear"),
    ("Invalid date. Please try again later.", "unclear"),
])
def test_offline_classifier(text, kind):
    out = LLMClient("offline").structured("classify_result", "", "", ResultClassification, hints={"page_text": text})
    assert out.value.kind == kind


def test_budget_blocks_extra_llm_calls():
    b = Budget(max_steps=10, max_llm_calls=1)
    c = LLMClient("offline")
    c.structured("classify_result", "", "", ResultClassification, hints={"page_text": "x"}, budget=b)
    with pytest.raises(BudgetExceeded):
        c.structured("classify_result", "", "", ResultClassification, hints={"page_text": "x"}, budget=b)


class Strict(BaseModel):
    n: int


@offline_handler("bad_output_task")
def _bad(h):
    return {"n": "not a number"}


def test_invalid_model_output_is_retried_then_raised():
    with pytest.raises(LLMError, match="no valid response"):
        LLMClient("offline", max_retries=1).structured("bad_output_task", "", "", Strict, hints={})


def test_gemini_without_key_fails_fast(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        LLMClient("gemini")
