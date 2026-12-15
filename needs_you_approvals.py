"""Owner-dashboard cards for exact local gateway waits, independent of push/calls.

The live waiter registers a fresh native id, consumes at most one tap and
settles through the native resolver in its own process. The dashboard never
matches by command/session alone or enqueues a command. No preview is stored
unless Hermes attests exactness and the forced display sanitizer agrees.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from pathlib import Path
import re
import sqlite3
import threading
import time

from . import calls

_ID = re.compile(r"[0-9a-f]{32}").fullmatch
_MAX_PREVIEW_BYTES = 4096
_SLOTS = threading.BoundedSemaphore(64)


class Store:
    def __init__(self, home, clock=time.time):
        self.path = Path(home) / "conduit" / "native-needs-you.db"
        self.clock = clock

    @contextmanager
    def _db(self):
        self.path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
        self.path.touch(mode=0o600, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=2)
        try:
            db.row_factory = sqlite3.Row
            db.execute("""CREATE TABLE IF NOT EXISTS waits (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL, alias TEXT NOT NULL,
                title TEXT NOT NULL, summary TEXT NOT NULL, preview TEXT NOT NULL,
                created REAL NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL,
                choice TEXT)""")
            with db:
                yield db
        finally:
            db.close()

    def add(self, rid, session_id, alias, title, summary, preview, timeout):
        now = self.clock()
        with self._db() as db:
            db.execute("DELETE FROM waits WHERE expires < ?", (now - 60,))
            return bool(db.execute("INSERT OR IGNORE INTO waits VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', NULL)",
                                   (rid, session_id, alias, title, summary, preview, now, now + timeout)).rowcount)

    def rows(self):
        if not self.path.is_file():
            return []
        with self._db() as db:
            rows = db.execute("SELECT * FROM waits WHERE expires > ? AND state = 'open' ORDER BY created DESC",
                              (self.clock(),)).fetchall()
        return [{"id": row["id"], "kind": "approval", "at": row["created"], "title": row["title"],
                 "summary": row["summary"], "session_ids": list(dict.fromkeys((row["session_id"], row["alias"]))),
                 "questions": 0, "approval": {"command": row["preview"],
                 "choices": ["once", "deny"] if row["preview"] else ["deny"]}} for row in rows]

    def answer(self, rid, session_id, choice):
        if not _ID(rid) or not self.path.is_file() or choice not in ("once", "deny"):
            return {"status": "not_waiting"}
        with self._db() as db:
            count = db.execute("""UPDATE waits SET state='queued', choice=?
                WHERE id=? AND session_id=? AND state='open' AND expires>?
                    AND (?='deny' OR preview<>'')""", (choice, rid, session_id, self.clock(), choice)).rowcount
        return {"status": "queued" if count else "not_waiting"}

    def claim(self, rid):
        with self._db() as db:
            if not db.execute("UPDATE waits SET state='claimed' WHERE id=? AND state='queued' AND expires>?",
                              (rid, self.clock())).rowcount:
                return None
            return db.execute("SELECT choice FROM waits WHERE id=?", (rid,)).fetchone()["choice"]

    def settle(self, rid, resolved):
        with self._db() as db:
            db.execute("UPDATE waits SET state=?, preview='' WHERE id=? AND state IN ('open','queued','claimed')",
                       ("answered" if resolved else "not_waiting", rid))

    def status(self, rid, *, withdraw=False):
        with self._db() as db:
            if withdraw:
                db.execute("UPDATE waits SET state='not_waiting', preview='' WHERE id=? AND state='queued'", (rid,))
            row = db.execute("SELECT state FROM waits WHERE id=?", (rid,)).fetchone()
            return row["state"] if row else "not_waiting"

    async def delivery(self, rid):
        deadline = time.monotonic() + 6
        while True:
            expired = time.monotonic() >= deadline
            state = await asyncio.to_thread(self.status, rid, withdraw=expired)
            if state in ("answered", "not_waiting"):
                return {"status": state}
            if expired:
                return {"status": "unconfirmed"}
            await asyncio.sleep(0.2)


def follow(home, session_key, stored_id, title, description, command, metadata):
    from agent.redact import redact_approval_display
    from tools.approval import (
        list_gateway_approvals, owner_dashboard_approval_ready, resolve_owner_dashboard_approval,
    )

    rid = metadata.get("native_request_id")
    timeout = metadata.get("native_timeout_s")
    if not isinstance(rid, str) or not _ID(rid) or type(timeout) is not int or not 0 < timeout <= 7200:
        return
    if not _SLOTS.acquire(blocking=False):
        return
    store = Store(home)

    def pending():
        return next((row for row in list_gateway_approvals(session_key) if row.get("request_id") == rid), None)

    def run():
        resolved = added = False
        try:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and not calls._stopped.wait(0.5):
                row = pending()
                if row is None or row.get("command") != command:
                    return
                if not owner_dashboard_approval_ready(session_key, rid):
                    if added:
                        return
                    continue  # pre-request hook can run before native presentation succeeds
                if not added:
                    added = store.add(rid, stored_id, session_key, title[:256], safe_description, preview, timeout)
                    if not added:
                        return
                choice = store.claim(rid)
                if choice in ("once", "deny"):
                    # Native queue commits by UUID under its own lock, so a competing tap,
                    # an expiry or an identical later command can never consume this answer.
                    resolved = resolve_owner_dashboard_approval(session_key, rid, choice, preview)
                    return
        finally:
            try:
                if added:
                    store.settle(rid, resolved)
            finally:
                _SLOTS.release()

    started = False
    try:
        row = pending()
        if row is None or row.get("command") != command:
            return
        preview = (command if metadata.get("native_preview_exact") is True and command
                   and len(command.encode("utf-8")) <= _MAX_PREVIEW_BYTES
                   and redact_approval_display(command, force=True) == command else "")
        safe_description = redact_approval_display(description, force=True, prose=True)[:512]
        threading.Thread(target=run, name="conduit-needs-you-approval", daemon=True).start()
        started = True
    finally:
        if not started:
            _SLOTS.release()
