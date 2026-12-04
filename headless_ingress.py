"""Headless reversible-question ingress into the originating profile's own Needs you feed.

Called by the profile's owner authority only: the profile is the ``Store``'s own home, never a
caller field. A producer is a registered (source type, producer, action class); the question's
source (Kanban claim, cron fire, bound Macro ACP admission) is validated against that source's
own authority by an adapter, at create, at feed read-back and at answer. Nothing here approves,
executes or calls back: an answer is data in a source-scoped receipt, read only by the same
profile and source object. No other profile's store is touched, no blocker comment is read.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Optional

from . import work_store

ACTION_CLASS = "reversible_question"
ALLOWED_FIELDS = {"producer", "action_class", "source_type", "source", "question_id", "text", "choices",
                  "recommended", "mode"}
TEXT_MAX, CHOICE_MAX = 1000, 80
SOURCE_OPEN, SOURCE_FREE = "headless", "headless_free"
SOURCES = (SOURCE_OPEN, SOURCE_FREE)
# Non-answerable reminders/reports: a proposals row with no choices whose only action is dismiss.
SOURCE_NOTICE = "headless_notice"
ALL_SOURCES = SOURCES + (SOURCE_NOTICE,)
NOTICE_CLASSES = ("reminder", "report")
NOTICE_FIELDS = {"producer", "action_class", "source_type", "source", "notice_id", "title", "body",
                 "due_date", "link"}
NOTICE_TITLE_MAX, NOTICE_BODY_MAX, NOTICE_LINK_MAX = 200, 2000, 500
_DDL = (
    "CREATE TABLE IF NOT EXISTS headless_questions (key TEXT PRIMARY KEY, source_type TEXT NOT NULL, "
    "source_ref TEXT NOT NULL, question_id TEXT NOT NULL, digest TEXT NOT NULL, epoch TEXT NOT NULL, "
    "revision INTEGER NOT NULL DEFAULT 1, proposal TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open', "
    "created_at REAL NOT NULL, source TEXT NOT NULL DEFAULT '{}')",
    "CREATE TABLE IF NOT EXISTS headless_notices (key TEXT PRIMARY KEY, producer TEXT NOT NULL, "
    "klass TEXT NOT NULL, payload TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS headless_receipts (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, "
    "kind TEXT NOT NULL, proposal TEXT NOT NULL, revision INTEGER NOT NULL, status TEXT NOT NULL DEFAULT '', "
    "answer TEXT NOT NULL DEFAULT '', at REAL NOT NULL, acked_at REAL NOT NULL DEFAULT 0, "
    "UNIQUE (key, kind, revision))",
)


class Refusal(Exception):
    def __init__(self, code: str, note: str = "") -> None:
        super().__init__(code)
        self.code, self.note = code, note

    def as_dict(self) -> dict:
        return {"ok": False, "error": self.code, "note": self.note}


# ---------------------------------------------------------------- source adapters

class Adapter:
    """Validates a source object against its own authority. ``epoch`` is what ownership is
    pinned to at create; ``check`` raises Refusal when the source is no longer that owner."""
    source_type = ""

    def ref(self, source: dict) -> str:
        raise NotImplementedError

    def epoch(self, source: dict) -> str:
        raise NotImplementedError

    def check(self, source: dict, epoch: str, *, answering: bool) -> None:
        raise NotImplementedError

    def check_payload(self, payload: dict) -> None:
        """Optional extra grant check on the whole payload; default none."""

    def check_replay(self, source: dict) -> None:
        """Authority a producer must hold again before any notice response (including a replay of an
        accepted key) exposes a receipt or card. Default none: cron notices outlive their run."""

    def authorize_notice(self, payload: dict):
        """Authority for one notice call, evaluated before any response exposes a receipt or card.
        Returns the epoch to pin on a new admission, or None to derive it via epoch()/check().
        Default: check_payload then check_replay (separate reads; fine for non-mutable authorities)."""
        self.check_payload(payload)
        self.check_replay(payload["source"])
        return None

    def needs_delivery(self, source: dict, epoch: str) -> bool:
        return False

    def deliver(self, source: dict, epoch: str, receipt: str, body: str) -> Optional[str]:
        """Durable destination write; None when this source has no destination (receipt only)."""
        return None


class KanbanAdapter(Adapter):
    """Exact board + task + claim event + run + assignment, read from the owner's own Kanban DB
    (read-only). Live: the task is running under the same claim. Waiting (after a normal worker
    end): the task is ``blocked`` with ``block_kind = needs_input``, its latest run is the pinned
    run, and the newest lifecycle event is a typed ``blocked`` event of that run's own needs_input
    kind (no blocker-text parsing). Any reassignment since creation (even a round trip back to the
    same profile), unblock, completion, archive, reclaim or newer run invalidates it."""
    source_type = "kanban"
    LIFECYCLE = ("claimed", "blocked", "unblocked", "completed", "archived", "reclaimed", "crashed",
                 "gave_up", "timed_out", "released", "spawn_failed")

    def __init__(self, db: Path, board: str, profile: str) -> None:
        self.db, self.board, self.profile = Path(db), board, profile

    def ref(self, source):
        return json.dumps([self.board, str(source["task_id"])])

    def _read(self, source):
        tid = str(source["task_id"])
        with closing(sqlite3.connect(self.db.resolve().as_uri() + "?mode=ro", uri=True)) as con:
            con.row_factory = sqlite3.Row
            task = con.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
            last = con.execute("SELECT MAX(id) FROM task_runs WHERE task_id = ?", (tid,)).fetchone()[0]
            assigned = con.execute("SELECT COALESCE(MAX(id), 0) FROM task_events WHERE task_id = ? AND kind = 'assigned'",
                                   (tid,)).fetchone()[0]
            marks = ",".join("?" * len(self.LIFECYCLE))
            newest = con.execute(f"SELECT * FROM task_events WHERE task_id = ? AND kind IN ({marks}) "
                                 "ORDER BY id DESC LIMIT 1", (tid, *self.LIFECYCLE)).fetchone()
            claim = con.execute("SELECT * FROM task_events WHERE task_id = ? AND kind = 'claimed' AND run_id = ? "
                                "ORDER BY id DESC LIMIT 1", (tid, source.get("run_id"))).fetchone()
        return task, last, assigned, newest, claim

    @staticmethod
    def _typed_wait(newest, run_id):
        if newest is None or newest["kind"] != "blocked" or newest["run_id"] != run_id:
            return False
        try:
            return json.loads(newest["payload"] or "{}").get("kind") == "needs_input"
        except ValueError:
            return False

    def epoch(self, source):
        if str(source.get("board", self.board)) != self.board:
            raise Refusal("wrong_scope", "different board")
        task, _, assigned, _, claim = self._read(source)
        if task is None or task["assignee"] != self.profile:
            raise Refusal("wrong_scope", "task is not this profile's")
        if (task["status"] != "running" or task["current_run_id"] != source.get("run_id")
                or task["claim_lock"] != source.get("claim_lock") or claim is None):
            raise Refusal("stale_source", "claim is not the live run")
        return json.dumps([self.board, task["assignee"], source["run_id"], claim["id"], assigned])

    def check(self, source, epoch, *, answering):
        """``answering`` is kept for the old call shape: it means a typed wait is acceptable. Every
        read (create, feed, list, reply, consume) of a Kanban question accepts live or typed wait."""
        board, assignee, run_id, claim_id, assigned_at = json.loads(epoch)
        task, last, assigned, newest, claim = self._read(source)
        if task is None or board != self.board or str(source.get("board", board)) != board:
            raise Refusal("wrong_scope", "board or task differs")
        if task["assignee"] != assignee or assignee != self.profile or assigned != assigned_at:
            raise Refusal("reassigned", "task owner changed since the question was asked")
        if source.get("run_id") != run_id or claim is None or claim["id"] != claim_id:
            raise Refusal("wrong_scope", "run or claim event differs")
        live = (task["status"] == "running" and task["current_run_id"] == run_id
                and task["claim_lock"] == source.get("claim_lock"))
        waiting = (task["status"] == "blocked" and task["block_kind"] == "needs_input"
                   and task["current_run_id"] is None and last == run_id and self._typed_wait(newest, run_id))
        if not (live or waiting):
            raise Refusal("stale_source", f"task is {task['status']}" + ("" if task["status"] != "blocked" else " without a typed needs_input wait"))


    # -- supported continuation: one comment on the exact parked task, written through Kanban's own
    # guarded write primitives (IMMEDIATE txn + add_comment). Never unblocks, claims or assigns.
    MARK = "[conduit-needs-you-answer receipt="

    def _kanban(self):
        import sys
        try:
            from hermes_cli import kanban_db, kanban_db_connect
        except ImportError:
            src = str(Path.home() / ".hermes" / "hermes-agent")
            if src not in sys.path:
                sys.path.append(src)
            from hermes_cli import kanban_db, kanban_db_connect
        return kanban_db, kanban_db_connect

    def needs_delivery(self, source, epoch):
        """True only while the task is parked in its typed wait; a live claim reads the receipt itself."""
        try:
            self.check(source, epoch, answering=True)
            task = self._read(source)[0]
        except (Refusal, KeyError, TypeError, OSError, ValueError, sqlite3.Error):
            return False
        return task["status"] == "blocked"

    def _exact_wait(self, con, epoch, source):
        """Same comparison as check(), on the writer's own connection inside its write lock."""
        board, assignee, run_id, claim_id, assigned_at = json.loads(epoch)
        tid = str(source["task_id"])
        task = con.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
        if task is None or board != self.board or str(source.get("board", board)) != board:
            raise Refusal("wrong_scope", "board or task differs")
        last = con.execute("SELECT MAX(id) FROM task_runs WHERE task_id = ?", (tid,)).fetchone()[0]
        assigned = con.execute("SELECT COALESCE(MAX(id), 0) FROM task_events WHERE task_id = ? AND kind = 'assigned'",
                               (tid,)).fetchone()[0]
        marks = ",".join("?" * len(self.LIFECYCLE))
        newest = con.execute(f"SELECT * FROM task_events WHERE task_id = ? AND kind IN ({marks}) "
                             "ORDER BY id DESC LIMIT 1", (tid, *self.LIFECYCLE)).fetchone()
        claim = con.execute("SELECT id FROM task_events WHERE task_id = ? AND kind = 'claimed' AND run_id = ? "
                            "ORDER BY id DESC LIMIT 1", (tid, run_id)).fetchone()
        if task["assignee"] != assignee or assignee != self.profile or assigned != assigned_at:
            raise Refusal("reassigned", "task owner changed since the question was asked")
        if source.get("run_id") != run_id or claim is None or claim["id"] != claim_id:
            raise Refusal("wrong_scope", "run or claim event differs")
        if task["status"] == "running" and task["current_run_id"] == run_id:
            return tid, None  # live claim: no parked destination, the worker consumes the receipt
        if not (task["status"] == "blocked" and task["block_kind"] == "needs_input"
                and task["current_run_id"] is None and last == run_id and self._typed_wait(newest, run_id)):
            raise Refusal("stale_source", "task is not in the exact needs_input wait")
        return tid, newest["id"]

    def deliver(self, source, epoch, receipt, body):
        kb, kc = self._kanban()
        mark = f"{self.MARK}{receipt}]"
        con = kc.connect(self.db)
        try:
            con.row_factory = sqlite3.Row
            with kc.write_txn(con):
                tid, blocked_event = self._exact_wait(con, epoch, source)
                if blocked_event is None:
                    return None
                if not any(r[0].startswith(mark) for r in
                           con.execute("SELECT body FROM task_comments WHERE task_id = ?", (tid,))):
                    kb.add_comment(con, tid, "conduit", f"{mark}\n{body}\n[blocked_event={blocked_event}]")
        finally:
            con.close()
        # Durable readback on a fresh read-only connection, before anything is acknowledged.
        with closing(sqlite3.connect(self.db.resolve().as_uri() + "?mode=ro", uri=True)) as ro:
            rows = [r for r in ro.execute("SELECT id, body FROM task_comments WHERE task_id = ?", (tid,))
                    if r[1].startswith(mark)]
        if len(rows) != 1:
            raise Refusal("readback_failed", f"expected one receipt comment, found {len(rows)}")
        return str(rows[0][0])


