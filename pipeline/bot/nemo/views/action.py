import datetime as dt
import re
from zoneinfo import ZoneInfo

import yaml

from bot.core import richtext
from bot.core.formatting import short_date, short_end, short_end_token
from bot.nemo.views import edit, lengths, resolve
from lib.paths import ACTIONS_FILE

CALLBACK = "case_action_log"

TARGET = "action_target"
TARGET_TEXT = "action_target_text"
KIND = "action_kind"
ALSO = "action_also"
UNTIL = "action_until"
UNTIL_TIME = "action_until_time"
DURATION = "action_duration"
WHERE = "action_where"
REASON = "action_reason"
SOLUTION = "action_solution"
RESOLVERS = "action_resolvers"
RESOLVE = "action_resolve"
NOTIFY = "action_notify"
MESSAGE = "action_message"
CATEGORY = "action_category"
GUARD_STATUS = "action_standing"
ENFORCEMENT = "action_settle"

RESOLVE_CASE = "resolve_case"
NOTIFY_REPORTER = "notify_reporter"

DEACTIVATION_GUARD = "deactivation"

ACTIONS_GROUP = "Actions"
DEACTIVATION_GROUP = "Account deactivation"

NO_GUARD = "no_guard"
NO_CASE = "no_case"
OTHER_CASE = "other_case"
THIS_CASE = "this_case"

OPEN_GUARD = "apply"
ATTACH = "adopt"
EXTEND = "extend"
LOG_ONLY = "record"

DEFAULT_ENFORCEMENT = {
    NO_GUARD: OPEN_GUARD,
    NO_CASE: ATTACH,
    OTHER_CASE: LOG_ONLY,
    THIS_CASE: LOG_ONLY,
}

REASON_LIMIT = 2000

MAX_TARGETS = 20

NO_REASON_CATEGORIES = ("adult",)

UNDER_13 = "under_13"
UNDER_13_GRACE = dt.timedelta(hours=48)

REQUIRED = "required"

EMAIL = re.compile(r"\A[^@\s]+@[^@\s]+\.[^@\s]+\Z")

INVALID_TARGET = "Invalid Slack ID or email"
END_OR_DURATION = "Use End or Duration, not both"
INVALID_DURATION = "Enter a duration such as 30m, 12h, 7d or 2w"
UNKNOWN_EMAIL = "Member not found"
SHARED_EMAIL = "Multiple members with this email"
ENDS_BEFORE_START = "Select an end after the deactivation starts in 48 hours"

TABLE = None


def targets(values):
    ids = values.get("target_user_ids")
    if ids is not None:
        return list(ids)
    return [values["target_user_id"]] if values.get("target_user_id") else []


def table():
    global TABLE
    if TABLE is None:
        TABLE = yaml.safe_load(ACTIONS_FILE.read_text())["actions"]
    return TABLE


def label(key):
    row = table().get(key)
    return row["label"] if row else key.replace("_", " ")


def additional_keys():
    excluded = {"enforce", "expires", "channel", "thread_lock"}
    return [key for key, row in table().items() if not excluded & set(row)]


def shows_also(key):
    return bool(key) and not table().get(key, {}).get("thread_lock")


def also_keys(values):
    wanted = set(values.get("also") or [])
    return [key for key in additional_keys() if key in wanted and key != values.get("type_key")]


def labels(values):
    return ", ".join(label(key) for key in [values["type_key"], *also_keys(values)])


def also_block(key, selected=()):
    options = [
        {"text": {"type": "plain_text", "text": label(one)}, "value": one}
        for one in additional_keys() if one != key
    ]
    element = {"type": "checkboxes", "action_id": ALSO, "options": options}
    initial = [one for one in options if one["value"] in selected]
    if initial:
        element["initial_options"] = initial
    return {
        "type": "input",
        "block_id": ALSO,
        "optional": True,
        "label": {"type": "plain_text", "text": "Additional actions"},
        "element": element,
    }


def takes_expiry(key):
    return bool(table().get(key, {}).get("expires"))


