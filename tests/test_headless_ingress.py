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

env_tid = [""]
PROD = {"kanban": {"lin": ["reversible_question"]}, "cron": {"digest": ["reversible_question"]},
        "macro_acp": {"macro": ["reversible_question"]}, "other": {"x": ["reversible_question"]}}
import os
import pathlib
import subprocess
import sys

AGENT = pathlib.Path.home() / ".hermes" / "hermes-agent"
if not (AGENT / "hermes_cli" / "kanban_db.py").exists():
    pytest.skip("Hermes kanban_db source not present", allow_module_level=True)
_RUN = """
import sys, json
sys.path.insert(0, %r)
import hermes_cli.kanban_db as k
from hermes_cli.kanban_db_connect import connect, init_db
import pathlib
db, op, args = pathlib.Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
init_db(db) if op == "init" else None
c = connect(db)
if op == "create": print(json.dumps(k.create_task(c, title="t", assignee=args[0])))
elif op == "claim":
    t = k.claim_task(c, args[0], claimer=args[1]); print(json.dumps([t.current_run_id, t.claim_lock]))
elif op == "block": print(json.dumps(k.block_task(c, args[0], reason="q", kind=args[1], expected_run_id=args[2])))
elif op == "unblock": print(json.dumps(k.unblock_task(c, args[0])))
elif op == "assign": print(json.dumps(k.assign_task(c, args[0], args[1])))
"""


class kdb:  # noqa: N801 - the producer's own Kanban functions, run in the real hermes source
    @staticmethod
    def _go(db, op, *args):
        env = dict(os.environ, HERMES_HOME=str(pathlib.Path(db).parent / "kh"))
        out = subprocess.run([sys.executable, "-I", "-c", _RUN % str(AGENT), str(db), op, json.dumps(args)],
                             capture_output=True, text=True, env=env, cwd=str(pathlib.Path(db).parent))
        assert out.returncode == 0, out.stderr[-800:]
        return json.loads(out.stdout.strip().splitlines()[-1]) if out.stdout.strip() else None

    create_task = staticmethod(lambda db, a: kdb._go(db, "create", a))
    claim_task = staticmethod(lambda db, t, who: kdb._go(db, "claim", t, who))
    block_task = staticmethod(lambda db, t, kind, run: kdb._go(db, "block", t, kind, run))
    unblock_task = staticmethod(lambda db, t: kdb._go(db, "unblock", t))
    assign_task = staticmethod(lambda db, t, p: kdb._go(db, "assign", t, p))


EXEC = "CREATE TABLE executions (id TEXT PRIMARY KEY, job_id TEXT NOT NULL, status TEXT NOT NULL);"
ADM = ("CREATE TABLE session_admissions (seq INTEGER PRIMARY KEY AUTOINCREMENT, admission_id TEXT UNIQUE, "
       "target_session_id TEXT, status TEXT);")


@pytest.fixture
def env(home, tmp_path, hermes):
    home.mkdir(parents=True, exist_ok=True)
    kb, ex, st = tmp_path / "kanban.db", tmp_path / "executions.db", tmp_path / "state.db"
    kdb._go(kb, "init")
    for path, ddl in ((ex, EXEC), (st, ADM)):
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
    tid = kdb.create_task(kb, "default")
    env_tid[0] = tid
    assert kdb.claim_task(kb, tid, "lock") == [1, "lock"]
    q(ex, "INSERT INTO executions VALUES ('E1','J1','running')")
    q(st, "INSERT INTO session_admissions (admission_id, target_session_id, status) VALUES ('A1','S1','started')")
    store = store_mod.Store(home)
    store.set_policy("strict")
    class E:  # noqa: N801
        pass
    e = E()
    e.tid, e.home, e.store, e.kb, e.ex, e.st, e.jobs, e.bind, e.q = tid, home, store, kb, ex, st, jobs, bind, q
    e.ing = hi.for_home(home)
    return e


