"""End to end through the HTTP API with fake models: upload -> index -> search -> ask -> lifecycle, plus the golden-set runner."""

from pathlib import Path

import pytest

KB_V1 = b"""# AU Test Savings Account
## Charges
- Minimum balance requirement is Rs 10,000 average monthly balance.
- Non-maintenance charge is 6% of the shortfall.
## Benefits
- Free debit card with lounge access twice a quarter.

# AU Test Fixed Deposit
## Rates
- Fixed deposit interest rate for senior citizens is 7.60% for 2 years.
"""

KB_V2 = KB_V1.replace(b"Rs 10,000", b"Rs 25,000")


def _index(container):
    container.worker.run_pending()


@pytest.fixture(scope="module")
def doc(client, container):
    r = client.post("/api/v1/documents", files={"file": ("test-kb.md", KB_V1)}, data={"category": "deposits"})
    assert r.status_code == 201, r.text
    _index(container)
    return r.json()


def test_upload_indexes_and_exposes_chunks(client, doc):
    d = client.get(f"/api/v1/documents/{doc['id']}").json()
    assert d["searchable"] and d["current_version"] == 1
    assert d["versions"][0]["status"] == "indexed"
    chunks = client.get(f"/api/v1/documents/{doc['id']}/chunks").json()
    assert chunks["count"] >= 2
    assert any("AU Test Fixed Deposit" in c["section_path"] for c in chunks["chunks"])


def test_same_file_is_not_stored_twice(client, doc):
    again = client.post("/api/v1/documents", files={"file": ("copy.md", KB_V1)}).json()
    assert again["deduplicated"] and again["id"] == doc["id"]


def test_ask_answers_with_citation_and_trace(client, doc):
    reply = client.post("/api/v1/ask", json={"question": "What is the minimum balance requirement for the savings account?"}).json()
    assert reply["outcome"] == "answered", reply
    assert "10,000" in reply["answer"] and reply["citations"]
    assert "10,000" in reply["speech_text"] and "[" not in reply["speech_text"]
    trace = client.get(f"/api/v1/traces/{reply['trace_id']}").json()
    assert trace["data"]["retrieval"]["reranked"]
    assert trace["data"]["checks"] and all(not c["unsupported_numbers"] for c in trace["data"]["checks"])
    assert "total_ms" in trace["data"]["timings"]


def test_personal_and_human_requests_are_routed(client, doc):
    personal = client.post("/api/v1/ask", json={"question": "What is my account balance?"}).json()
    assert personal["outcome"] == "needs_verification" and personal["route"] == "auth_required"
    human = client.post("/api/v1/ask", json={"question": "Connect me to a human agent"}).json()
    assert human["outcome"] == "handoff"


def test_unrelated_question_is_refused(client, doc):
    reply = client.post("/api/v1/ask", json={"question": "Who won the cricket world cup?"}).json()
    assert reply["outcome"] == "refused" and reply["reason"] == "low_relevance"


def test_sessions_keep_history(client, doc):
    session = client.post("/api/v1/sessions", json={}).json()["id"]
    client.post("/api/v1/ask", json={"question": "minimum balance requirement savings account", "session_id": session})
    s = client.get(f"/api/v1/sessions/{session}").json()
    assert len(s["turns"]) == 1


def test_replace_disable_rollback_delete(client, container, doc):
    q = {"question": "What is the minimum balance requirement for the savings account?"}
    r = client.post(f"/api/v1/documents/{doc['id']}/versions", files={"file": ("test-kb-v2.md", KB_V2)})
    assert r.status_code == 201
    _index(container)
    assert "25,000" in client.post("/api/v1/ask", json=q).json()["answer"]

    client.post(f"/api/v1/documents/{doc['id']}/versions/1/activate")
    assert "10,000" in client.post("/api/v1/ask", json=q).json()["answer"]

    client.patch(f"/api/v1/documents/{doc['id']}", json={"enabled": False})
    assert client.post("/api/v1/ask", json=q).json()["outcome"] == "refused"
    client.patch(f"/api/v1/documents/{doc['id']}", json={"enabled": True})
    assert client.post("/api/v1/ask", json=q).json()["outcome"] == "answered"

    versions = client.get(f"/api/v1/documents/{doc['id']}").json()["versions"]
    assert {v["version_no"]: v["status"] for v in versions} == {1: "indexed", 2: "superseded"}


def test_data_purpose_is_never_searchable(client, container):
    r = client.post("/api/v1/documents", files={"file": ("customers.csv", b"Name,Balance\nAsha,999999\n")},
                    data={"purpose": "data"}).json()
    _index(container)
    assert client.get(f"/api/v1/documents/{r['id']}").json()["searchable"] is False
    hits = client.post("/api/v1/search", json={"query": "Asha balance 999999"}).json()["reranked"]
    assert all("Asha" not in h["text"] for h in hits)


