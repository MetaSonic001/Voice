"""The suite list (tests/suites.yaml) and the check on what a run may be asked to do."""

from __future__ import annotations

from pathlib import Path

import yaml

FILE = Path(__file__).resolve().parents[1] / "suites.yaml"


def load() -> list[dict]:
    return yaml.safe_load(FILE.read_text(encoding="utf-8")) or []


def get(suite_id: str) -> dict:
    for s in load():
        if s["id"] == suite_id:
            return s
    raise KeyError(f"no suite '{suite_id}' (see tests/suites.yaml)")


def clean_params(suite: dict, params: dict | None) -> dict:
    """The suite's options with defaults filled in. Unknown keys or bad values raise ValueError (the brain's API
    applies the same rules before it queues a run, so the page can't ask for anything else)."""
    params = dict(params or {})
    out: dict = {}
    for opt in suite.get("options") or []:
        key, kind = opt["key"], opt["type"]
        value = params.pop(key, opt.get("default"))
        if kind == "int":
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise ValueError(f"{key}: a whole number is needed") from None
            if ("min" in opt and value < opt["min"]) or ("max" in opt and value > opt["max"]):
                raise ValueError(f"{key}: between {opt.get('min')} and {opt.get('max')}")
        elif kind == "bool":
            value = value in (True, "true", "1", 1, "yes")
        elif kind == "choice":
            value = "" if value is None else str(value)
            if value not in [str(c) for c in opt["choices"]]:
                raise ValueError(f"{key}: one of {opt['choices']}")
        else:
            value = "" if value is None else str(value)
            if len(value) > 300 or any(ch in value for ch in "\n\r\0"):
                raise ValueError(f"{key}: too long or not one line")
        out[key] = value
    if params:
        raise ValueError(f"unknown option(s): {', '.join(sorted(params))}")
    return out