class CronAdapter(Adapter):
    """Profile-owned job plus canonical execution (fire) id; the job must stay enabled and the
    execution must belong to it. A later independent fire is a different key."""
    source_type = "cron"

    def __init__(self, jobs: Path, executions: Path) -> None:
        self.jobs, self.executions = Path(jobs), Path(executions)

    def ref(self, source):
        return json.dumps([str(source["job_id"]), str(source["execution_id"])])

    def _job(self, job_id):
        data = json.loads(self.jobs.read_text())
        return next((j for j in data.get("jobs", []) if j.get("id") == job_id), None)

    def _exec(self, source):
        with closing(sqlite3.connect(self.executions.resolve().as_uri() + "?mode=ro", uri=True)) as con:
            con.row_factory = sqlite3.Row
            return con.execute("SELECT * FROM executions WHERE id = ?", (str(source["execution_id"]),)).fetchone()

    def epoch(self, source):
        self.check(source, json.dumps([source["job_id"], source["execution_id"]]), answering=False)
        run = self._exec(source)
        if run["status"] not in ("claimed", "running"):
            raise Refusal("stale_source", "fire is not live")
        return json.dumps([source["job_id"], source["execution_id"]])

    def check(self, source, epoch, *, answering):
        job_id, fire = json.loads(epoch)
        if (source.get("job_id"), source.get("execution_id")) != (job_id, fire):
            raise Refusal("wrong_scope", "job or fire differs")
        job = self._job(job_id)
        if job is None or not job.get("enabled", True) or job.get("state") in ("paused", "disabled"):
            raise Refusal("stale_source", "job is gone or disabled")
        run = self._exec(source)
        if run is None or run["job_id"] != job_id:
            raise Refusal("wrong_scope", "fire is not this job's")
        if not answering and run["status"] not in ("claimed", "running"):
            raise Refusal("stale_source", "fire is not live")
        if run["status"] in ("cancelled", "missed"):
            raise Refusal("stale_source", "fire was cancelled")


