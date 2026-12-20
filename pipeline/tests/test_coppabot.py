import contextlib
import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

from bot.nemo import coppabot
from bot.nemo.enforcement import deactivate

MEMBER_ID = "UFAKEKID1"
NAME = "Testy McTestface"
EMAIL = "kid@example.test"
OPENED = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
STARTS = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
DEACTIVATED = datetime(2026, 12, 3, 9, 1, tzinfo=timezone.utc)


def child(**overrides):
    values = dict(id=7, case_id=42, subject_id=MEMBER_ID, coppabot_id=None, scheduled_sent_at=None,
                  deactivated_at=None, deactivated_sent_at=None, attempts=0, guard_state="scheduled",
                  starts_at=STARTS, opened_at=OPENED, real_name=NAME, email=EMAIL,
                  schedule_cancel_sent_at=None, schedule_cancel_error=None)
    values.update(overrides)
    return coppabot.Child(**values)


class Conn:
    def __init__(self, known=None):
        self.executed = []
        self.known = known

    def execute(self, sql, args=None):
        self.executed.append((sql, args))
        self.last = sql
        return self

    def fetchone(self):
        return self.known if self.last == coppabot.KNOWN else None

    def args_for(self, sql):
        return [args for one, args in self.executed if one == sql]


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def conn(monkeypatch):
    one = Conn()

    @contextlib.contextmanager
    def fake_session():
        yield one

    monkeypatch.setattr(coppabot, "session", fake_session)
    return one


