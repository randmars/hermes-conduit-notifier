"""The same check on a live chat's new question (work_tool._not_his_job_in_chat): what should not reach
Rand is sent back with what to do instead; answers, withdrawals and rewordings pass; Op alone may ask
for the screen; a switch file turns it off without a restart; its own error never fails a question."""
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
    return work_tool._not_his_job_in_chat(tmp_path / "profiles" / profile, args)


def test_live_chat_new_question_is_checked(monkeypatch, tmp_path):
    out = _chat(monkeypatch, tmp_path, dict(HANDED))
    assert out == {"ok": False, "error": "not_rands_step", "kind": "sign-in", "note": out["note"]}
    assert _chat(monkeypatch, tmp_path, dict(ASK)) is None
    look = {"text": "(this tap does not approve) The runner reports disagree.",
            "choices": ["Not now", "Yes, check read-only and report"], "recommended": "Yes, check read-only and report"}
    assert _chat(monkeypatch, tmp_path, look)["kind"] == "nothing live"


def test_live_chat_answers_withdrawals_and_rewordings_pass(monkeypatch, tmp_path):
    for extra in ({"id": "P3", "answer": "Yes, I'll sign in now"}, {"withdraw": "P3"}, {"replaces": "P3"}):
        assert _chat(monkeypatch, tmp_path, dict(HANDED, **extra)) is None, extra
    assert _chat(monkeypatch, tmp_path, {"text": "Go ahead?"}) is None  # no choices: work_propose says why itself


def test_op_asks_for_the_screen_in_its_own_chat_and_nobody_else_does(monkeypatch, tmp_path):
    consent = {"text": "Op needs the screen once to open one tab in your Chrome on Stud.",
               "choices": ["Now", "When Stud is quiet", "Set a time", "No"], "recommended": "Now"}
    assert _chat(monkeypatch, tmp_path, dict(consent), profile="op") is None
    assert _chat(monkeypatch, tmp_path, dict(consent), profile="hank")["kind"] == "control"


def test_live_chat_check_has_an_off_switch_and_never_fails_the_question(monkeypatch, tmp_path):
    (tmp_path / "rand" / "conduit").mkdir(parents=True)
    (tmp_path / "rand" / "conduit" / "ask-guard-chat.off").write_text("")
    assert _chat(monkeypatch, tmp_path, dict(HANDED)) is None
    (tmp_path / "rand" / "conduit" / "ask-guard-chat.off").unlink()
    assert _chat(monkeypatch, tmp_path, dict(HANDED)) is not None

    def boom(*a, **k):
        raise RuntimeError("pattern error")

    monkeypatch.setattr(work_tool.ask_repeat, "not_his_job", boom)
    assert _chat(monkeypatch, tmp_path, dict(HANDED)) is None



def test_every_refusal_is_soft_the_same_question_again_goes_through(monkeypatch, tmp_path):
    first = _chat(monkeypatch, tmp_path, dict(HANDED))
    assert first and first["error"] == "not_rands_step" and "send it again unchanged" in first["note"]
    assert _chat(monkeypatch, tmp_path, dict(HANDED)) is None  # sent again unchanged: through
    other = dict(HANDED, text="The read needs a signed-in session in Chrome on stud, today.")
    assert _chat(monkeypatch, tmp_path, other) is not None  # a different question is checked afresh
