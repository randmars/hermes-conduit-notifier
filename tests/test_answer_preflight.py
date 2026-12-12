"""Exercise the single-question preflight without a live Hermes or ingress."""
from contextlib import closing
import json
import sqlite3

import pytest

from test_turn_end_pushes import plugin  # noqa: F401 - load the plugin's fixture package
from conduit_push import headless_ingress, hermes_store, work_coord, work_store


@pytest.fixture
def scoped_store(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    home.mkdir()
    (home / "headless_ingress.json").write_text(json.dumps({
        "kanban": {"db": str(tmp_path / "fixture-kanban.db"), "assignee": "fixture"},
    }))
    store = work_store.Store(home)
    with store._db() as db:
        for ddl in headless_ingress._DDL:
            db.execute(ddl)
        db.execute("INSERT INTO headless_receipts (key, kind, proposal, revision, answer, at) "
                   "VALUES ('fixture', 'answered', 'P999', 1, 'Fixture answer', 1)")
    receipts = store._read("SELECT * FROM headless_receipts")
    ingress = headless_ingress.for_home(home)
    assert ingress is not None and ingress.adapters
    calls = []

    def record_call(*args):
        calls.append(args)
        return []

    monkeypatch.setattr(ingress, "retry_pending", record_call)
    monkeypatch.setattr(ingress.adapters["kanban"], "deliver", record_call)
    monkeypatch.setattr(headless_ingress, "for_home", lambda home: ingress)
    # Positive control: the native feed really would hit the configured retry.
    work_coord._retry_headless_answers(store)
    assert len(calls) == 1
    calls.clear()
    yield store
    assert calls == []
    assert store._read("SELECT * FROM headless_receipts") == receipts


def test_ordinary_preflight_returns_fresh_exact_row(scoped_store, tmp_path):
    store = scoped_store
    item = store.proposal_add([], "Old wording")
    stale = store.proposal_add(["W999"], "Unrelated stale question")
    foreign = work_store.Store(tmp_path / "other-profile")
    assert foreign.proposal_add([], "Same ID, other profile") == item
    kept = store.proposal_reword(item, [], "New wording", choices=["One", "Two"])

    assert work_coord.answer_preflight(store, item) == kept
    assert store.proposal(item) == kept
    assert work_coord.answer_preflight(store, item.lower()) is None
    assert store.proposal(stale)["status"] == "open"
    assert foreign.proposal(item)["text"] == "Same ID, other profile"
    assert store.outbox_pending() == []


@pytest.mark.parametrize("chat", ["", "deleted-chat"])
def test_stale_preflight_withdraws_only_selected_row(scoped_store, chat, monkeypatch):
    store = scoped_store
    if chat:
        class FixtureSessions:
            def __init__(self, home):
                assert home == store.home
                self.db = sqlite3.connect(home / "state.db")

            def get_session(self, chat_id):
                return self.db.execute("SELECT id FROM sessions WHERE id = ?", (chat_id,)).fetchone()

            def close(self):
                self.db.close()

        with closing(sqlite3.connect(store.home / "state.db")) as db:
            db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY)")
        monkeypatch.setattr(hermes_store, "open_store", FixtureSessions)
    selected = store.proposal_add(["W999"], "Selected stale question", chat=chat)
    other = store.proposal_add(["W999"], "Another stale question", chat=chat)
    headless = store.proposal_add([], "Source-owned question", source="headless", source_id="fixture")
    before = store.proposal(other), store.proposal(headless)

    assert work_coord.answer_preflight(store, selected) is None
    assert store.proposal(selected)["status"] == "withdrawn"
    assert not store.proposal(selected)["answer"]
    assert (store.proposal(other), store.proposal(headless)) == before
    assert store.outbox_pending() == []


def test_preflight_keeps_a_reworded_row_it_did_not_check(scoped_store, monkeypatch):
    store = scoped_store
    item = store.proposal_add([], "Old wording", chat="fixture-chat")

    def chat_gone(home, chat):
        store.proposal_reword(item, [], "New wording", choices=[])
        return True

    monkeypatch.setattr(work_coord, "_chat_gone", chat_gone)
    assert work_coord.answer_preflight(store, item) is None
    assert (store.proposal(item)["status"], store.proposal(item)["text"]) == ("open", "New wording")
