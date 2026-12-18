"""The keep-warm round (app/main.py _warm_once): the PII model is woken together with the search model, only when idle."""
from types import SimpleNamespace

from app.main import _warm_once


class _Retriever:
    def __init__(self, idle: bool):
        self.idle = idle

    def keep_warm(self) -> bool:
        return self.idle


class _Masker:
    def __init__(self):
        self.texts: list[str] = []

    def mask(self, text: str, voice: bool = False) -> str:
        self.texts.append(text)
        return text


def test_pii_model_is_woken_with_the_search_model_when_idle():
    masker = _Masker()
    c = SimpleNamespace(retriever=_Retriever(idle=True), conversation=SimpleNamespace(masker=masker))
    assert _warm_once(c) is True
    assert masker.texts == ["warm up"]  # a fixed text: no caller data


def test_nothing_runs_while_the_brain_is_busy():
    masker = _Masker()
    c = SimpleNamespace(retriever=_Retriever(idle=False), conversation=SimpleNamespace(masker=masker))
    assert _warm_once(c) is False
    assert masker.texts == []


def test_without_the_pii_guard_only_search_is_warmed():
    c = SimpleNamespace(retriever=_Retriever(idle=True), conversation=SimpleNamespace(masker=None))
    assert _warm_once(c) is True