def pay(kind, **over):
    src = {"kanban": {"task_id": env_tid[0], "run_id": 1, "claim_lock": "lock"},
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


def _block(env, run=1, kind="needs_input"):
    assert kdb.block_task(env.kb, env.tid, kind, run)


def _sql(env, sql, *a):
    env.q(env.kb, sql, *a)


def test_kanban_wrong_claim_assignee_stale_and_unbound_refuse(env):
    bad = pay("kanban")
    bad["source"] = {"task_id": env.tid, "run_id": 1, "claim_lock": "other"}
    assert env.ing.create(bad)["error"] == "stale_source"
    bad["source"] = {"task_id": "nope", "run_id": 1, "claim_lock": "lock"}
    assert env.ing.create(bad)["error"] == "wrong_scope"
    _sql(env, "UPDATE tasks SET assignee='thot'")
    assert env.ing.create(pay("kanban"))["error"] == "wrong_scope"
    _sql(env, "UPDATE tasks SET assignee='default', status='done'")
    assert env.ing.create(pay("kanban"))["error"] == "stale_source"
    assert n_props(env) == 0


def test_exact_block_1_typed_wait_survives_feed_readback_and_list(env):
    out = env.ing.create(pay("kanban"))
    _block(env)
    read = env.ing.feed_readback(out["key"], pay("kanban")["source"])
    assert read["ok"] and read["id"] == out["id"], read
    assert out["id"] in {c["id"] for c in feed(env)}
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["ok"]
    assert env.ing.consume(out["key"], pay("kanban")["source"])["answer"] == "Tonight"


def test_exact_block_2_reassign_after_create_leaves_native_list(env):
    out = env.ing.create(pay("kanban"))
    _block(env)
    assert kdb.assign_task(env.kb, env.tid, "thot")
    assert out["id"] not in {c["id"] for c in feed(env)}
    assert env.store.proposal(out["id"])["status"] == "withdrawn"
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["error"] == "not_now"


def test_exact_block_2b_round_trip_reassignment_is_still_refused(env):
    out = env.ing.create(pay("kanban"))
    _block(env)
    kdb.assign_task(env.kb, env.tid, "thot")
    kdb.assign_task(env.kb, env.tid, "default")
    assert out["id"] not in {c["id"] for c in feed(env)}
    assert env.ing.create(pay("kanban"))["error"] in ("withdrawn", "stale_source") and n_props(env) == 0


def test_exact_block_3_untyped_block_cannot_be_answered_or_listed(env):
    out = env.ing.create(pay("kanban"))
    _sql(env, "UPDATE tasks SET status='blocked', current_run_id=NULL, claim_lock=NULL")
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tomorrow"})["error"] in ("stale_source", "not_now")
    assert out["id"] not in {c["id"] for c in feed(env)}


def test_exact_block_3b_block_kind_without_matching_event_is_refused(env):
    out = env.ing.create(pay("kanban"))
    _sql(env, "UPDATE tasks SET status='blocked', block_kind='needs_input', current_run_id=NULL, claim_lock=NULL")
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tomorrow"})["ok"] is False


def test_exact_block_non_needs_input_kind_refused(env):
    out = env.ing.create(pay("kanban"))
    _block(env, kind="capability")
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tomorrow"})["ok"] is False


def test_exact_block_replaced_reblocked_and_unblocked_refuse(env):
    out = env.ing.create(pay("kanban"))
    _block(env)
    assert kdb.unblock_task(env.kb, env.tid)
    assert env.ing.feed_readback(out["key"], pay("kanban")["source"])["ok"] is False
    assert env.store.proposal(out["id"])["status"] == "withdrawn"


def test_exact_block_newer_run_and_wrong_board_refuse(env):
    out = env.ing.create(pay("kanban"))
    _block(env)
    kdb.unblock_task(env.kb, env.tid)
    kdb.claim_task(env.kb, env.tid, "lock2")
    _block(env, run=2)  # a re-block of a newer run is a different question
    assert env.ing.consume(out["key"], pay("kanban")["source"])["ok"] is False
    wrong = pay("kanban")
    wrong["source"] = dict(wrong["source"], board="other")
    assert env.ing.create(wrong)["error"] == "wrong_scope"


def test_kanban_reassigned_between_publish_and_answer_refuses_before_commit(env):
    out = env.ing.create(pay("kanban"))
    _sql(env, "UPDATE tasks SET assignee='thot'")
    assert env.ing.feed_readback(out["key"], pay("kanban")["source"])["error"] == "reassigned"
    assert feed(env) == [] or all(c["id"] != out["id"] for c in feed(env) if c["status"] == "open")
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["error"] in ("not_now", "unknown_choice")
    assert env.ing.consume(out["key"], pay("kanban")["source"])["error"] == "reassigned"
    _sql(env, "UPDATE tasks SET assignee='default'")
    assert env.ing.create(pay("kanban"))["error"] == "withdrawn" and n_props(env) == 0


def test_kanban_newer_run_invalidates_unanswered_question(env):
    out = env.ing.create(pay("kanban"))
    _sql(env, "UPDATE tasks SET current_run_id=2")
    _sql(env, "INSERT INTO task_runs (id, task_id, status, started_at) VALUES (2, ?, 'running', 1)", env.tid)
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["error"] in ("stale_source", "not_now")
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
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["error"] in ("stale_source", "not_now")
    assert env.ing.create(pay("cron", question_id="q9"))["error"] == "stale_source"


def test_cron_fire_cancelled_refuses_answer(env):
    out = env.ing.create(pay("cron"))
    env.q(env.ex, "UPDATE executions SET status='cancelled' WHERE id='E1'")
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["error"] in ("stale_source", "not_now")


def test_macro_unbound_replaced_admission_and_other_profile(env):
    env.bind.write_text(json.dumps({"macro_acp": [{"profile": "/elsewhere", "session_id": "S1"}]}))
    assert env.ing.create(pay("macro_acp"))["error"] == "unbound"
    env.bind.write_text(json.dumps({"macro_acp": [{"profile": str(env.home.resolve()), "session_id": "S1"}]}))
    out = env.ing.create(pay("macro_acp"))
    assert out["ok"]
    env.q(env.st, "INSERT INTO session_admissions (admission_id, target_session_id, status) VALUES ('A2','S1','started')")
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["error"] in ("stale_source", "not_now")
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


# ---------------------------------------------------------------- destination delivery (exact parked card)

def _comments(env):
    c = sqlite3.connect(env.kb)
    try:
        return [r[0] for r in c.execute("SELECT body FROM task_comments WHERE task_id=? ORDER BY id", (env.tid,))]
    finally:
        c.close()


def _state(env):
    c = sqlite3.connect(env.kb)
    try:
        return c.execute("SELECT status, block_kind, current_run_id, claim_lock, assignee FROM tasks WHERE id=?",
                         (env.tid,)).fetchone()
    finally:
        c.close()


def _parked_answer(env, choice="Tonight"):
    out = env.ing.create(pay("kanban"))
    _block(env)
    r = work.app_act(env.home, out["id"], "answer", {"choice": choice})
    return out, r


def test_post_exit_answer_lands_on_parked_task_once_and_stays_parked(env):
    out, r = _parked_answer(env)
    assert r["ok"] and r["answer"] == "Tonight"
    got = [b for b in _comments(env) if "Tonight" in b]
    assert len(got) == 1 and f"receipt=" in got[0] and "blocked_event=" in got[0]
    assert _state(env) == ("blocked", "needs_input", None, None, "default")
    kinds = [x["kind"] for x in env.store._read("SELECT kind FROM headless_receipts ORDER BY id")]
    assert kinds[-2:] == ["answered", "delivered"]
    assert env.ing.deliver(out["key"])["replayed"] is True            # replay: no duplicate
    assert env.ing.retry_pending() == []
    assert len([b for b in _comments(env) if "Tonight" in b]) == 1
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tomorrow"})["error"] == "not_now"
    assert len(_comments(env)) == 1
    assert env.ing.consume(out["key"], pay("kanban")["source"], ack=True)["acked"]


def _patch_deliver(monkeypatch, fn):
    real = hi.KanbanAdapter.deliver
    monkeypatch.setattr(hi.KanbanAdapter, "deliver", lambda self, *a: fn(real, self, *a))
    return real


def test_lost_write_ack_retry_is_idempotent_and_ack_waits_for_readback(env, monkeypatch):
    out = env.ing.create(pay("kanban"))
    _block(env)

    def lost(real, self, *a):  # destination write commits, then the acknowledgement is lost
        real(self, *a)
        raise OSError("connection reset")
    real = _patch_deliver(monkeypatch, lost)
    work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})
    assert len(_comments(env)) == 1
    assert not env.store._read("SELECT 1 FROM headless_receipts WHERE kind='delivered'")
    assert env.ing.consume(out["key"], pay("kanban")["source"], ack=True)["error"] == "not_delivered"
    monkeypatch.setattr(hi.KanbanAdapter, "deliver", real)
    fresh = hi.for_home(env.home)                                     # restarted owner
    res = fresh.retry_pending()
    assert len(res) == 1 and res[0]["ok"] and len(_comments(env)) == 1
    assert fresh.retry_pending() == []
    assert fresh.consume(out["key"], pay("kanban")["source"], ack=True)["acked"]


