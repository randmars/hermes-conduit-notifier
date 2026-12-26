"""Reject credential-like text before Conduit persists or forwards it."""

from __future__ import annotations

import re
from typing import Any

REFUSAL_COPY = "Don't share passwords, sign-in codes, or keys here. Use the approved sign-in flow."
ERROR = "credential_input_refused"

# High-confidence field labels and well-known credential terms.  Deliberately
# do not treat IDs, choice labels, or arbitrary number strings as credentials.
_LABELED_SECRET = re.compile(
    r"\b(?:password|passcode|passphrase|api[ _-]?key|access[ _-]?(?:key|token)|secret(?:[ _-]?key)?|"
    r"private[ _-]?key|auth(?:entication)?[ _-]?token|bearer[ _-]?token|session[ _-]?token|"
    r"sign[ _-]?in[ _-]?(?:code|token)|verification[ _-]?code|one[ _-]?time[ _-]?(?:code|password)|otp)\b"
    r"(?:[ \t]*[:=][ \t]*|[ \t]+is[ \t]+)[`\"']?"
    r"(?=[^\s`\"']{4,})(?=[^\s`\"']*[0-9_@!#$%+./-])[^\s`\"']+",
    re.IGNORECASE,
)
_SIGN_IN_PROMPT = re.compile(
    r"\b(?:sign[ -]?in|log[ -]?in|login|verification|one[ -]?time|two[ -]?factor|2fa|mfa|auth(?:entication)?)\b",
    re.I,
)
_BARE_CODE = re.compile(r"^\s*[0-9]{6,8}\s*$")
_PEM_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")



class CredentialInputRefused(ValueError):
    def __init__(self) -> None:
        super().__init__(REFUSAL_COPY)


def is_credential_answer(value: Any, prompt: Any) -> bool:
    return is_credential_input(value, sign_in_context=isinstance(prompt, str) and bool(_SIGN_IN_PROMPT.search(prompt)))


def refusal() -> dict[str, Any]:
    """The stable, content-free error returned at every notifier boundary."""
    return {"ok": False, "error": ERROR, "note": REFUSAL_COPY}


def is_credential_input(value: Any, *, sign_in_context: bool = False) -> bool:
    """Recognize only high-confidence credentials; preserve normal labels/IDs."""
    if not isinstance(value, str):
        return False
    if _LABELED_SECRET.search(value) or _PEM_PRIVATE_KEY.search(value):
        return True
    return bool(sign_in_context and _BARE_CODE.fullmatch(value))


def refuse_if_credential_input(value: Any, *, sign_in_context: bool = False) -> dict[str, Any] | None:
    return refusal() if is_credential_input(value, sign_in_context=sign_in_context) else None


def notification_detail_has_credential(kind: Any, *, call: Any = None, room: Any = None) -> bool:
    """Call and invite display fields only; leave routing fields untouched."""
    if kind == "call.requested" and isinstance(call, dict):
        return any(is_credential_input(call.get(field)) for field in ("title", "reason"))
    if kind == "room.invite" and isinstance(room, dict):
        return any(is_credential_input(room.get(field)) for field in ("name", "from"))
    return False
