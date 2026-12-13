import datetime as dt
import logging
import re

from slack_sdk.errors import SlackApiError

from bot.core import access, audit, richtext, session
from bot.core.formatting import short_end
from bot.nemo import (
    case_actions,
    case_modal,
    channelguards,
    guard_commands,
    memberguards,
    mentions,
    open_cases,
    photo_removals,
    purge_requests,
    reactivation,
    record,
)
from bot.nemo.views import help as helping
from bot.nemo.views import action, lengths, member_view, merge
from bot.nemo.views import slowmode as slowcard

log = logging.getLogger("bot.nemo")

COMMAND = "/nemo"
LOOKUP = "lookup"
MENTIONS = "mentions"
NOTE = "note"
OPEN = "open"
MERGE = "merge"
SHUSH = "shush"
CHANNEL_BAN = "channelban"
UNSHUSH = "unshush"
UNBAN = "unban"
PURGE = "purge"
REMOVE_PFP = "removepfp"
SLOWMODE = "slowmode"
QUEUE = "queue"
OPEN_RECORD = member_view.OPEN_WEB
OFF = "off"

MEMBER_REQUIRED_VERBS = (LOOKUP, MENTIONS, NOTE, SHUSH, CHANNEL_BAN, UNSHUSH, UNBAN, REMOVE_PFP)
MEMBER_VERBS = (*MEMBER_REQUIRED_VERBS, OPEN, PURGE)
VERBS = (*MEMBER_REQUIRED_VERBS, OPEN, MERGE, PURGE, SLOWMODE, QUEUE, *guard_commands.VERBS)
TEXT_REQUIRED_VERBS = (NOTE, OPEN, SHUSH, CHANNEL_BAN, SLOWMODE)

