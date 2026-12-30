"""Exercise the installed owner route without posting to any real store."""
import pytest

from test_work import BOT_CHAT, OTHER_CHAT, call, hermes, home, on, start, store_mod, work  # noqa: F401
from test_work_coord import woken


@pytest.mark.parametrize("session", [BOT_CHAT, OTHER_CHAT])
def test_recover_exact_question_after_ask_first(on, hermes, home, monkeypatch, session):
    profile = "example-bot"
    monkeypatch.setattr(work.work_coord, "stud_home", lambda home: True)
    monkeypatch.setattr(work.work_broker, "profile_of", lambda home: profile)
    monkeypatch.setattr(work, "_soft_check", lambda *args: None)
    monkeypatch.setattr(work.ask_repeat, "ownership_target", lambda *args: None)
    monkeypatch.setattr(work.ask_repeat, "supervisor_of", lambda who: work.ask_repeat.COS)
    monkeypatch.setattr(work, "_bots", lambda home: [])
    woken(home)
    blocked = start("Staging changelog", "Review it without changes.")
    assert blocked["error"] == "ask_first" and "choices" in blocked["note"]
    relayed = []

    def relay(home, store, args, coordinator, *, include_user_words):
        assert not include_user_words
        relayed.append((args, coordinator))
        return {"ok": True, "ref": "A1", "note": "Owner notified."}

    monkeypatch.setattr(work, "_ask", relay)
    for args in ({}, {"text": " ", "question": "\t"}, {"question": {"text": "not a question"}}):
        failed = call("work_propose", args, session_id=session)
        assert failed["error"] == "missing" and "Retry" in failed["note"]
    assert not relayed and not on.proposals_open() and on.get("W1") is None

    question = "Start a read-only review of the staging changelog?"
    choices = ["Review the staging changelog", "Leave it alone"]
    assert call("work_propose", {"question": question, "choices": []}, session_id=session)["error"] == "missing"
    assert not relayed
    args = {"question": question, "choices": choices}
    result = call("work_propose", args, session_id=session)
    assert result["ref"] == "A1" and "not a Needs you receipt" in result["note"]
    assert len(relayed) == 1
    handoff, origin = relayed[0]
    assert handoff["bot"] == work.ask_repeat.COS and origin == session
    assert question in handoff["text"] and " / ".join(choices) in handoff["text"]
    assert not on.proposals_open() and on.get("W1") is None

    # Independently invoke the existing CoS proposal route with the same exact ask.
    profile = work.ask_repeat.COS
    result = call("work_propose", {"text": question, "choices": choices})
    row = on.proposal(result["id"])
    assert row["text"] == question and row["status"] == "open"
    assert store_mod.proposal_choices(row) == choices
    assert call("work_propose", {"id": result["id"], "answer": choices[0]})["error"] == "needs_you_only"
    assert on.proposal(result["id"])["status"] == "open"
    assert on.get("W1") is None


def test_alias_does_not_skip_length_or_owner_screening(on, hermes, monkeypatch):
    monkeypatch.setattr(work.work_coord, "stud_home", lambda home: True)
    monkeypatch.setattr(work.work_broker, "profile_of", lambda home: "example-bot")
    monkeypatch.setattr(work, "_bots", lambda home: [])
    monkeypatch.setattr(work, "_soft_check", lambda *args: None)
    monkeypatch.setattr(work.ask_repeat, "ownership_target", lambda *args: "example-bot")
    choices = ["Proceed with the review", "Do not review"]
    assert call("work_propose", {"question": "x" * (work.work_coord.PROPOSAL_CHARS + 1),
                                "choices": choices})["error"] == "too_long"
    assert call("work_propose", {"question": "Review staging?", "choices": choices})["error"] == "not_rands_step"
    assert not on.proposals_open()
