"""A question Hermes waits on outlives the process that asked it (clarify_journal)."""
import json
import os
import signal
import sqlite3
import subprocess
import sys
import textwrap
import time

import pytest

from test_turn_end_pushes import ROOT, _load
from test_work import BOT_CHAT, OTHER_CHAT, batched, hermes, home, on, store_mod, work  # noqa: F401

coord = work.work_coord
loop = sys.modules.get("conduit_push.clarify_loop") or _load("conduit_push.clarify_loop", ROOT / "clarify_loop.py")
journal = sys.modules.get("conduit_push.clarify_journal") or _load("conduit_push.clarify_journal",
                                                                   ROOT / "clarify_journal.py")
ASK = {"questions": [{"question": "Which branch should I ship?", "choices": ["main", "release (Recommended)"]}]}
DEAD = "999999:1.000"


@pytest.fixture
def chat(on, home, monkeypatch):
    monkeypatch.setattr(work, "_pinned_home", home)
    monkeypatch.setattr(work, "WAKE_BATCH_S", 60)
    monkeypatch.setattr(work, "_bot_chat_of", lambda home: BOT_CHAT)
    monkeypatch.setattr(work, "_is_shutting_down", lambda: False)
    monkeypatch.setattr(loop, "_card_asks_instead", lambda session: True)
    monkeypatch.setattr(coord, "_chat_gone", lambda home, chat: False)
    monkeypatch.setattr(journal, "RELAY_PAUSE_S", 0)
    monkeypatch.setattr(loop.client, "load_state", lambda: None)  # unpaired: Hermes' own prompt only
    monkeypatch.setattr(loop.client, "poll_decision", lambda rid: {"status": "unknown"})
    monkeypatch.setattr(loop.client, "cancel_decision", lambda rid: True)
    monkeypatch.setattr(loop.client, "paired_devices", lambda: [(None, {})])
    monkeypatch.setattr(journal, "_relay_away_since", {})
    return on


def ask(next_call, session_id=OTHER_CHAT, args=ASK, call="call_1"):
    return loop.middleware(tool_name="clarify", session_id=session_id, args=args, tool_call_id=call,
                           next_call=next_call)


def answered(text="main", question="Which branch should I ship?"):
    return json.dumps({"responses": [{"question": question, "status": "answered", "user_response": text}],
                       "outcome": "submitted"})


def left(store, **update):
    """The row a process that died while it asked leaves."""
    journal.asked(OTHER_CHAT, loop.normalize_clarify_questions(ASK), request_id="conduit-push-1", tool_call_id="call_1")
    with sqlite3.connect(store.path) as con:
        con.execute("UPDATE live_questions SET host = ?", (DEAD,))
        for key, value in update.items():
            con.execute(f"UPDATE live_questions SET {key} = ?", (value,))
    return store.questions()[0]


def saved_message(home, call="call_1", at=None):
    with sqlite3.connect(home / "state.db") as con:
        con.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, "
                    "content TEXT, tool_call_id TEXT, timestamp REAL)")
        con.execute("INSERT INTO messages (session_id, role, content, tool_call_id, timestamp) "
                    "VALUES ('later', 'tool', '{}', ?, ?)", (call, at or time.time()))


def test_it_is_written_before_it_is_shown_and_its_answer_before_the_turn_has_it(chat):
    seen = []

    def prompt(args):
        seen.extend(chat.questions())
        return answered()

    assert json.loads(ask(prompt))["responses"][0]["user_response"] == "main"
    assert seen[0]["session_id"] == OTHER_CHAT and seen[0]["batch"][0]["question"] == "Which branch should I ship?"
    assert list(chat.questions()[0]["answers"].values()) == ["main"]
    journal.saved(OTHER_CHAT)  # the turn went on
    assert chat.questions() == [] and coord.open_questions(chat) == []


def test_a_question_nobody_answered_is_dropped_but_not_by_a_restart(chat, monkeypatch):
    nothing = json.dumps({"responses": [{"status": "unanswered", "user_response": None}], "outcome": "cancelled"})
    ask(lambda args: nothing)
    assert chat.questions() == []
    with pytest.raises(RuntimeError):
        ask(lambda args: (_ for _ in ()).throw(RuntimeError("no prompt")))
    assert chat.questions() == []
    monkeypatch.setattr(work, "_is_shutting_down", lambda: True)
    ask(lambda args: nothing)  # Hermes cancels what waits on its way out
    assert len(chat.questions()) == 1


def test_a_question_whose_process_went_goes_on_the_list_once(chat, home):
    left(chat)
    journal.recover(home)
    journal.recover(home)
    rows = coord.open_questions(chat)
    assert [(row["text"], row["chat"], row["source"]) for row in rows] == [
        ("Which branch should I ship?", OTHER_CHAT, "clarify")]
    assert coord.question_card(rows[0])["choices"] == ["main", "release (Recommended)"]
    assert chat.questions() == []
    assert work.app_act(home, rows[0]["id"], "answer", {"choice": "main"})["ok"]
    assert "main" in batched()[0]


