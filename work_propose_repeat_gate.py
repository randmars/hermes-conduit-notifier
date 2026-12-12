"""work_tool headless work_propose repeat gate (G82).

Tracked caller path that live work_tool.py should use for the history filter
before ask_repeat.repeat_of. Standing decisions and prior answers suppress a
duplicate ask only: never approval or execution authority. Distinct item scope
or amount is not a repeat.

Live wiring (deploy time only): in _headless_propose, replace::

    history = [row for row in store.proposals_answered(since=since, limit=1000)
               if row.get("source_id") == task]
    again = ask_repeat.repeat_of(text, choices, history)

with::

    from work_propose_repeat_gate import check_repeat
    again = check_repeat(text, choices, store.proposals_answered(since=since, limit=1000))

Approval and execution paths are untouched. This module only de-dupes asks.
"""
from __future__ import annotations

import importlib.util
import time
from pathlib import Path
from typing import Any


def _load_ask_repeat():
    try:
        from . import ask_repeat as mod  # type: ignore
        return mod
    except Exception:
        pass
    path = Path(__file__).resolve().parent / "ask_repeat.py"
    spec = importlib.util.spec_from_file_location("g82_ask_repeat_gate", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


ask_repeat = _load_ask_repeat()


def answered_history_cross_card(
    answered_rows: list[dict],
    now: float | None = None,
    window: float | None = None,
) -> list[dict]:
    """Every answered proposal in the lookback, any card/chat. No source_id filter."""
    kw: dict[str, Any] = {}
    if now is not None:
        kw["now"] = now
    if window is not None:
        kw["window"] = window
    return ask_repeat.recent_answered(list(answered_rows or []), **kw)


def check_repeat(
    text: str,
    choices: list | None,
    answered_rows: list[dict],
    now: float | None = None,
    window: float | None = None,
):
    """Return repeat_of result for headless work_propose (cross-card 30d history).

    Returns (row, kind) when the ask repeats a prior answer, else None.
    Does not open cards, write state, approve, or execute anything.
    """
    history = answered_history_cross_card(answered_rows, now=now, window=window)
    win = window if window is not None else ask_repeat.REPEAT_WINDOW
    return ask_repeat.repeat_of(text, choices or [], history, now=now, window=win)


def check_repeat_from_store(text: str, choices: list | None, store, now: float | None = None):
    """Same gate using a store duck-type with proposals_answered(since=, limit=)."""
    stamp = float(now if now is not None else time.time())
    since = stamp - ask_repeat.REPEAT_WINDOW
    rows = list(store.proposals_answered(since=since, limit=1000) or [])
    return check_repeat(text, choices, rows, now=stamp)


def headless_propose_repeat_gate(
    text: str,
    choices: list,
    answered_rows: list[dict],
    task: str,
    now: float | None = None,
):
    """Mirrors live _headless_propose repeat block after G82.

    Pre-G82 filtered source_id == task. Post-G82 passes all answered rows in
    the 30d window. task is accepted for call-shape parity and ignored for
    history filtering (still available to callers for logging).
    """
    del task  # history is cross-card; task no longer filters
    again = check_repeat(text, choices, answered_rows, now=now)
    if again is not None:
        return {
            "ok": False,
            "error": "already_answered",
            "id": again[0]["id"],
            "note": ask_repeat.refusal(*again),
        }
    return None  # not a repeat; caller continues to propose