USER_MENTION = re.compile(r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>")
CHANNEL_MENTION = re.compile(r"<#(C[A-Z0-9]+)(?:\|[^>]*)?>")
CASE = re.compile(r"\A#?(\d+)\Z")
MEMBER_ID = re.compile(r"\A[UW][A-Z0-9]{2,}\Z")
END_DATE = re.compile(r"\A(\d{4})-(\d{2})-(\d{2})\Z")
COOLDOWN = re.compile(r"\A(\d{1,4})([sm]?)\Z", re.IGNORECASE)
MAX_DURATION_DAYS = lengths.MAX_DURATION_DAYS
MAX_DURATION = lengths.MAX_DURATION

SUBJECT_USAGE = {
    LOOKUP: "Name the member: */nemo lookup @member*",
    MENTIONS: "Name the member: */nemo mentions @member*",
    NOTE: "Name the member: */nemo note @member text*",
    SHUSH: "Name the member: */nemo shush @member 3d reason*",
    CHANNEL_BAN: "Name the member: */nemo channelban @member #channel 3d reason*",
    UNSHUSH: "Name the member: */nemo unshush @member*",
    UNBAN: "Name the member: */nemo unban @member*",
    REMOVE_PFP: "Name the member: */nemo removepfp @member* or */nemo removepfp @member reason*",
}

TEXT_USAGE = {
    NOTE: "Add the note: */nemo note @member text*",
    OPEN: "Add a summary: */nemo open @member summary*",
    SHUSH: "Add a reason: */nemo shush @member 3d reason*",
    CHANNEL_BAN: "Add a reason: */nemo channelban @member #channel 3d reason*",
    SLOWMODE: "Usage: */nemo slowmode #channel 30s 2h reason* or */nemo slowmode #channel off*",
}

DURATION_USAGE_TEMPLATE = (
    "Duration: 30m, 2h, 3d, 2w or a date (2026-10-15), up to "
    f"{MAX_DURATION_DAYS} days. Omit it for no end date: *{{example}}*"
)

DURATION_USAGE = {
    SHUSH: DURATION_USAGE_TEMPLATE.format(example="/nemo shush @member 3d reason"),
    CHANNEL_BAN: DURATION_USAGE_TEMPLATE.format(example="/nemo channelban @member #channel 3d reason"),
    SLOWMODE: DURATION_USAGE_TEMPLATE.format(example="/nemo slowmode #channel 30s 2h reason"),
}

OVERRIDDEN = "overridden"
NO_END = "no_end"

OVERRIDE_USAGE = {
    SHUSH: "Give the new end: */nemo shush @member 3d*",
    CHANNEL_BAN: "Give the new end: */nemo channelban @member #channel 3d*",
}

COOLDOWN_USAGE = (
    f"Cooldown: 30s, 2m or seconds, from {slowcard.MIN_SECONDS} to {slowcard.MAX_SECONDS}: "
    "*/nemo slowmode #channel 30s reason*"
)
SLOWMODE_REASON_USAGE = "Add a reason: */nemo slowmode #channel 30s reason*"

CHANNEL_USAGE = "Name the channel: */nemo channelban @member #channel 3d reason*"
CHANNEL_NOT_FOUND = "Channel `{channel_id}` not found"
CHANNEL_ARCHIVED = "Channel `{channel_id}` is archived"
CHANNEL_LOOKUP_FAILED = "Channel `{channel_id}` lookup failed"


def parse_command(text):
    text = (text or "").strip()
    if not text:
        return None, None, None

    first, _, remainder = text.partition(" ")
    number = CASE.match(first)
    if number:
        return "case", int(number.group(1)), None

    verb = first.lower()
    if verb not in VERBS:
        return None, None, None

    mention = USER_MENTION.search(remainder)
    if not mention:
        user_id, body = richtext.leading_user_id(remainder) if verb in MEMBER_VERBS else (None, remainder)
        return verb, user_id, re.sub(r"\s+", " ", body).strip() or None

    who = mention.group(1)
    body = re.sub(r"\s+", " ", remainder[: mention.start()] + " " + remainder[mention.end() :]).strip()
    return verb, (who if MEMBER_ID.match(who) else None), body or None


def end_of_day(on):
    return dt.datetime.combine(on, dt.time(23, 59, 59), dt.timezone.utc)


def is_duration(text):
    return bool(lengths.DURATION.match(text) or END_DATE.match(text))


def parse_end(text, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    if lengths.DURATION.match(text):
        length = lengths.duration(text)
        return now + length if length else None

    match = END_DATE.match(text)
    if not match:
        return None

    try:
        on = dt.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None
    if not now.date() < on <= (now + MAX_DURATION).date():
        return None
    return end_of_day(on)


def parse_end_and_reason(body, now=None):
    text = re.sub(r"\s+", " ", body or "").strip()
    first, _, remainder = text.partition(" ")
    if not is_duration(first):
        return True, None, text or None
    expires_at = parse_end(first, now)
    return expires_at is not None, expires_at, remainder or None


def cooldown_of(text):
    match = COOLDOWN.match(text or "")
    if not match:
        return None
    seconds = int(match.group(1)) * (60 if match.group(2).lower() == "m" else 1)
    return seconds if slowcard.MIN_SECONDS <= seconds <= slowcard.MAX_SECONDS else None


def channel_and_text(body, here):
    where, text = extract_channel(body)
    if where is None:
        where, text = here, re.sub(r"\s+", " ", body or "").strip()
    return where, text


def slowmode_request(body, here, now=None):
    where, text = channel_and_text(body, here)
    if not where or where.startswith("D"):
        return None, TEXT_USAGE[SLOWMODE]

    first, _, remainder = (text or "").partition(" ")
    if first.lower() == OFF:
        return {"channel_id": where, "off": True}, None
    seconds = cooldown_of(first)
    if seconds is None:
        return None, COOLDOWN_USAGE
    valid, expires_at, why = parse_end_and_reason(remainder, now)
    if not valid:
        return None, DURATION_USAGE[SLOWMODE]
    if not why:
        return None, SLOWMODE_REASON_USAGE
    return {"channel_id": where, "off": False, "seconds": seconds, "expires_at": expires_at,
            "reason": why}, None


def apply_slowmode(conn, request, by):
    channel_id = request["channel_id"]
    current = channelguards.slowmode_row(conn, channel_id)
    if request["off"]:
        if current is None:
            return f"No slow mode in <#{channel_id}>"
        channelguards.lift(conn, current["id"], by)
        return f"Slow mode disabled in <#{channel_id}>"

    seconds, expires_at, reason = request["seconds"], request["expires_at"], request["reason"]
    if current:
        channelguards.update_slowmode(conn, current, seconds, by, reason, expires_at)
    else:
        channelguards.open_slowmode(conn, channel_id, channelguards.CHANNEL_WIDE, seconds, by, reason,
                                    expires_at, notice_wanted=True)
    return None


def extract_channel(body):
    match = CHANNEL_MENTION.search(body or "")
    if not match:
        return None, None

    text = body[: match.start()] + " " + body[match.end() :]
    return match.group(1), re.sub(r"\s+", " ", text).strip() or None


def message_only(text):
    return {
        "text": text,
        "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": text}}],
    }


