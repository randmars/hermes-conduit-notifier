"""Reject credential-like text before Conduit persists or forwards it."""

from __future__ import annotations

import re
from typing import Any

REFUSAL_COPY = "Don't share passwords, sign-in codes, or keys here. Use the approved sign-in flow."
ERROR = "credential_input_refused"

# High-confidence field labels and well-known credential terms.  Deliberately
# do not treat IDs, choice labels, or arbitrary number strings as credentials.
_LABELED_SECRET = re.compile(
    r"\b(?:password|passcode|passphrase|api[ _-]?key|access[ _-]?key|secret(?:[ _-]?key)?|"
    r"private[ _-]?key|auth(?:entication)?[ _-]?token|bearer[ _-]?token|session[ _-]?token|"
    r"sign[ _-]?in[ _-]?(?:code|token)|verification[ _-]?code|one[ _-]?time[ _-]?(?:code|password)|otp)\b"
    r"\s*(?:is|=|:|-)?\s*\S+",
    re.IGNORECASE,
)
_BARE_CODE = re.compile(r"^\s*\d{6,8}\s*$")
_SIGN_IN_CONTEXT = re.compile(
    r"\b(?:sign[ -]?in|log[ -]?in|login|verification|one[ -]?time|two[ -]?factor|2fa|mfa|auth(?:entication)?)\b",
    re.IGNORECASE,
)


def refusal() -> dict[str, Any]:
    """The stable, content-free error returned at every notifier boundary."""
    return {"ok": False, "error": ERROR, "note": REFUSAL_COPY}


def is_credential_input(value: Any, *, sign_in_context: bool = False) -> bool:
    """Recognize only high-confidence credentials; preserve normal labels/IDs."""
    if not isinstance(value, str):
        return False
    if _LABELED_SECRET.search(value):
        return True
    return bool(_BARE_CODE.fullmatch(value) and (sign_in_context or _SIGN_IN_CONTEXT.search(value)))


def refuse_if_credential_input(value: Any, *, sign_in_context: bool = False) -> dict[str, Any] | None:
    return refusal() if is_credential_input(value, sign_in_context=sign_in_context) else None
