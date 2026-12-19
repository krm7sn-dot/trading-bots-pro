"""Unit tests for the opt-in SQLite lifecycle primitive.

These tests do not yet prove that legacy engine tracker call sites use it.
"""
import sqlite3
import pytest

from unified_bot.persistence import managed_connection


class CountingConnection:
    def __init__(self):
        self._connection = sqlite3.connect(":memory:")
        self.close_calls = 0
        self.open = True

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, *args):
        return self._connection.__exit__(*args)

    def execute(self, *args):
        return self._connection.execute(*args)

    def close(self):
        self.close_calls += 1
        self.open = False
        self._connection.close()


def test_managed_connection_closes_after_success():
    created = []

    def connect():
        conn = CountingConnection()
        created.append(conn)
        return conn

    for _ in range(5):
        with managed_connection(connect) as conn:
            conn.execute("CREATE TABLE entries (value INTEGER)")
            conn.execute("INSERT INTO entries VALUES (1)")
    assert len(created) == 5
    assert all(conn.close_calls == 1 and not conn.open for conn in created)


def test_managed_connection_rolls_back_and_closes_on_failure():
    conn = CountingConnection()
    with pytest.raises(RuntimeError, match="injected failure"):
        with managed_connection(lambda: conn) as active:
            active.execute("CREATE TABLE entries (value INTEGER)")
            active.execute("INSERT INTO entries VALUES (2)")
            raise RuntimeError("injected failure")
    assert conn.close_calls == 1
    assert not conn.open


def test_connect_failure_does_not_leak_connection():
    def cannot_connect():
        raise sqlite3.OperationalError("synthetic connect failure")
    with pytest.raises(sqlite3.OperationalError):
        with managed_connection(cannot_connect):
            pytest.fail("unreachable")
