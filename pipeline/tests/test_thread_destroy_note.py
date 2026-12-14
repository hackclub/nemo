import json

from bot.nemo import guards, guard_actions
from bot.nemo.views import guard as card


def rich_text(text):
    return {
        "type": "rich_text",
        "elements": [
            {"type": "rich_text_section", "elements": [{"type": "text", "text": text}]}
        ],
    }


def view_state(reason="enough", note_checked=False, note=None):
    values = {card.REASON: {card.REASON: {"value": reason}}}
    if note_checked:
        values[card.NOTE] = {card.NOTE: {"selected_options": [card.note_option()]}}
    if note is not None:
        values[card.NOTE_TEXT] = {card.NOTE_TEXT: {"rich_text_value": note}}
    return {"values": values}


def block_ids(view):
    return [one.get("block_id") for one in view["blocks"]]


def test_destroy_view_without_note_checkbox_hides_note_text_field():
    view = card.destroy_view("C1", "100.000")

    assert card.NOTE in block_ids(view)
    assert card.NOTE_TEXT not in block_ids(view)


def test_destroy_view_with_note_checkbox_shows_note_text_field():
    values = card.submitted_values(view_state(note_checked=True))
    view = card.destroy_view("C1", "100.000", values=values)

    assert card.NOTE_TEXT in block_ids(view)


def test_destroy_view_with_submitted_values_preserves_reason():
    values = card.submitted_values(view_state(reason="a raid", note_checked=True))
    view = card.destroy_view("C1", "100.000", values=values)
    reason = next(one for one in view["blocks"] if one.get("block_id") == card.REASON)

    assert reason["element"]["initial_value"] == "a raid"


def test_destroy_view_with_submitted_values_preserves_note_text():
    note = rich_text("we removed this")
    values = card.submitted_values(view_state(note_checked=True, note=note))
    view = card.destroy_view("C1", "100.000", values=values)
    field = next(one for one in view["blocks"] if one.get("block_id") == card.NOTE_TEXT)

    assert field["element"]["initial_value"] == note


def test_destroy_view_note_toggle_is_optional_dispatch_action():
    view = card.destroy_view("C1", "100.000")
    toggle = next(one for one in view["blocks"] if one.get("block_id") == card.NOTE)

    assert toggle["dispatch_action"] is True
    assert toggle["optional"] is True


def test_validation_errors_checked_note_without_text_returns_error():
    values = card.submitted_values(view_state(note_checked=True))

    assert card.validation_errors(values) == {card.NOTE_TEXT: "Enter note text"}


def test_validation_errors_unchecked_note_returns_none():
    assert card.validation_errors(card.submitted_values(view_state())) is None


def test_validation_errors_checked_note_with_text_returns_none():
    values = card.submitted_values(view_state(note_checked=True, note=rich_text("we removed this")))

    assert card.validation_errors(values) is None


def test_note_text_flattens_rich_text_to_plain_text():
    values = card.submitted_values(view_state(note_checked=True, note=rich_text("we removed this")))

    assert card.note_text(values) == "we removed this"


class Conn:
    def __init__(self, rows=None):
        self.rows = rows or {}
        self.executed = []

    def execute(self, sql, args=None):
        self.executed.append((sql, args))
        return self

    def fetchone(self):
        for mark, row in self.rows.items():
            if mark in self.executed[-1][0]:
                return row
        return None

    def args_for(self, mark):
        return [args for sql, args in self.executed if mark in sql]


def test_set_note_writes_rich_text_plain_text_and_guard_id():
    conn = Conn()
    note = rich_text("we removed this")
    guards.set_note(conn, 9, note, "we removed this")

    rich, text, guard_id = conn.args_for("SET note_rich")[0]
    assert json.loads(rich) == note
    assert text == "we removed this"
    assert guard_id == 9


class Client:
    def __init__(self, response=None, raises=False):
        self.response = response or {"ts": "100.500"}
        self.raises = raises
        self.posted = []

    def chat_postMessage(self, **kwargs):
        if self.raises:
            raise RuntimeError("channel_not_found")
        self.posted.append(kwargs)
        return self.response


def install_fakes(monkeypatch, note_row, note_posted_calls=None):
    conn = Conn()
    posted_calls = [] if note_posted_calls is None else note_posted_calls
    monkeypatch.setattr(guards, "note_for", lambda _conn, _gid: note_row)
    monkeypatch.setattr(guards, "note_posted",
                        lambda _conn, gid, ts: posted_calls.append((gid, ts)))
    monkeypatch.setattr(guard_actions, "session", lambda: _Session(conn))
    return conn


class _Session:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, *_):
        return False


