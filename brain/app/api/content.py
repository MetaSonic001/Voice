"""The journey catalogue editor (/journeys): read and edit the draft, translate, publish, canary, roll back.

Staff access in synthetic UAT is restricted by the deployment network. Every save carries the draft's `rev`; a stale one gets 409, so two editors never overwrite each other silently.
"""

import asyncio
from pathlib import Path

import yaml
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.deps import container
from app.container import Container
from app.services.content import SEED
from app.services.guardrails import GUARDRAILS
from app.services.releases import ReleaseError

router = APIRouter(prefix="/v1/content", tags=["journeys"])


def _releases(c: Container):
    if c.releases is None:
        raise HTTPException(503, "content releases are not available")
    return c.releases


def _error(e: ReleaseError) -> JSONResponse:
    return JSONResponse(status_code=e.status, content={"detail": str(e), "problems": e.problems})


@router.get("")
async def editor(c: Container = Depends(container)):
    """The draft (created from what is live on first open) with everything the editor shows."""
    return await asyncio.to_thread(_releases(c).editor)


class Save(BaseModel):
    rev: int
    author: str = Field("", max_length=80)
    changes: dict = Field(default_factory=dict, description="{messages: {id: {en} | null}, prompts, settings, tree}")


@router.patch("/draft")
async def save(body: Save, c: Container = Depends(container)):
    r = _releases(c)
    try:
        await asyncio.to_thread(r.save, body.changes, body.rev, body.author)
    except ReleaseError as e:
        return _error(e)
    return await asyncio.to_thread(r.editor)


class Translate(BaseModel):
    author: str = Field("", max_length=80)
    ids: list[str] | None = Field(None, max_length=50, description="sentences to translate now; none = every changed one still missing a language")
    languages: list[str] | None = Field(None, max_length=12, description="language codes; none = every language but English")
    hint: str = Field("", max_length=300, description="what to change in the last translation (sent to the LLM)")
    fill_missing: bool = Field(False, description="every sentence with no text yet in `languages` (50 per call; call again while remaining > 0)")


@router.post("/draft/translate")
async def translate(body: Translate, c: Container = Depends(container)):
    """Write other languages of English sentences with the LLM into the draft (a few seconds per dozen sentences)."""
    r = _releases(c)
    try:
        result = await r.translate(body.author, body.ids, body.languages, body.hint, body.fill_missing)
    except ReleaseError as e:
        return _error(e)
    return result | {"editor": await asyncio.to_thread(r.editor)}


@router.delete("/draft")
async def discard(confirm: bool = False, c: Container = Depends(container)):
    """Throw away every unpublished change. Needs ?confirm=true."""
    if not confirm:
        raise HTTPException(400, "add ?confirm=true to discard the draft")
    r = _releases(c)
    await asyncio.to_thread(r.discard)
    return await asyncio.to_thread(r.editor)


class Publish(BaseModel):
    share: int = Field(5, description="percent of calls: 1, 5, 10, 25 or 50 for a canary, 100 for all calls")
    notes: str = Field("", max_length=1000)
    author: str = Field("", max_length=80)


@router.post("/publish")
async def publish(body: Publish, c: Container = Depends(container)):
    r = _releases(c)
    try:
        await asyncio.to_thread(r.publish, body.share, body.notes, body.author)
    except ReleaseError as e:
        return _error(e)
    return await asyncio.to_thread(r.editor)


class Rollout(BaseModel):
    action: str = Field(description="promote | share | stop | live")
    share: int | None = None
    release: int | None = Field(None, description="for live: a published release id; 0 = as shipped in git")
    author: str = Field("", max_length=80)


@router.post("/rollout")
async def rollout(body: Rollout, c: Container = Depends(container)):
    r = _releases(c)
    actions = {"promote": lambda: r.promote(body.author), "stop": lambda: r.stop_canary(body.author),
               "share": lambda: r.set_share(body.share or 0, body.author),
               "live": lambda: r.make_live(body.release or None, body.author)}
    if body.action not in actions:
        raise HTTPException(400, f"action must be one of {', '.join(actions)}")
    try:
        await asyncio.to_thread(actions[body.action])
    except ReleaseError as e:
        return _error(e)
    return await asyncio.to_thread(_status, r)


def _status(r) -> dict:
    return r.history() | {"rollout": r.rollout_view(), "stats": r.stats()}


@router.get("/releases")
async def releases(c: Container = Depends(container)):
    """Published releases, the rollout log, what is live, and the canary vs main comparison."""
    return await asyncio.to_thread(_status, _releases(c))


def _pack(packs: Path, name: str) -> list[dict]:
    path = packs / f"{name}.yaml"
    if not path.is_file():
        return []
    items = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return [{"id": i.get("id"), "group": i.get("cls", ""), "caller": i.get("caller"),
             "turns": [{k: t.get(k) for k in ("say", "outcome", "has", "has_any", "lacks", "max_words") if t.get(k) is not None}
                       for t in i.get("turns") or []]} for i in items if isinstance(i, dict)]


@router.get("/reference")
def reference(c: Container = Depends(container)):
    """Read-only: the guardrails code enforces, and the test conversations run before a change ships."""
    packs = Path(c.settings.test_packs_dir)
    golden = packs / "golden.yaml"
    return {
        "guardrails": [{"name": n, "what": w, "where": f} for n, w, f in GUARDRAILS],
        "tests": {"smoke": _pack(packs, "smoke"), "regression": _pack(packs, "regression"),
                  "golden_count": len(yaml.safe_load(golden.read_text(encoding="utf-8")) or []) if golden.is_file() else 0},
    }


# ───────── the journey platform (ADR 0011): tests, simulation, the code comparison, routing, copilot, requests ─────────

