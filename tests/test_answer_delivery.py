"""His answer reaches the bot even when the asking run has ended: an answer line whose chat is gone goes to the
bot's own Bot Chat, once; an old one is listed, never replayed or dropped."""
import time

import pytest

from test_work import BOT_CHAT, OTHER_CHAT, home, hermes, on, store_mod, work  # noqa: F401


@pytest.fixture
def woken(monkeypatch):
    sent = []
    monkeypatch.setattr(work, "_queue_wake", lambda home, target, line, **kw: sent.append((target, line, kw.get("kind"))))
    monkeypatch.setattr(work, "_PROCESS_STARTED", time.time() + 60)
    monkeypatch.setattr(work, "_bot_chat_of", lambda home: BOT_CHAT)
    return sent


def _row(store, target, text="He answered yes: pay IRS (made-up $100).", age=0.0):
    item = store.outbox_add("", "line_answer", target, text)
    if age:
        with store._db() as con:
            con.execute("UPDATE outbox SET created_at = ? WHERE id = ?", (time.time() - age, item))
    return next(r for r in store.outbox_pending() if r["id"] == item)


def test_an_answer_for_a_chat_that_ended_goes_to_the_bots_own_chat(on, home, woken, monkeypatch):
    monkeypatch.setattr(work.work_coord, "_chat_gone", lambda h, chat: chat == OTHER_CHAT)
    row = _row(on, OTHER_CHAT)
    work._replay_one(home, on, None, row, time.time() - work.REPLAY_MAX_S)
    assert woken == [(BOT_CHAT, row["text"], "answer")]


def test_an_answer_for_a_chat_that_is_still_there_goes_where_it_was_asked(on, home, woken, monkeypatch):
    monkeypatch.setattr(work.work_coord, "_chat_gone", lambda h, chat: False)
    row = _row(on, OTHER_CHAT)
    work._replay_one(home, on, None, row, time.time() - work.REPLAY_MAX_S)
    assert woken == [(OTHER_CHAT, row["text"], "answer")]


def test_an_old_answer_is_left_for_the_list_not_replayed_or_dropped(on, home, woken, monkeypatch):
    monkeypatch.setattr(work.work_coord, "_chat_gone", lambda h, chat: True)
    row = _row(on, OTHER_CHAT, age=work.REPLAY_MAX_S + 3600)
    work._replay_one(home, on, None, row, time.time() - work.REPLAY_MAX_S)
    assert woken == []
    assert [r["id"] for r in on.outbox_pending()] == [row["id"]]  # still there, not expired


def test_an_old_ordinary_line_still_expires(on, home, woken):
    item = on.outbox_add("", "line", OTHER_CHAT, "an update")
    with on._db() as con:
        con.execute("UPDATE outbox SET created_at = ? WHERE id = ?", (time.time() - work.REPLAY_MAX_S - 3600, item))
    row = next(r for r in on.outbox_pending() if r["id"] == item)
    work._replay_one(home, on, None, row, time.time() - work.REPLAY_MAX_S)
    assert woken == [] and on.outbox_pending() == []


def test_undelivered_answers_lists_old_and_new_answers_only(on):
    old = _row(on, OTHER_CHAT, age=work.REPLAY_MAX_S + 3600)
    new = _row(on, OTHER_CHAT)
    on.outbox_add("", "line", OTHER_CHAT, "an update")
    assert {r["id"] for r in on.undelivered_answers()} == {old["id"], new["id"]}