def needs_expiry(key):
    return table().get(key, {}).get("expires") == REQUIRED


def enforce(key):
    return table().get(key, {}).get("enforce") or {}


def guard_kind(key):
    return enforce(key).get("guard")


def deactivates(key):
    return guard_kind(key) == DEACTIVATION_GUARD


def queues_deactivation(values, guard_status=None):
    return deactivates(values.get("type_key")) and not (guard_status or {}).get("guard")


def deactivation_note(values):
    ids = targets(values)
    when = " in 48 hours" if has_grace(values) else ""
    if len(ids) > 1:
        return f"Deactivates {len(ids)} accounts{when}"
    return f"Deactivates <@{ids[0]}>{when}" if ids else f"Deactivates the account{when}"


def has_grace(values):
    return (values.get("category_key") or values.get("case_category_key")) == UNDER_13


def with_start(values, guard_status=None):
    if not (queues_deactivation(values, guard_status) and has_grace(values)):
        return {**values, "starts_at": None}
    return {**values, "starts_at": (values.get("submitted_at") or dt.datetime.now(dt.UTC)) + UNDER_13_GRACE}


def guard_scope(key):
    return enforce(key).get("scope")


def guard_mode(key):
    return enforce(key).get("carry")


def needs_channel(key):
    return table().get(key, {}).get("channel") == "required"


def takes_channel(key):
    return bool(table().get(key, {}).get("channel"))


def choices():
    return [
        {"text": {"type": "plain_text", "text": row["label"]}, "value": key}
        for key, row in table().items()
    ]


def choice_groups():
    options = choices()
    groups = [
        (ACTIONS_GROUP, [one for one in options if not deactivates(one["value"])]),
        (DEACTIVATION_GROUP, [one for one in options if deactivates(one["value"])]),
    ]
    return [
        {"label": {"type": "plain_text", "text": text}, "options": grouped}
        for text, grouped in groups
        if grouped
    ]


def category_choices():
    return [edit.option(label, key) for key, label in edit.categories().items()]


def needs_reason(category_key):
    return category_key not in NO_REASON_CATEGORIES


def guard_reason(values):
    key = values.get("category_key")
    return values.get("reason") or edit.categories().get(key, key)


def category_initial_option(selected_key):
    matches = [one for one in category_choices() if one["value"] == selected_key]
    return {"initial_option": matches[0]} if matches else {}


def kind_initial_option(selected_key):
    matches = [one for one in choices() if one["value"] == selected_key]
    return {"initial_option": matches[0]} if matches else {}


def expiry(values):
    length = lengths.duration(values.get("duration"))
    if length:
        return (values.get("starts_at") or values.get("submitted_at") or dt.datetime.now(dt.UTC)) + length
    on = values.get("expires_on")
    if not on:
        return None
    zone = ZoneInfo(values["timezone"]) if values.get("timezone") else dt.UTC
    return lengths.end_at(on, values.get("expires_time"), zone)


def format_date(at):
    return short_date(at) if at else None


def format_end(at):
    return short_end(at) if at else None


def header_text(values, channel_name=None):
    key = values["type_key"]
    parts = [label(key)]
    if needs_channel(key) and values.get("channel_id"):
        parts.append(f"from #{channel_name}" if channel_name else f"from {values['channel_id']}")
    others = [label(one) for one in also_keys(values)]
    return ", ".join([" ".join(parts), *others])


def existing_action_text(guard):
    text = label(guard["kind"]).lower()
    where = guard.get("channel_id")
    return f"{text} in <#{where}>" if where else text


def case_attribution_text(guard, case_id):
    guard_case_id = guard.get("case_id")
    if guard_case_id is None:
        return "with no case"
    if case_id is not None and guard_case_id == case_id:
        return "on this case"
    return f"on *case {guard_case_id}*"