class ScheduledWindowAdapter(Adapter):
    """Owner-registered scheduled producer (e.g. an unattended LaunchAgent) whose notice is keyed by
    the *window it reports on*, not by the fire that carried it, so a later fire replaying the same
    window gets the same key (replayed) instead of a second card. Authority is a binding in the
    profile's own bindings file: job, owner profile, one exact target, the only action classes it may
    write, and an enabled flag. Wrong owner, wrong target, a producer registry wider than the binding,
    unknown source fields and a disabled binding all refuse. There is no fallback target."""
    source_type = "scheduled_window"
    SOURCE_FIELDS = {"job_id", "window_id", "target"}
    WINDOW_ID_MAX = 100

    def __init__(self, bindings: Path, profile: str, target: str) -> None:
        self.bindings, self.profile, self.target = Path(bindings), profile, target

    def _binding(self, job_id):
        """One typed snapshot of the job's binding, or a structured refusal if the file or the
        entry is malformed. Never returns a partially trusted entry."""
        try:
            data = json.loads(self.bindings.read_text())
            items = data["bindings"]
            if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
                raise ValueError("bindings shape")
            b = next((i for i in items if i.get("job_id") == job_id), None)
            if b is not None:
                classes = b.get("classes", [])
                if not isinstance(classes, list) or not all(isinstance(c, str) for c in classes) \
                        or not isinstance(b.get("producer"), str) \
                        or not all(isinstance(b.get(k), str) for k in ("owner", "target")):
                    raise ValueError("binding fields")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise Refusal("stale_source", "binding unreadable or malformed")
        return b

    def _scope(self, source):
        if not isinstance(source, dict) or set(source) != self.SOURCE_FIELDS:
            raise Refusal("invalid_payload", "source must be exactly job_id, window_id, target")
        job, win = source["job_id"], source["window_id"]
        if not all(isinstance(v, str) and v for v in (job, win, source["target"])) or win != win.strip() \
                or len(win) > self.WINDOW_ID_MAX or any(ord(c) < 33 for c in win):
            raise Refusal("invalid_payload", "source fields")
        return job, win

    def ref(self, source):
        job, win = self._scope(source)
        return json.dumps([job, win])

    def epoch(self, source):
        self.check(source, "", answering=False)
        return json.dumps([source["job_id"], self.profile, self.target])

    def check(self, source, epoch, *, answering):
        job, _ = self._scope(source)
        if source["target"] != self.target:
            raise Refusal("wrong_scope", "target is not this profile's own Needs you feed")
        b = self._binding(job)
        if b is None or b.get("enabled") is not True:
            raise Refusal("stale_source", "no enabled binding for this job")
        if b.get("owner") != self.profile or b.get("target") != self.target:
            raise Refusal("wrong_scope", "binding owner or target differs")
        if epoch and json.loads(epoch) != [job, self.profile, self.target]:
            raise Refusal("wrong_scope", "binding changed")

    def check_replay(self, source):
        self.check(source, "", answering=False)

    def authorize_notice(self, payload):
        """Full scheduled authority (target, owner, enabled, producer, class) from ONE read of the
        bindings file, so a replacement mid-validation cannot mix two versions. The epoch is built
        from the same snapshot and used for admission, so no later re-read is needed."""
        source = payload["source"]
        job, _ = self._scope(source)
        if source["target"] != self.target:
            raise Refusal("wrong_scope", "target is not this profile's own Needs you feed")
        b = self._binding(job)  # the single snapshot read
        self._verify(b, payload)
        return json.dumps([job, self.profile, self.target])

    def _verify(self, b, payload):
        if b is None or b.get("enabled") is not True:
            raise Refusal("stale_source", "no enabled binding for this job")
        if b.get("owner") != self.profile or b.get("target") != self.target:
            raise Refusal("wrong_scope", "binding owner or target differs")
        if payload.get("producer") != b.get("producer") or payload.get("action_class") not in set(b.get("classes", [])):
            raise Refusal("hard_gated", "producer or class is outside the binding")

    def check_payload(self, payload):
        b = self._binding(payload["source"]["job_id"])
        if b is None:
            raise Refusal("stale_source", "no enabled binding for this job")
        allowed = set(b.get("classes", []))
        if payload.get("producer") != b.get("producer") or payload.get("action_class") not in allowed:
            raise Refusal("hard_gated", "producer or class is outside the binding")