def test_crash_before_destination_write_retries_once(env, monkeypatch):
    out = env.ing.create(pay("kanban"))
    _block(env)

    def boom(real, self, *a):
        raise sqlite3.OperationalError("locked")
    real = _patch_deliver(monkeypatch, boom)
    work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})
    assert _comments(env) == []
    monkeypatch.setattr(hi.KanbanAdapter, "deliver", real)
    assert hi.for_home(env.home).retry_pending()[0]["delivered"] is True
    assert len(_comments(env)) == 1


@pytest.mark.parametrize("how", ["round_trip", "unblock_reblock", "unblock_only", "wrong_board", "wrong_profile"])
def test_stale_at_destination_delivers_nothing(env, monkeypatch, how):
    out = env.ing.create(pay("kanban"))
    _block(env)
    real = _patch_deliver(monkeypatch, lambda real, self, *a: (_ for _ in ()).throw(OSError("lost")))
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["ok"]  # answered while valid
    monkeypatch.setattr(hi.KanbanAdapter, "deliver", real)
    ing = hi.for_home(env.home)
    adapter = ing.adapters["kanban"]
    if how == "round_trip":
        kdb.assign_task(env.kb, env.tid, "thot"); kdb.assign_task(env.kb, env.tid, "default")
    elif how == "unblock_reblock":
        kdb.unblock_task(env.kb, env.tid); kdb.claim_task(env.kb, env.tid, "l2"); _block(env, run=2)
    elif how == "unblock_only":
        kdb.unblock_task(env.kb, env.tid)
    elif how == "wrong_board":
        adapter.board = "other"
    else:
        adapter.profile = "thot"
    res = ing.deliver(out["key"])
    assert res["ok"] is False and res["error"] in ("reassigned", "stale_source", "wrong_scope"), res
    assert _comments(env) == []
    assert not env.store._read("SELECT 1 FROM headless_receipts WHERE kind='delivered'")


