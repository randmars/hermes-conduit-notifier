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

import threading
from pathlib import Path
from typing import Any, Optional

from . import work_store

META = "card_session:"
BLOCK = ("This workstream only makes its one clarify call. Call no other tool; end your turn now with: Waiting.")
NO_ID = "Hermes gave no stored id before the first prompt, so the card workstream could not be held to its card"

_lock = threading.Lock()
_known: dict[tuple[str, str], bool] = {}
_KNOWN_MAX = 4096


def bind(store: work_store.Store, home: Path, session_id: str) -> None:
    """Marks ``session_id`` a card workstream. Called before its first prompt
    is submitted; raises if it cannot be recorded, which ends the launch."""
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("a card workstream needs its stored session id")
    store.set_meta(META + session_id, "1")
    with _lock:
        _known[(str(home), session_id)] = True


def is_card(home: Optional[Path], session_id: Any) -> bool:
    """Whether this session is a card workstream of ``home``. A session is
    bound before it runs, so one seen as not a card stays so and is asked of
    the store only once per process."""
    if home is None or not isinstance(session_id, str) or not session_id:
        return False
    key = (str(home), session_id)
    with _lock:
        if key in _known:
            return _known[key]
    found = work_store.Store(home).get_meta(META + session_id, "") == "1"
    with _lock:
        if len(_known) >= _KNOWN_MAX:
            for stale in [k for k, card in _known.items() if not card]:
                del _known[stale]
        _known[key] = found
    return found


def tool_block(home: Optional[Path], session_id: Any, tool_name: Any) -> Optional[dict]:
    """The block for any tool but clarify in a card workstream, else None."""
    if tool_name == "clarify" or not is_card(home, session_id):
        return None
    return {"action": "block", "message": BLOCK}