NEEDED = {
    LOOKUP: "case.read",
    MENTIONS: "case.read",
    NOTE: "member.note",
    OPEN: "case.open",
    MERGE: "case.resolve",
    SHUSH: "member.guard",
    CHANNEL_BAN: "member.guard",
    UNSHUSH: "member.guard",
    UNBAN: "member.guard",
    REMOVE_PFP: "member.guard",
    SLOWMODE: "channel.guard",
    QUEUE: "case.read",
    "case": "case.read",
    **{verb: "channel.guard" for verb in guard_commands.VERBS},
}


def already_open(user_id, numbers):
    text = ", ".join(f"*case {one}*" for one in numbers)
    return f"<@{user_id}> already has an open case: {text}"


def ending(expires_at):
    return f"until {short_end(expires_at)}" if expires_at else "with no end date"


def shush_confirmation(user_id, expires_at, why):
    return f"<@{user_id}> has been shushed {ending(expires_at)}. Reason: {why}"


def already_shushed(user_id):
    return f"<@{user_id}> is already shushed"


def ban_confirmation(user_id, channel_id, expires_at, why):
    return f"<@{user_id}> has been banned from <#{channel_id}> {ending(expires_at)}. Reason: {why}"


def already_banned(user_id, channel_id):
    return f"<@{user_id}> is already banned from <#{channel_id}>"


def channel_error(client, channel_id):
    try:
        info = (client.conversations_info(channel=channel_id) or {}).get("channel") or {}
    except SlackApiError as failure:
        code = (failure.response or {}).get("error", "")
        if code == "channel_not_found":
            return CHANNEL_NOT_FOUND.format(channel_id=channel_id)
        log.warning("nemo: channel %s lookup failed: %s", channel_id, code or failure)
        return CHANNEL_LOOKUP_FAILED.format(channel_id=channel_id)

    if info.get("is_archived"):
        return CHANNEL_ARCHIVED.format(channel_id=channel_id)
    return None


def with_reason(text, why):
    return f"{text}. Reason: {why}" if why else text


def lift_guard(conn, user_id, kind, channel_id, why, by):
    guard = memberguards.active_guard(conn, user_id, kind, channel_id)
    if guard is None or guard["state"] != "live":
        return False
    if guard.get("enforced_by") == memberguards.FIREHOSE:
        return memberguards.FIREHOSE
    return memberguards.lift(conn, guard["id"], by, why, kind=kind)


def live_guard(conn, user_id, kind, channel_id):
    guard = memberguards.active_guard(conn, user_id, kind, channel_id)
    return guard if guard is not None and guard["state"] == "live" else None


def override_end(conn, guard, expires_at, why, by):
    if guard.get("enforced_by") == memberguards.FIREHOSE:
        return memberguards.FIREHOSE
    if expires_at is None:
        return NO_END
    changed = memberguards.set_expiry(conn, guard["id"], expires_at, guard.get("expires_at"), by, why)
    return OVERRIDDEN if changed else None


def override_shush(conn, user_id, expires_at, why, by):
    guard = live_guard(conn, user_id, memberguards.SHUSH, None)
    if guard is None:
        return None
    outcome = override_end(conn, guard, expires_at, why, by)
    if outcome == memberguards.FIREHOSE:
        return f"<@{user_id}> is shushed in Firehose"
    if outcome == NO_END:
        return OVERRIDE_USAGE[SHUSH]
    if outcome is None:
        return already_shushed(user_id)
    return with_reason(f"<@{user_id}> shush overridden {ending(expires_at)}", why)


def override_channel_ban(conn, user_id, channel_id, expires_at, why, by):
    guard = live_guard(conn, user_id, memberguards.CHANNEL_BAN, channel_id)
    if guard is None:
        return None
    outcome = override_end(conn, guard, expires_at, why, by)
    if outcome == memberguards.FIREHOSE:
        return f"<@{user_id}> is banned from <#{channel_id}> in Firehose"
    if outcome == NO_END:
        return OVERRIDE_USAGE[CHANNEL_BAN]
    if outcome is None:
        return already_banned(user_id, channel_id)
    return with_reason(f"<@{user_id}> ban from <#{channel_id}> overridden {ending(expires_at)}", why)


def unshush(conn, user_id, why, by):
    lifted = lift_guard(conn, user_id, memberguards.SHUSH, None, why, by)
    if lifted == memberguards.FIREHOSE:
        return f"<@{user_id}> is shushed in Firehose"
    if not lifted:
        return f"<@{user_id}> is not shushed"
    return with_reason(f"<@{user_id}> has been unshushed", why)


