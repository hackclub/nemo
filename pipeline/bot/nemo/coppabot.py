import json
import logging
import os
import threading
import urllib.error
import urllib.request
from collections import namedtuple
from datetime import timedelta, timezone

from bot.core import privileged, session
from bot.nemo.channel import case_url
from bot.nemo.views.action import UNDER_13

log = logging.getLogger("bot.nemo")

TIMEOUT_SECONDS = 15
PER_PASS = 20
GIVE_UP_AFTER = 10
MAX_BACKOFF = timedelta(hours=6)
MAX_ERROR_LENGTH = 500
TRUTHY = ("1", "true", "yes", "on")
RETRYABLE_STATUSES = (408, 429)
REPORTABLE_GUARD_STATES = ("scheduled", "live", "lifting", "lifted")

Child = namedtuple(
    "Child",
    "id case_id subject_id coppabot_id scheduled_sent_at deactivated_at deactivated_sent_at "
    "attempts guard_state starts_at opened_at real_name email schedule_cancel_sent_at schedule_cancel_error",
)

READY = """
SELECT c.id, c.case_id, c.subject_id, c.coppabot_id, c.scheduled_sent_at, c.deactivated_at,
       c.deactivated_sent_at, c.attempts, g.state, g.starts_at, g.opened_at, i.real_name, i.email,
       c.schedule_cancel_sent_at, c.schedule_cancel_error
FROM fd.coppa_children c
LEFT JOIN fd.member_guards g ON g.id = c.guard_id
LEFT JOIN fd.member_identity i ON i.user_id = c.subject_id
WHERE c.gave_up_at IS NULL
  AND c.next_attempt_at <= now()
  AND (c.coppabot_id IS NULL
       OR (c.scheduled_sent_at IS NULL AND g.starts_at IS NOT NULL
           AND g.state IN ('scheduled', 'live', 'lifting', 'lifted'))
       OR (c.deactivated_at IS NOT NULL AND c.deactivated_sent_at IS NULL)
       OR (c.scheduled_sent_at IS NOT NULL AND c.deactivated_at IS NULL AND g.state = 'cancelled'
           AND c.schedule_cancel_sent_at IS NULL AND c.schedule_cancel_error IS NULL))
ORDER BY c.queued_at, c.id
LIMIT %s
"""

KNOWN = """
SELECT coppabot_id, coppabot_status, admin_url
FROM fd.coppa_children
WHERE subject_id = %s AND id <> %s AND coppabot_id IS NOT NULL
  AND coppabot_status IS DISTINCT FROM 'deleted'
ORDER BY created_in_coppabot_at, id
LIMIT 1
"""

QUEUE = """
INSERT INTO fd.coppa_children (case_id, subject_id, guard_id, queued_by, deactivated_at)
SELECT a.case_id, a.target_user_id, g.id, %s,
       CASE WHEN g.enforcement_status = 'held' AND NOT g.dry_run AND g.state <> 'scheduled'
            THEN g.opened_at END
FROM fd.actions a
JOIN fd.member_guards g ON g.id = a.guard_id
WHERE a.id = %s AND a.category_key = %s AND a.reversed_at IS NULL AND a.target_user_id IS NOT NULL
  AND g.kind = 'deactivation' AND g.state <> 'cancelled'
ON CONFLICT (case_id, subject_id) DO NOTHING
RETURNING id
"""

RECORD_CREATED = """
UPDATE fd.coppa_children
SET coppabot_id = %s, coppabot_status = %s::text, admin_url = %s::text, consent_email_sent = %s::boolean,
    created_in_coppabot_at = now(), attempts = 0, last_error = NULL, updated_at = now()
WHERE id = %s
"""

RECORD_REPORTED = """
UPDATE fd.coppa_children
SET coppabot_status = coalesce(%s::text, coppabot_status),
    scheduled_for = coalesce(%s::timestamptz, scheduled_for),
    scheduled_sent_at = CASE WHEN %s::boolean THEN now() ELSE scheduled_sent_at END,
    deactivated_sent_at = CASE WHEN %s::boolean THEN now() ELSE deactivated_sent_at END,
    attempts = 0, last_error = NULL, updated_at = now()
WHERE id = %s
"""

RECORD_FAILURE = """
UPDATE fd.coppa_children
SET attempts = attempts + 1, last_error = %s, next_attempt_at = now() + %s::interval,
    gave_up_at = CASE WHEN %s::boolean THEN now() ELSE NULL END, updated_at = now()
WHERE id = %s
"""

RECORD_CANCEL = """
UPDATE fd.coppa_children
SET schedule_cancel_sent_at = CASE WHEN %s::text IS NULL THEN now() END,
    schedule_cancel_error = %s::text, coppabot_status = coalesce(%s::text, coppabot_status),
    updated_at = now()
WHERE id = %s
"""

NOTE_DEACTIVATED = """
UPDATE fd.coppa_children
SET deactivated_at = now(), updated_at = now()
WHERE guard_id = %s AND deactivated_at IS NULL
"""

_lock = threading.Lock()


class CoppabotError(Exception):
    def __init__(self, message, retryable):
        super().__init__(message)
        self.retryable = retryable


def base_url():
    return (os.environ.get("COPPABOT_URL") or "").strip().rstrip("/") or None


def token():
    return (os.environ.get("COPPABOT_API_TOKEN") or "").strip() or None


def configured():
    return base_url() is not None and token() is not None


def sends_email():
    return (os.environ.get("COPPABOT_SEND_EMAIL") or "").strip().lower() in TRUTHY


