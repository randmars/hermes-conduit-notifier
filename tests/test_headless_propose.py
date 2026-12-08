"""work_propose from a headless Kanban worker (no session API) reaches Needs you."""
import json
import sqlite3

from test_turn_end_pushes import ROOT, _load

work_store = _load("conduit_push.work_store", ROOT / "work_store.py")
work_broker = _load("conduit_push.work_broker", ROOT / "work_broker.py")
work_tool = _load("conduit_push.work_tool", ROOT / "work_tool.py")


def _run(monkeypatch, tmp_path, args, task="t_abc12345"):
    monkeypatch.setenv("CONDUIT_NEEDS_YOU_HOME", str(tmp_path / "rand"))
    if task:
        monkeypatch.setenv("HERMES_KANBAN_TASK", task)
    else:
        monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    monkeypatch.setattr(work_tool, "_home", lambda: tmp_path / "profiles" / "op")
    monkeypatch.setattr(work_broker, "unavailable_reason", lambda: work_broker.UNAVAILABLE_NO_API)
    return work_tool._handle("work_propose", args, "s1")


def _rows(tmp_path):
    con = sqlite3.connect(work_store.path_for(tmp_path / "rand"))
    con.row_factory = sqlite3.Row
    return [dict(r) for r in con.execute("select * from proposals")]


# A question only Rand can answer. (Until 2026-12-07 this fixture asked him to sign in to a site himself,
# which "Does it need Rand?" sends to Op: see test_a_step_handed_to_rand_is_sent_back below.)
ASK = {"text": "(this tap does not approve) Two saved Logins could match the forum. Which one should Op use for the read?",
       "choices": ["The personal Login", "The work Login"], "recommended": "The personal Login"}


def test_headless_worker_posts_to_needs_you(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, dict(ASK))
    assert out["ok"] and out["id"].startswith("P"), out
    [row] = _rows(tmp_path)
    assert row["source"] == "kanban" and row["source_id"] == "t_abc12345"
    assert row["status"] == "open"
    assert "does not approve" not in row["text"] and row["text"].startswith("Op · t_abc12345:")
    assert json.loads(row["choices"]) == ASK["choices"] and row["recommended"] == ASK["recommended"]


def test_same_ask_twice_is_one_card(monkeypatch, tmp_path):
    first = _run(monkeypatch, tmp_path, dict(ASK))
    second = _run(monkeypatch, tmp_path, dict(ASK))
    assert first["id"] == second["id"] and len(_rows(tmp_path)) == 1


def test_answered_ask_is_not_reasked(monkeypatch, tmp_path):
    first = _run(monkeypatch, tmp_path, dict(ASK))
    con = sqlite3.connect(work_store.path_for(tmp_path / "rand"))
    con.execute("update proposals set status='answered', answer=?, answered_at=strftime('%s','now') where id=?",
                (ASK["choices"][0], first["id"]))
    con.commit()
    again = _run(monkeypatch, tmp_path, dict(ASK))
    # Rand 2026-12-06 ask_repeat: refuse a re-ask that repeats an answered card question
    assert again.get("ok") is False and again.get("error") == "already_answered"
    assert again.get("id") == first["id"]
    assert "will not be asked to say it again" in (again.get("note") or "").lower() or "already answered" in (again.get("note") or "").lower() or "already gave" in (again.get("note") or "").lower()
    assert len(_rows(tmp_path)) == 1


def test_offering_his_prior_answer_is_refused(monkeypatch, tmp_path):
    first = _run(monkeypatch, tmp_path, dict(ASK))
    con = sqlite3.connect(work_store.path_for(tmp_path / "rand"))
    con.execute("update proposals set status='answered', answer=?, answered_at=strftime('%s','now') where id=?",
                (ASK["choices"][0], first["id"]))
    con.commit()
    # Different wording, but one choice is the answer he already gave
    out = _run(monkeypatch, tmp_path, {
        "text": "Should Op keep waiting on Fora Circle sign-in?",
        "choices": [ASK["choices"][0], "Skip Fora for now"],
        "recommended": ASK["choices"][0],
    })
    assert out.get("ok") is False and out.get("error") == "already_answered"
    assert out.get("id") == first["id"]


def test_choices_still_required(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, {"text": "Go ahead?"})
    assert not out["ok"] and out["error"] == "missing"
    assert not work_store.path_for(tmp_path / "rand").exists() or _rows(tmp_path) == []


def test_not_a_kanban_worker_keeps_old_answer(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, dict(ASK), task="")
    assert not out["ok"] and out["error"] in ("unavailable", "off")
    assert not work_store.path_for(tmp_path / "rand").exists()


# ---- Does it need Rand? (ask_repeat.not_his_job) on both ask paths ----

HANDED = {"text": "The forum read needs a signed-in session in Chrome on stud.",
          "choices": ["Yes, I'll sign in now", "Not now"], "recommended": "Yes, I'll sign in now"}


def test_a_step_handed_to_rand_is_sent_back(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, dict(HANDED))
    assert out.get("ok") is False and out.get("error") == "not_rands_step" and out.get("kind") == "sign-in"
    assert "Kanban card assigned to op" in out["note"]
    assert not work_store.path_for(tmp_path / "rand").exists() or _rows(tmp_path) == []
    again = _run(monkeypatch, tmp_path, dict(HANDED))  # the same question sent again unchanged goes through
    assert again["ok"] and again["id"].startswith("P")
    # a real dead end, said as one, still reaches him
    tried = dict(HANDED, text="Tried: Op's browser and its visible profile were both refused by the site. " + HANDED["text"])
    assert _run(monkeypatch, tmp_path, tried)["ok"]


def test_the_recommended_choice_decides_wherever_it_is_listed(monkeypatch, tmp_path):
    listed_last = {"text": "The metrics proof needs a member session.",
                   "choices": ["Add the test member to the allowlist", "Hold", "I will sign in once myself"]}
    assert _run(monkeypatch, tmp_path, dict(listed_last))["ok"]  # one do-it-myself among real alternatives
    out = _run(monkeypatch, tmp_path, dict(listed_last, text="The second proof needs a member session.",
                                           recommended="I will sign in once myself"))
    assert out.get("error") == "not_rands_step" and out.get("kind") == "sign-in"


def test_a_status_note_and_a_look_only_ask_are_sent_back(monkeypatch, tmp_path):
    note = _run(monkeypatch, tmp_path, {"text": "Fields verified; the result is on the card.", "choices": ["Got it", "Review later"]})
    assert note.get("error") == "not_rands_step" and note.get("kind") == "not a question"
    look = _run(monkeypatch, tmp_path, {"text": "Two reports disagree.", "choices": ["Yes, check read-only and report", "Not now"]})
    assert look.get("error") == "not_rands_step" and look.get("kind") == "nothing live"
    assert not work_store.path_for(tmp_path / "rand").exists() or _rows(tmp_path) == []
