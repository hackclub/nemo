import os
import signal
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta

import psycopg
from dotenv import load_dotenv

from jobs.nightly_sync import (
    ENV_FILE,
    SOURCE,
    TRUTHY,
    credential_faults,
    run_sync,
    stage_plan,
)
from lib import settings
from lib.heartbeat import heartbeat_loop
from lib.proxy_client import ProxyClient
from lib.turn import take_turn
from lib.db import (
    record_heartbeat,
    set_worker,
    STALE_AFTER_HOURS,
    SeededDeployment,
    cancel_scope,
    connect,
    refuse_if_seeded,
    clear_stale_sessions,
    sweep_stale_runs,
)

DEFAULT_AT = "03:00"
DEFAULT_POLL_SECONDS = 60
NO_PROBE_YET = float("-inf")
CANCEL_POLL_SECONDS = 30
BEAT_SECONDS = 60
CHANNEL = "sync_request"
CANCEL_CHANNEL = "sync_cancel"

CLAIM_SQL = """
UPDATE app.sync_request
SET status = 'claimed', claimed_at = now(), updated_at = now()
WHERE id = (
    SELECT id FROM app.sync_request
    WHERE status = 'queued'
    ORDER BY id
    LIMIT 1
    FOR UPDATE SKIP LOCKED
)
RETURNING id, kind, stage
"""

RELEASE_SQL = """
UPDATE app.sync_request
SET status = %s, run_id = %s, finished_at = now(), updated_at = now()
WHERE id = %s
"""

RELEASE_STALE_SQL = """
UPDATE app.sync_request
SET status = 'failed', finished_at = now(), updated_at = now()
WHERE status IN ('claimed', 'cancelling')
  AND claimed_at < now() - make_interval(hours => %s)
RETURNING id
"""

MAX_CATCH_UPS = 2

RAN_TODAY_SQL = """
SELECT count(*) FILTER (WHERE status IS DISTINCT FROM 'abandoned'),
       count(*) FILTER (WHERE status = 'abandoned')
FROM   raw.ingest_run
WHERE  source = %s AND parent_run_id IS NULL AND logical_date = current_date
"""


def slot_today(at, now):
    hour, minute = (int(part) for part in at.split(":", 1))
    return now.replace(hour=hour, minute=minute, second=0, microsecond=0)


def next_run_at(at, now):
    scheduled = slot_today(at, now)
    return scheduled if scheduled > now else scheduled + timedelta(days=1)


def todays_run_status():
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(RAN_TODAY_SQL, (SOURCE,))
            completed, abandoned = cur.fetchone()
            return completed > 0, abandoned
    except Exception as exc:
        print(f"sync worker: could not read today's run status, {type(exc).__name__}: {exc}")
        return True, MAX_CATCH_UPS


def missed_today(at, now, already_ran, abandoned=0):
    if already_ran or abandoned >= MAX_CATCH_UPS:
        return False
    return now >= slot_today(at, now)


def boot_run(at, now, already_ran, abandoned=0):
    if abandoned >= MAX_CATCH_UPS:
        return None
    if run_at_start_enabled():
        return "startup"
    return "catch-up" if missed_today(at, now, already_ran, abandoned) else None


def wait_seconds(poll, scheduled, now):
    return max(1.0, min(float(poll), (scheduled - now).total_seconds()))


def listener():
    conn = connect()
    conn.autocommit = True
    conn.execute(f"LISTEN {CHANNEL}")
    return conn


def wait_for_request(conn, timeout):
    for _ in conn.notifies(timeout=timeout, stop_after=1):
        return True
    return False


def claim():
    with connect() as conn, conn.cursor() as cur:
        cur.execute(CLAIM_SQL)
        row = cur.fetchone()
        conn.commit()
        return row


def release(request_id, status, run_id):
    with connect() as conn, conn.cursor() as cur:
        cur.execute(RELEASE_SQL, (status, run_id, request_id))
        conn.commit()


@contextmanager
def cancel_watcher(request_id):
    listener = connect()
    listener.autocommit = True
    listener.execute(f"LISTEN {CANCEL_CHANNEL}")
    state = {"checked_at": time.monotonic(), "cancelled": False}
    expected_payload = str(request_id)
    lock = threading.Lock()

    def check():
        with lock:
            if state["cancelled"]:
                return True
            try:
                for note in listener.notifies(timeout=0):
                    if note.payload == expected_payload:
                        state["cancelled"] = True
            except psycopg.Error:
                pass
            if state["cancelled"]:
                return True
            now = time.monotonic()
            if now - state["checked_at"] >= CANCEL_POLL_SECONDS:
                state["checked_at"] = now
                try:
                    with connect() as conn, conn.cursor() as cur:
                        cur.execute(
                            "SELECT status FROM app.sync_request WHERE id = %s", (request_id,)
                        )
                        row = cur.fetchone()
                    state["cancelled"] = bool(row and row[0] == "cancelling")
                except Exception:
                    pass
            return state["cancelled"]

    try:
        yield check
    finally:
        listener.close()


def serve(request_id, kind, stage):
    label = f"sync request {request_id} ({stage or kind})"
    print(f"{label}: starting")
    try:
        plan = stage_plan(stage) if kind == "stage" else None
        with cancel_watcher(request_id) as check, cancel_scope(check):
            run_id, status = run_sync(plan)
    except Exception as exc:
        print(f"{label}: worker failed {type(exc).__name__}: {exc}")
        release(request_id, "failed", None)
        return
    release(request_id, "cancelled" if status == "cancelled" else "done", run_id)
    print(f"{label}: {status}, run {run_id}")