def reactivate_account(conn, user_id, why, by):
    allowed, refusal = access.may(conn, by, "member.deactivate")
    if not allowed:
        return refusal
    outcome, ended = reactivation.reactivate(conn, user_id, by, why)
    if outcome == reactivation.FIREHOSE:
        return f"<@{user_id}> is deactivated in Firehose"
    if outcome == reactivation.NOTHING and not ended:
        return f"<@{user_id}> is not deactivated"
    if outcome == reactivation.QUEUED:
        text = f"<@{user_id}> reactivation queued"
    elif outcome == reactivation.LIFTED:
        text = f"<@{user_id}> deactivation lifted"
    else:
        text = f"<@{user_id}> bans ended"
    if ended and outcome != reactivation.NOTHING:
        text += f" · {len(ended)} {'ban' if len(ended) == 1 else 'bans'} ended"
    return with_reason(text, why)


def unban(conn, user_id, body, by):
    where, why = extract_channel(body)
    if where is None:
        return reactivate_account(conn, user_id, (body or "").strip() or None, by)
    lifted = lift_guard(conn, user_id, memberguards.CHANNEL_BAN, where, why, by)
    if lifted == memberguards.FIREHOSE:
        return f"<@{user_id}> is banned from <#{where}> in Firehose"
    if not lifted:
        return f"<@{user_id}> is not banned from <#{where}>"
    return with_reason(f"<@{user_id}> has been unbanned from <#{where}>", why)


def case_opened_text(case_id, user_id):
    text = f"*Case {case_id}* opened"
    return f"{text} by <@{user_id}>" if user_id else text


def help_view(user_id):
    with session() as conn:
        capabilities = {row[0] for row in conn.execute(helping.USER_CAPABILITIES, (user_id,)).fetchall()}
        granters = (
            [row[0] for row in conn.execute(helping.GRANTERS).fetchall()] if not capabilities else []
        )
    return helping.build_view(capabilities, granters)


def button_value(body):
    actions = body.get("actions") or [{}]
    value = str(actions[0].get("value") or "")
    return int(value) if value.isdigit() else 0