class MacroAcpAdapter(Adapter):
    """Only an explicitly configured Macro binding (profile, ACP session, admission id) whose
    admission is the session's newest source=acp admission. No binding: refuse."""
    source_type = "macro_acp"

    def __init__(self, bindings: Path, state_db: Path, profile: str) -> None:
        self.bindings, self.state, self.profile = Path(bindings), Path(state_db), profile

    def ref(self, source):
        return json.dumps([str(source["session_id"])])

    def _bound(self, source):
        try:
            rows = json.loads(self.bindings.read_text()).get("macro_acp", [])
        except (OSError, ValueError):
            rows = []
        return any(r.get("profile") == self.profile and r.get("session_id") == source.get("session_id")
                   for r in rows)

    def epoch(self, source):
        self.check(source, json.dumps([source["session_id"], source["admission_id"]]), answering=False)
        return json.dumps([source["session_id"], source["admission_id"]])

    def check(self, source, epoch, *, answering):
        sid, admission = json.loads(epoch)
        if (source.get("session_id"), source.get("admission_id")) != (sid, admission):
            raise Refusal("wrong_scope", "session or admission differs")
        if not self._bound(source):
            raise Refusal("unbound", "no configured Macro binding for this session")
        with closing(sqlite3.connect(self.state.resolve().as_uri() + "?mode=ro", uri=True)) as con:
            con.row_factory = sqlite3.Row
            newest = con.execute("SELECT * FROM session_admissions WHERE target_session_id = ? "
                                 "ORDER BY seq DESC LIMIT 1", (sid,)).fetchone()
            mine = con.execute("SELECT * FROM session_admissions WHERE admission_id = ? AND target_session_id = ?",
                               (admission, sid)).fetchone()
        if mine is None:
            raise Refusal("stale_source", "admission unknown")
        if newest["admission_id"] != admission:
            raise Refusal("stale_source", "admission replaced")
        if mine["status"] == "terminal" and not answering:
            raise Refusal("stale_source", "admission closed")


# ---------------------------------------------------------------- payload

