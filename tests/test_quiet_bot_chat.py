"""The Bot Chat stays readable: an answer goes to whoever asked, not to a
Bot Chat that never asked it, and a run of routine work updates is one turn,
not a turn each. Nothing the user wrote is held, dropped or moved by this:
the plugin only ever queues its own updates."""
import threading

import pytest

from test_work import (BOT_CHAT, OTHER_CHAT, _chat_db, batched, call, home, hermes, on, start,  # noqa: F401
                       store_mod, submitted_to, work)

coord = work.work_coord
CARD_QUESTION = ("Op · t_21622baf: Stud still times out on the read-only CLI check. Can you be at Stud for one "
                 "attended check?")


class _Timer:
    """threading.Timer that never fires on its own: the test fires it."""
    made: list = []

    def __init__(self, delay, function, args=()):
        self.delay, self.function, self.args, self.kwargs = delay, function, args, {}
        self.daemon, self.cancelled = True, False
        _Timer.made.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True

    def fire(self):
        assert not self.cancelled
        self.function(*self.args, **self.kwargs)


@pytest.fixture
def timers(monkeypatch):
    _Timer.made = []
    monkeypatch.setattr(work.threading, "Timer", _Timer)
    monkeypatch.setattr(work, "_coordinator_busy", lambda home, coordinator: False)
    yield _Timer
    work.stop()


def _live(timers):
    return [timer for timer in timers.made if not timer.cancelled]


def _updates(hermes):
    return [sent["text"] for sent in submitted_to(hermes, BOT_CHAT)]


# (a) an answer goes to whoever asked ------------------------------------------------

@pytest.fixture
def bot_chat(monkeypatch):
    """The bot has a Bot Chat that an answer could be sent to."""
    monkeypatch.setattr(work, "WAKE_BATCH_S", 3600.0)
    monkeypatch.setattr(work, "_bot_chat_of", lambda home: BOT_CHAT)


def test_an_answer_to_a_cards_question_starts_no_bot_chat_turn(on, hermes, home, bot_chat):
    """The Needs-you bridge puts a card worker's question in the bot's store
    (source "kanban", the card as its id) and carries the answer back to
    the card itself. The Bot Chat never asked it: no update tells it to act."""
    made = on.proposal_add([], CARD_QUESTION, choices=["I can be at Stud for the check", "Not now"],
                           recommended="I can be at Stud for the check", source="kanban", source_id="t_21622baf")
    done = work.app_act(on.home, made, "answer", {"choice": "I can be at Stud for the check"})
    assert done["ok"] and done["status"] == "answered"
    assert batched() == [] and on.outbox_rows("", "line_answer") == []
    work.flush_wakes()
    assert _updates(hermes) == []
    kept = on.proposal(made)  # the record the bridge and needs-you-receipt read
    assert (kept["status"], kept["answer"], kept["source_id"]) == ("answered", "I can be at Stud for the check",
                                                                   "t_21622baf")


@pytest.mark.parametrize("action,body,status", [
    ("reply_text", {"text": "After lunch, around two."}, "answered"),
    ("dismiss", {}, "dismissed"),
])
def test_a_typed_or_dismissed_answer_to_a_cards_question_is_kept_without_a_turn(on, hermes, home, bot_chat, action, body, status):
    made = on.proposal_add([], CARD_QUESTION, choices=["Yes", "No"], source="kanban", source_id="t_21622baf")
    if "text" in body:
        body = {**body, "at": on.proposal(made)["created_at"]}
    done = work.app_act(on.home, made, action, body)
    assert done["ok"] and on.proposal(made)["status"] == status
    assert batched() == [] and on.outbox_rows("", "line_answer") == []


@pytest.mark.parametrize("source", ["plugin-missing", "attended", "kanban-overflow"])
def test_any_job_that_asked_reads_its_own_answer(on, hermes, home, bot_chat, source):
    made = on.proposal_add([], "Reopen Conduit on Stud now?", choices=["Yes, reopen it", "No"], source=source,
                           source_id="job:1")
    assert coord.asked_by_a_job(on.proposal(made))
    assert work.app_act(on.home, made, "answer", {"choice": "Yes, reopen it"})["ok"]
    assert batched() == []


def test_the_bot_chats_own_question_still_comes_back_to_it(on, hermes, home, monkeypatch):
    """What the Bot Chat asked itself (work_propose, a kept clarify) is its
    to act on, and a chat's own question goes to that chat, as before."""
    monkeypatch.setattr(work, "WAKE_BATCH_S", 3600.0)
    monkeypatch.setattr(work, "_bot_chat_of", lambda home: BOT_CHAT)
    mine = call("work_propose", {"text": "Move the export to v2?"})["id"]
    assert not coord.asked_by_a_job(on.proposal(mine))
    assert work.app_act(on.home, mine, "answer", {"choice": "Yes"})["ok"]
    line, = batched()
    assert line.startswith(f"- {mine}: the user picked «Yes»")
    assert on.outbox_rows("", "line_answer")[-1]["target"] == BOT_CHAT
    kept = on.proposal_add([], "Which region?", choices=["EU", "US"], source="clarify", source_id="c1")
    assert work.app_act(on.home, kept, "answer", {"choice": "EU"})["ok"]
    assert len(batched()) == 2
    # A question another of the bot's chats asked goes to that chat, whatever put it in.
    assert not coord.asked_by_a_job({"chat": OTHER_CHAT, "source": "clarify"})
    assert not coord.asked_by_a_job({"chat": OTHER_CHAT, "source": "kanban"})