def register(app):
    @app.action(OPEN_RECORD)
    def on_open_record(ack):
        ack()

    @app.action(purge_requests.CONFIRM)
    def on_purge_confirm(ack, body, respond):
        ack()
        answer = purge_requests.confirm(button_value(body), (body.get("user") or {}).get("id"))
        respond(replace_original=True, **message_only(answer))

    @app.action(purge_requests.CANCEL)
    def on_purge_cancel(ack, body, respond):
        ack()
        purge_requests.cancel(button_value(body), (body.get("user") or {}).get("id"))
        respond(delete_original=True)

    def on_merge_options(ack, body):
        with session() as conn:
            allowed, _refusal = access.may(conn, (body.get("user") or {}).get("id"), NEEDED[MERGE])
            cases = case_actions.find_case_options(conn, body.get("value")) if allowed else []
        ack(options=merge.options(cases))

    app.options(merge.TARGET)(on_merge_options)
    app.options(merge.DUPLICATES)(on_merge_options)

    @app.options(action.RESOLVERS)
    def on_resolver_options(ack, body):
        with session() as conn:
            allowed, _refusal = access.may(conn, (body.get("user") or {}).get("id"), "case.act")
            rows = case_actions.find_resolver_options(conn, body.get("value")) if allowed else []
        ack(options=action.resolver_options(rows))

    @app.command(COMMAND)
    def on_nemo(ack, command, respond, client):
        ack()
        verb, target_id, body = parse_command(command.get("text"))
        user_id = command["user_id"]
        mention_rows = None
        mention_view_id = None

        if verb is None:
            return respond(**help_view(user_id))
        if verb in MEMBER_REQUIRED_VERBS and target_id is None:
            return respond(**message_only(SUBJECT_USAGE[verb]))
        if verb in TEXT_REQUIRED_VERBS and not body:
            return respond(**message_only(TEXT_USAGE[verb]))

        with session() as conn:
            needs = purge_requests.capability_for(target_id) if verb == PURGE else NEEDED[verb]
            allowed, refusal = access.may(conn, user_id, needs)
            if not allowed:
                return respond(**message_only(refusal))

            if verb == MERGE:
                target_case_id, duplicate_ids = merge.parse_case_ids(body)
                cases = case_actions.case_options(conn, [one for one in (target_case_id, *duplicate_ids) if one])
                client.views_open(
                    trigger_id=command["trigger_id"], view=merge.build_view(cases, target_case_id, duplicate_ids)
                )
                return None

            if verb == LOOKUP:
                can_note, _why = access.may(conn, user_id, "member.note")
                view = record.build_view(conn, target_id, can_note)
                audit.record(conn, "member", 0, "looked_up", user_id,
                             after={"user_id": target_id})
                client.views_open(trigger_id=command["trigger_id"], view=view)
                return None
            elif verb == MENTIONS:
                audit.record(conn, "member", 0, "looked_up", user_id,
                             after={"user_id": target_id, "view": "mentions"})
                mention_rows = mentions.read(conn, target_id)
                mention_view_id = client.views_open(
                    trigger_id=command["trigger_id"], view=mentions.loading_view())["view"]["id"]
                answer = None
            elif verb == NOTE:
                case_actions.member_note(conn, target_id, body, user_id)
                answer = message_only(f"Note added to <@{target_id}>")
            elif verb == SHUSH:
                valid, expires_at, why = parse_end_and_reason(body)
                overridden = override_shush(conn, target_id, expires_at, why, user_id) if valid else None
                if not valid:
                    answer = message_only(DURATION_USAGE[SHUSH])
                elif overridden is not None:
                    answer = message_only(overridden)
                elif not why:
                    answer = message_only(TEXT_USAGE[SHUSH])
                else:
                    guard_id = memberguards.open_guard(
                        conn, memberguards.SHUSH, target_id, user_id, why,
                        expires_at=expires_at,
                    )
                    answer = message_only(
                        shush_confirmation(target_id, expires_at, why) if guard_id
                        else already_shushed(target_id)
                    )
            elif verb == CHANNEL_BAN:
                where, remainder = extract_channel(body)
                valid, expires_at, why = parse_end_and_reason(remainder)
                error = channel_error(client, where) if where is not None and valid else None
                overridden = (
                    override_channel_ban(conn, target_id, where, expires_at, why, user_id)
                    if where is not None and valid and error is None else None
                )
                if where is None:
                    answer = message_only(CHANNEL_USAGE)
                elif not valid:
                    answer = message_only(DURATION_USAGE[CHANNEL_BAN])
                elif error:
                    answer = message_only(error)
                elif overridden is not None:
                    answer = message_only(overridden)
                elif not why:
                    answer = message_only(TEXT_USAGE[CHANNEL_BAN])
                else:
                    guard_id = memberguards.open_guard(
                        conn, memberguards.CHANNEL_BAN, target_id, user_id, why,
                        channel_id=where, expires_at=expires_at,
                    )
                    answer = message_only(
                        ban_confirmation(target_id, where, expires_at, why) if guard_id
                        else already_banned(target_id, where)
                    )
            elif verb == UNSHUSH:
                answer = message_only(unshush(conn, target_id, body, user_id))
            elif verb == UNBAN:
                answer = message_only(unban(conn, target_id, body, user_id))
            elif verb == REMOVE_PFP:
                answer = message_only(photo_removals.queue_request(conn, target_id, body, user_id))
            elif verb == SLOWMODE:
                request, error = slowmode_request(body, command.get("channel_id"))
                answer_text = error or apply_slowmode(conn, request, user_id)
                answer = message_only(answer_text) if answer_text else None
            elif verb == PURGE:
                request, error = purge_requests.parse_request(
                    target_id, body, command.get("channel_id"))
                answer = (message_only(error) if error
                          else purge_requests.propose(conn, request, user_id))
            elif verb == QUEUE:
                answer = open_cases.build_reply(conn)
            elif verb in guard_commands.VERBS:
                where, text = channel_and_text(body, command.get("channel_id"))
                answer = message_only(
                    guard_commands.run(client, conn, verb, where, text, target_id, user_id)
                )
            elif verb == OPEN:
                open_case_ids = case_actions.open_cases_for_subject(conn, target_id) if target_id else []
                if open_case_ids:
                    answer = message_only(already_open(target_id, open_case_ids))
                else:
                    case_id = case_actions.open_case(conn, target_id, body, user_id)
                    answer = message_only(case_opened_text(case_id, target_id))
            else:
                view = case_modal.build(client, conn, target_id)
                if view is None:
                    answer = message_only(f"Case {target_id} not found")
                else:
                    client.views_open(trigger_id=command["trigger_id"], view=view)
                    return None

        if verb == MENTIONS:
            try:
                client.views_update(
                    view_id=mention_view_id, view=mentions.build_view(target_id, mentions.with_text(mention_rows)))
            except SlackApiError as failure:
                log.warning("nemo: mentions view %s not updated: %s", mention_view_id, failure)
            return None

        log.info("nemo: %s ran %s on %s", user_id, verb, target_id)
        return respond(**answer) if answer else None
