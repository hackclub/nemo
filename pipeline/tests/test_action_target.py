import contextlib
import datetime as dt

import pytest

from bot.nemo import case_actions, handlers, memberguards, profile
from bot.nemo.views import action


class Conn:
    def __init__(self, emails=None):
        self.emails = emails or {}
        self.looked_up = []

    def execute(self, sql, args=None):
        self.rows = []
        if sql == case_actions.MEMBERS_WITH_EMAIL:
            self.looked_up.append(args[0])
            self.rows = [(user_id,) for user_id in self.emails.get(args[0], [])]
        return self

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


@pytest.fixture
def denied(monkeypatch):
    refused = set()

    def may(conn, user_id, key, case_id=None):
        return (False, f"No {key}") if key in refused else (True, None)

    monkeypatch.setattr(case_actions.access, "may", may)
    return refused


def typed(text, selected=None):
    return {"selected_user_ids": [selected] if selected else [], "target_text": text}


@pytest.mark.parametrize(("text", "parsed"), [
    ("U0123ABCD", ("U0123ABCD", None)),
    ("w0123abcd", ("W0123ABCD", None)),
    ("Someone@Example.org", (None, "someone@example.org")),
    ("U12", (None, None)),
    ("U0123ABCD spam", (None, None)),
    ("someone", (None, None)),
    ("someone@example", (None, None)),
])
def test_typed_target_reads_a_slack_id_or_an_email(text, parsed):
    assert action.typed_target(text) == parsed


def test_resolve_target_takes_a_slack_id_as_is(denied):
    conn = Conn()

    values = case_actions.resolve_target(conn, typed("u0123abcd"), "UMOD")

    assert values["target_user_ids"] == ["U0123ABCD"]
    assert conn.looked_up == []


def test_resolve_target_finds_a_member_by_email(denied):
    conn = Conn({"gone@example.org": ["UGONE"]})

    values = case_actions.resolve_target(conn, typed("Gone@Example.org"), "UMOD")

    assert values["target_user_ids"] == ["UGONE"]
    assert conn.looked_up == ["gone@example.org"]


def test_resolve_target_adds_the_typed_member_to_the_selected_members(denied):
    conn = Conn({"gone@example.org": ["UGONE"]})

    values = case_actions.resolve_target(conn, typed("gone@example.org", selected="UPICKED"), "UMOD")

    assert values["target_user_ids"] == ["UPICKED", "UGONE"]


def test_resolve_target_does_not_repeat_a_selected_member(denied):
    values = case_actions.resolve_target(Conn(), typed("u0123abcd", selected="U0123ABCD"), "UMOD")

    assert values["target_user_ids"] == ["U0123ABCD"]


@pytest.mark.parametrize(("text", "emails", "error"), [
    ("nobody@example.org", {}, action.UNKNOWN_EMAIL),
    ("twice@example.org", {"twice@example.org": ["UONE", "UTWO"]}, action.SHARED_EMAIL),
    ("not an id", {}, action.INVALID_TARGET),
])
def test_resolve_target_reports_what_went_wrong(denied, text, emails, error):
    values = case_actions.resolve_target(Conn(emails), typed(text), "UMOD")

    assert values["target_user_ids"] == []
    assert action.validation_errors({**values, "type_key": "warning"}) == {action.TARGET_TEXT: error}


def test_resolve_target_needs_identity_read_for_an_email(denied):
    denied.add("identity.read")
    conn = Conn({"gone@example.org": ["UGONE"]})

    values = case_actions.resolve_target(conn, typed("gone@example.org"), "UMOD")

    assert values["target_user_ids"] == []
    assert values["target_error"] == "No identity.read"
    assert conn.looked_up == []


def test_resolve_target_needs_no_identity_read_for_a_slack_id(denied):
    denied.add("identity.read")

    values = case_actions.resolve_target(Conn(), typed("U0123ABCD"), "UMOD")

    assert values["target_user_ids"] == ["U0123ABCD"]


