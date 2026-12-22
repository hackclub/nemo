import os
import signal
import threading

from dotenv import load_dotenv

from ingest.channel_history_pull import run as walk_channels
from ingest.channel_replies_pull import LIVE as replies_pool
from ingest.channel_replies_pull import run as walk_replies
from lib import settings, shards, work
from lib.db import (
    SeededDeployment,
    SyncCancelled,
    cancel_scope,
    connect,
    refuse_if_seeded,
    set_worker,
    clear_stale_sessions,
)
from lib.heartbeat import heartbeat_loop, pause_stale_lane
from lib.paths import ENV_FILE
from lib.turn import take_turn

WORKER = "archive_worker"
DEFAULT_POLL_SECONDS = 300
DEFAULT_HISTORY_BATCH = 200
DEFAULT_REPLIES_BUDGET = 500
DEFAULT_REPLIES_FETCHERS = 4
JOIN_TIMEOUT = 10
PASS_MINUTES = 4
FETCHER_CEILING = 64
FETCHER_PER_MINUTE = 60
CONNECTION_HEADROOM = 25
BUSY_POLL_SECONDS = 2

SPARE_SQL = """
SELECT current_setting('max_connections')::int - (SELECT count(*) FROM pg_stat_activity)
"""


def seconds(name, fallback):
    return int(os.environ.get(name, "") or fallback)


def batch(conn):
    override = os.environ.get("ARCHIVE_HISTORY_BATCH")
    if override:
        return int(override)
    return settings.limit(conn, "channel_history", "batch") or DEFAULT_HISTORY_BATCH


def budget():
    override = os.environ.get("ARCHIVE_REPLIES_BUDGET")
    if override:
        return int(override)
    pace = shards.expected_per_minute()
    return int(pace * PASS_MINUTES) if pace else DEFAULT_REPLIES_BUDGET


def spare(conn):
    try:
        return (conn.execute(SPARE_SQL).fetchone()[0] or 0) - CONNECTION_HEADROOM
    except Exception:
        return DEFAULT_REPLIES_FETCHERS


def fetchers(conn=None):
    override = os.environ.get("ARCHIVE_REPLIES_FETCHERS")
    if override:
        return int(override)
    pace = shards.expected_per_minute()
    if not pace:
        return DEFAULT_REPLIES_FETCHERS
    required = -(-int(pace) // FETCHER_PER_MINUTE)
    available = FETCHER_CEILING if conn is None else spare(conn)
    return max(DEFAULT_REPLIES_FETCHERS, min(FETCHER_CEILING, required, available))


def history(conn):
    return walk_channels(conn, batch(conn))


def replies(conn):
    return walk_replies(conn, budget(), fetchers(conn))


LANES = (
    ("history", history, "ARCHIVE_POLL_SECONDS", DEFAULT_POLL_SECONDS),
    ("replies", replies, "ARCHIVE_POLL_SECONDS", DEFAULT_POLL_SECONDS),
)


def note(state):
    lanes = ", ".join(f"{name} {state[name]}" for name, *_ in LANES)
    pool = replies_pool.get("pool")
    return f"{lanes} | {pool.summary()}" if pool else lanes


def lane(name, work, state, stopping, poll):
    def loop():
        while not stopping.is_set():
            if pause_stale_lane(WORKER, name, state, stopping):
                continue
            processed = 0
            try:
                with connect() as conn, cancel_scope(stopping.is_set):
                    processed = work(conn)
                state[name] = f"idle after {processed}" if processed else "idle"
            except SyncCancelled:
                state[name] = "stopped mid-pass"
                return
            except Exception as failure:
                state[name] = f"failed, {type(failure).__name__}"
                print(f"{WORKER}: {name} lane failed: {failure}")
            if stopping.wait(BUSY_POLL_SECONDS if processed else poll):
                return
        state[name] = "stopped"

    thread = threading.Thread(target=loop, name=f"{WORKER}-{name}", daemon=True)
    thread.start()
    return thread


def main():
    load_dotenv(ENV_FILE)
    set_worker(WORKER)
    shards.report()
    stopping = threading.Event()

    def stop(*_):
        stopping.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    turn = take_turn(WORKER, stopping)
    return serve(stopping) if turn else 0


def serve(stopping):
    with connect() as conn:
        try:
            refuse_if_seeded(conn)
        except SeededDeployment as error:
            print(f"{WORKER}: {error}")
            raise SystemExit(1) from error
        for run_id, source in clear_stale_sessions(conn):
            print(f"{WORKER}: abandoned run {run_id} ({source}) from an earlier boot")

    state = {name: "starting" for name, *_ in LANES}

    print(f"{WORKER}: {len(LANES)} lane(s) running")
    with heartbeat_loop(WORKER, lambda: note(state)):
        running = [lane(name, work, state, stopping, seconds(var, fallback))
                   for name, work, var, fallback in LANES]
        stopping.wait()
        for thread in running:
            thread.join(timeout=JOIN_TIMEOUT)
        try:
            with connect() as conn:
                work.release_mine(conn)
        except Exception as failure:
            print(f"{WORKER}: could not release claimed work, {type(failure).__name__}: {failure}")

    print(f"{WORKER}: stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
