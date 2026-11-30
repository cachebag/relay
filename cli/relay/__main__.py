import argparse
import os
import sys
from importlib.metadata import version

import httpx

from relay import profile
from relay.commands import (
    auth,
    contribute,
    credits,
    dash,
    fetch,
    install,
    jobs,
    logs,
    node,
    nodes,
    pool,
    scheduler,
    status,
    submit,
    update,
)

DEFAULT_SCHEDULER = "http://localhost:8080"


def resolve(
    args: argparse.Namespace, env: dict, prof: dict, server: dict | None = None
) -> None:
    """Fill in the scheduler: flag, then $RELAY_SCHEDULER, then the saved
    login, then the scheduler this machine runs (its public address first)."""

    server = server or {}
    explicit = args.scheduler or env.get("RELAY_SCHEDULER")
    args.scheduler_given = bool(explicit)
    args.scheduler = (
        explicit
        or prof.get("scheduler")
        or server.get("public_url")
        or server.get("address")
        or DEFAULT_SCHEDULER
    ).rstrip("/")


def main() -> None:
    parser = argparse.ArgumentParser(prog="relay")
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"relay {version('relay')}",
        help="show relay version",
    )
    parser.add_argument(
        "--scheduler",
        default=None,
        help=(
            "scheduler base URL (default: flag, $RELAY_SCHEDULER,"
            f"saved login, then {DEFAULT_SCHEDULER})"
        ),
    )

    sub = parser.add_subparsers(dest="subcommand")
    nodes.register(sub)
    jobs.register(sub)
    fetch.register(sub)
    logs.register(sub)
    submit.register(sub)
    status.register(sub)
    pool.register(sub)
    dash.register(sub)
    auth.register(sub)
    contribute.register(sub)
    credits.register(sub)
    node.register(sub)
    install.register(sub)
    update.register(sub)
    scheduler.register(sub)

    args = parser.parse_args()

    try:
        resolve(args, os.environ, profile.load(), profile.server())
        if args.subcommand is None:
            dash.run(args)
            return
        args.func(args)
    except httpx.ConnectError:
        # Name the address that actually failed: commands like pool create
        # may not have used --scheduler.
        args.scheduler = failed_scheduler(sys.exception(), args.scheduler)
        print(
            f"relay: can't reach scheduler at {args.scheduler}",
            file=sys.stderr,
        )
        sys.exit(1)
    except httpx.HTTPStatusError as exc:
        # Any command can meet a join token the scheduler no longer accepts.
        text = exc.response.text.lower()
        if exc.response.status_code != 403 or "pool token" not in text:
            raise
        if "pool token was rotated" in text:
            print(
                "relay: pool token was rotated; ask the admin for the new invite. "
                "Run 'relay login' with the new token.",
                file=sys.stderr,
            )
        else:
            print(
                "relay: invalid pool token. Run 'relay login' again.", file=sys.stderr
            )
        sys.exit(1)
    except httpx.TransportError as exc:
        # Timeouts and other network errors get a message, not a traceback.
        print(
            f"relay: can't reach scheduler at "
            f"{failed_scheduler(exc, args.scheduler)} ({type(exc).__name__})",
            file=sys.stderr,
        )
        sys.exit(1)
    except KeyboardInterrupt:
        # Ctrl-C is a normal way out; a traceback isn't.
        sys.exit(130)


def failed_scheduler(exc, fallback: str) -> str:
    """The scheduler address a failed request went to, or fallback."""
    try:
        url = exc.request.url
    except AttributeError:
        return fallback
    except RuntimeError:
        # httpx raises this when the error has no request attached.
        return fallback
    port = f":{url.port}" if url.port else ""
    return f"{url.scheme}://{url.host}{port}"


if __name__ == "__main__":
    main()
