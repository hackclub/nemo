import psycopg
import pytest

from lib import turn


class LockConn:
    def __init__(self, answers, broken=False):
        self.answers = list(answers)
        self.broken = broken
        self.closed = False
        self.autocommit = False

    def execute(self, sql, *_args):
        if self.broken:
            raise psycopg.OperationalError("gone")
        self.sql = sql
        return self

    def fetchone(self):
        return (self.answers.pop(0),)

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def ready_file(monkeypatch, tmp_path):
    path = tmp_path / "ready"
    monkeypatch.setenv("NEMO_READY_FILE", str(path))
    return path


class Stopping:
    """Stands in for the stop event, running a callback in place of each wait."""

    def __init__(self, on_wait=lambda: None):
        self.on_wait = on_wait
        self.stopped = False

    def is_set(self):
        return self.stopped

    def set(self):
        self.stopped = True

    def wait(self, _seconds):
        self.on_wait()
        return self.stopped


@pytest.fixture(autouse=True)
def no_watcher(monkeypatch):
    monkeypatch.setattr(turn.threading.Thread, "start", lambda self: None)


def serve_connections(monkeypatch, *conns):
    remaining = list(conns)
    monkeypatch.setattr(turn, "connect", lambda: remaining.pop(0))


def test_take_turn_waits_for_the_running_copy_and_is_ready_while_waiting(monkeypatch, ready_file):
    conn = LockConn([False, False, True])
    serve_connections(monkeypatch, conn)
    ready = []
    stopping = Stopping(lambda: ready.append(ready_file.exists()))

    held = turn.take_turn("sync_worker", stopping, poll=0)

    assert held.conn is conn
    assert ready[:2] == [True, True]
    assert conn.autocommit


def test_take_turn_told_to_stop_while_waiting_returns_none_and_closes(monkeypatch):
    conn = LockConn([False])
    serve_connections(monkeypatch, conn)
    stopping = Stopping(lambda: stopping.set())

    assert turn.take_turn("sync_worker", stopping) is None
    assert conn.closed


def test_take_turn_without_a_database_is_not_ready_and_reconnects(monkeypatch, ready_file):
    broken, working = LockConn([], broken=True), LockConn([True])
    serve_connections(monkeypatch, broken, working)
    ready = []
    stopping = Stopping(lambda: ready.append(ready_file.exists()))

    assert turn.take_turn("sync_worker", stopping, poll=0).conn is working
    assert ready[0] is False
    assert broken.closed


def test_check_takes_the_lock_again_after_a_dropped_connection(monkeypatch):
    dropped, fresh = LockConn([], broken=True), LockConn([True])
    serve_connections(monkeypatch, fresh)
    held = turn.Turn("sync_worker", dropped, on_lost=None)

    assert held.check() is True
    assert held.conn is fresh
    assert dropped.closed


def test_watch_stops_the_worker_when_another_copy_has_the_lock(monkeypatch):
    serve_connections(monkeypatch, LockConn([False]))
    lost = []
    held = turn.Turn("sync_worker", LockConn([], broken=True), on_lost=lambda: lost.append(True))

    held.watch(Stopping(), every=0)

    assert lost == [True]
