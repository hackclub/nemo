import os
import pathlib
import threading

import psycopg

from lib.db import SINGLETON_NAMESPACE, connect

READY_FILE = "/tmp/nemo-ready"
POLL_SECONDS = 1.0
CHECK_SECONDS = 30.0

LOCK_SQL = "SELECT pg_try_advisory_lock(%s, hashtext(%s))"

# Without these the server can hold a dead pod's lock for hours.
KEEPALIVE_SQL = """
SELECT set_config('tcp_keepalives_idle', '30', false),
       set_config('tcp_keepalives_interval', '10', false),
       set_config('tcp_keepalives_count', '3', false)
"""


def mark_ready():
    pathlib.Path(os.environ.get("NEMO_READY_FILE") or READY_FILE).touch()


def open_lock_connection():
    conn = connect()
    try:
        conn.autocommit = True
        conn.execute(KEEPALIVE_SQL)
    except BaseException:
        conn.close()
        raise
    return conn


def try_lock(conn, name):
    return conn.execute(LOCK_SQL, (SINGLETON_NAMESPACE, name)).fetchone()[0]


class Turn:
    """Holds the lock that lets one copy of a worker run.

    The lock is never released by hand. It goes when the process does, so the next copy
    cannot start while a thread of this one is still finishing.
    """

    def __init__(self, name, conn, on_lost):
        self.name = name
        self.conn = conn
        self.on_lost = on_lost

    def check(self):
        try:
            self.conn.execute("SELECT 1")
            return True
        except psycopg.Error:
            self.conn.close()
        try:
            self.conn = open_lock_connection()
            held = try_lock(self.conn, self.name)
        except psycopg.Error as failure:
            print(f"{self.name}: lost the lock connection, trying again: {type(failure).__name__}")
            return True
        if not held:
            print(f"{self.name}: another copy took over, stopping")
        return held

    def watch(self, stopping, every=CHECK_SECONDS):
        while not stopping.wait(every):
            if not self.check():
                self.on_lost()
                return


def take_turn(name, stopping, on_lost=None, poll=POLL_SECONDS):
    """Wait until no other copy of this worker runs. Returns None if told to stop first."""
    conn, waiting = None, False
    while not stopping.is_set():
        try:
            if conn is None:
                conn = open_lock_connection()
            held = try_lock(conn, name)
            mark_ready()
        except psycopg.OperationalError as failure:
            print(f"{name}: could not ask for the lock, trying again: {type(failure).__name__}")
            if conn is not None:
                conn.close()
            conn, held = None, False
        if held:
            print(f"{name}: running")
            turn = Turn(name, conn, on_lost or stopping.set)
            threading.Thread(target=turn.watch, args=(stopping,), name=f"{name}-turn", daemon=True).start()
            return turn
        if conn is not None and not waiting:
            waiting = True
            print(f"{name}: standing by until the running copy stops")
        stopping.wait(poll)
    if conn is not None:
        conn.close()
    return None
