import argparse
import logging
import os
import signal
import sys
import threading
import time

from dotenv import load_dotenv
from slack_bolt.adapter.socket_mode import SocketModeHandler

from bot import APPS, NEEDS, NEMO, RELAY, http_server
from bot.core import session, shutdown
from lib import slack_connection, slack_dry_run
from lib.config import DATABASE
from lib.db import SeededDeployment, refuse_if_seeded
from lib.heartbeat import heartbeat_loop
from lib.paths import ENV_FILE
from lib.turn import mark_ready, take_turn

log = logging.getLogger("bot")

WORKER = "bot"
DRAIN_SECONDS = 5


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="nemo bot")
    parser.add_argument(
        "apps",
        nargs="*",
        choices=APPS,
        help="app to run; both if unspecified",
    )
    return parser.parse_args(argv)


def missing_variables(apps):
    required_vars = list(DATABASE)
    for name in apps:
        required_vars += NEEDS[name]
    required_vars += slack_connection.credential_variables(apps)
    return [name for name in required_vars if not os.environ.get(name)]


def worker(apps):
    return ".".join([WORKER] + sorted(apps))


def app_list(apps):
    listed = " and ".join(apps)
    if slack_dry_run.enabled():
        return f"{listed}, dry run, {slack_dry_run.held_count()} Slack writes held"
    return listed


def wire_relay(built, workers):
    from bot.relay import app as relay_app
    from bot.relay.messages import MessageRelay

    relay = MessageRelay()
    app = relay_app.build(relay.submit_report)
    relay.client = app.client
    built[RELAY] = app
    workers[RELAY] = relay


def wire_nemo(built, workers):
    from bot.nemo import app as nemo_app
    from bot.nemo.case_channel import CaseChannel

    case_channel = CaseChannel()
    app = nemo_app.build(case_channel.queue_reply)
    case_channel.client = app.client
    built[NEMO] = app
    workers[NEMO] = case_channel


def wire(apps):
    built, workers = {}, {}
    if RELAY in apps:
        wire_relay(built, workers)
    if NEMO in apps:
        wire_nemo(built, workers)
    return built, workers


def start_loops(workers, stopping):
    if RELAY in workers:
        from bot.relay import loop as relay_loop

        relay_loop.start(workers[RELAY], stopping)
    if NEMO in workers:
        from bot.nemo import loop as nemo_loop

        nemo_loop.start(workers[NEMO], stopping)
        nemo_loop.start_missed_reaction_pass(workers[NEMO].client)

        from lyla import tasks as lyla_tasks

        lyla_tasks.start(workers[NEMO].client, stopping)


def start_socket_mode(name, app):
    handler = SocketModeHandler(app, slack_connection.app_token(name))
    thread = threading.Thread(target=handler.start, name=name, daemon=True)
    thread.start()
    log.info("%s connected", name)
    return handler


def start_http_server(built):
    host, port = slack_connection.http_address()
    server = http_server.HttpServer(built, host, port)
    server.start()
    return server


def main(argv=None):
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(name)s %(message)s",
    )
    load_dotenv(ENV_FILE)

    apps = parse_args(sys.argv[1:] if argv is None else argv).apps or list(APPS)
    if slack_dry_run.enabled():
        slack_dry_run.install()

    missing = missing_variables(apps)
    if missing:
        print(
            f"bot: {', '.join(apps)} missing {len(missing)} variable(s): {', '.join(missing)}",
            file=sys.stderr,
        )
        print("Run `nemo doctor bot`", file=sys.stderr)
        return 78

    try:
        with session() as conn:
            refuse_if_seeded(conn)
    except SeededDeployment as refusal:
        print(f"bot: {refusal}", file=sys.stderr)
        shutdown()
        return 78

    weak = slack_connection.weak_signing_secrets(apps)
    if weak:
        print(f"bot: {', '.join(weak)} shorter than {slack_connection.MIN_SIGNING_SECRET_LENGTH} characters",
              file=sys.stderr)
        shutdown()
        return 78

    stopping = threading.Event()

    def stop(*_):
        stopping.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    built, workers = wire(apps)
    socket_handlers, server = [], None
    if not slack_connection.socket_mode_enabled():
        server = start_http_server(built)
        mark_ready()

    turn = take_turn(worker(apps), stopping)
    if turn:
        if server is None:
            socket_handlers = [start_socket_mode(name, app) for name, app in built.items()]
        start_loops(workers, stopping)
        log.info("bot: up, %s", " and ".join(apps))
        with heartbeat_loop(worker(apps), lambda: app_list(apps)):
            stopping.wait()

    for handler in socket_handlers:
        handler.close()
    if server:
        # Requests keep arriving until the load balancer notices this copy is going.
        time.sleep(DRAIN_SECONDS)
        server.stop()
    shutdown()
    log.info("bot: stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
