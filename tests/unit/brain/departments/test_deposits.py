"""Deposits department (app/departments/deposits): its passage note picks the rate-card row in code."""

import pytest

from app.agent import departments

pytestmark = [pytest.mark.unit, pytest.mark.brain]


# ── tenure rows: code picks the rate-card row (Groq, 21 Dec: "2 years" read from the 24-months-1-day row) ──

CARD = ("Rate of Interest › Interest Rate Tenure: 12 Months 1 Day to 15 Months | Regular: 7.10% | Senior citizen: 7.60% "
        "Tenure: 15 Months 1 Day to 18 Months | Regular: 7.00% | Senior citizen: 7.50% "
        "Tenure: 18 Months 1 Day to 24 Months | Regular: 7.00% | Senior citizen: 7.50% "
        "Tenure: 24 Months 1 Day to 30 Months | Regular: 7.10% | Senior citizen: 7.60%")


@pytest.mark.parametrize("question,row_start", [
    ("FD rate for senior citizens for 2 years?", "Tenure: 18 Months 1 Day to 24 Months"),
    ("two years FD rate", "Tenure: 18 Months 1 Day to 24 Months"),
    ("FD for 13 months", "Tenure: 12 Months 1 Day to 15 Months"),
    ("do saal ka FD rate kya hai", "Tenure: 18 Months 1 Day to 24 Months"),
    ("25 months fixed deposit", "Tenure: 24 Months 1 Day to 30 Months"),
])
def test_code_names_the_row_that_covers_the_tenure(question, row_start):
    from app.departments.deposits.tenure import row_note

    note = row_note(question, CARD)
    assert row_start in note and note.startswith("(Code: for ")
    assert note.count("Tenure:") == 1


@pytest.mark.parametrize("question", ["What is the FD rate?", "FD for 1 year or 2 years?", "senior citizen FD 5 years"])
def test_no_row_note_without_one_clear_tenure_inside_the_table(question):
    from app.departments.deposits.tenure import row_note

    assert row_note(question, CARD) == ""


def test_the_row_note_is_the_deposits_departments_passage_hook():
    assert "Tenure: 18 Months 1 Day to 24 Months" in departments.passage_notes("FD rate for 2 years", CARD)