def test_dismissal_withdrawal_and_hard_gate_deliver_nothing(env):
    out = env.ing.create(pay("kanban"))
    out2 = env.ing.create(pay("kanban", question_id="q2"))
    _block(env)
    assert work.app_act(env.home, out["id"], "dismiss", {})["status"] == "dismissed"
    assert env.ing.deliver(out["key"])["error"] == "no_answer"
    env.ing.withdraw(out2["key"])
    assert work.app_act(env.home, out2["id"], "answer", {"choice": "Tonight"})["error"] == "not_now"
    assert env.ing.deliver(out2["key"])["error"] == "no_answer"
    assert work.app_act(env.home, out2["id"], "approve", {})["ok"] is False
    assert env.ing.create(pay("kanban", question_id="q3", action_class="approval"))["error"] == "hard_gated"
    assert _comments(env) == [] and _state(env)[0] == "blocked"


def test_cron_and_macro_have_no_destination_write(env):
    out = env.ing.create(pay("cron"))
    work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})
    assert env.ing.deliver(out["key"]) == {"ok": True, "delivered": False, "note": "source has no destination"}
    assert env.ing.consume(out["key"], pay("cron")["source"], ack=True)["acked"]


def test_answer_before_park_lands_on_next_feed_read_once(env):
    out = env.ing.create(pay("kanban"))
    r = work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})  # worker still live
    assert r["ok"] and _comments(env) == []
    assert not env.store._read("SELECT 1 FROM headless_receipts WHERE kind='delivered'")
    feed(env)                                                           # live: nothing parked, nothing written
    assert _comments(env) == [] and _state(env)[0] == "running"
    _block(env)                                                         # worker parks
    feed(env); feed(env)                                                # native feed reads
    got = _comments(env)
    assert len(got) == 1 and "Tonight" in got[0] and _state(env) == ("blocked", "needs_input", None, None, "default")
    assert env.ing.retry_pending() == []


def test_answer_before_park_stale_wait_is_abandoned_never_delivered(env):
    out = env.ing.create(pay("kanban"))
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["ok"]
    _block(env)
    kdb.assign_task(env.kb, env.tid, "thot"); kdb.assign_task(env.kb, env.tid, "default")  # round trip
    feed(env)
    assert _comments(env) == []
    assert env.store._read("SELECT 1 FROM headless_receipts WHERE kind='abandoned'")
    kdb.unblock_task(env.kb, env.tid); kdb.claim_task(env.kb, env.tid, "l2"); _block(env, run=2)  # newer wait
    feed(env)
    assert _comments(env) == [] and env.ing.retry_pending() == []


def test_transient_failure_stays_pending_then_delivers_once(env, monkeypatch):
    out = env.ing.create(pay("kanban"))
    assert work.app_act(env.home, out["id"], "answer", {"choice": "Tonight"})["ok"]
    _block(env)
    real = _patch_deliver(monkeypatch, lambda real, self, *a: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    feed(env)
    assert _comments(env) == [] and not env.store._read("SELECT 1 FROM headless_receipts WHERE kind='abandoned'")
    monkeypatch.setattr(hi.KanbanAdapter, "deliver", real)
    feed(env); feed(env)
    assert len(_comments(env)) == 1
