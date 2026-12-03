"""Headless Needs-you ingress: real source adapters (Kanban DB, cron jobs/executions, Macro ACP
admissions, each on the installed table shapes in a temp dir) -> native feed -> app answer ->
source receipt, plus the refusals. Isolated state only."""
import json
import sqlite3
import time

import pytest

from test_work import ROOT, _load, home, hermes, on, work, store_mod  # noqa: F401

hi = _load("conduit_push.headless_ingress", ROOT / "headless_ingress.py")
coord = __import__("sys").modules["conduit_push.work_coord"]

PROD = {"kanban": {"lin": ["reversible_question"]}, "cron": {"digest": ["reversible_question"]},
        "macro_acp": {"macro": ["reversible_question"]}, "other": {"x": ["reversible_question"]}}
TASKS = ("CREATE TABLE tasks (id TEXT PRIMARY KEY, assignee TEXT, status TEXT, current_run_id INTEGER, claim_lock TEXT);"
         "CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT);")
EXEC = "CREATE TABLE executions (id TEXT PRIMARY KEY, job_id TEXT NOT NULL, status TEXT NOT NULL);"
ADM = ("CREATE TABLE session_admissions (seq INTEGER PRIMARY KEY AUTOINCREMENT, admission_id TEXT UNIQUE, "
       "target_session_id TEXT, status TEXT);")


@pytest.fixture
def env(home, tmp_path, hermes):
    home.mkdir(parents=True, exist_ok=True)
    kb, ex, st = tmp_path / "kanban.db", tmp_path / "executions.db", tmp_path / "state.db"
    for path, ddl in ((kb, TASKS), (ex, EXEC), (st, ADM)):
        con = sqlite3.connect(path)
        con.executescript(ddl)
        con.commit()
        con.close()
    jobs, bind = tmp_path / "jobs.json", tmp_path / "bindings.json"
    jobs.write_text(json.dumps({"jobs": [{"id": "J1", "enabled": True, "state": "scheduled"}]}))
    bind.write_text(json.dumps({"macro_acp": [{"profile": str(home.resolve()), "session_id": "S1"}]}))
    (home / "headless_ingress.json").write_text(json.dumps({
        "kanban": {"db": str(kb), "assignee": "default"}, "cron": {"jobs": str(jobs), "executions": str(ex)},
        "macro_acp": {"bindings": str(bind), "state_db": str(st), "profile": str(home.resolve())}, "producers": PROD}))
    q = lambda p, sql, *a: (lambda c: (c.execute(sql, a), c.commit(), c.close()))(sqlite3.connect(p))
    q(kb, "INSERT INTO tasks VALUES ('t1','default','running',1,'lock')")
    q(kb, "INSERT INTO task_runs VALUES (1,'t1')")
    q(ex, "INSERT INTO executions VALUES ('E1','J1','running')")
    q(st, "INSERT INTO session_admissions (admission_id, target_session_id, status) VALUES ('A1','S1','started')")
    store = store_mod.Store(home)
    store.set_policy("strict")
    class E:  # noqa: N801
        pass
    e = E()
    e.home, e.store, e.kb, e.ex, e.st, e.jobs, e.bind, e.q = home, store, kb, ex, st, jobs, bind, q
    e.ing = hi.for_home(home)
    return e


def pay(kind, **over):
    src = {"kanban": {"task_id": "t1", "run_id": 1, "claim_lock": "lock"},
           "cron": {"job_id": "J1", "execution_id": "E1"},
           "macro_acp": {"session_id": "S1", "admission_id": "A1"}}[kind]
    base = {"producer": {"kanban": "lin", "cron": "digest", "macro_acp": "macro"}[kind], "action_class": "reversible_question",
            "source_type": kind, "source": src, "question_id": "q1", "text": "Which window?",
            "choices": ["Tonight", "Tomorrow"], "recommended": "Tonight", "mode": "choices"}
    base.update(over)
    return base


def feed(e):
    return [c for c in work.app_list(e.home)["coordination"]["items"] if c.get("kind") == "proposal"]


