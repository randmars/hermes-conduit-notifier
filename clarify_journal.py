"""A question Hermes is waiting on, kept so a crash or a restart can't lose it.

A clarify lives in the memory of the process that asked it. When that process
went (a crash, a restart, a chat's helper shut down), the question left the
user's Needs you list unanswered, or the answer they had just given was gone
before the chat saved it. So each question is written to the bot's registry
before it is shown, and its answer before it is handed to the turn:

- ``asked`` writes it, ``ended`` drops it once the turn has gone on, or keeps
  its answer until the chat's saved messages hold it (``saved``).
- ``recover`` finds the ones whose process is gone. An unanswered one goes on
  the Needs you list as a kept question (as one that ran out does), and an
  answered one's answer is sent to the chat, which Hermes opens for it.

A workstream's question isn't kept: recovery runs its turn again, which asks
again. Nothing here ever raises: a question must be asked whatever happens.
"""

from __future__ import annotations

import contextvars
import json
import logging
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("hermes.plugins.conduit_push")

# A kept question's source: asked again in its chat, it's withdrawn for the new one.
SOURCE = "clarify"
RELAY_TRIES = 3
# An answer no process delivered is sent to its chat for this long.
ANSWER_KEEP_S = 24 * 3600.0
RELAY_PAUSE_S = 2.0

_recovering: set[str] = set()
_recovering_lock = threading.Lock()


def _store(session_id: str = "", home: Any = None) -> Any:
    """(work_tool, home, store) where questions are kept, else None: no Hermes
    home, the bot's work tools are off, or a workstream's session."""
    from . import work_store, work_tool

    home = home or work_tool._home()
    if home is None or work_tool.policy(home) == "off":
        return None
    if session_id and work_tool._workstream(session_id, home)[1] is not None:
        return None
    return work_tool, Path(home), work_store.Store(home)


def _chat(work_tool: Any, home: Path, session_id: str) -> str:
    # The Bot Chat's own questions are stored with no chat, as its work_propose stores them.
    return "" if session_id == work_tool._bot_chat_of(home) else session_id


def asked(session_id: str, batch: list[dict[str, Any]], *, request_id: str = "", tool_call_id: Any = "") -> str:
    """Keeps a question about to be shown; its id, or "" when it isn't kept."""
    try:
        from . import clarify_loop, work_coord

        if not session_id or not batch or not clarify_loop._card_asks_instead(session_id):
            return ""
        found = _store(session_id)
        if found is None:
            return ""
        work_tool, home, store = found
        item = f"q-{uuid.uuid4().hex[:16]}"
        store.question_add(item, session_id=session_id, request_id=request_id,
                           tool_call_id=tool_call_id if isinstance(tool_call_id, str) else "", batch=batch)
    except Exception:  # noqa: BLE001
        logger.warning("conduit_push: couldn't keep a question before asking it", exc_info=True)
        return ""
    try:
        # A turn a restart cut off asks its question again: the one kept from
        # before stands aside for the card now on screen.
        chat = _chat(work_tool, home, session_id)
        again = [row["id"] for row in store.proposals_open()
                 if row.get("source") == SOURCE and (row.get("chat") or "") == chat
                 and str(row.get("source_id") or "").startswith("q-")
                 and any(work_coord._same_words(row["text"], entry["question"]) for entry in batch)]
        if again:
            store.proposals_withdraw(again)
    except Exception:  # noqa: BLE001
        logger.debug("conduit_push: couldn't look for the same question kept before", exc_info=True)
    return item


def ended(item: str, result: Any = None) -> None:
    """The question ``item`` got ``result`` (None: the call failed). Its answer
    is kept until the chat's saved messages hold it; one with no answer is
    dropped, unless Hermes is on its way out: then nobody turned it down."""
    if not item:
        return
    try:
        found = _store()
        if found is None:
            return
        work_tool, home, store = found
        row = store.question(item)
        if row is None:
            return
        answers = _answers(result, row["batch"])
        if answers:
            store.question_answered(item, answers)
        elif not work_tool._is_shutting_down():
            store.question_drop(item)
    except Exception:  # noqa: BLE001
        logger.warning("conduit_push: couldn't keep a question's answer", exc_info=True)


