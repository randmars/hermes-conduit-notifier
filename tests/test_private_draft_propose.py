"""Exact private Needs you ingress, using only synthetic drafts and stores."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import sqlite3

import pytest

from test_headless_propose import work_store, work_tool

DRAFT = ("PRIVATE_SYNTHETIC_BODY café " * 20 + "\r\n\r\n").encode()
KEY = ("default", "t_abc12345", "123", "456")


@pytest.fixture
def private_producer(monkeypatch, tmp_path):
    home = tmp_path / "rand"
    monkeypatch.setenv("CONDUIT_NEEDS_YOU_HOME", str(home))
    monkeypatch.setenv("HERMES_KANBAN_TASK", KEY[1])
    monkeypatch.setenv("HERMES_KANBAN_BOARD", KEY[0])

    def submit(draft=DRAFT, part=KEY[3]):
        return work_tool.headless_propose_draft(
            conversation_id=KEY[2], customer_part_id=part, body=draft,
            customer="Synthetic customer", ask="Review the unsigned draft",
            link="https://example.com/conversation/123", open_facts="One detail unverified",
        )

    return work_store.Store(home), submit


def test_concurrent_retry_and_answer_use_one_exact_item(private_producer):
    store, submit = private_producer
    with ThreadPoolExecutor(max_workers=6) as pool:
        receipts = list(pool.map(lambda _: submit(), range(12)))
    assert all(r["ok"] for r in receipts)
    assert {r["id"] for r in receipts} == {"P1"}
    assert [r["id"] for r in store.proposals_open()] == ["P1"]
    assert store.proposal_answer("P1", "answered", "Reviewed")
    assert submit()["status"] == "answered"
    assert submit()["id"] == "P1"
    assert not store.proposals_open()


def test_parts_and_boards_do_not_alias(private_producer, monkeypatch):
    _, submit = private_producer
    first = submit()
    second = submit(part="457")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "second-board")
    third = submit()
    assert len({r["id"] for r in (first, second, third)}) == 3


def test_shared_prefix_revision_has_new_receipt_and_exact_private_bytes(private_producer, tmp_path, caplog):
    store, submit = private_producer
    kanban = tmp_path / "kanban.db"
    with sqlite3.connect(kanban) as db:
        db.execute("CREATE TABLE events (note TEXT)")
        db.execute("CREATE TABLE comments (body TEXT)")
    before = kanban.read_bytes()
    first = submit(DRAFT + b"a\x00")
    second = submit(DRAFT + b"b\xff")
    assert first["id"] != second["id"]
    assert [r["id"] for r in store.proposals_open()] == [second["id"]]
    assert submit(DRAFT + b"a\x00")["status"] == "withdrawn"
    for receipt, body in ((first, DRAFT + b"a\x00"), (second, DRAFT + b"b\xff")):
        assert (receipt["sha256"], receipt["length"]) == (sha256(body).hexdigest(), len(body))
        assert store.private_draft(*KEY, receipt["id"]) == (receipt["sha256"], receipt["length"], body)
        assert store.private_draft("other", *KEY[1:], receipt["id"]) is None
        assert store.private_draft(*KEY[:3], "457", receipt["id"]) is None
    [item] = store.proposals_open()
    assert all(s in item["text"] for s in ("Synthetic customer", "Review the unsigned draft",
                                          "https://example.com/conversation/123", "One detail unverified"))
    assert kanban.read_bytes() == before
    assert b"PRIVATE_SYNTHETIC_BODY" not in before
    assert "PRIVATE_SYNTHETIC_BODY" not in caplog.text + str([first, second, store.proposals(since=0)])


def test_private_readback_rejects_corruption_and_unprotected_storage(private_producer, caplog):
    store, submit = private_producer
    receipt = submit()
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE private_drafts SET body = ?", (b"PRIVATE_SYNTHETIC_BODY",))
    with pytest.raises(ValueError, match="draft integrity check failed"):
        store.private_draft(*KEY, receipt["id"])
    failure = submit()
    assert not failure["ok"]
    store.path.parent.chmod(0o755)
    assert not submit(part="457")["ok"]
    with pytest.raises(PermissionError):
        store.private_draft(*KEY, receipt["id"])
    assert "PRIVATE_SYNTHETIC_BODY" not in caplog.text + str(failure)


def test_failed_revision_rolls_back_withdrawal_and_item(private_producer, caplog):
    store, submit = private_producer
    first = submit()
    with sqlite3.connect(store.path) as db:
        db.execute("CREATE TRIGGER abort_draft BEFORE INSERT ON private_drafts BEGIN "
                   "SELECT RAISE(ABORT, 'PRIVATE_SYNTHETIC_BODY'); END")
    failure = submit(DRAFT + b"changed")
    assert not failure["ok"]
    assert [r["id"] for r in store.proposals_open()] == [first["id"]]
    assert store.proposal("P2") is None
    assert "PRIVATE_SYNTHETIC_BODY" not in caplog.text + str(failure)


def test_native_card_acknowledgment_is_not_an_approval_or_a_relay(private_producer):
    store, submit = private_producer
    receipt = submit()
    coord = work_tool.work_coord
    [row] = coord.open_questions(store)
    card = coord.question_card(row)
    assert card["id"] == receipt["id"]
    assert card["actions"] == ["answer", "dismiss"]
    assert "PRIVATE_SYNTHETIC_BODY" not in str(card)
    assert store.proposal_answer(card["id"], "approved") is None
    assert not coord.answer_tapped(store, card["id"], "answered", "synthetic-chat",
                                   "PRIVATE_SYNTHETIC_BODY", as_text=True)["ok"]
    reply = coord.answer_tapped(store, card["id"], "answered", "synthetic-chat", "Reviewed")
    assert reply["ok"] and "outbox" not in reply
    assert submit()["status"] == "answered"
