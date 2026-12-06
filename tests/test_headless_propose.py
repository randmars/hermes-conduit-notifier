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


ASK = {"text": "(this tap does not approve) Sign in to Fora Circle in Chrome on stud so Op can read the forum",
       "choices": ["Yes, I'll sign in now", "Not now"], "recommended": "Yes, I'll sign in now"}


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