def saved(session_id: str) -> None:
    """A turn of ``session_id`` ended: it had the answers it was given, unless
    Hermes stopped it on its way out before they were saved."""
    try:
        from . import work_store, work_tool

        home = work_tool._home()
        if home is None or not work_store.exists(home):
            return
        store = work_store.Store(home)
        stopping = work_tool._is_shutting_down()
        for row in store.questions(session_id=session_id):
            if row["answers"] and (not stopping or _in_messages(home, row)):
                store.question_drop(row["id"])
    except Exception:  # noqa: BLE001
        logger.debug("conduit_push: couldn't settle a question's answer", exc_info=True)


def _answers(result: Any, batch: list[dict[str, Any]]) -> dict[str, str]:
    """{qid: answer} out of a clarify result; {} when nothing was answered."""
    try:
        parsed = json.loads(result) if isinstance(result, str) else None
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    rows = parsed.get("responses")
    if not isinstance(rows, list):
        if parsed.get("error") or parsed.get("outcome") not in (None, "submitted"):
            return {}
        rows = [{"status": "answered", "user_response": parsed.get("user_response")}]
    if len(rows) != len(batch):
        return {}
    out = {}
    for entry, row in zip(batch, rows):
        if isinstance(row, dict) and row.get("status") == "answered":
            text = _words(row.get("user_response"))
            if text:
                out[entry["qid"]] = text
    return out


def _words(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(str(part) for part in value if str(part).strip())
    return str(value).strip() if value not in (None, False) else ""


def _in_messages(home: Path, row: dict) -> bool:
    """Whether the chat's saved messages hold the question's result."""
    path = Path(home) / "state.db"
    if not row["tool_call_id"] or not path.exists():
        return False
    try:
        db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1.0)
        try:
            # Whatever chat it's in now: a long turn's compaction gives the chat a new session.
            return db.execute("SELECT 1 FROM messages WHERE tool_call_id = ? AND role = 'tool' AND timestamp >= ? LIMIT 1",
                              (row["tool_call_id"], row["created_at"] - 5.0)).fetchone() is not None
        finally:
            db.close()
    except sqlite3.Error:
        return False


# Recovery -------------------------------------------------------------------------

def recover_soon(home: Any) -> None:
    """``recover``, on a thread of its own, when a question there lost its process."""
    try:
        if _lost(home):
            threading.Thread(target=contextvars.copy_context().run, args=(recover, home),
                             name="conduit-question-recovery", daemon=True).start()
    except Exception:  # noqa: BLE001
        logger.debug("conduit_push: couldn't look for lost questions", exc_info=True)


def _lost(home: Any) -> list[dict]:
    from . import work_store, work_tool

    if home is None or not work_store.exists(home):
        return []
    own = work_store.host_stamp()
    return [row for row in work_store.Store(home).questions()
            if row["host"] != own and not work_tool._hosted_elsewhere(row["host"])]


def recover(home: Any) -> None:
    key = str(home)
    with _recovering_lock:
        if key in _recovering:
            return
        _recovering.add(key)
    try:
        for row in _lost(home):
            try:
                _recover_one(home, row)
            except Exception:  # noqa: BLE001 — the others still are
                logger.warning("conduit_push: couldn't recover question %s", row["id"], exc_info=True)
    except Exception:  # noqa: BLE001
        logger.warning("conduit_push: recovering questions failed", exc_info=True)
    finally:
        with _recovering_lock:
            _recovering.discard(key)


