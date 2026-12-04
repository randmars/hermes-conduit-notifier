"""Headless Needs-you notices (reminders/reports): admission, native feed, non-answerability,
wrong-owner/revoked refusal, idempotency after timeout, unavailable/retry. Isolated state only."""
import json

import pytest

from test_headless_ingress import (hi, env, pay, feed, n_props, PROD, kdb, work, coord,  # noqa: F401
                                   home, hermes, on, store_mod)

NPROD = {"kanban": {"lin": ["reversible_question"], "reviewer": ["reminder", "report"]},
         "cron": {"digest": ["report"]}, "macro_acp": {"reviewer": ["reminder", "report"]}}


def npay(kind="macro_acp", **over):
    base = pay(kind)
    base = {"producer": "reviewer", "action_class": "reminder", "source_type": kind, "source": base["source"],
            "notice_id": "n1", "title": "Call Lisi", "body": "Tomorrow about the visa.",
            "due_date": "2026-12-05", "link": "https://stud.lykoi-beta.ts.net/app/task/abc"}
    if kind == "cron":
        base["producer"], base["action_class"] = "digest", "report"
        base.pop("due_date")
    base.update(over)
    return base


@pytest.fixture
def nenv(env):
    cfg = json.loads((env.home / "headless_ingress.json").read_text())
    cfg["producers"] = NPROD
    (env.home / "headless_ingress.json").write_text(json.dumps(cfg))
    env.ing = hi.for_home(env.home)
    return env


@pytest.mark.parametrize("kind", ["macro_acp", "kanban", "cron"])
def test_notice_reaches_native_feed_exactly_and_only_dismisses(nenv, kind):
    p = npay(kind)
    out = nenv.ing.create_notice(p)
    assert out["ok"] and not out["replayed"] and out["revision"] == 1
    read = nenv.ing.notice_readback(out["key"])
    assert read["ok"] and read["id"] == out["id"] and read["actions"] == ["dismiss"]
    assert read["choices"] == [] and read["notice"]["title"] == "Call Lisi" and read["notice"]["body"] == p["body"]
    assert read["notice"].get("due_date") == p.get("due_date") and read["notice"]["link"] == p["link"]
    assert read["producer"] == p["producer"] and read["source"] == p["source"]
    card = next(c for c in feed(nenv) if c["id"] == out["id"])
    assert card["notice"] is True and card["actions"] == ["dismiss"] and card["source"] == "headless_notice"
    assert card["text"].startswith("Call Lisi\nTomorrow")
    assert nenv.ing.notice_receipt(out["key"])["state"] == "open"


def test_notice_cannot_be_answered_approved_or_replied(nenv):
    out = nenv.ing.create_notice(npay())
    for act, body in (("approve", {}), ("decline", {}), ("answer", {"choice": "x"}),
                      ("reply_text", {"text": "yes", "at": nenv.store.proposal(out["id"])["created_at"]})):
        res = work.app_act(nenv.home, out["id"], act, body)
        assert res["ok"] is False and res["error"] in ("not_answerable", "unknown_action"), (act, res)
    assert nenv.store.proposal(out["id"])["status"] == "open"
    assert not nenv.store._read("SELECT * FROM headless_receipts WHERE kind IN ('answered','delivered')")
    assert not nenv.store._read("SELECT * FROM outbox")


def test_dismiss_is_a_noninteractive_receipt_and_leaves_the_feed(nenv):
    out = nenv.ing.create_notice(npay())
    assert work.app_act(nenv.home, out["id"], "dismiss", {})["status"] == "dismissed"
    r = nenv.ing.notice_receipt(out["key"])
    assert r["state"] == "dismissed" and r["dismissed_at"]
    assert nenv.ing.notice_readback(out["key"])["error"] == "dismissed"
    assert all(c["actions"] == [] for c in feed(nenv) if c["id"] == out["id"])  # closed: nothing to act on
    assert nenv.ing.create_notice(npay())["replayed"] is True and n_props(nenv) == 0  # no re-page after dismissal


def test_idempotent_after_timeout_even_when_source_moved_on(nenv):
    first = nenv.ing.create_notice(npay())  # the producer never saw this reply (timeout)
    nenv.q(nenv.st, "UPDATE session_admissions SET status = 'terminal'")
    nenv.q(nenv.st, "INSERT INTO session_admissions (admission_id, target_session_id, status) VALUES ('A2','S1','started')")
    again = hi.submit_notice(nenv.home, npay())
    assert again["ok"] and again["replayed"] and again["id"] == first["id"] and n_props(nenv) == 1
    assert nenv.store._read("SELECT COUNT(*) c FROM headless_receipts WHERE kind='accepted'")[0]["c"] == 1


def test_changed_payload_same_notice_id_conflicts_and_new_id_is_a_new_card(nenv):
    nenv.ing.create_notice(npay())
    assert nenv.ing.create_notice(npay(body="Different."))["error"] == "conflict"
    assert nenv.ing.create_notice(npay(notice_id="n2"))["ok"] and n_props(nenv) == 2


def test_concurrent_submits_make_one_card(nenv):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as pool:
        res = list(pool.map(lambda _: hi.for_home(nenv.home).create_notice(npay()), range(16)))
    assert all(r["ok"] for r in res) and len({r["id"] for r in res}) == 1 and n_props(nenv) == 1