class RunTests(BaseModel):
    journey: str | None = Field(None, max_length=60, description="one journey's tests; none = all (kept as evidence)")


@router.post("/tests/run")
async def run_tests(body: RunTests, c: Container = Depends(container)):
    """Run the saved tests on the draft as it is now (synthetic customers, actions simulated, no LLM)."""
    return await asyncio.to_thread(_releases(c).run_tests, body.journey)


class Simulate(BaseModel):
    journey: str = Field(max_length=60)
    caller: str = Field("9000000101", max_length=20)
    language: str = Field("en", max_length=20)
    request: dict | None = Field(None, description="the first turn: the request as understood (topic, detail, account...)")
    reply: str = Field("", max_length=500, description="later turns: what the caller says back")
    run: dict | None = Field(None, description="the `run` the last turn returned (the question waiting)")


@router.post("/simulate")
async def simulate(body: Simulate, c: Container = Depends(container)):
    """One turn of a test conversation on the draft, with the trace of every step and rule."""
    from app.services import flowtests

    catalog = await asyncio.to_thread(_releases(c).draft_catalog)
    return await asyncio.to_thread(flowtests.simulate, catalog, c.bank, c.settings.demo_today, body.journey, body.caller,
                                   body.language, body.request, body.reply, body.run)


class Journey(BaseModel):
    journey: str = Field(max_length=60)


def match_intent(header) -> str:
    """Which catalogue intent the agent's reading of a sentence corresponds to ("" when none): a custom intent it named,
    else the intent whose `match` lists the capability it chose; the most specific one (its `args`) wins."""
    name = header.capability
    if name in ("journey", "own_journey"):
        return str(header.args.get("intent") or "")
    best, score = "", -1
    for iid, intent in SEED.intents.items():  # the shipped ones: `match` is engineering's, a release can't change it
        m = intent.get("match") or {}
        if intent.get("recognition") != "code" or name not in (m.get("capability") or []):
            continue
        wanted = m.get("args") or {}
        if all(header.args.get(k) in v for k, v in wanted.items()) and len(wanted) > score:
            best, score = iid, len(wanted)
    return best


class RoutingCheck(BaseModel):
    intents: list[str] | None = Field(None, max_length=40)
    limit: int = Field(20, ge=1, le=60, description="examples to run (each is one LLM call)")


@router.post("/intents/check")
async def check_routing(body: RoutingCheck, c: Container = Depends(container)):
    """Run intent examples through the real agent on the draft and report which intent each reached.
    Uses the LLM: one call per example (at most `limit`)."""
    from app.services import content as catalogue

    catalog = await asyncio.to_thread(_releases(c).draft_catalog, True)  # as a preview: draft intents count as live
    todo = [(iid, lang, ex) for iid, it in catalog.intents.items() if not body.intents or iid in body.intents
            for lang, examples in (it.get("examples") or {}).items() for ex in examples][:body.limit]
    catalogue.use(catalog)
    results = []
    try:
        for iid, lang, example in todo:
            try:
                got = match_intent(await c.conversation.agent.classify(example))
                results.append({"intent": iid, "language": lang, "example": example, "got": got, "ok": got == iid})
            except Exception as e:  # one failure (a rate limit) must not lose the rest
                results.append({"intent": iid, "language": lang, "example": example, "got": "", "ok": False,
                                "error": type(e).__name__})
    finally:
        catalogue.use(None)
    return {"checked": len(results), "right": sum(x["ok"] for x in results), "results": results}


@router.post("/copilot/review")
async def copilot_review(body: Journey, c: Container = Depends(container)):
    """The AI reviewer: missing branches, untested paths, unclear wording, open questions, proposed tests (one LLM call)."""
    from app.services import copilot

    catalog = await asyncio.to_thread(_releases(c).draft_catalog)
    try:
        return await copilot.review(c.background_llm or c.llm, c.settings.answer_model, catalog, body.journey)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


class Brief(BaseModel):
    brief: str = Field(min_length=20, max_length=2000)
    domain: str = Field("", max_length=60)


@router.post("/copilot/draft")
async def copilot_draft(body: Brief, c: Container = Depends(container)):
    """The AI drafter: a proposed journey (a change set to accept or edit), checked by code first (one LLM call)."""
    from app.services import copilot

    catalog = await asyncio.to_thread(_releases(c).draft_catalog)
    return await copilot.draft(c.background_llm or c.llm, c.settings.answer_model, catalog, body.brief, body.domain)


@router.get("/requests")
async def list_requests(journey: str | None = None, c: Container = Depends(container)):
    return await asyncio.to_thread(_releases(c).requests, journey)


class NewRequest(BaseModel):
    journey: str = Field("", max_length=60)
    step: str = Field("", max_length=60)
    need: str = Field(min_length=10, max_length=2000)
    sample: str = Field("", max_length=4000)
    expected: str = Field("", max_length=2000)
    missing: str = Field("", max_length=1000)
    author: str = Field("", max_length=80)


@router.post("/requests")
async def add_request(body: NewRequest, c: Container = Depends(container)):
    """Ask engineering for something the platform can't do yet; it stays visible on the journey."""
    try:
        return await asyncio.to_thread(_releases(c).request_add, body.model_dump(), body.author)
    except ReleaseError as e:
        return _error(e)


class RequestStatus(BaseModel):
    status: str
    note: str = Field("", max_length=2000)
    author: str = Field("", max_length=80)


@router.patch("/requests/{request_id}")
async def update_request(request_id: int, body: RequestStatus, c: Container = Depends(container)):
    try:
        return await asyncio.to_thread(_releases(c).request_update, request_id, body.status, body.note, body.author)
    except ReleaseError as e:
        return _error(e)
