"""Exact, record-only Bot Chat choices; never an answer/approval executor."""
from contextlib import contextmanager
import json
import logging
import re
import sqlite3
import time
from uuid import uuid4

from . import work_broker, work_store

SOURCE = "bot-chat-item-decision-v1"
FIELDS = ("item", "action", "target", "artifact_revision")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
ITEM = re.compile(r"P[1-9][0-9]{0,14}")
logger = logging.getLogger(__name__)


def _key(scope):
    if not isinstance(scope, dict) or set(scope) != set(FIELDS):
        raise ValueError
    for value in scope.values():
        if (not isinstance(value, str) or not 1 <= len(value) <= 320 or value.strip() != value
                or not value.isprintable()):
            raise ValueError
    return json.dumps(scope, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def _result(status, **fields):
    return {"ok": status not in ("invalid", "not_now", "conflict", "unavailable"), "status": status,
            "authorizes_execution": False, **fields}


def _refuse(code):
    return _result(code, error=code)


def _can_create(con):
    row = con.execute("SELECT value FROM meta WHERE key='item_decisions_v1'").fetchone()
    return row is not None and row["value"] == "1"


def _disabled():
    return _result("unavailable", error="unavailable",
                   note="Exact cards aren't enabled in this profile. Don't fall back to a repeat ask.")


@contextmanager
def _existing(store, *, write=False):
    # Do not create or migrate a missing/old store during a preflight or tap.
    mode = "rw" if write else "ro"
    con = sqlite3.connect(store.path.absolute().as_uri() + f"?mode={mode}", uri=True, timeout=3, isolation_level=None)
    try:
        con.row_factory = sqlite3.Row
        if write:
            con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        # Check the event schema even when no proposal exists.
        con.execute("SELECT event_id, proposal_id, profile, scope, choice, actor, replaces_event_id, recorded_at "
                    "FROM item_decision_events LIMIT 0")
        con.execute("SELECT decision_binding, decision_profile FROM proposals LIMIT 0")
        yield con
        con.commit()
    finally:
        con.close()


def _lookup(con, key, profile):
    rows = con.execute("SELECT * FROM proposals WHERE source=? AND source_id=? AND status!='withdrawn' LIMIT 2",
                       (SOURCE, key)).fetchall()
    if not rows:
        if con.execute("SELECT 1 FROM item_decision_events WHERE scope=? LIMIT 1", (key,)).fetchone():
            return _refuse("unavailable")
        return _result("missing")
    if (len(rows) != 1 or not rows[0]["decision_binding"] or rows[0]["decision_profile"] != profile):
        return _refuse("unavailable")
    row = rows[0]
    tips = con.execute("SELECT * FROM item_decision_events AS e WHERE e.proposal_id=? AND NOT EXISTS "
                       "(SELECT 1 FROM item_decision_events WHERE replaces_event_id=e.event_id) LIMIT 2",
                       (row["id"],)).fetchall()
    if row["status"] == "open" and not tips:
        return _result("pending", id=row["id"], created=False, note="The exact card is already open. Don't ask again.")
    if (row["status"] != "recorded" or len(tips) != 1 or tips[0]["scope"] != key
            or tips[0]["profile"] != profile or tips[0]["choice"] != row["answer"]
            or tips[0]["choice"] not in work_store.proposal_choices(dict(row)) or not tips[0]["actor"]):
        return _refuse("unavailable")
    return _receipt(tips[0], current=True)


def _receipt(event, *, current):
    return _result("recorded", id=event["proposal_id"], event_id=event["event_id"],
                   profile=event["profile"], scope=json.loads(event["scope"]), choice=event["choice"],
                   replaces_event_id=event["replaces_event_id"], recorded_at=event["recorded_at"], current=current)


def status(store, scope):
    try:
        key = _key(scope)
        with _existing(store) as con:
            return _lookup(con, key, work_broker.profile_of(store.home))
    except ValueError:
        return _refuse("invalid")
    except (OSError, sqlite3.Error):
        return _refuse("unavailable")


def propose(store, scope, text, choices, recommended, *, before_create, max_open):
    first = status(store, scope)
    if first["status"] == "missing":
        try:
            with _existing(store) as con:
                if not _can_create(con):
                    return _disabled()
        except (OSError, sqlite3.Error):
            return _refuse("unavailable")
        denied = before_create()
        if denied is not None:
            return denied
    elif not first["ok"]:
        return first
    key = _key(scope)
    encoded = json.dumps(choices, ensure_ascii=False)
    try:
        number = work_store._fleet_number(store.home) if first["status"] == "missing" else None
        with _existing(store, write=first["status"] == "missing") as con:
            profile = work_broker.profile_of(store.home)
            found = _lookup(con, key, profile)
            if found["status"] in ("recorded", "pending"):
                actual = con.execute("SELECT choices FROM proposals WHERE id=?", (found["id"],)).fetchone()
                if actual["choices"] != encoded:
                    return _refuse("conflict")
                return found
            if found["status"] != "missing":
                return found
            # A concurrent withdrawal after preflight must not create a new ask.
            if first["status"] != "missing":
                return _refuse("conflict")
            if not _can_create(con):
                return _disabled()
            if con.execute("SELECT count(*) FROM proposals WHERE status='open' AND chat=''").fetchone()[0] >= max_open:
                return {"ok": False, "error": "too_many_open", "authorizes_execution": False}
            item = store._allocate_proposal_id(con, number)
            con.execute("INSERT INTO proposals (id,text,created_at,choices,recommended,source,source_id,decision_binding,decision_profile) "
                        "VALUES (?,?,?,?,?,?,?,?,?)", (item, text, time.time(), encoded, recommended, SOURCE, key, str(uuid4()), profile))
            return _result("pending", id=item, created=True)
    except (OSError, sqlite3.Error, ValueError) as exc:
        logger.warning("Scoped question unavailable (%s)", getattr(exc, "sqlite_errorname", type(exc).__name__))
        return _refuse("unavailable")


def _uuid(value):
    return isinstance(value, str) and bool(UUID.fullmatch(value))


def record(store, item, body, *, actor):
    """Only the first-party operator HTTP route calls this; never app_act or a tool."""
    fields = {"event_id", "scope", "choice", "binding", "profile"}
    if (not actor or not ITEM.fullmatch(item) or not isinstance(body, dict) or
            set(body) not in (fields, fields | {"replaces_event_id"})):
        return _refuse("invalid")
    event, choice, previous = body["event_id"], body["choice"], body.get("replaces_event_id")
    if (not _uuid(event) or ("replaces_event_id" in body and (not _uuid(previous) or previous == event))
            or not _uuid(body["binding"]) or not isinstance(choice, str) or not 1 <= len(choice) <= 60):
        return _refuse("invalid")
    profile = work_broker.profile_of(store.home)
    if body["profile"] != profile:
        return _refuse("not_now")
    try:
        key = _key(body["scope"])
        with _existing(store, write=True) as con:
            row = con.execute("SELECT * FROM proposals WHERE id=? AND source=? AND source_id=? AND decision_binding=?",
                              (item, SOURCE, key, body["binding"])).fetchone()
            if row is None:
                return _refuse("not_now")
            state = _lookup(con, key, profile)
            saved = con.execute("SELECT * FROM item_decision_events WHERE event_id=?", (event,)).fetchone()
            if saved is not None:
                if (saved["proposal_id"], saved["profile"], saved["scope"], saved["choice"],
                        saved["replaces_event_id"], saved["actor"]) != (item, profile, key, choice, previous, actor):
                    return _refuse("conflict")
                if state["status"] != "recorded":
                    return _refuse("unavailable")
                return _receipt(saved, current=state["event_id"] == event)
            if choice not in work_store.proposal_choices(dict(row)):
                return _refuse("invalid")
            if state.get("id") != item:
                return state if not state["ok"] else _refuse("not_now")
            if state["status"] not in ("pending", "recorded") or state.get("event_id") != previous:
                return _refuse("conflict")
            now = time.time()
            con.execute("INSERT INTO item_decision_events VALUES (?,?,?,?,?,?,?,?)",
                        (event, item, profile, key, choice, actor, previous, now))
            con.execute("UPDATE proposals SET status='recorded', answer=?, answered_at=? WHERE id=?", (choice, now, item))
            return _lookup(con, key, profile)
    except ValueError:
        return _refuse("invalid")
    except (OSError, sqlite3.Error):
        return _refuse("unavailable")


def history(store, scope):
    key = _key(scope)
    with _existing(store) as con:
        profile = work_broker.profile_of(store.home)
        state = _lookup(con, key, profile)
        if not state["ok"]:
            raise sqlite3.OperationalError("item decision store unavailable")
        return [_receipt(row, current=row["event_id"] == state.get("event_id")) for row in con.execute(
            "SELECT * FROM item_decision_events WHERE scope=? AND profile=? ORDER BY recorded_at,event_id", (key, profile))]
