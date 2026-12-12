"""A live chat's new question (work_tool._report_chat_ask): the wider check sends it back once, softly
(Rand, 2026-12-08: "Ship it soft"), and the same question sent again goes through; every new question
is reported; answers, withdrawals and rewordings are neither; Op alone may ask for the screen; the
switch file turns it back to report-only; its own error never fails a question."""
import json

from test_turn_end_pushes import ROOT, _load

work_store = _load("conduit_push.work_store", ROOT / "work_store.py")
work_broker = _load("conduit_push.work_broker", ROOT / "work_broker.py")
work_tool = _load("conduit_push.work_tool", ROOT / "work_tool.py")

ASK = {"text": "(this tap does not approve) Two saved Logins could match the forum. Which one should Op use for the read?",
       "choices": ["The personal Login", "The work Login"], "recommended": "The personal Login"}
HANDED = {"text": "The forum read needs a signed-in session in Chrome on stud.",
          "choices": ["Yes, I'll sign in now", "Not now"], "recommended": "Yes, I'll sign in now"}
# A kind that stays soft (the same question sent again unchanged goes through).
SOFTLY = {"text": "A system prompt is waiting on Stud.",
          "choices": ["I'll click Allow now", "Not now"], "recommended": "I'll click Allow now"}


def _ask(monkeypatch, tmp_path, args, profile="hank"):
    monkeypatch.setenv("CONDUIT_NEEDS_YOU_HOME", str(tmp_path / "rand"))
    return work_tool._report_chat_ask(tmp_path / "profiles" / profile, args)


def _chat(monkeypatch, tmp_path, args, profile="hank"):
    _ask(monkeypatch, tmp_path, args, profile)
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


def test_a_question_the_check_would_refuse_is_sent_back_once(monkeypatch, tmp_path):
    first = _ask(monkeypatch, tmp_path, dict(SOFTLY))
    assert first["error"] == "not_rands_step" and first["kind"] == "his hands" and "send it again unchanged" in first["note"]
    assert _ask(monkeypatch, tmp_path, dict(SOFTLY)) is None  # the same question again: through
    other = dict(SOFTLY, text="Another system prompt is waiting on Stud.")
    assert _ask(monkeypatch, tmp_path, other) is not None  # a different question is checked afresh
    assert _ask(monkeypatch, tmp_path, dict(ASK)) is None
    path = tmp_path / "rand" / "conduit" / "ask-guard-report.jsonl"
    sent = [json.loads(line)["sent_back"] for line in path.read_text().splitlines()]
    assert sent == [True, False, True, False]


def test_a_kind_the_rules_settle_is_sent_back_every_time(monkeypatch, tmp_path):
    for _ in range(3):  # Rand, 2026-12-12: hard again; an unchanged resend does not go through
        back = _ask(monkeypatch, tmp_path, dict(HANDED))
        assert back["error"] == "not_rands_step" and back["kind"] == "sign-in"
        assert "does not go through" in back["note"] and "send it again unchanged" not in back["note"]
    tried = dict(HANDED, text=HANDED["text"] + " Tried: Op's saved Login; the site returned error 403 twice.")
    assert _ask(monkeypatch, tmp_path, tried) is None  # a real dead end still reaches him
    assert _ask(monkeypatch, tmp_path, dict(HANDED), profile="op") is not None  # Op: soft, sent back once
    assert _ask(monkeypatch, tmp_path, dict(HANDED), profile="op") is None


def test_a_gated_question_is_never_sent_back(monkeypatch, tmp_path):
    gated = {"text": "The forum read needs a session. Then merge PR 42 at abc1234?",
             "choices": ["Yes, I'll sign in and merge", "Not now"], "recommended": "Yes, I'll sign in and merge"}
    assert _ask(monkeypatch, tmp_path, gated) is None


def test_the_switch_file_turns_it_back_to_report_only(monkeypatch, tmp_path):
    (tmp_path / "rand" / "conduit").mkdir(parents=True)
    (tmp_path / "rand" / "conduit" / "ask-guard.off").write_text("")
    assert _ask(monkeypatch, tmp_path, dict(HANDED)) is None
    assert _chat(monkeypatch, tmp_path, dict(HANDED))["would_refuse"] == "sign-in"
    (tmp_path / "rand" / "conduit" / "ask-guard.off").unlink()
    assert _ask(monkeypatch, tmp_path, dict(HANDED)) is not None


def test_a_record_that_cannot_be_kept_lets_the_question_through(monkeypatch, tmp_path):
    (tmp_path / "rand" / "conduit").mkdir(parents=True)
    (tmp_path / "rand" / "conduit" / "ask-guard-refused.json").mkdir()  # cannot be replaced by a file
    assert _ask(monkeypatch, tmp_path, dict(SOFTLY)) is None


def test_a_gate_word_past_the_shortening_still_counts(monkeypatch, tmp_path):
    ask = dict(HANDED, choices=["Yes, I will sign in on Stud Chrome in my own browser session and then merge PR 42",
                                "Not now"], recommended="")
    assert _ask(monkeypatch, tmp_path, ask) is None


def test_a_broken_record_lets_the_question_through(monkeypatch, tmp_path):
    path = tmp_path / "rand" / "conduit" / "ask-guard-refused.json"
    path.parent.mkdir(parents=True)
    path.write_text("{")
    assert _ask(monkeypatch, tmp_path, dict(SOFTLY)) is None  # the check's own error never sends back
    assert json.loads(path.read_text())  # and a good record is kept from then on
    assert _ask(monkeypatch, tmp_path, dict(SOFTLY)) is None


def test_two_askers_at_once_both_keep_their_resend(monkeypatch, tmp_path):
    import threading

    monkeypatch.setenv("CONDUIT_NEEDS_YOU_HOME", str(tmp_path / "rand"))
    shown = ["Yes, I'll sign in now", "Not now"]
    first = []
    threads = [threading.Thread(target=lambda n=n: first.append(work_tool._refused_before(f"chat:p{n}", "q", shown)))
               for n in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert first == [False] * 12
    assert all(work_tool._refused_before(f"chat:p{n}", "q", shown) for n in range(12))
