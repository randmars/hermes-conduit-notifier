"""Opening the Pulse store brings a store file up to date once per process."""
import importlib
import sqlite3
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

if "conduit_push" not in sys.modules:
    package = types.ModuleType("conduit_push")
    package.__path__ = [str(ROOT)]
    sys.modules["conduit_push"] = package
store = importlib.import_module("conduit_push.pulse_store")


def _count_table_info(monkeypatch):
    seen = []
    real = store._columns

    def counted(conn, table):
        seen.append(table)
        return real(conn, table)

    monkeypatch.setattr(store, "_columns", counted)
    return seen


def test_second_open_does_not_reread_columns(tmp_path, monkeypatch):
    seen = _count_table_info(monkeypatch)
    store.open_store(tmp_path)
    first = len(seen)
    assert 0 < first <= len({table for table, _, _ in store._ADDED_COLUMNS})
    store.open_store(tmp_path)
    assert len(seen) == first


def test_an_older_store_copied_over_the_file_in_place_is_set_up_again(tmp_path, monkeypatch):
    store.open_store(tmp_path)
    path = tmp_path / store.DB_NAME
    # An old store written over the same file (same inode): attempts without text_sha,
    # cards without the added columns, and no stamp.
    old = tmp_path / "old.db"
    conn = sqlite3.connect(old)
    conn.execute("CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY, kind TEXT, state TEXT, text TEXT)")
    conn.execute("INSERT INTO attempts VALUES ('a1', 'probe', 'sent', 'whole text')")
    conn.commit()
    conn.close()
    for extra in ("-wal", "-shm"):
        path.with_name(path.name + extra).unlink(missing_ok=True)
    inode = path.stat().st_ino
    with open(path, "r+b") as target:
        target.truncate(0)
        target.write(old.read_bytes())
    assert path.stat().st_ino == inode

    seen = _count_table_info(monkeypatch)
    opened = store.open_store(tmp_path)
    assert seen
    with opened._connect() as conn:
        for table in {table for table, _, _ in store._ADDED_COLUMNS}:
            have = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            assert {column for t, column, _ in store._ADDED_COLUMNS if t == table} <= have
        assert conn.execute("SELECT text_sha FROM attempts WHERE attempt_id='a1'").fetchone()[0] == \
            store.text_digest("whole text")
        assert conn.execute("PRAGMA user_version").fetchone()[0] == store._setup_stamp()


def test_a_setup_that_fails_is_tried_again(tmp_path, monkeypatch):
    real = store.PulseStore._migrate
    monkeypatch.setattr(store.PulseStore, "_migrate", lambda self, conn: (_ for _ in ()).throw(sqlite3.OperationalError("x")))
    try:
        store.open_store(tmp_path)
    except sqlite3.OperationalError:
        pass
    monkeypatch.setattr(store.PulseStore, "_migrate", real)
    seen = _count_table_info(monkeypatch)
    store.open_store(tmp_path)
    assert seen


def test_signals_are_still_taken_in_on_every_open(tmp_path, monkeypatch):
    store.open_store(tmp_path)
    calls = []
    real = store._signal_gaps
    monkeypatch.setattr(store, "_signal_gaps", lambda conn, since: calls.append(1) or real(conn, since))
    store.open_store(tmp_path)
    assert calls
