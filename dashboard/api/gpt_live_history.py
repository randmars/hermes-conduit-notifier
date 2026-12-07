"""One-use, profile-bound authorization for GPT-Live text backfill."""
from __future__ import annotations

import re
import secrets
import threading
import time
from contextlib import closing
from pathlib import Path

from fastapi import HTTPException, Request

from . import chats, core, voice_calls, watch_jobs

_TTL = 30.0
_MAX_BINDINGS = 256
_PAGE_SIZE = 64
_BINDINGS: dict[str, tuple[Path, str, float]] = {}
_LOCK = threading.Lock()
_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_VOICE_BLOCK = re.compile(r"(?:<\s*/?\s*voice[-_ ](?:context|resume|transcript)\b|\[voice[ _-](?:message|context|resume|transcript)\b)", re.I)


def authorize(request: Request):
    # This is Hermes' REST owner admission (including trusted hosted-plugin
    # IPC), not the presence of a cookie or a client-supplied ticket header.
    try:
        from hermes_cli.web_server import _require_token
    except ImportError:
        raise HTTPException(503, "GPT-Live history authorization is unavailable") from None
    _require_token(request)
    return core._native_ticket_home(request)


def _home(ticket_home: str | None) -> Path:
    from hermes_constants import get_hermes_home

    home = Path(get_hermes_home()).resolve()
    # Check actual scope inside the executor, even for an omitted query profile.
    if ticket_home is not None and (not ticket_home or Path(ticket_home).resolve() != home):
        raise core.TokenError(403, core.CONDUIT_PROFILE_TICKET_REASON)
    return home


def _visible_session(db, session_id: str) -> dict:
    from persistence.conversation.sessions import INTERNAL_LISTING_SOURCES

    row = db.get_session(session_id)
    # REST owner admission is profile-wide. Backfill is narrower: an exact,
    # visible chat or saved call, not a hidden session or internal worker.
    if (not row or row.get("id") != session_id or row.get("hidden")
            or row.get("source") in (*INTERNAL_LISTING_SOURCES, "cron", "subagent")):
        raise core.TokenError(404, "No visible session is available for GPT-Live history")
    return row


def issue(session_id, ticket_home: str | None) -> str:
    if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
        raise core.TokenError(400, "An exact GPT-Live chat ID is required")
    home = _home(ticket_home)
    with closing(core._hermes_store().open_store(home, read_only=True)) as db:
        if not callable(getattr(db, "get_exact_message_page", None)):
            raise core.TokenError(501, "GPT-Live history is not supported on this Hermes")
        _visible_session(db, session_id)
    with _LOCK:
        now = time.monotonic()
        for token, (_, _, expires) in list(_BINDINGS.items()):
            if expires <= now:
                del _BINDINGS[token]
        if len(_BINDINGS) >= _MAX_BINDINGS:
            raise core.TokenError(429, "Too many pending GPT-Live history bindings")
        token = secrets.token_urlsafe(32)
        _BINDINGS[token] = (home, session_id, now + _TTL)
    return token


def _consume(binding, home: Path) -> str:
    with _LOCK:
        record = _BINDINGS.get(binding) if isinstance(binding, str) and len(binding) == 43 else None
        if record is None or record[0] != home or record[2] <= time.monotonic():
            raise core.TokenError(403, "Invalid or expired GPT-Live history binding")
        del _BINDINGS[binding]
        return record[1]


def _from_voice(row: dict) -> bool:
    # Typed SQLite normalizes the old message_id spelling to platform_message_id.
    # The receipt is independent of the text, on both sides of the call.
    receipt = row.get("platform_message_id") or row.get("message_id")
    if isinstance(receipt, str) and receipt.startswith(voice_calls.VOICE_TURN_RECEIPT_PREFIX):
        return True
    content = row["content"]
    return bool(_VOICE_BLOCK.search(content) or (
        row.get("role") == "user" and (
            chats._voice_archive().is_voice_request(content) or watch_jobs._WATCH_CONTEXT_MARKER.search(content)
        )
    ))


def _text_candidate(row: dict, session_id: str) -> bool:
    from session_rules.turns import is_compaction_summary_message, withheld_prompt_text

    return (
        row.get("session_id") == session_id and row.get("role") in {"user", "assistant"}
        and isinstance(row.get("content"), str) and bool(row.get("active", True))
        and not any(row.get(k) for k in ("compacted", "display_kind", "tool_calls", "tool_call_id", "tool_name",
                                        "effect_disposition", "codex_message_items"))
        and not is_compaction_summary_message(row) and withheld_prompt_text(row) is None
        and not _from_voice(row)
    )


def read(binding, ticket_home: str | None, *, max_items: int) -> list:
    from hermes_cli.web_routers.sessions import _project_for_display

    home = _home(ticket_home)
    session_id = _consume(binding, home)
    remaining = 6000
    items = []
    deadline = time.monotonic() + 4.0  # Don't leave a detached worker scanning a very large chat.
    with closing(core._hermes_store().open_store(home, read_only=True)) as db:
        session = _visible_session(db, session_id)
        # Older standalone saves have plain-text rows with no per-message
        # receipt. The saved-call stamp/tag is their only provenance, so don't
        # seed from that row, even if it was later reopened as a chat.
        if voice_calls._is_voice_row(db, session_id, session):
            return []
        offset = 0
        while True:
            if time.monotonic() >= deadline:
                raise core.TokenError(504, "GPT-Live chat history read timed out")
            # Active rows only, newest page first, no ID resolution or lineage.
            page = db.get_exact_message_page(session_id, limit=_PAGE_SIZE, offset=offset)
            candidates = [row for row in page if _text_candidate(row, session_id)]
            visible = _project_for_display(candidates, home=home, inline_images=True)
            for row in reversed(visible):
                if not _text_candidate(row, session_id) or "display_content" in row:
                    continue  # Never use either side of a rewritten/display-only row.
                text = row["content"].strip()[:min(1200, remaining)]
                if not text:
                    continue
                role = row["role"]
                items.append({"type": "message", "role": role, "content": [
                    {"type": "input_text" if role == "user" else "output_text", "text": text}
                ]})
                remaining -= len(text)
                if len(items) == min(24, max_items) or not remaining:
                    return items[::-1]
            if len(page) < _PAGE_SIZE:
                return items[::-1]
            offset += len(page)