# (b) a run of routine updates is one turn ---------------------------------------------

def test_routine_updates_that_follow_one_another_go_as_one_turn(on, hermes, home, timers):
    work._queue_wake(on.home, BOT_CHAT, "- W1 reported: step one done")
    first, = _live(timers)
    assert first.delay == work.WAKE_BATCH_S
    first.fire()
    assert len(_updates(hermes)) == 1  # the first in a while goes at once
    for line in ("- W1 reported: step two done", "- W2 reported: tests pass", "- W1 reported: step three done"):
        work._queue_wake(on.home, BOT_CHAT, line)
    batch, = [timer for timer in _live(timers) if timer is not first]
    batch.fire()
    assert len(_updates(hermes)) == 1  # too soon after the last: they wait together
    paced, = [timer for timer in _live(timers) if timer not in (first, batch)]
    assert 0 < paced.delay <= work.WAKE_PACE_S
    work._wake_sent_at[(str(on.home), BOT_CHAT)] -= work.WAKE_PACE_S  # the pace has passed
    paced.fire()
    sent = _updates(hermes)
    assert len(sent) == 2
    assert [sent[1].index(line) for line in ("step two", "tests pass", "step three")] == sorted(
        sent[1].index(line) for line in ("step two", "tests pass", "step three"))  # every line, in the order reported
    assert on.outbox_pending() == []  # none left behind


def test_an_ask_an_answer_or_a_wait_is_never_held_back_and_takes_the_waiting_lines(on, hermes, home, timers):
    work._queue_wake(on.home, BOT_CHAT, "- W1 reported: step one done")
    _live(timers)[0].fire()
    work._queue_wake(on.home, BOT_CHAT, "- W1 reported: step two done")
    _live(timers)[-1].fire()  # held for pace
    waiting = _live(timers)[-1]
    assert waiting.delay > work.WAKE_BATCH_S and len(_updates(hermes)) == 1
    answer = "- P1: the user picked «Yes» just now. You asked: «Move the export to v2?»"
    work._queue_wake(on.home, BOT_CHAT, answer, kind="answer")
    assert waiting.cancelled
    soon = _live(timers)[-1]
    assert soon.delay == work.WAKE_BATCH_S
    soon.fire()
    sent = _updates(hermes)
    assert len(sent) == 2 and answer in sent[1] and "step two done" in sent[1]
    # An ask from another bot, a note from one, and a line the Bot Chat waits on go at once too.
    for kind, line in (("ask", "- A1 Nahida asks: the weather"), ("tell", "- Nahida says: deploy is done")):
        work._queue_wake(on.home, BOT_CHAT, line, kind=kind)
        timer = _live(timers)[-1]
        assert timer.delay == work.WAKE_BATCH_S
        timer.fire()
        assert line in _updates(hermes)[-1]
    wait = "- W1 “Login bug” is waiting on the user (a question)."
    work._note_wait_line(BOT_CHAT, wait)
    work._queue_wake(on.home, BOT_CHAT, wait)
    _live(timers)[-1].fire()
    assert wait in _updates(hermes)[-1]


def test_a_lone_update_after_a_quiet_while_is_not_delayed(on, hermes, home, timers):
    work._queue_wake(on.home, BOT_CHAT, "- W1 reported: step one done")
    _live(timers)[0].fire()
    work._wake_sent_at[(str(on.home), BOT_CHAT)] -= work.WAKE_PACE_S + 1
    work._queue_wake(on.home, BOT_CHAT, "- W1 reported: all done")
    _live(timers)[-1].fire()
    assert len(_updates(hermes)) == 2


# (c) nothing the user wrote is touched -------------------------------------------------

def test_what_the_user_wrote_is_never_held_dropped_or_moved(on, hermes, home, timers):
    """The plugin holds back only lines of its own. The user's messages go
    to Hermes by Hermes' own path: the chat's saved rows are as they were
    after an update waited and was sent, and in the same order."""
    _chat_db(home, [(BOT_CHAT, "user", "First thing I typed", None),
                    (BOT_CHAT, "assistant", "On it.", None),
                    (BOT_CHAT, "user", "Second thing I typed", None)])
    import sqlite3

    def rows():
        with sqlite3.connect(home / "state.db") as con:
            return con.execute("SELECT id, role, content FROM messages ORDER BY id").fetchall()

    before = rows()
    work._queue_wake(on.home, BOT_CHAT, "- W1 reported: step one done")
    _live(timers)[0].fire()
    work._queue_wake(on.home, BOT_CHAT, "- W1 reported: step two done")
    _live(timers)[-1].fire()
    work._wake_sent_at[(str(on.home), BOT_CHAT)] -= work.WAKE_PACE_S
    _live(timers)[-1].fire()
    assert rows() == before
    assert all(text.startswith("Work update from ") for text in _updates(hermes))
    assert not any("thing I typed" in text for text in _updates(hermes))