def _digest(parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def validate_payload(payload: dict, producers: dict) -> dict:
    """Exact, never normalized: unknown fields, going-ahead/approval/callback fields, and any
    out-of-range text refuse. Eligibility is the registry's, not the wording's."""
    if not isinstance(payload, dict):
        raise Refusal("invalid_payload")
    extra = set(payload) - ALLOWED_FIELDS
    if extra:
        raise Refusal("invalid_payload", f"unknown fields: {sorted(extra)}")
    allowed = (producers.get(payload.get("source_type")) or {}).get(payload.get("producer"))
    if not allowed:
        raise Refusal("unregistered_producer")
    if payload.get("action_class") != ACTION_CLASS or ACTION_CLASS not in allowed:
        raise Refusal("hard_gated", "only the registered reversible-question class is accepted")
    text, mode = payload.get("text"), payload.get("mode")
    choices, rec = payload.get("choices", []), payload.get("recommended", "")
    if not isinstance(payload.get("question_id"), str) or not payload["question_id"].strip():
        raise Refusal("invalid_payload", "question_id")
    if not isinstance(text, str) or not text or text != text.strip() or len(text) > TEXT_MAX \
            or any(ord(c) < 32 and c not in "\n" for c in text):
        raise Refusal("invalid_payload", "text")
    if mode == "free_text":
        if choices or rec:
            raise Refusal("invalid_payload", "free_text takes no choices or recommendation")
    elif mode == "choices":
        if (not isinstance(choices, list) or not 2 <= len(choices) <= 4
                or any(not isinstance(c, str) or not c or c != c.strip() or len(c) > CHOICE_MAX for c in choices)
                or len({c.casefold() for c in choices}) != len(choices)):
            raise Refusal("invalid_payload", "choices")
        if rec and rec not in choices:
            raise Refusal("invalid_payload", "recommended is not a choice")
    else:
        raise Refusal("invalid_payload", "mode")
    return {"text": text, "choices": list(choices), "recommended": rec, "mode": mode}



# ---------------------------------------------------------------- notices (reminders / reports)

def validate_notice(payload: dict, producers: dict) -> dict:
    """Exact, never normalized. A notice carries title/body/optional due_date/optional link and
    nothing that can be answered: no choices, recommendation, approval, callback or going-ahead."""
    import datetime as _dt
    if not isinstance(payload, dict):
        raise Refusal("invalid_payload")
    extra = set(payload) - NOTICE_FIELDS
    if extra:
        raise Refusal("invalid_payload", f"unknown fields: {sorted(extra)}")
    allowed = (producers.get(payload.get("source_type")) or {}).get(payload.get("producer"))
    if not allowed:
        raise Refusal("unregistered_producer")
    klass = payload.get("action_class")
    if klass not in NOTICE_CLASSES or klass not in allowed:
        raise Refusal("hard_gated", "only a registered reminder or report class is accepted")
    nid, title, body = payload.get("notice_id"), payload.get("title"), payload.get("body")
    if not isinstance(nid, str) or not nid.strip() or nid != nid.strip() or len(nid) > 200:
        raise Refusal("invalid_payload", "notice_id")
    if not isinstance(title, str) or not title or title != title.strip() or len(title) > NOTICE_TITLE_MAX \
            or any(ord(c) < 32 for c in title):
        raise Refusal("invalid_payload", "title")
    if not isinstance(body, str) or not body or body != body.strip() or len(body) > NOTICE_BODY_MAX \
            or any(ord(c) < 32 and c not in "\n" for c in body):
        raise Refusal("invalid_payload", "body")
    out = {"class": klass, "title": title, "body": body}
    due = payload.get("due_date")
    if due is not None:
        if klass != "reminder" or not isinstance(due, str):
            raise Refusal("invalid_payload", "due_date")
        try:
            _dt.datetime.fromisoformat(due.replace("Z", "+00:00"))
        except ValueError:
            raise Refusal("invalid_payload", "due_date") from None
        out["due_date"] = due
    link = payload.get("link")
    if link is not None:
        if not isinstance(link, str) or not link.startswith(("https://", "http://")) or len(link) > NOTICE_LINK_MAX \
                or any(c.isspace() for c in link):
            raise Refusal("invalid_payload", "link")
        out["link"] = link
    return out


def notice_text(n: dict) -> str:
    due = f"\nDue: {n['due_date']}" if n.get("due_date") else ""
    return f"{n['title']}\n{n['body']}{due}"

# ---------------------------------------------------------------- ingress

class Ingress:
    def __init__(self, store: work_store.Store, adapters: dict[str, Adapter], producers: dict) -> None:
        self.store, self.adapters, self.producers = store, adapters, producers

    def _key(self, stype, ref, qid):
        return _digest([str(self.store.home.resolve()), stype, ref, qid])

    def create(self, payload: dict) -> dict:
        try:
            exact = validate_payload(payload, self.producers)
            stype = payload["source_type"]
            adapter = self.adapters.get(stype)
            if adapter is None or not isinstance(payload.get("source"), dict):
                raise Refusal("unbound", "no adapter for this source")
            source, qid = payload["source"], payload["question_id"]
            try:
                ref = adapter.ref(source)
                key = self._key(stype, ref, qid)
                epoch = adapter.epoch(source)
            except (KeyError, TypeError, OSError, ValueError, sqlite3.Error) as exc:
                raise Refusal("stale_source", f"source unreadable: {type(exc).__name__}") from exc
            digest = _digest([exact, epoch])
            return self._publish(key, stype, ref, qid, digest, epoch, exact, adapter, source)
        except Refusal as r:
            return r.as_dict()

    def _publish(self, key, stype, ref, qid, digest, epoch, exact, adapter, source) -> dict:
        with self.store._db() as con:
            for ddl in _DDL:
                con.execute(ddl)
            row = con.execute("SELECT * FROM headless_questions WHERE key = ?", (key,)).fetchone()
            if row is not None:
                if row["state"] == "withdrawn":
                    return {"ok": False, "error": "withdrawn", "note": "question was withdrawn"}
                if row["digest"] != digest:
                    return {"ok": False, "error": "conflict", "note": "same key, different payload or owner"}
                rec = con.execute("SELECT * FROM headless_receipts WHERE key = ? AND kind = 'accepted'",
                                  (key,)).fetchone()
                return {"ok": True, "replayed": True, "key": key, "id": row["proposal"], "revision": row["revision"],
                        "accepted_at": rec["at"]}
            # Revalidate under the write lock; a change in between refuses to commit.
            try:
                adapter.check(source, epoch, answering=False)
            except Refusal as r:
                return r.as_dict()
            number_row = con.execute("SELECT value FROM meta WHERE key = 'next_P'").fetchone()
            number = int(number_row["value"]) if number_row else 1
            con.execute("INSERT INTO meta (key, value) VALUES ('next_P', ?) ON CONFLICT(key) DO UPDATE SET value = ?",
                        (str(number + 1), str(number + 1)))
            pid, now = f"P{number}", time.time()
            con.execute("INSERT INTO proposals (id, ref, also, text, new, created_at, chat, choices, recommended, "
                        "going_ahead, source, source_id) VALUES (?, '', '', ?, '', ?, '', ?, ?, 0, ?, ?)",
                        (pid, exact["text"], now, json.dumps(exact["choices"], ensure_ascii=False),
                         exact["recommended"], SOURCE_FREE if exact["mode"] == "free_text" else SOURCE_OPEN, key))
            con.execute("INSERT INTO headless_questions (key, source_type, source_ref, question_id, digest, epoch, "
                        "revision, proposal, state, created_at, source) VALUES (?, ?, ?, ?, ?, ?, 1, ?, 'open', ?, ?)",
                        (key, stype, ref, qid, digest, epoch, pid, now, json.dumps(source, sort_keys=True)))
            con.execute("INSERT INTO headless_receipts (key, kind, proposal, revision, at) VALUES (?, 'accepted', ?, 1, ?)",
                        (key, pid, now))
        return {"ok": True, "replayed": False, "key": key, "id": pid, "revision": 1, "accepted_at": now}

    # -- shared
    def _meta(self, key):
        with self.store._db(write=False) as con:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'headless_questions'").fetchone():
                return None
            row = con.execute("SELECT * FROM headless_questions WHERE key = ?", (key,)).fetchone()
        return dict(row) if row else None

    def withdraw(self, key: str, why: str = "withdrawn") -> None:
        with self.store._db() as con:
            row = con.execute("SELECT * FROM headless_questions WHERE key = ?", (key,)).fetchone()
            if row and row["state"] == "open":
                con.execute("UPDATE headless_questions SET state = 'withdrawn' WHERE key = ?", (key,))
                con.execute("UPDATE proposals SET status = 'withdrawn', answered_at = ? WHERE id = ? AND status = 'open'",
                            (time.time(), row["proposal"]))

    def revoke_if_stale(self, key: str, source: Optional[dict] = None) -> Optional[Refusal]:
        meta = self._meta(key)
        if meta is None:
            return Refusal("unknown")
        if meta["state"] == "withdrawn":
            return Refusal("withdrawn")
        source = source if source is not None else json.loads(meta["source"])
        try:
            self.adapters[meta["source_type"]].check(source, meta["epoch"], answering=False)
        except Refusal as r:
            self.withdraw(key)
            return r
        except (KeyError, TypeError, OSError, ValueError, sqlite3.Error):
            self.withdraw(key)
            return Refusal("stale_source", "source unreadable")
        return None

    def sweep(self, sources: dict[str, dict]) -> list[str]:
        """Revoke every open headless question whose source is no longer its owner."""
        gone = []
        for key, source in sources.items():
            r = self.revoke_if_stale(key, source)
            if r is not None:
                gone.append(key)
        return gone

    def create_notice(self, payload: dict) -> dict:
        """Admit one reminder/report into this profile's own feed. Idempotent on (source object,
        notice_id): a retry after a timeout returns the same card without re-reading the source, so a
        source that finished meanwhile cannot lose or double the notice. Cron: the source is checked at
        admission only (wrong owner, stale, unbound refuse); an admitted notice stays until the user
        dismisses it, because a reminder outlives the run that made it, and a replay re-reads nothing.
        Scheduled window: every response that exposes a receipt or card, replay and conflict included,
        first needs the current binding (owner, target, enabled, producer, class) judged together from
        one read of the bindings file; new admission uses the same snapshot."""
        try:
            n = validate_notice(payload, self.producers)
            stype = payload["source_type"]
            adapter = self.adapters.get(stype)
            if adapter is None or not isinstance(payload.get("source"), dict):
                raise Refusal("unbound", "no adapter for this source")
            source, nid = payload["source"], payload["notice_id"]
            try:
                ref = adapter.ref(source)
                pinned_epoch = adapter.authorize_notice(payload)
            except (KeyError, TypeError, OSError, ValueError) as exc:
                raise Refusal("stale_source", f"source unreadable: {type(exc).__name__}") from exc
            key = self._key("notice:" + stype, ref, nid)
            digest = _digest([n, payload["producer"]])
            with self.store._db() as con:
                for ddl in _DDL:
                    con.execute(ddl)
                row = con.execute("SELECT * FROM headless_questions WHERE key = ?", (key,)).fetchone()
                if row is not None:
                    if row["digest"] != digest:
                        return {"ok": False, "error": "conflict", "note": "same key, different notice"}
                    rec = con.execute("SELECT * FROM headless_receipts WHERE key = ? AND kind = 'accepted'",
                                      (key,)).fetchone()
                    return {"ok": True, "replayed": True, "key": key, "id": row["proposal"],
                            "revision": row["revision"], "accepted_at": rec["at"], "state": row["state"]}
                try:
                    if pinned_epoch is None:
                        epoch = adapter.epoch(source)
                        adapter.check(source, epoch, answering=False)
                    else:
                        epoch = pinned_epoch
                except Refusal:
                    raise
                except (KeyError, TypeError, OSError, ValueError, sqlite3.Error) as exc:
                    raise Refusal("stale_source", f"source unreadable: {type(exc).__name__}") from exc
                number_row = con.execute("SELECT value FROM meta WHERE key = 'next_P'").fetchone()
                number = int(number_row["value"]) if number_row else 1
                con.execute("INSERT INTO meta (key, value) VALUES ('next_P', ?) ON CONFLICT(key) DO UPDATE SET value = ?",
                            (str(number + 1), str(number + 1)))
                pid, now = f"P{number}", time.time()
                con.execute("INSERT INTO proposals (id, ref, also, text, new, created_at, chat, choices, recommended, "
                            "going_ahead, source, source_id) VALUES (?, '', '', ?, '', ?, '', '[]', '', 0, ?, ?)",
                            (pid, notice_text(n), now, SOURCE_NOTICE, key))
                con.execute("INSERT INTO headless_questions (key, source_type, source_ref, question_id, digest, epoch, "
                            "revision, proposal, state, created_at, source) VALUES (?, ?, ?, ?, ?, ?, 1, ?, 'open', ?, ?)",
                            (key, stype, ref, nid, digest, epoch, pid, now, json.dumps(source, sort_keys=True)))
                con.execute("INSERT INTO headless_notices (key, producer, klass, payload) VALUES (?, ?, ?, ?)",
                            (key, payload["producer"], n["class"], json.dumps(n, sort_keys=True, ensure_ascii=False)))
                con.execute("INSERT INTO headless_receipts (key, kind, proposal, revision, at) VALUES (?, 'accepted', ?, 1, ?)",
                            (key, pid, now))
            return {"ok": True, "replayed": False, "key": key, "id": pid, "revision": 1, "accepted_at": now, "state": "open"}
        except Refusal as r:
            return r.as_dict()
        except sqlite3.Error as exc:
            return {"ok": False, "error": "unavailable", "note": f"store busy: {type(exc).__name__}", "retry": True}

    def notice_readback(self, key: str) -> dict:
        """Exact (profile, key, P-id, revision, payload) read back from the native Needs you feed.
        Reading does not re-check the source; the card is exactly what was admitted."""
        from . import work_coord
        meta = self._meta(key)
        if meta is None:
            return {"ok": False, "error": "unknown"}
        with self.store._db(write=False) as con:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'headless_notices'").fetchone():
                return {"ok": False, "error": "unknown"}
            nrow = con.execute("SELECT * FROM headless_notices WHERE key = ?", (key,)).fetchone()
        if nrow is None:
            return {"ok": False, "error": "unknown"}
        if meta["state"] != "open":
            return {"ok": False, "error": meta["state"], "id": meta["proposal"]}
        card = next((work_coord.question_card(r) for r in work_coord.open_questions(self.store)
                     if r.get("source_id") == key and r["id"] == meta["proposal"]), None)
        if card is None:
            return {"ok": False, "error": "not_in_feed"}
        with self.store._db() as con:
            con.execute("INSERT OR IGNORE INTO headless_receipts (key, kind, proposal, revision, at) "
                        "VALUES (?, 'feed_readback', ?, ?, ?)", (key, meta["proposal"], meta["revision"], time.time()))
        return {"ok": True, "key": key, "id": card["id"], "revision": meta["revision"], "actions": card["actions"],
                "choices": card["choices"], "text": card["text"], "producer": nrow["producer"],
                "notice": json.loads(nrow["payload"]), "source": json.loads(meta["source"])}

    def notice_receipt(self, key: str) -> dict:
        """Noninteractive state: open, or dismissed (with when). Never an answer."""
        meta = self._meta(key)
        if meta is None:
            return {"ok": False, "error": "unknown"}
        with self.store._db(write=False) as con:
            rec = con.execute("SELECT at FROM headless_receipts WHERE key = ? AND kind = 'dismissed'", (key,)).fetchone()
        return {"ok": True, "key": key, "id": meta["proposal"], "state": meta["state"],
                "dismissed_at": rec["at"] if rec else None}

    def feed_readback(self, key: str, source: dict) -> dict:
        """Fact 2: the exact (profile, key, P-id, revision) read back from the native Needs you feed."""
        from . import work_coord
        stale = self.revoke_if_stale(key, source)
        if stale:
            return stale.as_dict()
        meta = self._meta(key)
        card = next((work_coord.question_card(r) for r in work_coord.open_questions(self.store)
                     if r.get("source_id") == key and r["id"] == meta["proposal"]), None)
        if card is None:
            return {"ok": False, "error": "not_in_feed"}
        with self.store._db() as con:
            con.execute("INSERT OR IGNORE INTO headless_receipts (key, kind, proposal, revision, at) "
                        "VALUES (?, 'feed_readback', ?, ?, ?)", (key, meta["proposal"], meta["revision"], time.time()))
        return {"ok": True, "key": key, "id": card["id"], "revision": meta["revision"], "actions": card["actions"],
                "choices": card["choices"], "text": card["text"]}

    def deliver(self, key: str) -> dict:
        """Continue an accepted native answer to its source destination (Kanban: one comment on the
        exact parked task). Idempotent per (key, revision): a retry after a lost acknowledgement or
        crash finds the existing destination comment and records the same receipt. The 'delivered'
        receipt is written only after the destination is read back. Revalidated at the
        destination under its own write lock; stale sources refuse and write nothing."""
        meta = self._meta(key)
        if meta is None:
            return {"ok": False, "error": "unknown"}
        adapter = self.adapters.get(meta["source_type"])
        if adapter is None:
            return {"ok": False, "error": "unavailable"}
        with self.store._db(write=False) as con:
            rec = con.execute("SELECT * FROM headless_receipts WHERE key = ? AND kind = 'answered' AND revision = ?",
                              (key, meta["revision"])).fetchone()
            done = con.execute("SELECT * FROM headless_receipts WHERE key = ? AND kind = 'delivered' AND revision = ?",
                               (key, meta["revision"])).fetchone()
        if rec is None:
            return {"ok": False, "error": "no_answer"}
        with self.store._db(write=False) as con:
            if con.execute("SELECT 1 FROM headless_receipts WHERE key = ? AND kind = 'abandoned' AND revision = ?",
                           (key, meta["revision"])).fetchone():
                return {"ok": False, "error": "stale_source", "note": "abandoned: source moved on"}
        if done is not None:
            return {"ok": True, "delivered": True, "replayed": True, "destination": done["status"]}
        receipt = _digest([key, meta["proposal"], meta["revision"]])[:16]
        body = f"Needs you answer ({meta['proposal']} r{meta['revision']}): {rec['answer']}"
        try:
            dest = adapter.deliver(json.loads(meta["source"]), meta["epoch"], receipt, body)
        except Refusal as r:
            return r.as_dict()
        except (KeyError, TypeError, OSError, ValueError, sqlite3.Error, ImportError) as exc:
            return {"ok": False, "error": "delivery_uncertain", "note": type(exc).__name__}
        if dest is None:
            return {"ok": True, "delivered": False, "note": "source has no destination"}
        with self.store._db() as con:
            con.execute("INSERT OR IGNORE INTO headless_receipts (key, kind, proposal, revision, status, at) "
                        "VALUES (?, 'delivered', ?, ?, ?, ?)", (key, meta["proposal"], meta["revision"], dest, time.time()))
        return {"ok": True, "delivered": True, "replayed": False, "destination": dest}

    TERMINAL = ("reassigned", "stale_source", "wrong_scope")

    def retry_pending(self) -> list[dict]:
        """Owner-native retry trigger (run on every native feed read and after a restart): re-deliver
        each answered, not-yet-delivered receipt of this profile. A live claim is a no-op (the worker
        reads the receipt itself); the answer waits and lands once the exact typed wait is parked.
        A source that moved on (reassigned, newer run, unblocked, other board/profile) is abandoned
        for good with a receipt, so it is neither retried nor delivered to a newer wait. A transient
        failure stays pending."""
        with self.store._db(write=False) as con:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'headless_receipts'").fetchone():
                return []
            keys = [r[0] for r in con.execute(
                "SELECT a.key FROM headless_receipts a WHERE a.kind = 'answered' AND NOT EXISTS (SELECT 1 FROM "
                "headless_receipts d WHERE d.key = a.key AND d.kind IN ('delivered', 'abandoned') "
                "AND d.revision = a.revision)")]
        out = []
        for k in keys:
            res = self.deliver(k)
            if res.get("error") in self.TERMINAL:
                meta = self._meta(k)
                if meta is not None:
                    with self.store._db() as con:
                        con.execute("INSERT INTO headless_receipts (key, kind, proposal, revision, status, at) "
                                    "VALUES (?, 'abandoned', ?, ?, ?, ?)",
                                    (k, meta["proposal"], meta["revision"], res["error"], time.time()))
            out.append(res)
        return out

    def consume(self, key: str, source: dict, *, ack: bool = False) -> dict:
        """The answer receipt, to the same profile's same source object only. Reading it does not
        authorize anything; an unacked read can be repeated, an acked one is not replayed."""
        meta = self._meta(key)
        if meta is None:
            return {"ok": False, "error": "unknown"}
        adapter = self.adapters.get(meta["source_type"])
        try:
            if adapter is None or adapter.ref(source) != meta["source_ref"]:
                raise Refusal("wrong_scope", "different source object")
            adapter.check(source, meta["epoch"], answering=True)
        except Refusal as r:
            return r.as_dict()
        except (KeyError, TypeError, OSError, ValueError, sqlite3.Error):
            return Refusal("stale_source", "source unreadable").as_dict()
        with self.store._db() as con:
            rec = con.execute("SELECT * FROM headless_receipts WHERE key = ? AND kind = 'answered' AND revision = ?",
                              (key, meta["revision"])).fetchone()
            if rec is None:
                return {"ok": False, "error": "no_answer"}
            if rec["acked_at"]:
                return {"ok": False, "error": "already_consumed", "note": "answer already acknowledged"}
            if ack:
                adapter = self.adapters.get(meta["source_type"])
                if adapter is not None and not con.execute(
                        "SELECT 1 FROM headless_receipts WHERE key = ? AND kind = 'delivered' AND revision = ?",
                        (key, meta["revision"])).fetchone() and adapter.needs_delivery(source, meta["epoch"]):
                    return {"ok": False, "error": "not_delivered", "note": "no ack before destination readback"}
                con.execute("UPDATE headless_receipts SET acked_at = ? WHERE id = ?", (time.time(), rec["id"]))
            return {"ok": True, "key": key, "id": rec["proposal"], "revision": rec["revision"],
                    "status": rec["status"], "answer": rec["answer"], "at": rec["at"], "acked": ack}


# ---------------------------------------------------------------- answer hook (called by work_coord.answer_tapped)

def is_headless(row: dict) -> bool:
    return row.get("source") in ALL_SOURCES


def answer_gate(ingress: "Ingress", row: dict, answer: str) -> Optional[dict]:
    """Refusal dict for a headless row's answer, or None. Approve/decline never apply; a stale,
    withdrawn or reassigned source is revoked and refused before anything is committed. A
    Kanban task that is explicitly waiting (blocked on this run) may still be answered."""
    if row.get("source") == SOURCE_NOTICE:  # a notice can only be dismissed, never answered
        if answer != "dismissed":
            return {"ok": False, "id": row["id"], "error": "not_answerable", "note": "a notice has no answer"}
        return None
    if answer in ("approved", "declined"):
        return {"ok": False, "id": row["id"], "error": "unknown_action", "note": "not an approval question"}
    meta = ingress._meta(row.get("source_id", ""))
    if meta is None or meta["state"] != "open" or meta["proposal"] != row["id"]:
        return {"ok": False, "id": row["id"], "error": "not_now", "note": "question is not live"}
    adapter = ingress.adapters.get(meta["source_type"])
    if adapter is None:  # not configured here: nothing is committed or revoked
        return {"ok": False, "id": row["id"], "error": "unavailable", "note": "source adapter is not configured"}
    try:
        adapter.check(json.loads(meta["source"]), meta["epoch"], answering=True)
    except (Refusal, KeyError, TypeError, OSError, ValueError, sqlite3.Error) as exc:
        ingress.withdraw(meta["key"])
        return {"ok": False, "id": row["id"], "error": getattr(exc, "code", "stale_source"), "note": "source is no longer current"}
    return None


def record_answer(con: sqlite3.Connection, row: dict) -> None:
    """Inside the answer's own transaction: the source receipt is committed with the answer."""
    status, answer = row["status"], row["answer"]
    meta = con.execute("SELECT * FROM headless_questions WHERE key = ? AND proposal = ? AND state = 'open'",
                       (row.get("source_id"), row["id"])).fetchone()
    if meta is None:
        raise sqlite3.IntegrityError("headless question is not open")
    con.execute("UPDATE headless_questions SET state = ? WHERE key = ?", ("answered" if status == "answered" else "dismissed", meta["key"]))
    if row.get("source") == SOURCE_NOTICE:
        con.execute("INSERT INTO headless_receipts (key, kind, proposal, revision, status, at) "
                    "VALUES (?, 'dismissed', ?, ?, 'dismissed', ?)", (meta["key"], row["id"], meta["revision"], time.time()))
        return
    if status == "answered":  # dismissal is not an answer: no receipt
        con.execute("INSERT INTO headless_receipts (key, kind, proposal, revision, status, answer, at) "
                    "VALUES (?, 'answered', ?, ?, ?, ?, ?)", (meta["key"], row["id"], meta["revision"], status, answer, time.time()))


def for_home(home: Path) -> Optional[Ingress]:
    """This profile's ingress from its own ``headless_ingress.json`` (producers registry and the
    source locations); None when the profile has not configured one. Profile is the home itself."""
    home = Path(home)
    try:
        cfg = json.loads((home / "headless_ingress.json").read_text())
    except (OSError, ValueError):
        return None
    adapters: dict[str, Adapter] = {}
    profile = str(home.resolve())
    if cfg.get("kanban"):
        adapters["kanban"] = KanbanAdapter(Path(cfg["kanban"]["db"]), cfg["kanban"].get("board", "default"),
                                           cfg["kanban"]["assignee"])
    if cfg.get("cron"):
        adapters["cron"] = CronAdapter(Path(cfg["cron"]["jobs"]), Path(cfg["cron"]["executions"]))
    if cfg.get("macro_acp"):
        adapters["macro_acp"] = MacroAcpAdapter(Path(cfg["macro_acp"]["bindings"]), Path(cfg["macro_acp"]["state_db"]),
                                                cfg["macro_acp"].get("profile", profile))
    producers = cfg.get("producers", {})
    if cfg.get("scheduled_window"):
        w = cfg["scheduled_window"]
        adapters["scheduled_window"] = ScheduledWindowAdapter(Path(w["bindings"]), w.get("profile", profile),
                                                              w["target"])  # explicit, no fallback
        # A registry grant wider than the binding is refused at the source: the registry may only
        # list classes the binding itself allows (checked per call in check_payload).
    return Ingress(work_store.Store(home), adapters, producers)


def submit_notice(home: Path, payload: dict, *, attempts: int = 3, pause_s: float = 0.2) -> dict:
    """Producer-facing call, run in the producer's own process under its own profile home.
    Retries only ``unavailable`` (store busy / ingress not configured yet); every other refusal is
    final. Reuse the same ``notice_id`` for every retry: a timeout then returns the same card."""
    out: dict = {"ok": False, "error": "unavailable", "note": "headless ingress is not configured", "retry": True}
    for i in range(max(1, attempts)):
        ingress = for_home(home)
        if ingress is not None and ingress.adapters:
            out = ingress.create_notice(payload)
            if out.get("error") != "unavailable":
                return out
        if i + 1 < attempts:
            time.sleep(pause_s * (2 ** i))
    return out
