"""Card workstreams (work_cards): held to clarify from before the first
prompt, given the starter's words alone, and not held back by Ask."""

import sys

import pytest

from test_work import (BOT_CHAT, broker_mod, call, home, hermes, on, plugin, start, store_mod,  # noqa: F401
                       work)

cards = sys.modules["conduit_push.work_cards"]
coord = sys.modules["conduit_push.work_coord"]

CARD = "20261031_work_1"
TEXT = 'Call clarify once with {"questions": [{"question": "[Hermes card 1a2b3c4d] stand-in", "choices": ["OK"]}]}'


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(cards, "_known", {})


def marked_text(hermes):
    return hermes.named("prompt.submit")[0][1]["text"]


def card(**extra):
    return start("Card 1a2b3c4d", TEXT, card=True, new=True, **extra)


def prompts(hermes):
    return [c[1]["text"] for c in hermes.named("prompt.submit")]


def test_a_card_workstream_gets_the_starters_words_and_nothing_else(on, hermes):
    call("work_note", {"text": "Rand never sends email himself"})
    assert card()["ok"]
    (mark, rest), = [text.split("\n", 1) for text in prompts(hermes)]
    assert mark.startswith("[card workstream ") and mark.endswith("]") and rest == TEXT  # no coordinator notes, no rules, no quoted user words
    assert start("Login bug", "Find out why the login page is slow.")["ok"]
    assert "Rand never sends email himself" in prompts(hermes)[-1]  # an ordinary one still gets its brief


def test_it_is_bound_before_its_first_prompt_goes_in(on, hermes, monkeypatch):
    seen = {}
    submit = hermes.prompt_submit

    def watched(params):
        seen["bound"] = cards.is_card(on.home if hasattr(on, "home") else work._home(), CARD)
        seen["stored"] = on.get_meta(cards.META + CARD, "")
        return submit(params)

    monkeypatch.setattr(hermes, "prompt_submit", watched)
    assert card()["ok"]
    assert seen == {"bound": True, "stored": "1"}


def test_every_tool_but_clarify_is_blocked_from_its_first_call(on, hermes):
    assert card()["ok"]
    for tool in ("terminal", "work_start", "send_message", "browser_exec", "execute_code", "patch"):
        block = plugin._pre_tool_call(session_id=CARD, tool_name=tool, args={}, turn_id="t1", tool_call_id="c1")
        assert block == {"action": "block", "message": cards.BLOCK}, tool
    assert cards.tool_block(work._home(), CARD, "clarify") is None


def test_another_process_holds_it_too(on, hermes):
    """The session may run in a different Hermes process from the one that started it."""
    assert card()["ok"]
    cards._known.clear()  # as a process that never saw the launch
    assert cards.tool_block(work._home(), CARD, "terminal") == {"action": "block", "message": cards.BLOCK}


def test_an_ordinary_workstream_and_other_chats_are_untouched(on, hermes):
    assert start()["ok"]
    assert cards.tool_block(work._home(), CARD, "terminal") is None
    assert cards.tool_block(work._home(), BOT_CHAT, "terminal") is None
    assert cards.tool_block(None, CARD, "terminal") is None
    assert cards.tool_block(work._home(), "", "terminal") is None


def test_a_launch_whose_id_is_not_known_before_the_prompt_is_ended_not_run(on, hermes, monkeypatch):
    create = hermes.session_create

    def nameless(params):
        made = create(params)
        made.pop("stored_session_id")
        return made

    monkeypatch.setattr(hermes, "session_create", nameless)
    monkeypatch.setattr(broker_mod.Broker, "_stored_id", lambda self, runtime: "")
    out = card()
    assert not out["ok"] and "no stored id before the first prompt" in out["note"]
    assert hermes.named("prompt.submit") == []  # nothing was ever submitted
    assert hermes.named("session.close") or hermes.named("session.interrupt")  # and the session was ended
    assert on.get("W1").status == "failed"


def test_a_launch_that_cannot_be_recorded_is_ended_not_run(on, hermes, monkeypatch):
    def broken(store, home, session_id):
        raise RuntimeError("meta store is read-only")

    monkeypatch.setattr(cards, "bind", broken)
    out = card()
    assert not out["ok"]
    assert hermes.named("prompt.submit") == []
    assert on.get("W1").status == "failed"


def test_ask_does_not_hold_a_card_back_but_still_holds_ordinary_work(on, hermes, monkeypatch):
    on.set_coordination("ask")
    monkeypatch.setattr(coord, "self_started", lambda home, session_id, store=None: True)
    assert start()["error"] == "ask_first"
    out = card()
    assert out["ok"], out
    assert prompts(hermes)[0].endswith(TEXT)


def test_card_must_be_exactly_true(on, hermes, monkeypatch):
    on.set_coordination("ask")
    monkeypatch.setattr(coord, "self_started", lambda home, session_id, store=None: True)
    for value in ("true", 1, "yes", None):
        assert start("Card x", TEXT, card=value, new=True)["error"] == "ask_first", value


