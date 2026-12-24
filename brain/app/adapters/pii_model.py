"""The PII model (pii_guard_v1, delivered by the bank-side team) as our PIIMasker port.

pii_guard finds PII in three layers: regex with checksums, the Chitragupta NER model (INT8 ONNX, CPU, offline) for names,
addresses and other IDs, and a fail-safe for long digit runs. It replaces each value with a token such as [NAME_1] or
[ACCOUNT_1 ending 7891]. Our own rules (services/privacy.py) then run on its output as a second net (they also read
Hindi number words, which pii_guard does not yet).

How it is used here, and why:
- One pii_guard session per turn. Its vault (token -> real value) is wiped when the turn's masking is done, so real
  values are never kept in memory beyond that moment.
- Nothing is restored from the vault. In this agent the LLM never needs the real values back: bank data is said through fixed
  templates filled in code, and knowledge answers come from the documents. Restoring would put personal data back into
  model output and from there into traces. A payee the caller named is the one thing code itself needs: agent/hidden.py
  matches it with their own transactions, in memory, and the model still never sees it.
- The package is used as delivered (not copied, not edited: its README asks that rules, model and threshold change
  only through its owner). It is put on the import path from PII_GUARD_DIR.
- The tokens' HMAC key only makes one value map to the same token inside a session. Sessions last one turn here and
  nothing is restored, so a random key per process is enough: no secret to store.
"""

import os
import secrets
import sys
from contextlib import contextmanager

from app.services.privacy import redact


@contextmanager
def _offline_env_untouched():
    """pii_guard sets HF_HUB_OFFLINE / TRANSFORMERS_OFFLINE when imported. Keep the brain's own setting as it was."""
    keys = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")
    before = {k: os.environ.get(k) for k in keys}
    try:
        yield
    finally:
        for k, v in before.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class PIIModelMasker:
    def __init__(self, settings) -> None:
        package_dir = settings.pii_guard_dir
        model_dir = settings.pii_model_dir or package_dir / "models" / "chitragupta"
        if not (package_dir / "pii_guard" / "__init__.py").is_file():
            raise RuntimeError(f"PII_GUARD=true but {package_dir} has no pii_guard package (set PII_GUARD_DIR)")
        if not model_dir.is_dir():
            raise RuntimeError(f"PII_GUARD=true but the model folder {model_dir} is missing (set PII_MODEL_DIR)")
        if str(package_dir) not in sys.path:
            sys.path.insert(0, str(package_dir))
        with _offline_env_untouched():
            from pii_guard.model_ner import CHITRAGUPTA_LABELS, ModelNER
            from pii_guard.pii_guard import PIIGuard

            ner = ModelNER(str(model_dir), CHITRAGUPTA_LABELS, threshold=settings.pii_threshold,
                           threads=settings.pii_threads)  # loads and warms up the model: seconds, once
        self.guard = PIIGuard(secret_key=secrets.token_bytes(32), ner=ner)

    def mask(self, text: str, voice: bool = False) -> str:
        """Raises pii_guard's PIIGuardUnavailable if the model fails: the turn then gets the 'system problem' reply and
        a transfer offer, and the LLM is not called (services/conversation.py)."""
        with self.guard.session("turn") as s:
            return redact(s.protect_text(text, voice=voice))