def test_post_note_without_note_returns_none_and_does_not_post(monkeypatch):
    install_fakes(monkeypatch, (None, None, None))
    client = Client()

    assert guard_actions.post_note(client, 9, "C1", "100.000", "UMOD") is None
    assert client.posted == []


def test_post_note_posts_in_thread_with_moderator_signature_and_records_ts(monkeypatch):
    note_posted_calls = []
    note = rich_text("we removed this")
    install_fakes(monkeypatch, (note, "we removed this", None), note_posted_calls)
    client = Client()

    ts = guard_actions.post_note(client, 9, "C1", "100.000", "UMOD")

    assert ts == "100.500"
    assert note_posted_calls == [(9, "100.500")]
    message = client.posted[0]
    assert message["thread_ts"] == "100.000"
    assert message["text"] == "we removed this"
    assert message["blocks"][0] == note
    assert "<@UMOD>" in message["blocks"][1]["elements"][0]["text"]


def test_post_note_already_posted_returns_existing_ts_without_posting(monkeypatch):
    install_fakes(monkeypatch, (rich_text("x"), "x", "100.400"))
    client = Client()

    assert guard_actions.post_note(client, 9, "C1", "100.000", "UMOD") == "100.400"
    assert client.posted == []


def test_post_note_slack_error_returns_none(monkeypatch):
    install_fakes(monkeypatch, (rich_text("x"), "x", None))
    client = Client(raises=True)

    assert guard_actions.post_note(client, 9, "C1", "100.000", "UMOD") is None


def messages(*stamps):
    return [{"ts": ts} for ts in stamps]


def test_unremoved_timestamps_excludes_note_timestamp():
    values = messages("100.000", "100.100", "100.500", "100.200")

    assert guard_actions.unremoved_timestamps(values, "100.000", "100.500") == ["100.100", "100.200"]


def test_unremoved_timestamps_with_root_and_note_only_returns_root():
    values = messages("100.000", "100.500")

    assert guard_actions.unremoved_timestamps(values, "100.000", "100.500") == ["100.000"]


def test_unremoved_timestamps_excludes_undeletable_replies():
    values = messages("100.000", "100.100", "100.200")

    assert guard_actions.unremoved_timestamps(values, "100.000", None, {"100.100"}) == ["100.200"]


def test_unremoved_timestamps_falls_back_to_root_when_only_undeletable_replies_remain():
    values = messages("100.000", "100.100")

    assert guard_actions.unremoved_timestamps(values, "100.000", None, {"100.100"}) == ["100.000"]


def test_unremoved_timestamps_is_empty_when_the_root_is_undeletable():
    values = messages("100.000", "100.100")

    assert guard_actions.unremoved_timestamps(values, "100.000", None, {"100.000", "100.100"}) == []


def test_unremoved_timestamps_without_note_returns_root_only_when_no_replies():
    values = messages("100.000", "100.100")

    assert guard_actions.unremoved_timestamps(values, "100.000") == ["100.100"]
    assert guard_actions.unremoved_timestamps(messages("100.000"), "100.000") == ["100.000"]


def test_destroy_view_first_block_is_sign_out_context():
    view = card.destroy_view("C1", "100.000")

    assert view["blocks"][0] == card.context_block()


class Rows(Conn):
    def __init__(self, reason=None):
        super().__init__()
        self.reason = reason

    def fetchone(self):
        return (self.reason,) if self.reason else None


def test_reason_of_reads_the_guard_reason():
    assert guards.reason_of(Rows("raid"), 9) == "raid"
    assert guards.reason_of(Rows(), 9) is None


def test_adopt_notice_sets_the_warning_and_marks_it_removed():
    conn = Conn()

    guards.adopt_notice(conn, 12, "100.500")

    assert conn.args_for("SET warned_ts") == [("100.500", 12)]
    assert conn.args_for("SET warning_removed_at") == [(12,)]


def test_lock_notice_query_skips_a_lock_whose_notice_is_the_destroy_note():
    assert "warning_removed_at IS NULL" in guards.LOCK_NOTICE


def test_lock_destroyed_thread_opens_an_open_ended_lock_under_the_note(monkeypatch):
    opened, adopted = [], []
    monkeypatch.setattr(guards, "reason_of", lambda conn, guard_id: "raid")
    monkeypatch.setattr(guards, "open_guard", lambda *args, **kwargs: opened.append((args, kwargs)) or 12)
    monkeypatch.setattr(guards, "adopt_notice", lambda conn, guard_id, ts: adopted.append((guard_id, ts)))

    lock_id = guard_actions.lock_destroyed_thread(Conn(), 9, "C1", "100.000", "UMOD", "100.500")

    assert lock_id == 12
    assert opened[0][0][1:] == (guards.LOCK, "C1", "100.000", "UMOD", "raid")
    assert opened[0][1] == {}
    assert adopted == [(12, "100.500")]