def footnote(guard):
    parts = [f"set by <@{guard['opened_by']}>"]
    since = format_date(guard.get("opened_at"))
    if since:
        parts.append(f"since {since}")
    until = format_end(guard.get("expires_at"))
    parts.append(f"until {until}" if until else "no end date")
    if guard.get("enforced_by") == "by_hand":
        parts.append("manual")
    elif guard.get("enforced_by") == "firehose":
        parts.append("Firehose")
    elif guard.get("enforcement_status") == "failed":
        parts.append("not enforced")
    elif guard.get("enforcement_status") == "pending":
        parts.append("pending")
    return ", ".join(parts)


def existing_guard_blocks(guard_status):
    guard = (guard_status or {}).get("guard")
    if not guard:
        return []

    return [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": "<@{}> already has an active {} {}.".format(
                    guard["subject_id"], existing_action_text(guard), case_attribution_text(guard, guard_status.get("case_id"))
                ),
            },
        },
        {
            "type": "context",
            "block_id": GUARD_STATUS,
            "elements": [{"type": "mrkdwn", "text": footnote(guard)}],
        },
    ]


def enforcement_options(values, guard_status):
    guard_status = guard_status or {}
    if not guard_status.get("enforceable"):
        return []

    relation = guard_status.get("relation") or NO_GUARD
    if relation == NO_GUARD:
        return []
    if relation == NO_CASE:
        return [
            (ATTACH, "Attach to case"),
            (LOG_ONLY, "Log only"),
        ]

    built = []
    if takes_expiry(values.get("type_key")):
        built.append((EXTEND, "Update end date"))
    built.append((LOG_ONLY, "Log only"))
    return built if len(built) > 1 else []


def enforcement_blocks(values, guard_status):
    options = enforcement_options(values, guard_status)
    if not options:
        return []

    relation = (guard_status or {}).get("relation") or NO_GUARD
    selected = values.get("enforcement")
    if selected not in dict(options):
        selected = DEFAULT_ENFORCEMENT.get(relation, LOG_ONLY)

    built = [
        {"text": {"type": "plain_text", "text": text}, "value": value}
        for value, text in options
    ]
    matches = [one for one in built if one["value"] == selected]
    return [
        {
            "type": "input",
            "block_id": ENFORCEMENT,
            "label": {"type": "plain_text",
                      "text": "Deactivation" if deactivates(values.get("type_key")) else "Enforcement"},
            "element": {
                "type": "radio_buttons",
                "action_id": ENFORCEMENT,
                "options": built,
                **({"initial_option": matches[0]} if matches else {}),
            },
        }
    ]


def typed_target(text):
    user_id, rest = richtext.leading_user_id(text.upper())
    if user_id and not rest:
        return user_id, None
    if EMAIL.match(text):
        return None, text.lower()
    return None, None


def initial_values(subjects=(), category=None):
    return {
        "selected_user_ids": list(subjects[:1]),
        "target_user_ids": list(subjects[:1]),
        "category_key": category,
    }