def n_props(e):
    return len(e.store.proposals_open())


@pytest.mark.parametrize("kind", ["kanban", "cron", "macro_acp"])
def test_each_source_end_to_end_choice(env, kind):
    out = env.ing.create(pay(kind))
    assert out["ok"] and not out["replayed"]
    again = env.ing.create(pay(kind))  # retry: same card, same receipt
    assert again["replayed"] and again["id"] == out["id"] and n_props(env) == 1
    read = env.ing.feed_readback(out["key"], pay(kind)["source"])
    assert read["ok"] and read["id"] == out["id"] and read["choices"] == ["Tonight", "Tomorrow"]
    assert read["actions"] == ["answer", "reply_text", "dismiss"] and "approve" not in read["actions"]
    src = pay(kind)["source"]
    assert env.ing.consume(out["key"], src)["error"] == "no_answer"
    assert work.app_act(env.home, out["id"], "answer", {"choice": "tomorrow"}) == {
        "ok": True, "id": out["id"], "status": "answered", "answer": "Tomorrow"}
    got = env.ing.consume(out["key"], src)
    assert got["ok"] and got["answer"] == "Tomorrow" and got["revision"] == 1
    assert env.ing.consume(out["key"], src, ack=True)["acked"]
    assert env.ing.consume(out["key"], src)["error"] == "already_consumed"
    assert env.store.outbox_pending() == [] and not env.store._read("SELECT * FROM outbox")


def test_free_text_mode_renders_no_choices_and_keeps_exact_text(env):
    out = env.ing.create(pay("kanban", mode="free_text", choices=[], recommended="", text="What should we call it?"))
    card = next(c for c in feed(env) if c["id"] == out["id"])
    assert card["choices"] == [] and "approve" not in card["actions"] and "answer" in card["actions"]
    typed = "approved\n  spacing  kept"
    assert work.app_act(env.home, out["id"], "reply_text", {"text": typed, "at": card["at"]})["answer"] == typed
    got = env.ing.consume(out["key"], pay("kanban")["source"])
    assert got["answer"] == typed and got["status"] == "answered"
    assert not env.store._read("SELECT * FROM outbox")  # typed approval-looking text: data only


def test_approve_decline_never_apply_and_dismiss_is_not_an_answer(env):
    out = env.ing.create(pay("cron"))
    for action in ("approve", "decline"):
        assert work.app_act(env.home, out["id"], action, {})["error"] == "unknown_action"
    assert env.store.proposal(out["id"])["status"] == "open"
    assert work.app_act(env.home, out["id"], "dismiss", {})["status"] == "dismissed"
    assert env.ing.consume(out["key"], pay("cron")["source"])["error"] == "no_answer"


def test_concurrent_creates_make_one_card(env):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as pool:
        res = list(pool.map(lambda _: hi.for_home(env.home).create(pay("kanban")), range(16)))
    assert all(r["ok"] for r in res) and len({r["id"] for r in res}) == 1 and n_props(env) == 1
    assert sum(not r["replayed"] for r in res) == 1


def test_restart_keeps_one_card_and_conflict_on_changed_payload(env):
    first = env.ing.create(pay("kanban"))
    fresh = hi.for_home(env.home)  # a restarted owner
    assert fresh.create(pay("kanban"))["id"] == first["id"]
    assert fresh.create(pay("kanban", text="Different?"))["error"] == "conflict"
    assert n_props(env) == 1


@pytest.mark.parametrize("over,code", [
    ({"unknown": 1}, "invalid_payload"), ({"going_ahead": True}, "invalid_payload"),
    ({"text": " padded"}, "invalid_payload"), ({"text": "x" * 1001}, "invalid_payload"),
    ({"choices": ["One"]}, "invalid_payload"), ({"choices": ["A", "a"], "recommended": ""}, "invalid_payload"),
    ({"recommended": "Never"}, "invalid_payload"), ({"mode": "free_text"}, "invalid_payload"),
    ({"action_class": "approval"}, "hard_gated"), ({"producer": "rogue"}, "unregistered_producer"),
    ({"source_type": "slack"}, "unregistered_producer"), ({"reversible": True}, "invalid_payload"),
    ({"owner": "other"}, "invalid_payload"), ({"home": "/tmp"}, "invalid_payload")])