def test_bad_uploads_are_rejected(client):
    assert client.post("/api/v1/documents", files={"file": ("x.exe", b"MZ")}).status_code == 415
    assert client.post("/api/v1/documents", files={"file": ("empty.md", b"")}).status_code == 400
    assert client.get("/api/v1/documents/not-a-uuid").status_code == 404


async def test_golden_runner_scores_and_writes_a_report(container, doc):
    """The runner behind evals/golden_run.py: scores each item and writes the Markdown report."""
    golden = container.evals.golden_dir / "mini.yaml"
    golden.write_text(
        "- id: balance\n  q: What is the minimum balance requirement for the savings account?\n  lang: en\n"
        "  expect: answer\n  facts: [['10000']]\n  sources: ['Minimum balance']\n"
        "- id: personal\n  q: What is my account balance?\n  lang: en\n  expect: verify\n", encoding="utf-8")
    run_id = container.evals.start("mini")
    metrics = await container.evals.run(run_id, "mini")
    assert metrics["overall"]["pass_rate"] == 100.0
    run = container.evals.get(run_id)
    assert run["status"] == "done"
    assert "Evaluation run" in Path(run["report_path"]).read_text(encoding="utf-8")


def test_search_timeout_answers_from_the_keyword_hits(client, container, doc):
    # call 1ffce1c0: the search vector took 3.7 s (a cold model), so the question was refused although keyword search
    # had found the passage. Now the keyword hits go to the answer model (which may still say NO_ANSWER).
    import time

    s, r = container.settings, container.retriever
    before, slow = (s.search_timeout_s, s.rerank), r.embed
    s.search_timeout_s, s.rerank = 0.05, False
    r.embed = lambda text: (time.sleep(0.4), slow(text))[1]
    try:
        reply = client.post("/api/v1/ask", json={"question": "What is the minimum balance requirement for the savings account?"}).json()
        assert reply["outcome"] == "answered" and "10,000" in reply["answer"], reply
        data = client.get(f"/api/v1/traces/{reply['trace_id']}").json()["data"]
        assert data["timings"]["dense_timeout"] is True and data["retrieval"]["keyword_only"] is True
        unrelated = client.post("/api/v1/ask", json={"question": "Who won the cricket world cup?"}).json()
        assert unrelated["outcome"] == "refused"  # no keyword hit, or the answer model's NO_ANSWER
    finally:
        s.search_timeout_s, s.rerank = before
        del r.embed


def test_the_opener_is_said_only_when_an_answer_can_follow(client, container, doc, monkeypatch):
    # call 780c1892: "Sure, let me check the FD rates for you." then "I don't have the details". The opener now waits
    # until search has found passages to answer from.
    understand = container.llm.json

    async def with_opener(*a, **kw):
        data, meta = await understand(*a, **kw)
        return {**data, "opener": "Sure, let me look that up for you."}, meta

    monkeypatch.setattr(container.llm, "json", with_opener)
    refused = client.post("/api/v1/ask", json={"question": "Who won the cricket world cup?"}).json()
    assert refused["outcome"] == "refused" and "look that up" not in refused["answer"]
    answered = client.post("/api/v1/ask", json={"question": "What is the minimum balance requirement for the savings account?"}).json()
    assert answered["outcome"] == "answered" and answered["answer"].startswith("Sure, let me look that up for you."), answered


def test_keyword_search_ranks_a_passage_with_every_word_above_one_repeating_a_common_word(client, container):
    """Office A2, 22 Dec: "gold loan processing fee" ranked the gold-loan table holding all four words 23rd, below
    passages that say "gold loan" many times. Distinct words matched now come first."""
    overview = (b"# Kw Probe Gold Overview\nGold loan, gold loan, gold loan: quick processing of your gold loan. "
                b"Gold loan at home, gold loan top-up, gold loan renewal, gold loan in minutes.\n")
    table = (b"# Kw Probe Gold Features\nFeature: Gold purity accepted | Details: 18 to 22 carat\nFeature: Age | Details: "
             b"18 to 70 years\nFeature: Income proof | Details: not needed up to Rs 10 lakh\nFeature: Storage | Details: "
             b"bank custody\nFeature: Processing fee | Details: up to Rs 750\nFeature: Minimum loan amount | Details: "
             b"Rs 20,000\n")
    ids = []
    for name, body in (("kw-overview.md", overview), ("kw-table.md", table)):
        r = client.post("/api/v1/documents", files={"file": (name, body)}, data={"category": "loans"})
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    container.worker.run_pending()
    try:
        hits = [h for h in container.retriever.keyword("gold loan processing fee", 30)
                if "Rs 750" in h.text or "gold loan in minutes" in h.text]  # this test's two passages
        assert len(hits) == 2 and "Rs 750" in hits[0].text, [h.text[:40] for h in hits]
    finally:
        for i in ids:
            client.delete(f"/api/v1/documents/{i}", params={"purge": "true"})
