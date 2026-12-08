"""A live chat's new question (work_tool._report_chat_ask) is reported, never refused (2026-12-08): the
wider check writes what it would have done; answers, withdrawals and rewordings are not reported; Op
alone may ask for the screen; its own error never fails a question."""
import json

from test_turn_end_pushes import ROOT, _load

work_store = _load("conduit_push.work_store", ROOT / "work_store.py")
work_broker = _load("conduit_push.work_broker", ROOT / "work_broker.py")
work_tool = _load("conduit_push.work_tool", ROOT / "work_tool.py")

ASK = {"text": "(this tap does not approve) Two saved Logins could match the forum. Which one should Op use for the read?",
       "choices": ["The personal Login", "The work Login"], "recommended": "The personal Login"}
HANDED = {"text": "The forum read needs a signed-in session in Chrome on stud.",
          "choices": ["Yes, I'll sign in now", "Not now"], "recommended": "Yes, I'll sign in now"}


def _chat(monkeypatch, tmp_path, args, profile="hank"):
    monkeypatch.setenv("CONDUIT_NEEDS_YOU_HOME", str(tmp_path / "rand"))
    assert work_tool._report_chat_ask(tmp_path / "profiles" / profile, args) is None  # never a refusal
    path = tmp_path / "rand" / "conduit" / "ask-guard-report.jsonl"
    lines = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return lines[-1] if lines else None


def test_live_chat_new_question_is_reported(monkeypatch, tmp_path):
    line = _chat(monkeypatch, tmp_path, dict(HANDED))
    assert line["where"] == "chat" and line["profile"] == "hank" and line["would_refuse"] == "sign-in"
    assert line["refused_now"] is None and "forum" not in json.dumps(line)
    assert _chat(monkeypatch, tmp_path, dict(ASK))["would_refuse"] is None
    look = {"text": "(this tap does not approve) The runner reports disagree.",
            "choices": ["Not now", "Yes, check read-only and report"], "recommended": "Yes, check read-only and report"}
    assert _chat(monkeypatch, tmp_path, look)["would_refuse"] == "nothing live"


def test_the_same_question_has_the_same_key(monkeypatch, tmp_path):
    one = _chat(monkeypatch, tmp_path, dict(HANDED))
    two = _chat(monkeypatch, tmp_path, dict(HANDED, text="  The forum read needs a signed-in   session in Chrome on stud. "))
    other = _chat(monkeypatch, tmp_path, dict(HANDED, text="Another read needs a session."))
    assert one["key"] == two["key"] != other["key"]


def test_answers_withdrawals_and_rewordings_are_not_reported(monkeypatch, tmp_path):
    for extra in ({"id": "P3", "answer": "Yes, I'll sign in now"}, {"withdraw": "P3"}, {"replaces": "P3"}):
        assert _chat(monkeypatch, tmp_path, dict(HANDED, **extra)) is None, extra


def test_op_asks_for_the_screen_in_its_own_chat_and_nobody_else_does(monkeypatch, tmp_path):
    consent = {"text": "Op needs the screen once to open one tab in your Chrome on Stud.",
               "choices": ["Now", "When Stud is quiet", "Set a time", "No"], "recommended": "Now"}
    assert _chat(monkeypatch, tmp_path, dict(consent), profile="op")["would_refuse"] is None
    assert _chat(monkeypatch, tmp_path, dict(consent), profile="hank")["would_refuse"] == "control"


def test_the_report_never_fails_the_question(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("pattern error")

    monkeypatch.setattr(work_tool.ask_repeat, "would_refuse", boom)
    assert _chat(monkeypatch, tmp_path, dict(HANDED)) is None


def test_the_report_stops_growing_at_its_cap(monkeypatch, tmp_path):
    monkeypatch.setattr(work_tool, "_REPORT_CAP", 10)
    _chat(monkeypatch, tmp_path, dict(HANDED))
    _chat(monkeypatch, tmp_path, dict(ASK))
    path = tmp_path / "rand" / "conduit" / "ask-guard-report.jsonl"
    assert len(path.read_text().splitlines()) == 1
