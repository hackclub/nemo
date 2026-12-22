import os
import signal
import threading

from dotenv import load_dotenv

from ingest.member_history import (
    prepare as prepare_member_history,
    search as search_member_history,
)
from lib import settings, work
from lib.db import (
    SeededDeployment, SyncCancelled, cancel_scope, connect, raise_if_cancelled, refuse_if_seeded, set_worker,
)
from lib.heartbeat import heartbeat_loop
from lib.paths import ENV_FILE
from lib.turn import take_turn

WORKER = "member_history_worker"
DEFAULT_POLL_SECONDS = 1800
INPUTS = ("member_days", "member_range", "users_list")


def latest_input_at(conn):
    stamps = [settings.last_ok(conn, key) for key in INPUTS]
    return max((stamp for stamp in stamps if stamp is not None), default=None)


def prepare_if_new(conn, prepared):
    latest_input = latest_input_at(conn)
    if prepared is not None and (latest_input is None or latest_input <= prepared):
        return prepared
    queued = prepare_member_history(conn)
    print(f"{WORKER}: queued {queued} member(s) for new inputs")
    return latest_input


def drain(conn, progress=None):
    searched = 0
    while True:
        raise_if_cancelled()
        limit = settings.limit(conn, "member_history", "batch")
        batch_count = search_member_history(conn, limit)
        if not batch_count:
            return searched
        searched += batch_count
        if progress is not None:
            progress(searched)


def main():
    load_dotenv(ENV_FILE)
    set_worker(WORKER)
    poll = int(os.environ.get("MEMBER_HISTORY_POLL_SECONDS", "") or DEFAULT_POLL_SECONDS)

    with connect() as conn:
        try:
            refuse_if_seeded(conn)
        except SeededDeployment as exc:
            print(f"{WORKER}: {exc}")
            raise SystemExit(1) from exc

    stopping = threading.Event()

    def stop(*_):
        stopping.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    turn = take_turn(WORKER, stopping)
    if turn:
        serve(stopping, poll)
    print(f"{WORKER}: stopped")


def serve(stopping, poll):
    print(f"{WORKER}: draining member_history, idle poll {poll}s")
    prepared = None
    while not stopping.is_set():
        state = {"note": "draining"}
        try:
            with connect() as conn, cancel_scope(stopping.is_set), heartbeat_loop(WORKER, lambda: state["note"]):
                prepared = prepare_if_new(conn, prepared)
                searched = drain(conn, lambda n: state.update(note=f"draining, {n} searched this wake"))
                state["note"] = (
                    "idle, every member searched" if not searched else f"idle after searching {searched}"
                )
                if searched:
                    print(f"{WORKER}: searched {searched} member(s)")
        except SyncCancelled:
            break
        except Exception as exc:
            print(f"{WORKER}: drain failed, {type(exc).__name__}: {exc}")
        stopping.wait(poll)

    try:
        with connect() as conn:
            work.release_mine(conn)
    except Exception as exc:
        print(f"{WORKER}: could not release claimed work, {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