def test_invalid_hard_gated_and_caller_supplied_identity_refuse(env, over, code):
    assert env.ing.create(pay("kanban", **over))["error"] == code
    assert n_props(env) == 0


def test_producer_registered_for_another_source_is_refused(env):
    assert env.ing.create(pay("cron", producer="lin"))["error"] == "unregistered_producer"


def test_kanban_wrong_claim_assignee_stale_and_unbound_refuse(env):
    bad = pay("kanban")
    bad["source"] = {"task_id": "t1", "run_id": 1, "claim_lock": "other"}
    assert env.ing.create(bad)["error"] == "stale_source"
    bad["source"] = {"task_id": "nope", "run_id": 1, "claim_lock": "lock"}
    assert env.ing.create(bad)["error"] == "wrong_scope"
    env.q(env.kb, "UPDATE tasks SET assignee='thot'")
    assert env.ing.create(pay("kanban"))["error"] == "wrong_scope"
    env.q(env.kb, "UPDATE tasks SET assignee='default', status='done'")
    assert env.ing.create(pay("kanban"))["error"] == "stale_source"
    assert n_props(env) == 0


def test_kanban_reassigned_between_publish_and_answer_refuses_before_commit(env):
    out = env.ing.create(pay("kanban"))
    env.q(env.kb, "UPDATE tasks SET assignee='thot'")
    assert env.ing.feed_readback(out["key"], pay("kanban")["source"])["error"] == "reassigned"
    assert feed(env) == [] or all(c["id"] != out["id"] for c in feed(env) if c["status"] == "open")
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["error"] in ("not_now", "unknown_choice")
    assert env.ing.consume(out["key"], pay("kanban")["source"])["error"] == "reassigned"
    # a new owner's replay does not reopen: the key stays withdrawn
    env.q(env.kb, "UPDATE tasks SET assignee='default'")
    assert env.ing.create(pay("kanban"))["error"] == "withdrawn" and n_props(env) == 0


def test_kanban_waiting_blocked_same_run_can_be_answered_but_newer_run_cannot(env):
    out = env.ing.create(pay("kanban"))
    env.q(env.kb, "UPDATE tasks SET status='blocked', claim_lock=NULL")  # worker ended, explicit waiting state
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["ok"]
    assert env.ing.consume(out["key"], pay("kanban")["source"])["answer"] == "Tonight"
    out2 = env.ing.create(pay("kanban", question_id="q2"))
    assert out2["error"] == "stale_source"  # no live claim: cannot create from a waiting task
    env.q(env.kb, "UPDATE tasks SET status='running', claim_lock='lock', current_run_id=2")
    env.q(env.kb, "INSERT INTO task_runs VALUES (2,'t1')")
    assert env.ing.consume(out["key"], pay("kanban")["source"])["error"] == "stale_source"


def test_kanban_newer_run_invalidates_unanswered_question(env):
    out = env.ing.create(pay("kanban"))
    env.q(env.kb, "UPDATE tasks SET current_run_id=2")
    env.q(env.kb, "INSERT INTO task_runs VALUES (2,'t1')")
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["error"] == "stale_source"
    assert env.store.proposal(out["id"])["status"] == "withdrawn"


def test_cron_disabled_job_independent_fire_and_wrong_job(env):
    out = env.ing.create(pay("cron"))
    other = pay("cron", question_id="q1")
    other["source"] = {"job_id": "J1", "execution_id": "E2"}
    env.q(env.ex, "INSERT INTO executions VALUES ('E2','J1','running')")
    later = env.ing.create(other)  # an independent later fire is a new key, not a retry
    assert later["ok"] and later["id"] != out["id"]
    env.q(env.ex, "INSERT INTO executions VALUES ('E3','JX','running')")
    bad = pay("cron")
    bad["source"] = {"job_id": "J1", "execution_id": "E3"}
    assert env.ing.create(bad)["error"] == "wrong_scope"
    env.jobs.write_text(json.dumps({"jobs": [{"id": "J1", "enabled": False}]}))
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["error"] == "stale_source"
    assert env.ing.create(pay("cron", question_id="q9"))["error"] == "stale_source"