def build_blocks(case_id, values, guard_status=None, end_error=None, open_report=False):
    key = values.get("type_key")
    built = [
        {
            "type": "input",
            "block_id": TARGET,
            "dispatch_action": True,
            "optional": True,
            "label": {"type": "plain_text", "text": "Members"},
            "element": {
                "type": "multi_users_select",
                "action_id": TARGET,
                "placeholder": {"type": "plain_text", "text": "Select members"},
                "max_selected_items": MAX_TARGETS,
                **(
                    {"initial_users": values["selected_user_ids"]}
                    if values.get("selected_user_ids")
                    else {}
                ),
            },
        },
        {
            "type": "input",
            "block_id": TARGET_TEXT,
            "dispatch_action": True,
            "optional": True,
            "label": {"type": "plain_text", "text": "Slack ID or email"},
            "element": {
                "type": "plain_text_input",
                "action_id": TARGET_TEXT,
                "dispatch_action_config": {"trigger_actions_on": ["on_enter_pressed"]},
                **({"initial_value": values["target_text"]} if values.get("target_text") else {}),
            },
        },
        {
            "type": "input",
            "block_id": KIND,
            "dispatch_action": True,
            "label": {"type": "plain_text", "text": "Action"},
            "element": {
                "type": "static_select",
                "action_id": KIND,
                "placeholder": {"type": "plain_text", "text": "Select an action"},
                "option_groups": choice_groups(),
                **kind_initial_option(key),
            },
        },
    ]

    if shows_also(key):
        built.append(also_block(key, values.get("also") or []))

    if queues_deactivation(values, guard_status):
        built.append({"type": "context", "elements": [{"type": "mrkdwn", "text": deactivation_note(values)}]})

    built += existing_guard_blocks(guard_status)

    if takes_expiry(key):
        built += lengths.end_row(
            UNTIL, "End", (values.get("expires_on"), values.get("expires_time")), end_error,
            date_action=UNTIL, time_action=UNTIL_TIME, tz=values.get("timezone"), optional=not needs_expiry(key),
        )
        built.append(duration_block(values.get("duration")))

    if takes_channel(key):
        built.append(
            {
                "type": "input",
                "block_id": WHERE,
                "dispatch_action": True,
                "optional": not needs_channel(key),
                "label": {"type": "plain_text", "text": "Channel"},
                "element": {
                    "type": "conversations_select",
                    "action_id": WHERE,
                    "placeholder": {"type": "plain_text", "text": "Select a channel"},
                    **(
                        {"initial_conversation": values["channel_id"]}
                        if values.get("channel_id")
                        else {}
                    ),
                },
            }
        )

    built += enforcement_blocks(values, guard_status)

    built.append(
        {
            "type": "input",
            "block_id": CATEGORY,
            "dispatch_action": True,
            "optional": True,
            "label": {"type": "plain_text", "text": "Violation"},
            "element": {
                "type": "static_select",
                "action_id": CATEGORY,
                "placeholder": {"type": "plain_text", "text": "Select a violation"},
                "options": category_choices(),
                **category_initial_option(values.get("category_key")),
            },
        }
    )
    if needs_reason(values.get("category_key")):
        built.append(
            {
                "type": "input",
                "block_id": REASON,
                "label": {"type": "plain_text", "text": "Reason"},
                "element": {
                    "type": "plain_text_input",
                    "action_id": REASON,
                    "multiline": True,
                    "max_length": REASON_LIMIT,
                    **({"initial_value": values["reason"]} if values.get("reason") else {}),
                },
            }
        )
    built += [
        {
            "type": "input",
            "block_id": SOLUTION,
            "optional": True,
            "label": {"type": "plain_text", "text": "How Was This Solved? (Text edition)"},
            "element": {
                "type": "plain_text_input",
                "action_id": SOLUTION,
                "multiline": True,
                "max_length": REASON_LIMIT,
                **({"initial_value": values["solution"]} if values.get("solution") else {}),
            },
        },
        {
            "type": "input",
            "block_id": RESOLVERS,
            "optional": True,
            "label": {"type": "plain_text", "text": "Who Resolved This? (Thank you btw <3)"},
            "element": {
                "type": "multi_external_select",
                "action_id": RESOLVERS,
                "placeholder": {"type": "plain_text", "text": "Select people"},
                "min_query_length": 0,
                **({"initial_options": resolver_initial_options(values)} if values.get("resolved_by") else {}),
            },
        },
        resolve_block(values.get("resolve_case")),
    ]
    if values.get("resolve_case") and open_report:
        built += notify_blocks(values)
    return built


OPTION_TEXT_LIMIT = 75


def resolver_option(user_id, name=None):
    return {"text": {"type": "plain_text", "text": (name or user_id)[:OPTION_TEXT_LIMIT]}, "value": user_id}


def resolver_options(rows):
    return [resolver_option(user_id, name) for user_id, name in rows]


def resolver_initial_options(values):
    labels = values.get("resolver_labels") or {}
    return [resolver_option(one, labels.get(one)) for one in values["resolved_by"]]


def duration_block(value=None):
    return {
        "type": "input",
        "block_id": DURATION,
        "optional": True,
        "label": {"type": "plain_text", "text": "Duration"},
        "element": {
            "type": "plain_text_input",
            "action_id": DURATION,
            "placeholder": {"type": "plain_text", "text": "7d"},
            **({"initial_value": value} if value else {}),
        },
    }