@pytest.mark.parametrize("bad", [
    {"choices": ["a", "b"]}, {"recommended": "a"}, {"going_ahead": True}, {"callback": "x"}, {"mode": "choices"},
    {"action_class": "reversible_question"}, {"action_class": "approval"}, {"action_class": "blocker"},
    {"title": ""}, {"title": " x"}, {"body": ""}, {"body": "x" * 2001}, {"due_date": "tomorrow"}, {"due_date": 5},
    {"link": "javascript:alert(1)"}, {"link": "https://a b"}, {"notice_id": ""}, {"producer": "other"},
    {"profile": "/elsewhere"}])
def test_invalid_or_question_shaped_notices_refuse_and_write_nothing(nenv, bad):
    out = nenv.ing.create_notice(npay(**bad))
    assert out["ok"] is False and out["error"] in ("invalid_payload", "hard_gated", "unregistered_producer")
    assert n_props(nenv) == 0


def test_report_takes_no_due_date_and_question_producer_cannot_send_notice(nenv):
    assert nenv.ing.create_notice(npay(action_class="report"))["error"] == "invalid_payload"
    assert nenv.ing.create_notice(npay("kanban", producer="lin", action_class="reminder"))["error"] == "hard_gated"


def test_wrong_owner_unbound_and_revoked_sources_refuse(nenv):
    nenv.bind.write_text(json.dumps({"macro_acp": [{"profile": "/elsewhere", "session_id": "S1"}]}))
    assert nenv.ing.create_notice(npay())["error"] == "unbound"
    nenv.bind.write_text(json.dumps({"macro_acp": [{"profile": str(nenv.home.resolve()), "session_id": "S1"}]}))
    assert nenv.ing.create_notice(npay(source={"session_id": "S1", "admission_id": "A9"}))["error"] == "stale_source"
    nenv.q(nenv.st, "UPDATE session_admissions SET status = 'terminal'")
    assert nenv.ing.create_notice(npay(notice_id="n3"))["error"] == "stale_source"
    # kanban: wrong claim and reassigned task refuse
    assert nenv.ing.create_notice(npay("kanban", source={"task_id": nenv.tid, "run_id": 1, "claim_lock": "nope"}))["ok"] is False
    cfgp = nenv.home / "headless_ingress.json"  # this profile is not the task's assignee
    cfg = json.loads(cfgp.read_text()); cfg["kanban"]["assignee"] = "someone-else"; cfgp.write_text(json.dumps(cfg))
    assert hi.for_home(nenv.home).create_notice(npay("kanban", notice_id="n4"))["ok"] is False
    assert n_props(nenv) == 0


def test_no_cross_profile_write_and_questions_unaffected(nenv, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    nenv.ing.create_notice(npay())
    assert not (other / "work.db").exists() and not list(other.iterdir())
    q = nenv.ing.create(pay("kanban"))  # the question path still works beside notices
    assert q["ok"] and nenv.ing.feed_readback(q["key"], pay("kanban")["source"])["actions"] == ["answer", "reply_text", "dismiss"]


def test_notice_survives_source_end_unlike_a_question(nenv):
    out = nenv.ing.create_notice(npay())
    nenv.q(nenv.st, "UPDATE session_admissions SET status = 'terminal'")
    nenv.q(nenv.st, "INSERT INTO session_admissions (admission_id, target_session_id, status) VALUES ('A2','S1','started')")
    assert nenv.ing.notice_readback(out["key"])["ok"] and [c for c in feed(nenv) if c["id"] == out["id"]]


def test_unavailable_then_retry_succeeds_once(nenv, monkeypatch):
    cfg = nenv.home / "headless_ingress.json"
    saved = cfg.read_text()
    cfg.unlink()  # ingress not configured: unavailable, retryable, nothing written
    res = hi.submit_notice(nenv.home, npay(), attempts=2, pause_s=0.01)
    assert res["ok"] is False and res["error"] == "unavailable" and res["retry"] is True and n_props(nenv) == 0
    calls = {"n": 0}
    real = hi.for_home
    def flaky(home):
        calls["n"] += 1
        if calls["n"] == 1:
            return None
        return real(home)
    cfg.write_text(saved)
    monkeypatch.setattr(hi, "for_home", flaky)
    ok = hi.submit_notice(nenv.home, npay(), attempts=3, pause_s=0.01)
    assert ok["ok"] and not ok["replayed"] and calls["n"] == 2 and n_props(nenv) == 1
    assert hi.submit_notice(nenv.home, npay())["replayed"] is True


def test_store_busy_is_unavailable_and_retryable(nenv, monkeypatch):
    import sqlite3
    ing = nenv.ing
    def boom(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(ing.store, "_db", boom)
    res = ing.create_notice(npay())
    assert res["error"] == "unavailable" and res["retry"] is True
    monkeypatch.undo()
    assert hi.for_home(nenv.home).create_notice(npay())["ok"] and n_props(nenv) == 1


def test_notice_text_survives_feed_restart_exactly(nenv):
    out = nenv.ing.create_notice(npay(body="Line one\nLine two: approved?"))
    fresh = hi.for_home(nenv.home)
    read = fresh.notice_readback(out["key"])
    assert read["notice"]["body"] == "Line one\nLine two: approved?" and read["actions"] == ["dismiss"]
