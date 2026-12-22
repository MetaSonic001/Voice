"""The journey flow engine (ADR 0035): a journey as data the product manager edits, and the code that runs it.

One definition drives the editor, the draft tests and live calls, so what the page shows is what a caller gets.

A flow is a set of steps, one of:
  say      say a response (with its blanks filled from fields), or a sentence a capability worded
  ask      say a question and wait: a yes / no (read in code) or a choice between named options
  use      call a capability; its outputs are saved under a name ("bal.accounts")
  branch   ordered rules "when <conditions> -> next step"; the first that matches wins, else `else`
  each     run a few steps once per item of a list ("for each account")
  handover hand the caller to a team (asking first, or straight away)
  goto     continue in another journey
  end      finish, with an outcome (answered, clarify, cancelled)
  legacy   let the code-managed journey handle this case (used while a journey is being migrated)

The engine enforces the controls every time, whatever the flow says: a capability that needs a verified caller is never
called without one, and an action that needs consent runs only on the "yes" path of the question that confirms exactly
that action. Conditions are a field, an operator and a value (no code). A turn has a step limit, so a loop can't hang.
"""

import copy
import re
from dataclasses import dataclass, field

from app.services.capabilities import CALLER_FIELDS, OPERATORS, REGISTRY, REQUEST_FIELDS, Field, RunContext
from app.services.confirm import consents_to, read_reply
from app.services.content import Catalog, note, placeholders
from app.services.personal import _cap, fill, money

STEP_TYPES = ("say", "ask", "use", "branch", "each", "handover", "goto", "end", "legacy")
OUTCOMES = ("answered", "clarify", "cancelled", "confirm", "action_done", "action_failed", "handoff")
MODES = ("legacy", "shadow", "live")  # legacy: code answers; shadow: code answers, the flow runs alongside and is compared
HOOKS = {  # where the engine can plug into a live call (engineering adds hooks; the PM picks one)
    "personal": "Questions about the caller's own accounts (after verification), as the code reads them today.",
    "custom": "Your own intents: the caller's words are matched to an intent you defined.",
    "": "None yet: runs in draft tests only.",
}
MAX_STEPS = 200
_WORD = re.compile(r"[\wऀ-ॿ']+", re.UNICODE)


class FlowError(Exception):
    pass


@dataclass
class RunResult:
    sentences: list = field(default_factory=list)
    outcome: str = "answered"
    fields: list = field(default_factory=list)  # what was disclosed (audit)
    trace: list = field(default_factory=list)  # every step taken: why each line was said
    pending: dict | None = None  # the flow waits for the caller's reply (an ask step)
    handover: dict | None = None  # {department, reason, ask_first}
    legacy: bool = False  # handed back to the code-managed journey
    goto: str = ""
    used: list = field(default_factory=list)  # capabilities called


# ───────── fields: what a flow can read ─────────

def symbols(flow: dict) -> dict:
    """Every name a flow can read -> its fields: request, caller, each `use` (its capability's outputs), each `each`
    alias (the list's item fields) and each choice question's answer."""
    out = {"request": {f.name: f for f in REQUEST_FIELDS}, "caller": {f.name: f for f in CALLER_FIELDS}}
    steps = flow.get("steps") or {}
    for s in steps.values():
        if s.get("type") == "use" and s.get("save_as") and s.get("capability") in REGISTRY:
            out[s["save_as"]] = {f.name: f for f in REGISTRY[s["capability"]].outputs}
        if s.get("type") == "ask" and s.get("save_as"):
            ids = tuple(c.get("id") for c in s.get("choices") or [])
            out[s["save_as"]] = {"answer": Field("answer", "status", "Caller's answer", values=ids or ("yes", "no"))}
    for _ in range(3):  # aliases of lists inside lists resolve in a few passes
        for s in steps.values():
            if s.get("type") == "each" and s.get("as"):
                spec = field_spec(out, s.get("list", ""))
                if spec is not None and spec.kind == "list":
                    out[s["as"]] = {f.name: f for f in spec.fields}
    return out


def field_spec(syms: dict, path: str) -> Field | None:
    """The Field a dotted path points to ("bal.hold_match.hold_amount"), or None."""
    parts = [p for p in str(path or "").split(".") if p]
    if len(parts) < 2 or parts[0] not in syms:
        return None
    spec = syms[parts[0]].get(parts[1])
    for p in parts[2:]:
        if spec is None or spec.kind not in ("object", "list"):
            return None
        spec = next((f for f in spec.fields if f.name == p), None)
    return spec