@pytest.fixture
def http(monkeypatch):
    calls = []
    replies = []

    def fake_urlopen(request, timeout=None):
        calls.append({"method": request.get_method(), "url": request.full_url,
                      "headers": dict(request.header_items()),
                      "body": json.loads(request.data) if request.data else None})
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Response(json.dumps(reply).encode())

    monkeypatch.setattr(coppabot.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("COPPABOT_URL", "http://coppabot.test/")
    monkeypatch.setenv("COPPABOT_API_TOKEN", "coppa_fake_token")
    monkeypatch.setenv("APP_HOST", "nemo.example.test")
    monkeypatch.delenv("COPPABOT_SEND_EMAIL", raising=False)
    return calls, replies


def http_error(status, code, message):
    body = json.dumps({"error": {"code": code, "message": message}}).encode()
    return urllib.error.HTTPError("http://coppabot.test", status, message, {}, io.BytesIO(body))


def test_creates_child_then_reports_schedule(conn, http):
    calls, replies = http
    replies.extend([
        {"id": 99, "status": "pending_consent", "admin_url": "http://coppabot.test/admin/children/99",
         "consent_email_sent": False, "consent_url": "http://coppabot.test/consent/secret"},
        {"id": 99, "status": "pending_consent"},
    ])

    assert coppabot.run(child())

    create, report = calls
    assert create["method"] == "POST"
    assert create["url"] == "http://coppabot.test/api/v1/children"
    assert create["headers"]["Authorization"] == "Bearer coppa_fake_token"
    assert create["body"] == {"name": NAME, "email": EMAIL, "slack_id": MEMBER_ID,
                              "external_id": "nemo-case-42-UFAKEKID1", "send_email": False,
                              "external_url": "https://nemo.example.test/fd/cases/42"}
    assert report["method"] == "PUT"
    assert report["url"] == "http://coppabot.test/api/v1/children/99/slack_deactivation"
    assert report["body"] == {"scheduled_for": "2026-12-03T09:00:00Z"}

    created = conn.args_for(coppabot.RECORD_CREATED)[0]
    assert created == ("99", "pending_consent", "http://coppabot.test/admin/children/99", False, 7)
    assert "secret" not in repr(conn.executed)
    assert conn.args_for(coppabot.RECORD_REPORTED) == [("pending_consent", STARTS, True, False, 7)]


def test_send_email_follows_setting(conn, http, monkeypatch):
    calls, replies = http
    monkeypatch.setenv("COPPABOT_SEND_EMAIL", "true")
    replies.extend([{"id": 1, "status": "pending_consent"}, {"id": 1}])

    coppabot.run(child())

    assert calls[0]["body"]["send_email"] is True


def test_immediate_deactivation_sends_no_schedule(conn, http):
    calls, _ = http

    assert coppabot.run(child(coppabot_id="5", guard_state="live", starts_at=None))
    assert calls == []


def test_times_are_sent_in_utc_with_z(conn, http):
    calls, replies = http
    replies.append({"id": 5})
    elsewhere = timezone(timedelta(hours=-5))

    coppabot.run(child(coppabot_id="5", starts_at=datetime(2026, 12, 27, 4, 0, tzinfo=elsewhere)))

    assert calls[0]["body"] == {"scheduled_for": "2026-12-27T09:00:00Z"}


def test_member_already_in_coppabot_is_reused(conn, http):
    calls, replies = http
    conn.known = ("55", "consent_received", "http://coppabot.test/admin/children/55")
    replies.append({"id": 55, "status": "consent_received"})

    assert coppabot.run(child())

    assert [call["method"] for call in calls] == ["PUT"]
    assert calls[0]["url"] == "http://coppabot.test/api/v1/children/55/slack_deactivation"
    assert conn.args_for(coppabot.KNOWN) == [(MEMBER_ID, 7)]
    assert conn.args_for(coppabot.RECORD_CREATED) == [
        ("55", "consent_received", "http://coppabot.test/admin/children/55", None, 7)
    ]


def test_revoked_token_gives_up(conn, http):
    _, replies = http
    replies.append(http_error(401, "unauthorized", "token revoked"))

    coppabot.run(child())

    assert conn.args_for(coppabot.RECORD_FAILURE)[0][:3] == ("unauthorized: token revoked", timedelta(minutes=1), True)


def test_reports_deactivation_once_created_and_scheduled(conn, http):
    calls, replies = http
    replies.append({"id": 5, "status": "pending_consent"})

    coppabot.run(child(coppabot_id="5", scheduled_sent_at=OPENED, guard_state="live",
                       deactivated_at=DEACTIVATED))

    assert calls[0]["body"] == {"deactivated_at": "2026-12-03T09:01:00Z"}
    assert conn.args_for(coppabot.RECORD_REPORTED) == [("pending_consent", None, False, True, 7)]


def test_cancelled_guard_is_not_reported_as_scheduled(conn, http):
    calls, _ = http

    assert coppabot.run(child(coppabot_id="5", guard_state="cancelled"))
    assert calls == []


def test_server_error_retries_with_backoff(conn, http):
    _, replies = http
    replies.append(http_error(503, "unavailable", "down for maintenance"))

    assert not coppabot.run(child(attempts=2))

    error, wait, gives_up, child_id = conn.args_for(coppabot.RECORD_FAILURE)[0]
    assert error == "unavailable: down for maintenance"
    assert wait == timedelta(minutes=4)
    assert gives_up is False
    assert child_id == 7


def test_validation_error_gives_up(conn, http):
    _, replies = http
    replies.append(http_error(422, "validation_failed", "email is invalid"))

    coppabot.run(child())

    assert conn.args_for(coppabot.RECORD_FAILURE)[0][2] is True


def test_gives_up_after_too_many_attempts(conn, http):
    _, replies = http
    replies.append(urllib.error.URLError("connection refused"))

    coppabot.run(child(attempts=coppabot.GIVE_UP_AFTER - 1))

    assert conn.args_for(coppabot.RECORD_FAILURE)[0][2] is True


def test_missing_identity_falls_back_to_profile(conn, http, monkeypatch):
    calls, replies = http
    monkeypatch.setattr(coppabot.privileged, "profile",
                        lambda user_id: {"profile": {"real_name": "Fake Kid", "email": "fake@example.test"}})
    replies.extend([{"id": 3}, {"id": 3}])

    coppabot.run(child(real_name=None, email=None))

    assert calls[0]["body"]["name"] == "Fake Kid"
    assert calls[0]["body"]["email"] == "fake@example.test"


def test_no_email_anywhere_retries_without_calling(conn, http, monkeypatch):
    calls, _ = http
    monkeypatch.setattr(coppabot.privileged, "profile", lambda user_id: None)

    assert not coppabot.run(child(email=None))
    assert calls == []
    assert conn.args_for(coppabot.RECORD_FAILURE)[0][2] is False


def test_drain_does_nothing_unconfigured(monkeypatch):
    monkeypatch.delenv("COPPABOT_API_TOKEN", raising=False)
    monkeypatch.setattr(coppabot, "session", lambda: pytest.fail("should not touch the database"))

    assert coppabot.drain() == 0


@pytest.mark.parametrize("outcome, noted", [
    (deactivate.DEACTIVATED, True), ("off", False), ("would", False),
])
def test_deactivation_notes_coppabot_only_for_real_ones(monkeypatch, outcome, noted):
    conn = Conn()
    monkeypatch.setattr(deactivate.privileged, "deactivate", lambda user_id, conn=None: outcome)
    monkeypatch.setattr(deactivate.memberguards, "mark_enforced", lambda *args, **kwargs: True)
    monkeypatch.setattr(deactivate.memberguards, "record_enforcement", lambda *args, **kwargs: 1)

    assert deactivate.enforce(None, conn, {"id": 11, "subject_id": MEMBER_ID})

    assert (conn.args_for(coppabot.NOTE_DEACTIVATED) == [(11,)]) is noted


def cancelled_child():
    return child(coppabot_id="5", scheduled_sent_at=OPENED, guard_state="cancelled")


def test_cancelled_schedule_sends_explicit_null(conn, http):
    calls, replies = http
    replies.append({"id": 5, "status": "pending_consent", "slack_deactivation": {}})

    assert coppabot.run(cancelled_child())

    assert calls[0]["method"] == "PUT"
    assert calls[0]["body"] == {"scheduled_for": None}
    assert conn.args_for(coppabot.RECORD_CANCEL) == [(None, None, "pending_consent", 7)]


def test_cancel_ignored_by_older_coppabot_fails_softly(conn, http):
    _, replies = http
    replies.append({"id": 5, "slack_deactivation": {"scheduled_for": "2026-12-03T09:00:00Z"}})

    assert coppabot.run(cancelled_child())

    error = conn.args_for(coppabot.RECORD_CANCEL)[0][0]
    assert "kept the schedule" in error
    assert conn.args_for(coppabot.RECORD_FAILURE) == []


def test_cancel_rejected_fails_softly(conn, http):
    _, replies = http
    replies.append(http_error(422, "validation_failed", "already deactivated"))

    assert coppabot.run(cancelled_child())

    assert conn.args_for(coppabot.RECORD_CANCEL)[0][0] == "validation_failed: already deactivated"
    assert conn.args_for(coppabot.RECORD_FAILURE) == []


def test_cancel_retries_on_server_error(conn, http):
    _, replies = http
    replies.append(http_error(503, "unavailable", "down"))

    assert not coppabot.run(cancelled_child())

    assert conn.args_for(coppabot.RECORD_CANCEL) == []
    assert conn.args_for(coppabot.RECORD_FAILURE)[0][2] is False


def test_cancel_not_sent_after_deactivation(conn, http):
    calls, replies = http
    replies.append({"id": 5})

    coppabot.run(child(coppabot_id="5", scheduled_sent_at=OPENED, guard_state="cancelled",
                       deactivated_at=DEACTIVATED))

    assert calls[0]["body"] == {"deactivated_at": "2026-12-03T09:01:00Z"}