def expire_stale_runs(stale_after_hours=STALE_AFTER_HOURS):
    try:
        with connect() as conn, conn.cursor() as cur:
            abandoned_runs = sweep_stale_runs(conn)
            cur.execute(RELEASE_STALE_SQL, (stale_after_hours,))
            failed_request_ids = [row[0] for row in cur.fetchall()]
            conn.commit()
    except psycopg.Error as exc:
        print(f"sync worker: stale run cleanup skipped after {type(exc).__name__}: {exc}")
        return
    for run_id, source in abandoned_runs:
        print(f"sync worker: abandoned stale run {run_id} ({source})")
    for request_id in failed_request_ids:
        print(f"sync worker: failed stale sync request {request_id}")


def scheduled_at():
    from_env = os.environ.get("NIGHTLY_AT", "").strip()
    try:
        with connect() as conn:
            return settings.run_at(conn)
    except Exception as exc:
        print(f"sync worker: reading the schedule failed, {type(exc).__name__}: {exc}")
        return from_env or DEFAULT_AT


def run_at_start_enabled():
    return os.environ.get("NIGHTLY_RUN_AT_START", "").strip().lower() in TRUTHY


WORKER = "sync_worker"


set_worker(WORKER)

PROXY_WORKER = "proxy"
VERIFY_EVERY_SECONDS = 300


def proxy_note():
    try:
        report = ProxyClient().verify()
    except Exception as exc:
        return f"FAILED unreachable, {type(exc).__name__}: {exc}"[:240]
    faults = credential_faults(report)
    if faults:
        return "FAILED " + "; ".join(faults)
    credential_summary = ", ".join(
        f"{name} {state.get('user')}" for name, state in (report.get("credentials") or {}).items()
    )
    pacing = ", ".join(
        f"{key.rsplit(':', 1)[-1]} {rate}/min"
        for key, rate in sorted((report.get("pacing") or {}).items())
    )
    build = (report.get("build") or {}).get("fingerprint")
    return (f"ok, {credential_summary}"
            + (f" | build {build}" if build else "")
            + (f" | {pacing}" if pacing else ""))


def probe_proxy(last_at):
    if time.monotonic() - last_at < VERIFY_EVERY_SECONDS:
        return last_at
    note = proxy_note()
    try:
        with connect() as conn:
            record_heartbeat(conn, PROXY_WORKER, note)
    except Exception as exc:
        print(f"sync worker: proxy probe could not be recorded, {type(exc).__name__}: {exc}")
    if note.startswith("FAILED"):
        print(f"sync worker: proxy {note}")
    return time.monotonic()


def waiting_note(scheduled):
    return f"next scheduled run at {scheduled:%Y-%m-%dT%H:%M}"


def run_scheduled(label="scheduled"):
    print(f"sync worker: {label} run starting at {datetime.now():%Y-%m-%dT%H:%M:%S}")
    try:
        run_id, status = run_sync()
        print(f"sync worker: {label} run {status}, run {run_id}")
    except Exception as exc:
        print(f"sync worker: {label} run failed {type(exc).__name__}: {exc}")


def quit_now(*_):
    # Unwinding would record a half-done nightly run as failed, and failed runs are not caught up.
    # Left running, the next worker marks it abandoned and starts it again.
    os._exit(0)


def main():
    load_dotenv(ENV_FILE)
    signal.signal(signal.SIGTERM, quit_now)
    turn = take_turn(WORKER, threading.Event(), on_lost=quit_now)  # noqa: F841
    with connect() as conn:
        try:
            refuse_if_seeded(conn)
        except SeededDeployment as exc:
            print(f"sync worker: {exc}")
            raise SystemExit(1) from exc
        for run_id, source in clear_stale_sessions(conn):
            print(f"sync worker: abandoned run {run_id} ({source}) from an earlier boot")

    at = scheduled_at()
    poll = int(os.environ.get("SYNC_POLL_SECONDS", "") or DEFAULT_POLL_SECONDS)
    scheduled = next_run_at(at, datetime.now())
    print(
        f"sync worker: listening on {CHANNEL}, {poll}s fallback poll, "
        f"next scheduled run at {scheduled:%Y-%m-%dT%H:%M}"
    )
    listen_conn = listener()
    expire_stale_runs(stale_after_hours=0)
    state = {"note": waiting_note(scheduled)}
    last_probe_at = NO_PROBE_YET

    with heartbeat_loop(WORKER, lambda: state["note"], every=BEAT_SECONDS):
        boot_reason = boot_run(at, datetime.now(), *todays_run_status())
        if boot_reason:
            state["note"] = f"{boot_reason} run"
            run_scheduled(boot_reason)
            scheduled = next_run_at(at, datetime.now())
            print(f"sync worker: next scheduled run at {scheduled:%Y-%m-%dT%H:%M}")

        while True:
            last_probe_at = probe_proxy(last_probe_at)
            state["note"] = waiting_note(scheduled)
            if datetime.now() >= scheduled:
                state["note"] = "scheduled run"
                run_scheduled()
                scheduled = next_run_at(at, datetime.now())
                print(f"sync worker: next scheduled run at {scheduled:%Y-%m-%dT%H:%M}")
                continue

            request = claim()
            if request:
                request_id, kind, stage = request
                state["note"] = f"sync request {request_id} ({stage or kind})"
                serve(*request)
                expire_stale_runs()
                continue

            try:
                if not wait_for_request(listen_conn, wait_seconds(poll, scheduled, datetime.now())):
                    expire_stale_runs()
            except psycopg.OperationalError as exc:
                print(f"sync worker: listener reconnecting after {type(exc).__name__}: {exc}")
                listen_conn = listener()


if __name__ == "__main__":
    main()