def test_cron_fire_cancelled_refuses_answer(env):
    out = env.ing.create(pay("cron"))
    env.q(env.ex, "UPDATE executions SET status='cancelled' WHERE id='E1'")
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["error"] == "stale_source"


def test_macro_unbound_replaced_admission_and_other_profile(env):
    env.bind.write_text(json.dumps({"macro_acp": [{"profile": "/elsewhere", "session_id": "S1"}]}))
    assert env.ing.create(pay("macro_acp"))["error"] == "unbound"
    env.bind.write_text(json.dumps({"macro_acp": [{"profile": str(env.home.resolve()), "session_id": "S1"}]}))
    out = env.ing.create(pay("macro_acp"))
    assert out["ok"]
    env.q(env.st, "INSERT INTO session_admissions (admission_id, target_session_id, status) VALUES ('A2','S1','started')")
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["error"] == "stale_source"
    assert env.ing.create(pay("macro_acp", question_id="q5"))["error"] == "stale_source"
    assert env.ing.create(pay("macro_acp", question_id="q6", source={"session_id": "S1", "admission_id": "A2"}))["ok"]


def test_receipt_is_source_scoped_wrong_source_cannot_read(env):
    out = env.ing.create(pay("kanban"))
    work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})
    wrong = {"task_id": "t2", "run_id": 1, "claim_lock": "lock"}
    assert env.ing.consume(out["key"], wrong)["error"] == "wrong_scope"
    assert env.ing.consume("deadbeef", pay("kanban")["source"])["error"] == "unknown"


def test_answer_replay_does_not_make_new_receipt_and_stale_click_refused(env):
    out = env.ing.create(pay("kanban"))
    card = next(c for c in feed(env) if c["id"] == out["id"])
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["ok"]
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tomorrow"})["error"] == "not_now"
    rows = env.store._read("SELECT * FROM headless_receipts WHERE kind='answered'")
    assert len(rows) == 1 and rows[0]["answer"] == "Tonight"
    assert work.app_act(env.home, out["id"], "reply_text", {"text": "x", "at": card["at"] + 1})["error"] == "not_now"
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Never"})["error"] in ("not_now", "unknown_choice")


def test_no_ingress_config_keeps_question_unpublished_and_answer_unavailable(env):
    (env.home / "headless_ingress.json").unlink()
    assert hi.for_home(env.home) is None
    out = env.ing.create(pay("kanban"))  # the card exists only while this authority could create it
    (env.home / "headless_ingress.json").write_text("{}")
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["error"] == "unavailable"
    assert env.store.proposal(out["id"])["status"] == "open"  # nothing committed


def test_no_cross_profile_write_and_legacy_proposals_untouched(env, tmp_path):
    other = tmp_path / "other-home"
    other.mkdir()
    env.ing.create(pay("kanban"))
    assert not (other / "work.db").exists() and not list(other.iterdir())
    legacy = env.store.proposal_add([], "Plain legacy?", chat="", choices=["Yes", "No"])
    assert env.store.proposal(legacy)["source"] == ""
    assert work.app_act(env.home, legacy, "answer", {"choice": "Yes"})["ok"]
    assert not env.store._read("SELECT * FROM headless_receipts WHERE proposal = ?", (legacy,))


def test_feed_readback_fact_is_distinct_and_recorded_once(env):
    out = env.ing.create(pay("kanban"))
    kinds = lambda: [r["kind"] for r in env.store._read("SELECT kind FROM headless_receipts ORDER BY id")]
    assert kinds() == ["accepted"]
    env.ing.feed_readback(out["key"], pay("kanban")["source"])
    env.ing.feed_readback(out["key"], pay("kanban")["source"])
    assert kinds() == ["accepted", "feed_readback"]
    work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})
    assert kinds() == ["accepted", "feed_readback", "answered"]