def test_validation_errors_ask_for_a_member_when_both_fields_are_empty():
    assert action.validation_errors({**typed(""), "type_key": "warning"}) == {action.TARGET: "Select a member"}


def test_build_blocks_keeps_the_typed_text_out_of_the_member_picker():
    values = {**typed("gone@example.org"), "target_user_ids": ["UGONE"], "type_key": "warning"}

    blocks = {block.get("block_id"): block for block in action.build_blocks(49, values)}

    assert "initial_users" not in blocks[action.TARGET]["element"]
    assert blocks[action.TARGET]["optional"] is True
    assert blocks[action.TARGET_TEXT]["label"]["text"] == "Slack ID or email"
    assert blocks[action.TARGET_TEXT]["element"]["initial_value"] == "gone@example.org"


def test_submitted_values_read_the_typed_text():
    state = {"values": {action.TARGET_TEXT: {action.TARGET_TEXT: {"value": "  U0123ABCD "}}}}

    values = action.submitted_values(state)

    assert values["target_text"] == "U0123ABCD"
    assert values["target_user_ids"] == []


class App:
    def __init__(self):
        self.views = {}

    def action(self, key):
        return lambda fn: fn

    def view(self, key):
        def register(fn):
            self.views[key] = fn
            return fn
        return register


class Ack:
    def __init__(self):
        self.responses = []

    def __call__(self, **kwargs):
        self.responses.append(kwargs)


@pytest.fixture
def world(monkeypatch, denied):
    seen = {"logged": [], "denied": denied}

    @contextlib.contextmanager
    def session():
        yield Conn({"gone@example.org": ["UGONE"]})

    monkeypatch.setattr(handlers, "session", session)
    monkeypatch.setattr(handlers, "has_open_report", lambda conn, case_id: False)
    monkeypatch.setattr(memberguards, "guard_status",
                        lambda *args: {"enforceable": False, "guard": None, "relation": action.NO_GUARD})
    monkeypatch.setattr(memberguards, "apply_enforcement", lambda *args: None)
    monkeypatch.setattr(profile, "timezone", lambda client, user_id: dt.UTC)
    monkeypatch.setattr(handlers, "log_action",
                        lambda conn, case_id, values, user_id: seen["logged"].append(values["target_user_id"]))
    monkeypatch.setattr(handlers, "resolve_with_action", lambda *args: None)
    monkeypatch.setattr(handlers, "refresh_card", lambda *args: None)
    monkeypatch.setattr(handlers, "post_action_log", lambda *args: None)
    app = App()
    handlers.register(app)

    def submit(text, ack):
        state = {"values": {
            action.TARGET_TEXT: {action.TARGET_TEXT: {"value": text}},
            action.KIND: {action.KIND: {"selected_option": {"value": "warning"}}},
            action.REASON: {action.REASON: {"value": "spam"}},
        }}
        view = {"private_metadata": "49", "state": state, "blocks": []}
        app.views[action.CALLBACK](ack, {"user": {"id": "UMOD"}}, view, object())

    def submit_members(user_ids, ack, type_key="warning"):
        state = {"values": {
            action.TARGET: {action.TARGET: {"selected_users": user_ids}},
            action.KIND: {action.KIND: {"selected_option": {"value": type_key}}},
            action.REASON: {action.REASON: {"value": "spam"}},
        }}
        view = {"private_metadata": "49", "state": state, "blocks": []}
        app.views[action.CALLBACK](ack, {"user": {"id": "UMOD"}}, view, object())

    seen["submit"] = submit
    seen["submit_members"] = submit_members
    return seen


def test_log_action_against_a_member_found_by_email(world):
    ack = Ack()

    world["submit"]("gone@example.org", ack)

    assert ack.responses == [{}]
    assert world["logged"] == ["UGONE"]


def test_log_action_with_an_unknown_email_is_refused(world):
    ack = Ack()

    world["submit"]("nobody@example.org", ack)

    assert ack.responses == [{"response_action": "errors", "errors": {action.TARGET_TEXT: action.UNKNOWN_EMAIL}}]
    assert world["logged"] == []