RESOLVE_OPTION = {"text": {"type": "plain_text", "text": "Yes"}, "value": RESOLVE_CASE}
NOTIFY_OPTION = {"text": {"type": "plain_text", "text": "Yes"}, "value": NOTIFY_REPORTER}


def tick_block(block_id, label, option, checked):
    return {
        "type": "input",
        "block_id": block_id,
        "dispatch_action": True,
        "optional": True,
        "label": {"type": "plain_text", "text": label},
        "element": {
            "type": "checkboxes",
            "action_id": block_id,
            "options": [option],
            **({"initial_options": [option]} if checked else {}),
        },
    }


def resolve_block(checked):
    return tick_block(RESOLVE, "Resolve Case?", RESOLVE_OPTION, checked)


def notify_blocks(values):
    notify = values.get("notify_reporter", True)
    built = [tick_block(NOTIFY, "Notify the reporter", NOTIFY_OPTION, notify)]
    if notify:
        built.append({
            "type": "input",
            "block_id": MESSAGE,
            "label": {"type": "plain_text", "text": "Message to reporter"},
            "element": {
                "type": "plain_text_input",
                "action_id": MESSAGE,
                "multiline": True,
                "max_length": REASON_LIMIT,
                "initial_value": values.get("message") or resolve.default_message(),
            },
        })
    return built


def build_view(case_id, subjects=(), category=None, values=None, guard_status=None, end_error=None,
               open_report=False, timezone=None):
    shown = values or initial_values(subjects, category)
    if timezone:
        shown = {**shown, "timezone": timezone}
    submit = "Log"
    if queues_deactivation(shown, guard_status):
        submit = "Log and schedule" if has_grace(shown) else "Log and deactivate"
    return {
        "type": "modal",
        "callback_id": CALLBACK,
        "private_metadata": str(case_id),
        "title": {"type": "plain_text", "text": "Log action"},
        "submit": {"type": "plain_text", "text": submit},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": build_blocks(case_id, shown, guard_status, end_error, open_report),
    }


HEADER_TEXT_LIMIT = 150


def resolvers(values, by):
    return list(values.get("resolved_by") or []) or [by]


def byline(values, by):
    text = "Against " + ", ".join(f"<@{one}>" for one in targets(values))
    if values.get("starts_at"):
        text += f", deactivates {short_end_token(values['starts_at'])}"
    until = expiry(values) if takes_expiry(values["type_key"]) else None
    if until:
        text += f" {lengths.logged_ends(until)}"
    text += f", logged by <@{by}>"
    resolved_by = resolvers(values, by)
    if resolved_by != [by]:
        text += ", resolved by " + ", ".join(f"<@{one}>" for one in resolved_by)
    return text


def log_blocks(values, by, channel_name=None):
    built = [
        {
            "type": "header",
            "text": {"type": "plain_text",
                      "text": header_text(values, channel_name)[:HEADER_TEXT_LIMIT]},
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": byline(values, by)}],
        },
    ]
    if values.get("reason"):
        built += [
            {"type": "divider"},
            {"type": "section", "text": {"type": "mrkdwn", "text": f"> {values['reason']}"}},
        ]
    if values.get("solution"):
        built.append({
            "type": "context",
            "elements": [{
                "type": "mrkdwn",
                "text": f"*How Was This Solved?* {values['solution']}",
            }],
        })
    return built


def requires_refresh(values, block_ids, guard_status=None, open_report=False):
    key = values.get("type_key")
    if values.get("resolve_case") and open_report and NOTIFY not in block_ids:
        return True
    if takes_expiry(key) and UNTIL not in block_ids:
        return True
    if needs_channel(key) and WHERE not in block_ids:
        return True
    if CATEGORY in block_ids and needs_reason(values.get("category_key")) and REASON not in block_ids:
        return True
    if (guard_status or {}).get("guard") and GUARD_STATUS not in block_ids:
        return True
    return bool(enforcement_options(values, guard_status)) and ENFORCEMENT not in block_ids