def test_a_live_processs_question_is_left_alone(chat, home):
    journal.asked(OTHER_CHAT, loop.normalize_clarify_questions(ASK))
    journal.recover(home)
    assert len(chat.questions()) == 1 and coord.open_questions(chat) == []
    with sqlite3.connect(chat.path) as con:
        con.execute("UPDATE live_questions SET host = ?", (f"{os.getppid()}:{time.time()}",))
    journal.recover(home)  # another Hermes process, still up
    assert len(chat.questions()) == 1 and coord.open_questions(chat) == []


def test_an_answer_the_chat_never_saved_is_sent_to_it_once(chat, home):
    row = left(chat)
    chat.question_answered(row["id"], {row["batch"][0]["qid"]: "release"}, row["batch"])
    journal.recover(home)
    journal.recover(home)
    lines = batched()
    assert len(lines) == 1 and "release (Recommended)" in lines[0]
    assert coord.open_questions(chat) == [] and chat.questions() == []


def test_an_answer_the_chat_saved_is_not_sent_again(chat, home):
    row = left(chat)
    chat.question_answered(row["id"], {row["batch"][0]["qid"]: "main"}, row["batch"])
    saved_message(home)
    journal.recover(home)
    assert not batched() and chat.questions() == []


def test_a_reused_tool_call_id_from_before_the_question_is_not_its_answer(chat, home):
    row = left(chat)
    chat.question_answered(row["id"], {row["batch"][0]["qid"]: "main"}, row["batch"])
    saved_message(home, at=time.time() - 3600)
    journal.recover(home)
    assert len(batched()) == 1


def test_an_old_undelivered_answer_is_not_acted_on(chat, home):
    row = left(chat, created_at=time.time() - 2 * 86400)
    chat.question_answered(row["id"], {row["batch"][0]["qid"]: "main"}, row["batch"])
    journal.recover(home)
    assert not batched() and chat.questions() == []


def test_an_answer_tapped_on_the_phone_after_the_crash_counts(chat, home, monkeypatch):
    row = left(chat)
    tries = []

    def poll(request_id):
        tries.append(request_id)
        if len(tries) == 1:
            raise OSError("relay away")
        return {"status": "answered", "answers": {row["batch"][0]["qid"]: "main"}}

    monkeypatch.setattr(loop.client, "poll_decision", poll)
    journal.recover(home)
    lines = batched()
    assert tries == ["conduit-push-1"] * 2 and len(lines) == 1 and "main" in lines[0]


def test_an_answer_not_sealed_by_the_phone_never_counts(chat, home, monkeypatch):
    left(chat)
    monkeypatch.setattr(loop.client, "poll_decision", lambda rid: {"status": "rejected", "answers": {}})
    journal.recover(home)
    assert not batched() and len(coord.open_questions(chat)) == 1


def test_asked_again_in_its_chat_the_kept_one_stands_aside(chat, home):
    left(chat)
    journal.recover(home)
    assert len(coord.open_questions(chat)) == 1
    ask(lambda args: answered(), session_id="another")  # another chat's question is its own
    assert len(coord.open_questions(chat)) == 1
    ask(lambda args: answered())
    assert coord.open_questions(chat) == []


def test_a_failed_recovery_leaves_it_for_the_next_try(chat, home, monkeypatch):
    left(chat)
    with monkeypatch.context() as patch:
        patch.setattr(loop, "keep_questions", lambda *a: (_ for _ in ()).throw(OSError("disk")))
        journal.recover(home)
    assert coord.open_questions(chat) == [] and len(chat.questions()) == 1
    journal.recover(home)
    assert len(coord.open_questions(chat)) == 1


TWO = {"questions": [{"question": "Which branch should I ship?", "choices": ["main", "release"]},
                     {"question": "Who gets the report email?", "choices": ["Ana", "Bo"]}]}


def half():
    return json.dumps({"responses": [{"status": "answered", "user_response": "main"},
                                     {"status": "unanswered", "user_response": None}], "outcome": "cancelled"})


def all_lost(store):
    with sqlite3.connect(store.path) as con:
        con.execute("UPDATE live_questions SET host = ?", (DEAD,))


def test_a_batch_a_restart_cut_off_half_answered_keeps_the_rest(chat, home, monkeypatch):
    monkeypatch.setattr(work, "_is_shutting_down", lambda: True)
    ask(lambda args: half(), args=TWO)
    saved_message(home)
    journal.saved(OTHER_CHAT)
    all_lost(chat)
    journal.recover(home)
    assert [row["text"] for row in coord.open_questions(chat)] == ["Who gets the report email?"]
    assert not batched()  # the chat saved the one it got


def test_a_batch_the_user_half_answered_is_not_asked_again(chat, home):
    ask(lambda args: half(), args=TWO)
    all_lost(chat)
    journal.recover(home)
    assert coord.open_questions(chat) == [] and len(batched()) == 1


def test_asked_again_and_not_answered_the_kept_one_stays(chat, home):
    left(chat)
    journal.recover(home)
    with pytest.raises(RuntimeError):
        ask(lambda args: (_ for _ in ()).throw(RuntimeError("no prompt")))
    assert len(coord.open_questions(chat)) == 1


