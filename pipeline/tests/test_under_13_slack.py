import contextlib
import datetime as dt

import pytest

from bot.nemo import coppabot, handlers, memberguards, profile
from bot.nemo.case_actions import CASE_CATEGORY
from bot.nemo.views import action

NOW = dt.datetime(2026, 12, 29, 19, tzinfo=dt.UTC)
START = NOW + dt.timedelta(hours=48)


def ban(**over):
    return {"type_key": "perma_ban", "target_user_id": "UKID", "target_user_ids": ["UKID"],
            "category_key": "under_13", "reason": "Under 13", "submitted_at": NOW, **over}


def test_under_13_deactivation_starts_after_48_hours():
    assert action.with_start(ban())["starts_at"] == START


def test_case_category_counts_when_the_action_has_none():
    assert action.with_start(ban(category_key=None, case_category_key="under_13"))["starts_at"] == START


@pytest.mark.parametrize("over, status", [
    ({"category_key": "spam", "case_category_key": "under_13"}, None),
    ({"type_key": "warning"}, None),
    ({}, {"guard": {"id": 7}}),
])
def test_no_start_without_a_new_under_13_deactivation(over, status):
    assert action.with_start(ban(**over), status)["starts_at"] is None


def test_duration_runs_from_the_start():
    assert action.expiry(action.with_start(ban(type_key="temp_ban", duration="7d"))) == START + dt.timedelta(days=7)


def test_end_before_the_start_is_refused():
    values = action.with_start(ban(type_key="temp_ban", expires_on="2026-12-30"))
    assert action.validation_errors(values) == {action.UNTIL: action.ENDS_BEFORE_START}


def test_modal_and_thread_say_when_it_deactivates():
    view = action.build_view(49, values=ban())
    assert view["submit"]["text"] == "Log and schedule"
    assert "Deactivates <@UKID> in 48 hours" in str(view["blocks"])
    assert f"<!date^{int(START.timestamp())}^" in action.byline(action.with_start(ban()), "UMOD")


class Conn:
    def __init__(self, scheduled=None):
        self.executed = []
        self.scheduled = scheduled

    def execute(self, sql, args=None):
        self.executed.append((sql, args))
        self.row = {memberguards.OPEN: (9,), memberguards.LINK: (77,), coppabot.QUEUE: (3,),
                    CASE_CATEGORY: ("under_13",),
                    memberguards.SCHEDULED_AMONG: self.scheduled and (self.scheduled,)}.get(sql)
        return self

    def fetchone(self):
        return self.row

    def args_for(self, sql):
        return [args for one, args in self.executed if one == sql]


class App:
    def __init__(self):
        self.views = {}

    def action(self, key):
        return lambda fn: fn

    def view(self, key):
        return lambda fn: self.views.setdefault(key, fn)


def submit(monkeypatch, conn):
    @contextlib.contextmanager
    def session():
        yield conn

    monkeypatch.setattr(handlers, "session", session)
    monkeypatch.setattr(handlers.access, "may", lambda *args: (True, None))
    monkeypatch.setattr(handlers, "has_open_report", lambda *args: False)
    monkeypatch.setattr(handlers, "log_action", lambda *args: 77)
    monkeypatch.setattr(handlers, "log_additional", lambda *args: None)
    monkeypatch.setattr(handlers, "resolve_with_action", lambda *args: None)
    monkeypatch.setattr(handlers, "refresh_card", lambda *args: None)
    monkeypatch.setattr(handlers, "post_action_log", lambda *args: None)
    monkeypatch.setattr(memberguards.audit, "record", lambda *args, **kwargs: None)
    monkeypatch.setattr(profile, "timezone", lambda *args: dt.UTC)
    app = App()
    handlers.register(app)
    state = {"values": {
        action.TARGET: {action.TARGET: {"selected_users": ["UKID"]}},
        action.KIND: {action.KIND: {"selected_option": {"value": "perma_ban"}}},
        action.CATEGORY: {action.CATEGORY: {"selected_option": {"value": "under_13"}}},
        action.REASON: {action.REASON: {"value": "Under 13"}},
    }}
    responses = []
    app.views[action.CALLBACK](lambda **kwargs: responses.append(kwargs), {"user": {"id": "UMOD"}},
                               {"private_metadata": "49", "state": state, "blocks": []}, object())
    return responses


def test_slack_under_13_ban_schedules_and_queues_coppabot(monkeypatch):
    conn = Conn()
    before = dt.datetime.now(dt.UTC).replace(microsecond=0)

    assert submit(monkeypatch, conn) == [{}]

    [opened] = conn.args_for(memberguards.OPEN)
    assert opened[-2] == "scheduled"
    assert opened[-1] >= before + dt.timedelta(hours=48)
    assert conn.args_for(coppabot.QUEUE) == [("UMOD", 77, "under_13")]
    order = [sql for sql, _ in conn.executed]
    assert order.index(memberguards.LINK) < order.index(coppabot.QUEUE)


def test_member_already_scheduled_is_refused(monkeypatch):
    conn = Conn(scheduled="UKID")

    [response] = submit(monkeypatch, conn)

    assert response["errors"] == {action.TARGET: "UKID already has a scheduled deactivation"}
    assert conn.args_for(memberguards.OPEN) == []
