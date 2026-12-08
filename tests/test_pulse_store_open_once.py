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


def test_a_replaced_store_file_is_set_up_again(tmp_path, monkeypatch):
    store.open_store(tmp_path)
    path = tmp_path / store.DB_NAME
    for extra in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        extra.unlink(missing_ok=True)
    # An old store put in its place: a cards table without the added columns.
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE keep_inode_apart (x)")
    conn.close()
    seen = _count_table_info(monkeypatch)
    opened = store.open_store(tmp_path)
    assert seen
    with opened._connect() as conn:
        have = {row[1] for row in conn.execute("PRAGMA table_info(cards)")}
    assert {column for table, column, _ in store._ADDED_COLUMNS if table == "cards"} <= have


def test_signals_are_still_taken_in_on_every_open(tmp_path, monkeypatch):
    store.open_store(tmp_path)
    calls = []
    real = store._signal_gaps
    monkeypatch.setattr(store, "_signal_gaps", lambda conn, since: calls.append(1) or real(conn, since))
    store.open_store(tmp_path)
    assert calls