def test_log_action_against_several_members_logs_each_one(world):
    ack = Ack()

    world["submit_members"](["UONE", "UTWO", "UTHREE"], ack)

    assert ack.responses == [{}]
    assert world["logged"] == ["UONE", "UTWO", "UTHREE"]


def test_log_action_against_several_members_takes_each_guard_default(world, monkeypatch):
    relations = {"UFREE": action.NO_GUARD, "UORPHAN": action.NO_CASE, "UBUSY": action.OTHER_CASE}
    seen = []
    monkeypatch.setattr(memberguards, "guard_status",
                        lambda conn, type_key, user_id, case_id, channel_id: {"enforceable": True, "guard": None,
                                                                              "relation": relations[user_id]})
    monkeypatch.setattr(memberguards, "apply_enforcement",
                        lambda conn, action_id, values, status, by: seen.append((values["target_user_id"],
                                                                                   values["enforcement"])))

    world["submit_members"](["UFREE", "UORPHAN", "UBUSY"], Ack(), type_key="perma_ban")

    assert seen == [("UFREE", action.OPEN_GUARD), ("UORPHAN", action.ATTACH), ("UBUSY", action.LOG_ONLY)]


def test_log_action_against_one_member_sets_no_default_enforcement(world, monkeypatch):
    seen = []
    monkeypatch.setattr(memberguards, "guard_status",
                        lambda *args: {"enforceable": True, "guard": None, "relation": action.NO_GUARD})
    monkeypatch.setattr(memberguards, "apply_enforcement",
                        lambda conn, action_id, values, status, by: seen.append(values.get("enforcement")))

    world["submit_members"](["UONE"], Ack(), type_key="perma_ban")

    assert seen == [None]


def test_log_action_with_no_member_is_refused(world):
    ack = Ack()

    world["submit_members"]([], ack)

    assert ack.responses == [{"response_action": "errors", "errors": {action.TARGET: "Select a member"}}]
    assert world["logged"] == []


def test_submitted_values_read_every_selected_member():
    state = {"values": {action.TARGET: {action.TARGET: {"selected_users": ["UONE", "UTWO"]}}}}

    values = action.submitted_values(state)

    assert values["selected_user_ids"] == ["UONE", "UTWO"] and values["target_user_ids"] == ["UONE", "UTWO"]


def test_build_blocks_offers_a_multi_select_with_the_selection_and_a_cap():
    values = {"selected_user_ids": ["UONE", "UTWO"], "target_user_ids": ["UONE", "UTWO"], "type_key": "warning"}

    element = {block.get("block_id"): block for block in action.build_blocks(49, values)}[action.TARGET]["element"]

    assert element["type"] == "multi_users_select"
    assert element["initial_users"] == ["UONE", "UTWO"]
    assert element["max_selected_items"] == action.MAX_TARGETS


def test_initial_values_preselect_only_the_first_subject():
    assert action.initial_values(["UONE", "UTWO"])["selected_user_ids"] == ["UONE"]
    assert action.initial_values([])["selected_user_ids"] == []


def test_validation_errors_cap_the_member_count():
    ids = [f"U{n}" for n in range(action.MAX_TARGETS + 1)]

    assert action.validation_errors({"type_key": "warning", "target_user_ids": ids, "reason": "spam"}) == \
        {action.TARGET: f"Select at most {action.MAX_TARGETS} members"}


def test_byline_names_every_member():
    values = {"type_key": "warning", "target_user_ids": ["UONE", "UTWO"]}

    assert action.byline(values, "UMOD") == "Against <@UONE>, <@UTWO>, logged by <@UMOD>"


def test_deactivation_note_counts_several_accounts():
    assert action.deactivation_note({"target_user_ids": ["UONE", "UTWO", "UTHREE"]}) == "Deactivates 3 accounts"
    assert action.deactivation_note({"target_user_ids": ["UONE"]}) == "Deactivates <@UONE>"