def test_lock_destroyed_thread_leaves_a_thread_that_already_has_a_live_guard(monkeypatch):
    adopted = []
    monkeypatch.setattr(guards, "reason_of", lambda conn, guard_id: "raid")
    monkeypatch.setattr(guards, "open_guard", lambda *args, **kwargs: None)
    monkeypatch.setattr(guards, "adopt_notice", lambda conn, guard_id, ts: adopted.append(guard_id))

    assert guard_actions.lock_destroyed_thread(Conn(), 9, "C1", "100.000", "UMOD", "100.500") is None
    assert adopted == []


def run_destroy(monkeypatch, note_ts, refuse_deletes=False, stamps=("100.000", "100.500"), refused=None):
    calls = {"opened": [], "adopted": [], "finished": [], "removed": [], "noticed": []}
    guard_row = (9, guards.DESTROY, "C1", "100.000", "warned", "UMOD", None, None)
    refused = refused or {}

    def remove(client, channel_id, ts):
        error = refused.get(ts) or ("internal_error" if refuse_deletes else None)
        if error:
            raise RuntimeError(error)
        calls["removed"].append(ts)

    monkeypatch.setattr(guard_actions, "session", lambda: _Session(Conn()))
    monkeypatch.setattr(guards, "by_id", lambda conn, guard_id: guard_row)
    monkeypatch.setattr(guards, "start", lambda conn, guard_id: None)
    monkeypatch.setattr(guards, "transcript", lambda client, channel_id, thread_ts: [
        one for one in messages(*stamps) if one["ts"] not in calls["removed"]])
    monkeypatch.setattr(guards, "store_transcript", lambda *args: None)
    monkeypatch.setattr(guards, "add_progress", lambda *args: None)
    monkeypatch.setattr(guards, "refresh", lambda conn: 0)
    monkeypatch.setattr(guards, "finish", lambda conn, guard_id, state, *args, **kwargs: calls["finished"].append(state))
    monkeypatch.setattr(guards, "reason_of", lambda conn, guard_id: "raid")
    monkeypatch.setattr(guards, "open_guard", lambda conn, *args: calls["opened"].append(args) or 12)
    monkeypatch.setattr(guards, "adopt_notice", lambda conn, guard_id, ts: calls["adopted"].append((guard_id, ts)))
    monkeypatch.setattr(guard_actions, "user_names", lambda client, found: {})
    monkeypatch.setattr(guard_actions, "post_note", lambda *args: note_ts)
    monkeypatch.setattr(guard_actions, "remove", remove)
    monkeypatch.setattr(guard_actions, "post_destroy_notice", lambda *args: calls["noticed"].append(args))
    guard_actions.destroy(object(), 9)
    return calls


def test_destroy_with_a_note_locks_the_thread_without_posting(monkeypatch):
    calls = run_destroy(monkeypatch, "100.500")

    assert calls["finished"] == ["done"]
    assert calls["opened"] == [(guards.LOCK, "C1", "100.000", "UMOD", "raid")]
    assert calls["adopted"] == [(12, "100.500")]


def test_destroy_without_a_note_does_not_lock(monkeypatch):
    calls = run_destroy(monkeypatch, None)

    assert calls["finished"] == ["done"] and calls["opened"] == []


def test_destroy_that_fails_does_not_lock(monkeypatch):
    calls = run_destroy(monkeypatch, "100.500", refuse_deletes=True)

    assert calls["finished"] == ["failed"] and calls["opened"] == []


def test_destroy_skips_replies_slack_will_not_delete(monkeypatch):
    calls = run_destroy(monkeypatch, "100.500", stamps=("100.000", "100.100", "100.200", "100.500"),
                        refused={"100.200": "cant_delete_message"})

    assert calls["finished"] == ["done"]
    assert calls["removed"] == ["100.100", "100.000"]
    assert calls["noticed"][0][-3:] == (2, 1, "raid")
    assert calls["opened"] == [(guards.LOCK, "C1", "100.000", "UMOD", "raid")]


def test_destroy_with_an_undeletable_root_finishes_without_retrying(monkeypatch):
    calls = run_destroy(monkeypatch, "100.500", refused={"100.000": "cant_delete_message"})

    assert calls["finished"] == ["done"]
    assert calls["removed"] == []
    assert calls["noticed"][0][-3:] == (0, 1, "raid")


def test_destroy_still_fails_on_errors_other_than_cant_delete(monkeypatch):
    calls = run_destroy(monkeypatch, "100.500", stamps=("100.000", "100.100", "100.200", "100.500"),
                        refused={"100.100": "cant_delete_message", "100.200": "internal_error"})

    assert calls["finished"] == ["failed"]
    assert calls["noticed"] == []