def test_one_its_chat_already_asks_again_is_not_kept_beside_it(chat, home):
    left(chat)
    seen = []

    def prompt(args):
        journal.recover(home)
        seen.append(coord.open_questions(chat))
        return answered()

    ask(prompt, call="call_2")
    assert seen == [[]]


def test_while_its_chat_asks_again_the_kept_one_is_not_shown_too(chat, home):
    left(chat)
    journal.recover(home)
    seen = []

    def prompt(args):
        seen.append(journal.asked_again(home, coord.open_questions(chat)))
        return json.dumps({"responses": [{"status": "unanswered"}], "outcome": "cancelled"})

    ask(prompt, call="call_2")
    assert seen == [[]]
    assert len(journal.asked_again(home, coord.open_questions(chat))) == 1


def test_the_chats_new_wait_outlives_the_old_ones_recovery(chat, home):
    store = loop.calls._store(home)
    store.note_waiting(OTHER_CHAT, "question", request_id="conduit-push-2", questions=loop.normalize_clarify_questions(ASK))
    left(chat)
    journal.recover(home)
    assert len(store.waiting_list()) == 1


def test_messages_that_cannot_be_read_send_no_answer_twice(chat, home):
    row = left(chat)
    chat.question_answered(row["id"], {row["batch"][0]["qid"]: "main"}, row["batch"])
    saved_message(home)
    with sqlite3.connect(home / "state.db", isolation_level=None) as con:
        con.execute("PRAGMA locking_mode=EXCLUSIVE")
        con.execute("BEGIN EXCLUSIVE")
        journal.recover(home)
        con.execute("ROLLBACK")
    con.close()
    assert not batched() and len(chat.questions()) == 1
    journal.recover(home)
    assert not batched() and chat.questions() == []


def test_with_the_relay_away_it_waits_a_while_for_the_phones_answer(chat, home, monkeypatch):
    left(chat)

    def away(request_id):
        raise OSError("relay away")

    monkeypatch.setattr(loop.client, "poll_decision", away)
    journal.recover(home)
    assert len(chat.questions()) == 1 and coord.open_questions(chat) == []
    monkeypatch.setattr(journal, "RELAY_WAIT_S", 0)
    journal.recover(home)
    assert chat.questions() == [] and len(coord.open_questions(chat)) == 1


def test_a_clock_that_is_set_does_not_lose_a_live_question(chat, home, monkeypatch):
    import psutil

    journal.asked(OTHER_CHAT, loop.normalize_clarify_questions(ASK))
    real = psutil.Process.create_time
    monkeypatch.setattr(psutil.Process, "create_time", lambda self: real(self) + 2)
    journal.recover(home)
    assert len(chat.questions()) == 1 and coord.open_questions(chat) == []


def test_a_recovered_answer_says_it_is_late(chat, home):
    row = left(chat)
    chat.question_answered(row["id"], {row["batch"][0]["qid"]: "main"}, row["batch"])
    journal.recover(home)
    assert "if you already acted" in batched()[0]


def test_a_long_choices_ending_is_never_cut_from_the_answer(chat, home):
    same = "Merge PR 3051 into main once every required check is green and "
    batch = loop.normalize_clarify_questions({"questions": [
        {"question": "How should I ship it?", "choices": [same + "then deploy", same + "do NOT deploy"]}]})
    journal.asked(OTHER_CHAT, batch, tool_call_id="call_1")
    all_lost(chat)
    row = chat.questions()[0]
    chat.question_answered(row["id"], {batch[0]["qid"]: same + "do NOT deploy"}, batch)
    journal.recover(home)
    line = batched()[0]
    assert "do NOT deploy" in line and "not an approval" in line


def test_a_workers_long_question_is_refused_not_cut(on, home, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    out = work._headless_propose({"text": "word " * 400, "choices": ["a", "b"]}, home)
    assert out["error"] == "too_long"


def test_a_broken_registry_never_stops_the_question(chat, monkeypatch):
    monkeypatch.setattr(store_mod.Store, "question_add", lambda *a, **k: (_ for _ in ()).throw(sqlite3.Error("full")))
    assert json.loads(ask(lambda args: answered()))["outcome"] == "submitted"


def test_a_question_survives_its_process_being_killed(chat, home, tmp_path):
    script = tmp_path / "asker.py"
    script.write_text(textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {str(ROOT / "tests")!r})
        import conftest
        import test_clarify_journal as t
        from pathlib import Path
        home = Path({str(home)!r})
        t.work._pinned_home = home
        t.work._home = lambda: home
        t.work._bot_chat_of = lambda home: t.BOT_CHAT
        t.loop._card_asks_instead = lambda session: True
        t.loop.client.load_state = lambda: None
        def prompt(args):
            print("shown", flush=True)
            time.sleep(60)
        t.ask(prompt)
    """))
    process = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True)
    try:
        assert process.stdout.readline().strip() == "shown"
        journal.recover(home)
        assert coord.open_questions(chat) == []  # it still waits there
    finally:
        process.send_signal(signal.SIGKILL)
        process.wait(10)
    journal.recover(home)
    assert [row["text"] for row in coord.open_questions(chat)] == ["Which branch should I ship?"]