def test_a_card_workstream_still_counts_against_the_running_limit(on, hermes):
    on.set_max_running(1) if hasattr(on, "set_max_running") else pytest.skip("no limit setter")
    assert card()["ok"]
    assert start("Card 2", TEXT, card=True, new=True)["error"] == "busy"


def test_a_card_workstream_never_gets_the_approval_bypass(on, hermes):
    on.set_workstream_approvals("off")
    assert card()["ok"]
    assert hermes.named("config.set") == []


def _sessions(home, *rows):
    import sqlite3

    home.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(home / "state.db")
    db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, parent_session_id TEXT)")
    db.executemany("INSERT OR REPLACE INTO sessions VALUES (?, ?)", rows)
    db.commit()
    db.close()


def test_the_hold_follows_a_session_hermes_moves_to_a_new_id(on, hermes):
    """Compaction and branching give the session a new id, saved with its parent."""
    assert card()["ok"]
    home = work._home()
    _sessions(home, (CARD, None), ("compacted_1", CARD), ("compacted_2", "compacted_1"))
    for successor in ("compacted_2", "compacted_1"):
        assert cards.tool_block(home, successor, "terminal") == {"action": "block", "message": cards.BLOCK}
        assert cards.tool_block(home, successor, "clarify") is None
    cards._known.clear()
    assert on.get_meta(cards.META + "compacted_2", "") == "1"  # kept under the new id


def test_unrelated_chains_stay_free_and_a_row_not_written_yet_is_asked_again(on, hermes):
    assert card()["ok"]
    home = work._home()
    _sessions(home, ("other", None), ("other_child", "other"))
    assert cards.tool_block(home, "other_child", "terminal") is None
    assert cards.tool_block(home, "late", "terminal") is None  # no row yet: not remembered
    _sessions(home, ("late", CARD))
    assert cards.tool_block(home, "late", "terminal") is not None


def test_a_chain_that_cannot_be_read_blocks_the_call(on, hermes):
    assert card()["ok"]
    home = work._home()
    (home / "state.db").write_bytes(b"this is not a database" * 100)
    with pytest.raises(Exception):
        cards.tool_block(home, "someone", "terminal")


def test_a_card_start_takes_no_folder_worktree_model_or_ask(on, hermes, tmp_path):
    for extra in ({"worktree": True}, {"cwd": str(tmp_path)}, {"model": "gpt-x"}, {"ask": "A1"}, {"reasoning_effort": "high"}):
        out = card(**extra)
        assert out["error"] == "card_options", (extra, out)
    assert on.list() == [] and hermes.named("session.create") == []  # nothing was allocated


def _messages(home, *rows):
    import sqlite3

    db = sqlite3.connect(home / "state.db")
    db.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT)")
    db.executemany("INSERT INTO messages (session_id, role, content) VALUES (?, ?, ?)", rows)
    db.commit()
    db.close()


def test_a_branch_is_held_even_when_the_session_it_came_from_is_gone(on, hermes):
    """A branch copies the history; removing the original detaches it (parent_session_id goes)."""
    assert card()["ok"]
    home, text = work._home(), marked_text(hermes)
    _sessions(home, ("branch", None))
    _messages(home, ("branch", "user", text))
    assert cards.tool_block(home, "branch", "terminal") == {"action": "block", "message": cards.BLOCK}
    assert on.get_meta(cards.META + "branch", "") == "1"


def test_a_card_line_with_an_unrecorded_key_or_further_down_holds_nothing(on, hermes):
    assert card()["ok"]
    home = work._home()
    _sessions(home, ("typed", None), ("quoted", None))
    _messages(home, ("typed", "user", "[card workstream made-up]\nhello"),
              ("quoted", "user", "look at this:\n" + marked_text(hermes)))
    assert cards.tool_block(home, "typed", "terminal") is None
    assert cards.tool_block(home, "quoted", "terminal") is None


def test_a_branch_compacted_before_it_ever_called_a_tool_is_held_through_its_parent(on, hermes):
    assert card()["ok"]
    home, text = work._home(), marked_text(hermes)
    _sessions(home, ("branch", None), ("compacted", "branch"))
    _messages(home, ("branch", "user", text), ("compacted", "user", "Summary of the earlier conversation."))
    assert cards.tool_block(home, "compacted", "terminal") == {"action": "block", "message": cards.BLOCK}


def test_a_copy_is_recorded_at_the_start_of_its_turn(on, hermes):
    """So it stays held after the history is compacted and the earlier sessions are removed."""
    assert card()["ok"]
    home, text = work._home(), marked_text(hermes)
    _sessions(home, ("branch", None))
    _messages(home, ("branch", "user", text))
    plugin._pre_llm_call(session_id="branch", user_message="hi", platform="desktop")
    assert on.get_meta(cards.META + "branch", "") == "1"
    import sqlite3

    db = sqlite3.connect(home / "state.db")
    db.execute("DELETE FROM messages")
    db.commit()
    db.close()
    cards._known.clear()
    assert cards.tool_block(home, "branch", "terminal") is not None
