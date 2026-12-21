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


def _part(cid, rows):
    from app.domain import Hit

    return Hit(cid, "\n".join(f"Tenure: {r} | Senior citizen: {p}" for r, p in rows), "Rates › Domestic", "d", "Rates",
               "v", 1)


def test_the_rate_table_part_with_the_asked_row_is_added_when_it_ranked_below_the_cut():
    """Office A2, 22 Dec: the part of the rate table with the 24-month row ranked 5th; the model saw 3 and refused."""
    from app.agent.departments import more_passages

    low = _part("a", [("12 Months 1 Day to 15 Months", "7.60%"), ("15 Months 1 Day to 18 Months", "7.50%")])
    high = _part("b", [("30 Months 1 Day to 36 Months", "7.75%")])
    row = _part("c", [("18 Months 1 Day to 24 Months", "7.50%"), ("24 Months 1 Day to 30 Months", "7.60%")])
    other = _part("d", [("18 Months 1 Day to 24 Months", "7.00%")])
    q = "FD rate for senior citizens for 2 years?"
    assert [h.chunk_id for h in more_passages(q, [low, high], [low, high, row, other])] == ["c"]
    assert more_passages(q, [row], [row, other]) == []  # already has it
    assert more_passages("FD rate for senior citizens?", [low], [low, row]) == []  # no tenure asked
