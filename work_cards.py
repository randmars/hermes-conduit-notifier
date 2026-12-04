"""Card workstreams: a workstream whose whole job is to put one clarify card
in front of the user.

A plugin that owns a question for the user (the approvals plugin's send
cards) starts one with ``work_start`` and ``card: true``. It differs from an
ordinary workstream in three ways, all so the card reliably reaches the user:

- It is held to ``clarify`` from before its first prompt. Its stored session
  id is bound here before ``prompt.submit`` goes out, and a launch whose id is
  not known by then is ended, not run. Every other tool is blocked by
  ``tool_block`` (wired into the plugin's ``pre_tool_call``, fail closed).
- Its first prompt is the starter's instructions and nothing else: no
  coordinator notes, no quoted user words, no approval rules. The worker has
  one call to make and nothing to weigh.
- "Coordination: Ask" does not hold it back. That setting has the bot ask the
  user before it starts work of its own; a card workstream is that ask.

Being clarify-only is the whole of what ``card`` grants, so any caller may
pass it: the most a card workstream can do is ask the user a question.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any, Optional

from . import work_store

META = "card_session:"
MARK_META = "card_mark:"
_MARK = "[card workstream "  # the first line of a card workstream's first prompt, then its key and "]"
BLOCK = ("This workstream only makes its one clarify call. Call no other tool; end your turn now with: Waiting.")
NO_ID = "Hermes gave no stored id before the first prompt, so the card workstream could not be held to its card"

_lock = threading.Lock()
_known: dict[tuple[str, str], bool] = {}
_KNOWN_MAX = 4096
_MAX_CHAIN = 256
# A card start takes these and nothing else: no folder, worktree, model or ask
# to act on before the worker exists and is held.
ARGS = frozenset({"title", "instructions", "new", "card"})
REFUSED = "A card workstream takes a title and instructions only: no folder, worktree, model or ask."


def marked(store: work_store.Store, key: str, prompt: str) -> str:
    """``prompt`` as a card workstream is given it: under a first line naming a key recorded here. A
    branch or copy of the session carries that line in its history, so it is held however the copy was
    made and whether or not the session it came from still exists."""
    store.set_meta(MARK_META + key, "1")
    return f"{_MARK}{key}]\n{prompt}"


def _carries_mark(store: work_store.Store, home: Path, session_id: str) -> tuple[bool, bool]:
    """(the session's history opens with a recorded card line, there was a first user message to read)."""
    path = Path(home) / "state.db"
    if not path.is_file():
        return False, False
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'messages'").fetchone():
            return False, False
        row = db.execute("SELECT content FROM messages WHERE session_id = ? AND role = 'user' ORDER BY id LIMIT 1",
                         (session_id,)).fetchone()
    finally:
        db.close()
    if row is None:
        return False, False
    first = str(row[0] or "").split("\n", 1)[0]
    if not (first.startswith(_MARK) and first.endswith("]")):
        return False, True
    return store.get_meta(MARK_META + first[len(_MARK):-1], "") == "1", True


def bind(store: work_store.Store, home: Path, session_id: str) -> None:
    """Marks ``session_id`` a card workstream. Called before its first prompt
    is submitted; raises if it cannot be recorded, which ends the launch."""
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("a card workstream needs its stored session id")
    store.set_meta(META + session_id, "1")
    with _lock:
        _known[(str(home), session_id)] = True


def is_card(home: Optional[Path], session_id: Any) -> bool:
    """Whether this session is a card workstream of ``home``, itself or through
    an earlier id: Hermes moves a session to a new id when it compacts or
    branches it, and saves the new row with its parent's id before the switch,
    so the hold follows ``parent_session_id`` and is then kept under the new id
    too. Raises when the chain cannot be read (the hook then blocks the call)."""
    if home is None or not isinstance(session_id, str) or not session_id:
        return False
    key = (str(home), session_id)
    with _lock:
        if key in _known:
            return _known[key]
    store = work_store.Store(home)
    if store.get_meta(META + session_id, "") == "1":
        _remember(key, True)
        return True
    if not store.meta_keys(META):
        return False  # no card workstream was ever started here: nothing to follow
    found, read = _carries_mark(store, home, session_id)
    settled = False
    for ancestor, known_row in () if found else _ancestors(home, session_id):
        settled = settled or known_row
        # An earlier id is a card by record, or by the line its history opens with (a branch that
        # compacted before it was ever recorded).
        if ancestor and (store.get_meta(META + ancestor, "") == "1" or _carries_mark(store, home, ancestor)[0]):
            found = True
            break
    if found:
        bind(store, home, session_id)  # kept under the new id: the chain need not be walked again
        return True
    if settled and read:
        _remember(key, False)  # its row and first message are there and neither says card: it never will
    return False


def _remember(key: tuple[str, str], card: bool) -> None:
    with _lock:
        if len(_known) >= _KNOWN_MAX:
            for stale in [k for k, held in _known.items() if not held]:
                del _known[stale]
        _known[key] = card


def _ancestors(home: Path, session_id: str):
    """(parent id or "", whether the session's own row was found) up the chain."""
    path = Path(home) / "state.db"
    if not path.is_file():
        return
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
    try:
        if "parent_session_id" not in {row[1] for row in db.execute("PRAGMA table_info(sessions)")}:
            return
        current, seen, first = session_id, {session_id}, True
        while len(seen) <= _MAX_CHAIN:
            row = db.execute("SELECT parent_session_id FROM sessions WHERE id = ?", (current,)).fetchone()
            if row is None:
                return
            parent = str(row[0] or "")
            yield parent, first
            first = False
            if not parent or parent in seen:
                return
            seen.add(parent)
            current = parent
    finally:
        db.close()


def tool_block(home: Optional[Path], session_id: Any, tool_name: Any) -> Optional[dict]:
    """The block for any tool but clarify in a card workstream, else None."""
    if tool_name == "clarify" or not is_card(home, session_id):
        return None
    return {"action": "block", "message": BLOCK}