def _get(scope: dict, path: str):
    cur = scope
    for p in str(path).split("."):
        if isinstance(cur, dict):
            cur = cur.get(p)
        else:
            return None
    return cur


# ───────── conditions ─────────

def check(cond: dict, scope: dict) -> bool:
    value, op, want = _get(scope, cond.get("field", "")), cond.get("op", "is"), cond.get("value")
    if op == "exists":
        return value not in (None, "", [], {})
    if op == "missing":
        return value in (None, "", [], {})
    if op == "is_true":
        return value is True
    if op == "is_false":
        return not value
    if op == "empty":
        return not value
    if op == "not_empty":
        return bool(value)
    if op == "count_is":
        return len(value or []) == _num(want)
    if op == "count_gt":
        return len(value or []) > _num(want)
    if op == "in":
        return str(value or "") in [str(x) for x in (want if isinstance(want, list) else str(want or "").split(","))]
    if op == "contains":
        return str(want or "").lower() in str(value or "").lower()
    if op in ("gt", "gte", "lt", "lte"):
        try:
            a, b = float(value or 0), _num(want)
        except (TypeError, ValueError):
            return False
        return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
    if op == "is_not":
        return not _same(value, want)
    return _same(value, want)


def _num(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _same(value, want) -> bool:
    if isinstance(value, bool) or isinstance(want, bool):
        return bool(value) == (want in (True, "true", "yes", 1))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == _num(want)
    return str(value if value is not None else "") == str(want if want is not None else "")


def describe(cond: dict, syms: dict | None = None) -> str:
    """"Hold amount is more than 0", for the readable rule view and the copilot."""
    spec = field_spec(syms or {}, cond.get("field", "")) if syms else None
    name = spec.label if spec else cond.get("field", "")
    words = {"is": "is", "is_not": "is not", "gt": "is more than", "gte": "is at least", "lt": "is less than",
             "lte": "is at most", "exists": "is known", "missing": "is not known", "is_true": "is yes", "is_false": "is no",
             "in": "is one of", "contains": "contains", "empty": "is empty", "not_empty": "has items",
             "count_is": "count is", "count_gt": "count is more than"}
    op = cond.get("op", "is")
    tail = "" if op in ("exists", "missing", "is_true", "is_false", "empty", "not_empty") else f" {cond.get('value')}"
    return f"{name} {words.get(op, op)}{tail}"


# ───────── saying things ─────────

def _render_value(ref, scope: dict, syms: dict, catalog: Catalog, lang: str, disclosed: list, caps: dict) -> str:
    """One blank's value: a field ("account.balance"), a phrase ("phrase:account_label" or "phrase:id@bal.hold_match"),
    or a literal ("=text")."""
    ref = str(ref or "")
    if ref.startswith("="):
        return ref[1:]
    if ref.startswith("phrase:"):
        name, _, subject = ref[7:].partition("@")
        return render_phrase(name, scope, syms, catalog, lang, disclosed, caps, subject)
    value = _get(scope, ref)
    _disclose(ref, scope, disclosed, caps)
    spec = field_spec(syms, ref)
    kind = spec.kind if spec else ""
    if value is None:
        return ""
    if kind == "money":
        return money(float(value))
    if kind in ("count", "number") and isinstance(value, (int, float)) and float(value).is_integer():
        return str(int(value))
    return str(value)


def _disclose(ref: str, scope: dict, disclosed: list, caps: dict) -> None:
    """A spoken value from an account (an item with last4) discloses that account's data (for the audit)."""
    root = ref.split(".")[0]
    cap = caps.get(root)
    if not cap or not cap.get("item"):
        return
    cur, item = scope, None
    for p in ref.split("."):
        cur = cur.get(p) if isinstance(cur, dict) else None
        if isinstance(cur, dict) and "last4" in cur:
            item = cur
    if item:
        key = cap["item"].format(**item)
        if key not in disclosed:
            disclosed.append(key)


def render_phrase(name: str, scope: dict, syms: dict, catalog: Catalog, lang: str, disclosed: list, caps: dict,
                  subject: str = "") -> str:
    phrase = (catalog.phrases or {}).get(name)
    if not phrase:
        raise FlowError(f"unknown phrase '{name}'")
    local = dict(scope)
    if subject:
        local[phrase.get("subject") or "account"] = _get(scope, subject)
        sub_root = subject.split(".")[0]
        if sub_root in caps:
            caps = caps | {phrase.get("subject") or "account": caps[sub_root]}
    pick = phrase.get("default") or {}
    for variant in phrase.get("variants") or []:
        if all(check(c, local) for c in variant.get("when") or []):
            pick = variant
            break
    return render_response(pick.get("response", ""), pick.get("values") or {}, local, syms, catalog, lang, disclosed, caps)


def render_response(mid: str, values: dict, scope: dict, syms: dict, catalog: Catalog, lang: str, disclosed: list,
                    caps: dict, override: dict | None = None) -> str:
    texts = dict(catalog.text(mid))
    note(mid)
    if override:  # a local variation of a shared response, for this step only
        texts |= {k: v for k, v in override.items() if isinstance(v, str) and v.strip()}
    filled = {name: _render_value(ref, scope, syms, catalog, lang, disclosed, caps) for name, ref in (values or {}).items()}
    return fill({mid: texts}, mid, lang, **filled)


# ───────── running a flow ─────────

def _caps_index(flow: dict) -> dict:
    """save_as / each alias -> {"id": capability, "item": disclosure template for one item}."""
    out = {}
    steps = flow.get("steps") or {}
    for s in steps.values():
        if s.get("type") == "use" and s.get("capability") in REGISTRY:
            out[s.get("save_as") or s["capability"]] = {"id": s["capability"], "item": REGISTRY[s["capability"]].item_disclosure}
    for s in steps.values():
        if s.get("type") == "each" and s.get("as"):
            root = str(s.get("list", "")).split(".")[0]
            if root in out:
                out[s["as"]] = out[root]
    return out


class Engine:
    def __init__(self, catalog: Catalog):
        self.catalog = catalog

    def flow(self, journey: str) -> dict:
        flow = (self.catalog.flows or {}).get(journey)
        if not flow:
            raise FlowError(f"no flow for journey '{journey}'")
        return flow

    def start(self, journey: str, ctx: RunContext) -> RunResult:
        flow = self.flow(journey)
        scope = {"request": dict(ctx.request), "caller": dict(ctx.caller)}
        run = {"journey": journey, "release": self.catalog.release, "scope": scope, "consent": [], "tries": {}}
        return self._go(flow, flow.get("start"), run, ctx, RunResult())

    def resume(self, run: dict, reply: str, ctx: RunContext) -> RunResult | None:
        """The caller's reply to the question a flow asked. None: not an answer to it (carry on normally)."""
        flow = self.flow(run["journey"])
        step = (flow.get("steps") or {}).get(run.get("at") or "")
        if not step or step.get("type") != "ask":
            return None
        result = RunResult()
        result.trace.append({"step": step["id"], "type": "reply", "label": step.get("label", ""), "reply": _short(reply)})
        on = step.get("on") or {}
        if step.get("expect") == "choice":
            picked = match_choice(reply, step.get("choices") or [], ctx.lang)
            if picked:
                if step.get("save_as"):
                    run["scope"][step["save_as"]] = {"answer": picked}
                return self._go(flow, on.get(picked) or step.get("next"), run, ctx, result)
            answer = read_reply(reply)
            if answer == "no" and on.get("no"):
                return self._go(flow, on["no"], run, ctx, result)
        else:
            answer = read_reply(reply)
            if answer == "yes" and step.get("confirms"):  # a card change needs a clear yes to exactly that change (ADR 0042)
                plan = next((v["plan"] for v in run["scope"].values() if isinstance(v, dict) and isinstance(v.get("plan"), dict)), None)
                if plan and not consents_to(reply, plan):
                    answer = "unclear"
            if answer in ("yes", "no"):
                if answer == "yes" and step.get("confirms"):
                    run["consent"].append(step["confirms"])  # the caller said yes to exactly this action
                if step.get("save_as"):
                    run["scope"][step["save_as"]] = {"answer": answer}
                return self._go(flow, on.get(answer), run, ctx, result)
            if answer == "question" and len(reply.split()) > 3:
                return None  # a real question while we wait: the conversation handles it, the question is dropped
        tries = run["tries"].get(step["id"], 0)
        if tries < int(step.get("retries", 1)):  # not clear: ask again (the reprompt wording if there is one)
            run["tries"][step["id"]] = tries + 1
            return self._ask(flow, step, run, ctx, result, again=True)
        target = on.get("unclear") or step.get("fallback")  # still not clear: the path the author chose
        return self._go(flow, target, run, ctx, result) if target else None

    # the loop: run steps until the flow ends, asks something, hands over or hands back to code
    def _go(self, flow: dict, at: str | None, run: dict, ctx: RunContext, result: RunResult) -> RunResult:
        steps, syms, caps = flow.get("steps") or {}, symbols(flow), _caps_index(flow)
        stack: list = []  # open "each" loops: [step, items, index, next]
        count = 0
        while True:
            count += 1
            if count > MAX_STEPS:
                raise FlowError("the flow ran more than 200 steps in one turn: check it for a loop")
            if not at:
                if stack:  # the end of a loop body: next item, or leave the loop
                    loop = stack[-1]
                    loop[2] += 1
                    if loop[2] < len(loop[1]):
                        run["scope"][loop[0]["as"]] = loop[1][loop[2]]
                        at = loop[0]["do"]
                        continue
                    stack.pop()
                    run["scope"].pop(loop[0]["as"], None)
                    at = loop[3]
                    continue
                result.outcome = result.outcome or "answered"
                return result
            step = steps.get(at)
            if step is None:
                raise FlowError(f"step '{at}' does not exist")
            kind = step.get("type")
            entry = {"step": step["id"], "type": kind, "label": step.get("label", "")}
            result.trace.append(entry)
            if kind == "say":
                text = self._say(step, run["scope"], syms, ctx, result, caps)
                entry |= {"response": step.get("response") or step.get("field", ""), "said": text,
                          "local_variation": bool(step.get("override"))}
                at = step.get("next")
            elif kind == "use":
                cap = REGISTRY.get(step.get("capability"))
                if cap is None:
                    raise FlowError(f"unknown capability '{step.get('capability')}'")
                if cap.needs_verification and (ctx.customer is None or not ctx.caller.get("verified")):
                    raise FlowError(f"'{cap.name}' needs a verified caller")  # the conversation verifies before a flow runs
                if cap.consent:
                    if cap.id not in run["consent"]:
                        raise FlowError(f"'{cap.name}' needs the caller's yes first")
                    run["consent"].remove(cap.id)  # a yes is used once
                args = {k: (_get(run["scope"], v) if isinstance(v, str) and not v.startswith("=") else
                            (v[1:] if isinstance(v, str) else v)) for k, v in (step.get("args") or {}).items()}
                out = cap.call(ctx, args)
                run["scope"][step.get("save_as") or cap.id] = out
                result.used.append(cap.id)
                entry |= {"capability": cap.id, "status": out.get("status")}
                if ctx.simulate:
                    entry["outputs"] = _preview(out)
                at = step.get("next")
            elif kind == "branch":
                at, matched = self._branch(step, run["scope"])
                entry |= {"rule": matched, "next": at}
            elif kind == "each":
                items = _get(run["scope"], step.get("list", "")) or []
                entry["items"] = len(items)
                if not items:
                    at = step.get("next")
                    continue
                stack.append([step, list(items), 0, step.get("next")])
                run["scope"][step["as"]] = items[0]
                at = step.get("do")
            elif kind == "ask":
                if stack:
                    raise FlowError("a question can't be asked inside 'for each'")
                return self._ask(flow, step, run, ctx, result)
            elif kind == "handover":
                result.handover = {"department": step.get("department") or "general", "reason": step.get("reason") or
                                   f"journey {run['journey']}", "ask_first": step.get("ask_first", True)}
                result.outcome = "confirm" if result.handover["ask_first"] else "handoff"
                return result
            elif kind == "goto":
                result.goto = step.get("journey", "")
                target = (self.catalog.flows or {}).get(result.goto)
                if not target:
                    raise FlowError(f"journey '{result.goto}' has no flow")
                run["journey"] = result.goto
                flow, steps, syms, caps = target, target.get("steps") or {}, symbols(target), _caps_index(target)
                at = target.get("start")
            elif kind == "end":
                result.outcome = step.get("outcome") or "answered"
                return result
            elif kind == "legacy":
                result.legacy = True
                return result
            else:
                raise FlowError(f"unknown step type '{kind}'")

    def _say(self, step: dict, scope: dict, syms: dict, ctx: RunContext, result: RunResult, caps: dict) -> str:
        if step.get("field"):  # a sentence a capability worded (code-managed wording)
            text = str(_get(scope, step["field"]) or "")
        else:
            text = render_response(step.get("response", ""), step.get("values") or {}, scope, syms, self.catalog,
                                   ctx.lang, result.fields, caps, step.get("override"))
        for path in step.get("discloses") or []:  # the answer speaks about these accounts without naming a value
            for item in _get(scope, path) or []:
                cap = caps.get(path.split(".")[0])
                if cap and cap.get("item") and isinstance(item, dict):
                    key = cap["item"].format(**item)
                    if key not in result.fields:
                        result.fields.append(key)
        if text.strip():
            result.sentences.append(_cap(text.strip()) if step.get("capitalize", True) else text.strip())
        return text

    def _branch(self, step: dict, scope: dict) -> tuple[str | None, str]:
        for i, rule in enumerate(step.get("rules") or []):
            if all(check(c, scope) for c in rule.get("when") or []):
                return rule.get("next"), rule.get("label") or f"rule {i + 1}"
        return step.get("else"), "otherwise"

    def _ask(self, flow: dict, step: dict, run: dict, ctx: RunContext, result: RunResult, again: bool = False) -> RunResult:
        syms, caps = symbols(flow), _caps_index(flow)
        said = {**step, "response": step["reprompt"], "values": step.get("reprompt_values") or {}, "override": None} \
            if again and step.get("reprompt") else step
        text = self._say(said, run["scope"], syms, ctx, result, caps)
        result.trace.append({"step": step["id"], "type": "ask", "label": step.get("label", ""), "said": text,
                             "response": step.get("response", ""), "waits_for": step.get("expect", "yes_no")})
        run["at"] = step["id"]
        result.pending = copy.deepcopy(run)
        result.outcome = "confirm" if step.get("confirms") else "clarify"
        return result


def match_choice(reply: str, choices: list, lang: str) -> str:
    """The option whose words the caller used ("temporarily" -> temporary). None or several: "" (unclear)."""
    low = reply.lower()
    words = set(_WORD.findall(low))
    hits = []
    for c in choices:
        options = (c.get("words") or {}).get(lang) or (c.get("words") or {}).get("en") or []
        if any((w.lower() in words) if " " not in w else (w.lower() in low) for w in options):
            hits.append(c["id"])
    return hits[0] if len(hits) == 1 else ""


def _short(text: str) -> str:
    return text if len(text) <= 120 else text[:117] + "..."


def _preview(out: dict) -> dict:
    """Capability outputs for the test view (lists shortened)."""
    return {k: (v[:3] if isinstance(v, list) else v) for k, v in out.items() if k != "plan"}


# ───────── checking a flow (on every save, and before publishing) ─────────

def validate(flow: dict, catalog: Catalog, spoken: tuple = ("en", "hi", "hinglish")) -> list[dict]:
    """Problems that stop a flow from working (error) or deserve a look (warning). Mechanical: the copilot and the tests
    cover what makes sense; this covers what is connected."""
    out = []
    steps = flow.get("steps") or {}
    syms = symbols(flow)
    jid = flow.get("id", "")

    def err(step, text, level="error"):
        out.append({"level": level, "area": "flow", "id": jid, "step": step, "text": text})

    if not steps:
        err("", "The journey has no steps yet.")
        return out
    if flow.get("start") not in steps:
        err("", "Pick the step the journey starts with.")
    if flow.get("hook", "") not in HOOKS:
        err("", f"Unknown way to start: {flow.get('hook')}.")
    if flow.get("mode", "legacy") not in MODES:
        err("", "Mode must be code, compare or live.")
    if flow.get("mode") in ("shadow", "live") and not flow.get("hook"):
        err("", "This journey has no way to start in a call yet (no hook): it can only run in tests.", "warning")
    for sid, s in steps.items():
        kind = s.get("type")
        if s.get("id") != sid:
            err(sid, "Step id mismatch.")
        if kind not in STEP_TYPES:
            err(sid, f"Unknown step type '{kind}'.")
            continue
        targets = _targets(s)
        for t in targets:
            if t and t not in steps:
                err(sid, f"Goes to a step that doesn't exist ('{t}').")
        if kind in ("say", "ask"):
            if s.get("field"):
                spec = field_spec(syms, s["field"])
                if spec is None or spec.kind != "sentence":
                    err(sid, f"'{s['field']}' isn't a sentence a capability gives.")
            else:
                mid = s.get("response", "")
                if mid not in catalog.messages and mid not in catalog.aliases:
                    err(sid, f"Pick a response (unknown '{mid}').")
                else:
                    need = placeholders(catalog.text(mid).get("en", "")) - {"Acct"}
                    given = set((s.get("values") or {}))
                    if "Acct" in placeholders(catalog.text(mid).get("en", "")):
                        need.add("acct")
                    for name in sorted(need - given):
                        err(sid, f"Fill the blank {{{name}}} of the response.")
                    for name, ref in (s.get("values") or {}).items():
                        _check_ref(ref, syms, catalog, sid, err)
                    missing = [lang for lang in spoken if lang not in catalog.text(mid)]
                    if missing:
                        err(sid, f"The response has no {', '.join(missing)}: callers hear the English.", "warning")
        if kind == "ask":
            if s.get("expect", "yes_no") == "choice" and not s.get("choices"):
                err(sid, "A choice question needs its options.")
            on = s.get("on") or {}
            if s.get("expect", "yes_no") == "yes_no" and not (on.get("yes") and on.get("no")):
                err(sid, "Say what happens on yes and on no.")
            if not (on.get("unclear") or s.get("fallback")):
                err(sid, "Say what happens when the reply isn't clear (after asking again once).")
            if s.get("confirms") and s["confirms"] not in REGISTRY:
                err(sid, f"Confirms an unknown capability '{s['confirms']}'.")
        if kind == "use":
            cap = REGISTRY.get(s.get("capability"))
            if cap is None:
                err(sid, f"Unknown capability '{s.get('capability')}'.")
            else:
                for name, ref in (s.get("args") or {}).items():
                    if name not in {f.name for f in cap.inputs}:
                        err(sid, f"'{cap.name}' has no input '{name}'.")
                    if isinstance(ref, str) and not ref.startswith("="):
                        _check_ref(ref, syms, catalog, sid, err)
                if cap.consent and not _confirmed_before(steps, sid, cap.id, flow.get("start")):
                    err(sid, f"'{cap.name}' changes something: it must come right after the 'yes' of a question that "
                             f"confirms it.")
                if not s.get("save_as"):
                    err(sid, "Name the result (save as) so later steps can use it.", "warning")
        if kind == "branch":
            if "else" not in s:
                err(sid, "Say what happens when no rule matches (otherwise).")
            for i, rule in enumerate(s.get("rules") or []):
                if not rule.get("when"):
                    err(sid, f"Rule {i + 1} has no condition.")
                for c in rule.get("when") or []:
                    spec = field_spec(syms, c.get("field", ""))
                    if spec is None:
                        err(sid, f"Rule {i + 1}: unknown field '{c.get('field')}'.")
                    elif c.get("op") not in OPERATORS[spec.kind]:
                        err(sid, f"Rule {i + 1}: '{c.get('op')}' can't be used with {spec.label}.")
        if kind == "each":
            spec = field_spec(syms, s.get("list", ""))
            if spec is None or spec.kind != "list":
                err(sid, "Pick a list to go through.")
            if not s.get("as"):
                err(sid, "Name one item (for example 'account').")
            if s.get("do") not in steps:
                err(sid, "Pick the first step to run for each item.")
            for t in _body(steps, s.get("do")):
                if steps[t].get("type") == "ask":
                    err(t, "A question can't be asked inside 'for each'.")
        if kind == "goto" and s.get("journey") not in (catalog.flows or {}):
            err(sid, f"Goes to a journey without a flow ('{s.get('journey')}').")
        if kind == "end" and s.get("outcome", "answered") not in OUTCOMES:
            err(sid, f"Unknown outcome '{s.get('outcome')}'.")
    reach = _reachable(steps, flow.get("start"))
    for sid in steps:
        if sid not in reach:
            err(sid, "No path leads to this step.", "warning")
    if _silent_loop(steps):
        err("", "Some steps go round in a loop without asking the caller anything.")
    return out


def _check_ref(ref, syms, catalog, sid, err) -> None:
    ref = str(ref or "")
    if ref.startswith("="):
        return
    if ref.startswith("phrase:"):
        name = ref[7:].partition("@")[0]
        if name not in (catalog.phrases or {}):
            err(sid, f"Unknown phrase '{name}'.")
        return
    if field_spec(syms, ref) is None:
        err(sid, f"Unknown field '{ref}'.")


def _targets(s: dict) -> list:
    out = [s.get("next")]
    if s.get("type") == "branch":
        out += [r.get("next") for r in s.get("rules") or []] + [s.get("else")]
    if s.get("type") == "ask":
        out += list((s.get("on") or {}).values()) + [s.get("fallback")]
    if s.get("type") == "each":
        out.append(s.get("do"))
    return [t for t in out if t]


def _reachable(steps: dict, start) -> set:
    seen, todo = set(), [start]
    while todo:
        s = todo.pop()
        if s in steps and s not in seen:
            seen.add(s)
            todo += _targets(steps[s])
    return seen


def _body(steps: dict, first) -> list:
    """The steps of a loop body (until a step with no next)."""
    seen, todo = [], [first]
    while todo:
        s = todo.pop()
        if s in steps and s not in seen:
            seen.append(s)
            todo += [t for t in _targets(steps[s])]
    return seen


def _confirmed_before(steps: dict, sid: str, cap_id: str, start=None) -> bool:
    """A consent capability must be reached only from the 'yes' of an ask that confirms it: every way in, not just one."""
    if sid == start:
        return False
    ways_in = 0
    for s in steps.values():
        links = _targets(s).count(sid)
        if not links:
            continue
        confirmed = s.get("type") == "ask" and s.get("confirms") == cap_id and (s.get("on") or {}).get("yes") == sid
        if not confirmed or links > 1:  # also reached from the ask's 'no', 'unclear' or fallback
            return False
        ways_in += 1
    return ways_in > 0


def _silent_loop(steps: dict) -> bool:
    """A cycle made only of steps that don't wait for the caller would spin forever."""
    graph = {k: [t for t in _targets(v) if t in steps] for k, v in steps.items() if v.get("type") != "ask"}
    state: dict = {}

    def visit(n) -> bool:
        if n not in graph:
            return False
        if state.get(n) == 1:
            return True
        if state.get(n) == 2:
            return False
        state[n] = 1
        if any(visit(m) for m in graph[n]):
            return True
        state[n] = 2
        return False

    return any(visit(n) for n in graph)


def needs_verification(flow: dict) -> bool:
    return any(REGISTRY[s["capability"]].needs_verification for s in (flow.get("steps") or {}).values()
               if s.get("type") == "use" and s.get("capability") in REGISTRY)


def uses(flow: dict) -> dict:
    """What a flow refers to: responses, phrases, capabilities (for "used by" and impact views)."""
    out = {"responses": set(), "phrases": set(), "capabilities": set(), "journeys": set()}
    for s in (flow.get("steps") or {}).values():
        if s.get("response"):
            out["responses"].add(s["response"])
        if s.get("type") == "use" and s.get("capability"):
            out["capabilities"].add(s["capability"])
        if s.get("type") == "goto" and s.get("journey"):
            out["journeys"].add(s["journey"])
        for ref in (s.get("values") or {}).values():
            if isinstance(ref, str) and ref.startswith("phrase:"):
                out["phrases"].add(ref[7:].partition("@")[0])
    return {k: sorted(v) for k, v in out.items()}


def readable(flow: dict) -> list[dict]:
    """Each step as when / then / next sentences, for the overview and for the copilot."""
    syms = symbols(flow)
    out = []
    for sid, s in (flow.get("steps") or {}).items():
        kind = s.get("type")
        line = {"id": sid, "type": kind, "label": s.get("label", "")}
        if kind == "branch":
            line["rules"] = [{"label": r.get("label", ""), "when": " and ".join(describe(c, syms) for c in r.get("when") or []),
                              "next": r.get("next")} for r in s.get("rules") or []] + [{"label": "otherwise", "when": "",
                                                                                         "next": s.get("else")}]
        elif kind in ("say", "ask"):
            line["says"] = s.get("response") or s.get("field")
            line["next"] = s.get("next") if kind == "say" else (s.get("on") or {})
        elif kind == "use":
            line["capability"] = s.get("capability")
            line["next"] = s.get("next")
        else:
            line["next"] = s.get("next")
        out.append(line)
    return out