def ticked(values, block_id, value):
    return any(
        one.get("value") == value
        for one in values.get(block_id, {}).get(block_id, {}).get("selected_options") or []
    )


def submitted_values(view_state):
    values = view_state.get("values", {})
    selected_user_ids = values.get(TARGET, {}).get(TARGET, {}).get("selected_users") or []
    selected_resolvers = values.get(RESOLVERS, {}).get(RESOLVERS, {}).get("selected_options") or []
    return {
        "selected_user_ids": selected_user_ids,
        "target_user_ids": list(selected_user_ids),
        "target_text": (values.get(TARGET_TEXT, {}).get(TARGET_TEXT, {}).get("value") or "").strip(),
        "type_key": (
            (values.get(KIND, {}).get(KIND, {}).get("selected_option") or {}).get("value")
        ),
        "also": [one.get("value") for one in values.get(ALSO, {}).get(ALSO, {}).get("selected_options") or []],
        "expires_on": values.get(UNTIL, {}).get(UNTIL, {}).get("selected_date"),
        "expires_time": values.get(UNTIL, {}).get(UNTIL_TIME, {}).get("selected_time"),
        "duration": (values.get(DURATION, {}).get(DURATION, {}).get("value") or "").strip(),
        "submitted_at": dt.datetime.now(dt.UTC).replace(microsecond=0),
        "channel_id": values.get(WHERE, {}).get(WHERE, {}).get("selected_conversation"),
        "enforcement": (
            (values.get(ENFORCEMENT, {}).get(ENFORCEMENT, {}).get("selected_option") or {}).get("value")
        ),
        "reason": (values.get(REASON, {}).get(REASON, {}).get("value") or "").strip(),
        "solution": (values.get(SOLUTION, {}).get(SOLUTION, {}).get("value") or "").strip(),
        "resolved_by": [one["value"] for one in selected_resolvers],
        "resolver_labels": {one["value"]: one["text"]["text"] for one in selected_resolvers},
        "resolve_case": ticked(values, RESOLVE, RESOLVE_CASE),
        "notify_reporter": ticked(values, NOTIFY, NOTIFY_REPORTER) if NOTIFY in values else True,
        "message": (values.get(MESSAGE, {}).get(MESSAGE, {}).get("value") or "").strip() or None,
        "category_key": (
            (values.get(CATEGORY, {}).get(CATEGORY, {}).get("selected_option") or {})
            .get("value")
        ),
    }


def validation_errors(values):
    key = values.get("type_key")
    if not key:
        return {KIND: "Select an action"}
    if values.get("target_error"):
        return {TARGET_TEXT: values["target_error"]}
    if not targets(values):
        return {TARGET: "Select a member"}
    if len(targets(values)) > MAX_TARGETS:
        return {TARGET: f"Select at most {MAX_TARGETS} members"}
    if values.get("duration"):
        if values.get("expires_on") or values.get("expires_time"):
            return {DURATION: END_OR_DURATION}
        if lengths.duration(values["duration"]) is None:
            return {DURATION: INVALID_DURATION}
    if needs_expiry(key) and not values.get("expires_on") and not values.get("duration"):
        return {UNTIL: f"A {label(key).lower()} needs an end date or duration."}
    if values.get("expires_time") and not values.get("expires_on"):
        return {UNTIL: "Pick a date for the end time."}
    if values.get("starts_at") and takes_expiry(key):
        ends = expiry(values)
        if ends and ends <= values["starts_at"]:
            return {UNTIL: ENDS_BEFORE_START}
    if needs_channel(key) and not values.get("channel_id"):
        return {WHERE: "Select a channel"}
    if values.get("enforcement") == EXTEND and not values.get("expires_on") and not values.get("duration"):
        return {UNTIL: "Select an end date or duration"}
    if needs_reason(values.get("category_key")) and not values.get("reason"):
        return {REASON: "Add a reason."}
    return None


def details(values):
    if not takes_channel(values["type_key"]) or not values.get("channel_id"):
        return {}
    return {"channel_id": values["channel_id"]}
