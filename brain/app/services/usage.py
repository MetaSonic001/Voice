"""Where each sentence is used, for the editor's "Used by" and impact views (ADR 0011).

Three sources:
- authored flows: every step that says it (and whether that step has its own local wording);
- phrases: every variant that uses it;
- code-managed journeys: the Python functions that say it, found by reading the source once at start-up (best effort:
  a sentence picked with a computed key, such as f"done_{action}", is listed under the function that builds the key
  only when the key's fixed part matches). The code ships with the image, so this never drifts from what runs.
"""

import re
from functools import lru_cache
from pathlib import Path

from app.config import ROOT
from app.services.content import Catalog

_SOURCES = {  # file -> the message prefix its short keys belong to
    "app/services/personal.py": "bank", "app/services/journeys.py": "journey", "app/services/conversation.py": "core",
    "app/services/actions.py": "card", "app/services/agenda.py": "agenda", "app/services/smalltalk.py": "smalltalk",
    "app/services/desk.py": "", "app/agent/turn.py": "", "app/services/open_questions.py": "",
    "app/departments/fraud/report.py": "", "app/voice/session.py": "voice", "app/voice/phrases.py": "voice",
}
_CALL = re.compile(r"\b(?:t|j|w|template|say|phrase|phrase_text|get)\(\s*f?\"([a-z0-9_.{}]+)\"")
_INDEX = re.compile(r"\b(?:T|J|W|TEMPLATES|REPLIES|SMALLTALK|PHRASES)\[\s*\"([a-z0-9_]+)\"\s*\]")
_DEF = re.compile(r"^\s*(?:async\s+)?def\s+([a-zA-Z0-9_]+)\(")


@lru_cache(maxsize=1)
def code_usage(messages: frozenset) -> dict:
    """message id -> ["personal.py › charges", ...]."""
    out: dict = {}
    for rel, prefix in _SOURCES.items():
        path = ROOT / rel
        if not path.is_file():
            continue
        func = "(module)"
        for line in path.read_text(encoding="utf-8").splitlines():
            m = _DEF.match(line)
            if m:
                func = m.group(1)
            for key in _CALL.findall(line) + _INDEX.findall(line):
                for mid in _resolve(key, prefix, messages):
                    where = f"{Path(rel).name} › {func}"
                    if where not in out.setdefault(mid, []):
                        out[mid].append(where)
    return out


def _resolve(key: str, prefix: str, messages: frozenset) -> list:
    if "{" in key:  # a computed key: every sentence that starts with its fixed part
        fixed = key.split("{")[0]
        full = f"{prefix}.{fixed}" if prefix and "." not in fixed else fixed
        return [m for m in messages if m.startswith(full)] if len(fixed) > 3 else []
    if "." in key and key in messages:
        return [key]
    if prefix and f"{prefix}.{key}" in messages:
        return [f"{prefix}.{key}"]
    return []


def usage(catalog: Catalog) -> dict:
    """message id -> where it is used: [{"kind": "flow"|"phrase"|"code", ...}]."""
    out: dict = {}
    for jid, flow in (catalog.flows or {}).items():
        for sid, step in (flow.get("steps") or {}).items():
            for mid in (step.get("response"), step.get("reprompt")):
                if mid:
                    out.setdefault(mid, []).append({"kind": "flow", "journey": jid, "journey_name": flow.get("name", jid),
                                                    "step": sid, "label": step.get("label", ""),
                                                    "local_variation": bool(step.get("override")) and mid == step.get("response")})
    for pid, phrase in (catalog.phrases or {}).items():
        for v in (phrase.get("variants") or []) + [phrase.get("default") or {}]:
            if v.get("response"):
                out.setdefault(v["response"], []).append({"kind": "phrase", "phrase": pid, "name": phrase.get("name", pid),
                                                          "label": v.get("label", "")})
    for mid, places in code_usage(frozenset(catalog.messages)).items():
        for where in places:
            out.setdefault(mid, []).append({"kind": "code", "where": where})
    return out


def phrase_usage(catalog: Catalog) -> dict:
    """phrase id -> the flow steps that use it."""
    out: dict = {}
    for jid, flow in (catalog.flows or {}).items():
        for sid, step in (flow.get("steps") or {}).items():
            for ref in (step.get("values") or {}).values():
                if isinstance(ref, str) and ref.startswith("phrase:"):
                    pid = ref[7:].partition("@")[0]
                    out.setdefault(pid, []).append({"journey": jid, "step": sid, "label": step.get("label", "")})
    return out