def _recover_one(home: Any, row: dict) -> None:
    found = _store(home=home)
    if found is None:
        return
    work_tool, home, store = found
    from . import work_store

    # One process recovers it; one that dies at it leaves it for the next.
    if not store.question_claim(row["id"], row["host"], work_store.host_stamp()):
        return
    try:
        if row["answers"] and (not row["tool_call_id"] or time.time() - row["created_at"] > ANSWER_KEEP_S
                               or _in_messages(home, row)):
            store.question_drop(row["id"])  # the chat has it, or it's too old to act on unasked
            return
        answers = dict(row["answers"])
        if not answers:
            answers = _late_answers(home, row)
            if answers:
                store.question_answered(row["id"], answers)
        _keep(work_tool, home, store, row, answers)
        store.question_drop(row["id"])
    except BaseException:
        store.question_claim(row["id"], work_store.host_stamp(), row["host"])
        raise


def _late_answers(home: Path, row: dict) -> dict[str, str]:
    """What the user answered after the question's process went: on the phone's
    card (the relay holds it), or on a call. The card is released, so a later
    tap is told it didn't count rather than lost."""
    from . import calls, clarify_loop, client

    request_id = row["request_id"]
    taken: dict[str, Any] = {}
    if request_id:
        taken = calls.taken_answers(request_id) or {}
        for attempt in range(0 if taken else RELAY_TRIES):
            try:
                status = client.poll_decision(request_id)
            except Exception:  # noqa: BLE001
                if attempt + 1 < RELAY_TRIES:
                    time.sleep(RELAY_PAUSE_S)
                continue
            if isinstance(status, dict) and status.get("status") in ("answered", "pending"):
                many = status.get("answers")
                taken = many if isinstance(many, dict) else (
                    {row["batch"][0]["qid"]: status["answer"]} if status.get("answer") else {})
            break
        client.cancel_decision(request_id)
        calls._store(home).forget_waiting(row["session_id"], "question")
        calls.cancel_alerts(row["session_id"], "question")
    out = {}
    for entry in row["batch"]:
        if entry["qid"] in taken:
            text = _words(clarify_loop._full_choice_answer(taken[entry["qid"]], entry["choices"],
                                                           entry["multi_select"]))
            if text:
                out[entry["qid"]] = text
    return out


def _keep(work_tool: Any, home: Path, store: Any, row: dict, answers: dict[str, str]) -> None:
    from . import clarify_loop, work_coord

    chat = _chat(work_tool, home, row["session_id"])
    unanswered = [entry for entry in row["batch"] if entry["qid"] not in answers]
    if unanswered:
        clarify_loop.keep_questions(store, chat, unanswered, row["id"])
    coordinator = chat or work_tool._bot_chat_of(home)
    for entry in row["batch"]:
        if entry["qid"] not in answers:
            continue
        # Kept as the question it was and answered as a tap on it is: the
        # answer and its line for the chat are one write.
        source_id = f"{row['id']}:{entry['qid']}"
        said = answers[entry["qid"]]
        made = store.proposal_from(SOURCE, source_id)
        if made is None:
            choices = clarify_loop.kept_choices(entry)
            made = store.proposal_add([], work_coord._short(entry["question"], work_coord.PROPOSAL_CHARS),
                                      chat=chat, choices=choices, source=SOURCE, source_id=source_id)
        picked = next((choice for choice in _choices_of(store, made)
                       if _plain(choice) == _plain(said)), "")
        done = work_coord.answer_tapped(store, made, "answered", coordinator, picked or said[:work_coord.REPLY_TEXT_CHARS],
                                        as_text=not picked)
        if done.get("line"):
            work_tool._queue_wake(home, coordinator, done["line"], kind="answer", item=done.get("outbox") or "")


def _choices_of(store: Any, item: str) -> list[str]:
    from . import work_store

    return work_store.proposal_choices(store.proposal(item) or {})


def _plain(choice: str) -> str:
    return " ".join(choice.split()).casefold().removesuffix("(recommended)").strip()