def error_message(status, body):
    try:
        error = json.loads(body or b"{}").get("error") or {}
    except ValueError:
        error = {}
    code = error.get("code") or f"http_{status}"
    detail = error.get("message") or ""
    details = error.get("details")
    if details:
        detail = f"{detail} {json.dumps(details, sort_keys=True)}".strip()
    return f"{code}: {detail}".strip(": ")


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        f"{base_url()}{path}", data=data, method=method,
        headers={"Authorization": f"Bearer {token()}", "Content-Type": "application/json",
                 "Accept": "application/json", "User-Agent": "nemo"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as failure:
        retryable = failure.code >= 500 or failure.code in RETRYABLE_STATUSES
        raise CoppabotError(error_message(failure.code, failure.read()), retryable) from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as failure:
        raise CoppabotError(f"unreachable: {failure}", True) from None


def identity(child):
    name, email = child.real_name, child.email
    if name and email:
        return name, email
    profile = (privileged.profile(child.subject_id) or {}).get("profile") or {}
    return (name or profile.get("real_name") or profile.get("display_name"),
            email or profile.get("email"))


def external_id(child):
    return f"nemo-case-{child.case_id}-{child.subject_id}"


def create(child):
    name, email = identity(child)
    if not name or not email:
        raise CoppabotError("member has no name or email on record", True)
    body = {"name": name, "email": email, "slack_id": child.subject_id,
            "external_id": external_id(child), "send_email": sends_email()}
    url = case_url(child.case_id)
    if url:
        body["external_url"] = url
    return call("POST", "/api/v1/children", body)


def scheduled_for(child):
    if child.scheduled_sent_at is not None or child.guard_state not in REPORTABLE_GUARD_STATES:
        return None
    return child.starts_at


def utc_stamp(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cancel_pending(child):
    return (child.scheduled_sent_at is not None and child.deactivated_at is None
            and child.guard_state == "cancelled" and child.schedule_cancel_sent_at is None
            and child.schedule_cancel_error is None)


def cancel_schedule(child, coppabot_id):
    status, error = None, None
    try:
        reply = call("PUT", f"/api/v1/children/{coppabot_id}/slack_deactivation", {"scheduled_for": None})
        status = reply.get("status")
        if (reply.get("slack_deactivation") or {}).get("scheduled_for"):
            error = "COPPABot kept the schedule; it may not support cancelling yet"
    except CoppabotError as failure:
        if failure.retryable:
            raise
        error = str(failure)[:MAX_ERROR_LENGTH]
    with session() as conn:
        conn.execute(RECORD_CANCEL, (error, error, status, child.id))
    if error:
        log.warning("nemo: coppabot child %s schedule cancel not reported: %s", child.id, error)


def report(coppabot_id, scheduled_at, deactivated_at):
    body = {}
    if scheduled_at is not None:
        body["scheduled_for"] = utc_stamp(scheduled_at)
    if deactivated_at is not None:
        body["deactivated_at"] = utc_stamp(deactivated_at)
    return call("PUT", f"/api/v1/children/{coppabot_id}/slack_deactivation", body)


def backoff(attempts):
    return min(timedelta(minutes=2 ** attempts), MAX_BACKOFF)


def known_child(child):
    with session() as conn:
        return conn.execute(KNOWN, (child.subject_id, child.id)).fetchone()


def fail(child, failure):
    gives_up = not failure.retryable or child.attempts + 1 >= GIVE_UP_AFTER
    with session() as conn:
        conn.execute(RECORD_FAILURE, (str(failure)[:MAX_ERROR_LENGTH], backoff(child.attempts),
                                      gives_up, child.id))
    log.warning("nemo: coppabot child %s %s: %s", child.id,
                "gave up" if gives_up else "will retry", failure)


def run(child):
    try:
        coppabot_id = child.coppabot_id
        known = known_child(child) if coppabot_id is None else None
        if known is not None:
            coppabot_id, status, admin_url = known
            with session() as conn:
                conn.execute(RECORD_CREATED, (coppabot_id, status, admin_url, None, child.id))
        elif coppabot_id is None:
            created = create(child)
            coppabot_id = str(created["id"])
            with session() as conn:
                conn.execute(RECORD_CREATED, (coppabot_id, created.get("status"), created.get("admin_url"),
                                              created.get("consent_email_sent"), child.id))

        if cancel_pending(child):
            cancel_schedule(child, coppabot_id)
            return True

        scheduled_at = scheduled_for(child)
        deactivated_at = child.deactivated_at if child.deactivated_sent_at is None else None
        if scheduled_at is None and deactivated_at is None:
            return True

        reported = report(coppabot_id, scheduled_at, deactivated_at)
        with session() as conn:
            conn.execute(RECORD_REPORTED, (reported.get("status"), scheduled_at,
                                           scheduled_at is not None, deactivated_at is not None, child.id))
        return True
    except CoppabotError as failure:
        fail(child, failure)
    except Exception as failure:
        log.exception("nemo: coppabot child %s raised", child.id)
        fail(child, CoppabotError(f"failed: {str(failure)[:200]}", True))
    return False


def queue_for(conn, action_id, by):
    row = conn.execute(QUEUE, (by, action_id, UNDER_13)).fetchone()
    return row[0] if row else None


def note_deactivated(conn, guard_id):
    conn.execute(NOTE_DEACTIVATED, (guard_id,))


def drain():
    if not configured() or not _lock.acquire(blocking=False):
        return 0
    try:
        with session() as conn:
            children = [Child(*row) for row in conn.execute(READY, (PER_PASS,)).fetchall()]
        return sum(1 for child in children if run(child))
    finally:
        _lock.release()
