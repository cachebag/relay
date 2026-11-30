import os
import sys
from ipaddress import ip_address
from urllib.parse import urlsplit, urlunsplit

import httpx

from relay import profile
from relay.prompt import ask

ADMIN_TOKEN_HINT = (
    "a server admin token is required: pass --admin-token, set RELAY_ADMIN_TOKEN, "
    "or start the scheduler with relay scheduler start, which saves it"
)

NO_SERVER_HINT = (
    "no scheduler on this machine; run relay scheduler start, or pass --scheduler"
)


def invite_scheduler_url(scheduler: str) -> tuple[str, bool]:
    """Return a shareable scheduler URL and whether its host was replaced."""
    parts = urlsplit(scheduler)
    host = parts.hostname
    if host is None:
        return scheduler, False

    loopback = host.rstrip(".").lower() == "localhost"
    if not loopback:
        try:
            loopback = ip_address(host).is_loopback
        except ValueError:
            pass

    if not loopback:
        return scheduler, False

    port = f":{parts.port}" if parts.port is not None else ""
    return urlunsplit(parts._replace(netloc=f"<your address>{port}")), True


def print_agent_invite(scheduler: str, token: str, public_url: str = "") -> None:
    """Print the contributor command, with a hint for local schedulers.

    When relayd runs with --public it sends its public address, and the
    invite uses that as-is, with no hint (#113).
    """
    if public_url:
        print(f"relay-agent --scheduler {public_url} --pool-token {token}")
        return

    invite_url, needs_address = invite_scheduler_url(scheduler)
    print(f"relay-agent --scheduler {invite_url} --pool-token {token}")
    if needs_address:
        print(
            "replace <your address> with an address contributors can reach, "
            "for example your Tailscale name."
        )


def register(sub) -> None:
    p = sub.add_parser("pool", help="manage pools")
    ps = p.add_subparsers(dest="pool_command", required=True)

    c = ps.add_parser("create", help="create a pool and print its join token")
    c.add_argument("name")
    c.add_argument(
        "--admin-token",
        help="server admin token printed by relayd (defaults to $RELAY_ADMIN_TOKEN)",
    )
    c.set_defaults(func=run_create)

    r = ps.add_parser("rotate-token", help="replace a pool's join token")
    r.add_argument("--pool", help="pool id (defaults to the pool you logged in to)")
    r.add_argument(
        "--admin-token", help="pool admin token (defaults to $RELAY_ADMIN_TOKEN)"
    )
    r.add_argument("--yes", action="store_true", help="skip the name confirmation")
    r.set_defaults(func=run_rotate_token)

    d = ps.add_parser(
        "delete", help="delete a pool with no machines or unfinished jobs"
    )
    d.add_argument("pool", help="pool name or id")
    d.add_argument(
        "--admin-token",
        help="server admin token printed by relayd (defaults to $RELAY_ADMIN_TOKEN)",
    )
    d.add_argument("--yes", action="store_true", help="skip the name confirmation")
    d.set_defaults(func=run_delete)


def server_admin_token(flag: str | None) -> str:
    """The server admin token from the flag or the environment, or exit 1."""
    token = (
        flag
        or os.environ.get("RELAY_ADMIN_TOKEN")
        or profile.server().get("admin_token")
    )
    if not token:
        print(ADMIN_TOKEN_HINT, file=sys.stderr)
        sys.exit(1)
    return token


def own_scheduler(server: dict | None = None) -> str:
    server = profile.server() if server is None else server
    return server.get("public_url") or server.get("address") or ""


def local_fallback(args, tried: str) -> str:
    """This machine's local scheduler address, to retry on when the public
    address doesn't answer (a fresh Funnel address can take a minute for its
    first TLS handshake). Empty when --scheduler was given or there is no
    different local address to try."""
    if getattr(args, "scheduler_given", True):
        return ""
    local = profile.server().get("address") or ""
    return local if local and local != tried else ""


def create_scheduler(args) -> str:
    if getattr(args, "scheduler_given", True):
        return args.scheduler
    return own_scheduler()


def create(
    scheduler: str, name: str, admin_token: str, client: httpx.Client | None = None
) -> dict:
    """Create a pool. Only the server admin token is allowed to."""
    client = client or httpx.Client(timeout=5)
    r = client.post(
        f"{scheduler}/pools", json={"name": name}, headers=profile.bearer(admin_token)
    )
    r.raise_for_status()
    return r.json()


def run_create(args) -> None:
    scheduler = create_scheduler(args)
    if not scheduler:
        raise SystemExit(NO_SERVER_HINT)
    admin_token = server_admin_token(args.admin_token)
    try:
        p = create(scheduler, args.name, admin_token)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 401:
            raise SystemExit("create failed: the server admin token was rejected")
        raise SystemExit(
            f"create failed: {e.response.status_code} {e.response.text.strip()}"
        )
    except httpx.TransportError:
        local = local_fallback(args, scheduler)
        if not local:
            raise
        print(f"{scheduler} didn't answer; using {local} instead", file=sys.stderr)
        try:
            p = create(local, args.name, admin_token)
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 401:
                raise SystemExit("create failed: the server admin token was rejected")
            raise SystemExit(
                f"create failed: {e.response.status_code} {e.response.text.strip()}"
            )
    print(f"pool id:    {p['id']}")
    print(f"join token: {p['token']}")
    if "admin_token" in p:
        print(f"admin token: {p['admin_token']}")
        print("warning: the admin token is shown only once. Save it now.")
    else:
        print("note: this scheduler didn't return a pool admin token.")
    print()
    print("share the token with contributors; they run:")
    print_agent_invite(scheduler, p["token"], p.get("public_url") or "")


def pool_from_login(flag: str | None) -> tuple[str, str]:
    """The pool to act on: --pool, or the one in the saved login.

    Returns the pool ID and the name to confirm with. The name only comes
    from the login, since listing pools needs the server admin token.
    """
    prof = profile.load()
    pool_id = flag or prof.get("pool_id")
    if not pool_id:
        raise SystemExit("no pool selected: run relay login first or pass --pool")
    name = prof.get("pool_name", "") if pool_id == prof.get("pool_id") else ""
    return pool_id, name


def confirm_pool(pool_id: str, name: str, what: str) -> None:
    """Make the admin type the pool name before a destructive action (UI-11)."""
    if not name:
        raise SystemExit(
            f"can't confirm pool {pool_id}: log in to it first, or pass --yes"
        )
    typed = ask(f"type the pool name ({name}) to confirm {what}: ").strip()
    if typed != name:
        raise SystemExit("name did not match; aborted. Nothing was changed.")


def rotate_token(
    scheduler: str,
    pool_id: str,
    admin_token: str,
    client: httpx.Client | None = None,
) -> str:
    client = client or httpx.Client(timeout=5)
    r = client.post(
        f"{scheduler}/pools/{pool_id}/token",
        headers=profile.bearer(admin_token),
    )
    r.raise_for_status()
    return r.json()["token"]


def rotate(
    scheduler: str,
    pool_id: str,
    admin_token: str,
    client: httpx.Client | None = None,
) -> dict:
    """Rotate the join token and return the whole response.

    Same request as rotate_token, but the caller also gets public_url,
    relayd's public address ("" when it isn't running with --public).
    """
    client = client or httpx.Client(timeout=5)
    r = client.post(
        f"{scheduler}/pools/{pool_id}/token",
        headers=profile.bearer(admin_token),
    )
    r.raise_for_status()
    return r.json()


def run_rotate_token(args) -> None:
    admin_token = args.admin_token or os.environ.get("RELAY_ADMIN_TOKEN")
    if not admin_token:
        raise SystemExit(
            "an admin token is required: pass --admin-token or set RELAY_ADMIN_TOKEN"
        )

    pool_id, name = pool_from_login(args.pool)
    if not args.yes:
        confirm_pool(pool_id, name, "rotation")

    try:
        rotated = rotate(args.scheduler, pool_id, admin_token)
        new_token = rotated["token"]
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404 and not args.pool:
            raise SystemExit(
                f"rotation failed: pool {pool_id} from your saved login isn't on "
                f"{args.scheduler}; pass --pool <pool id>, or run relay use to "
                "switch to the right pool"
            )
        if e.response.status_code == 404:
            raise SystemExit(f"rotation failed: no pool {pool_id} on {args.scheduler}")
        raise SystemExit(
            f"rotation failed: {e.response.status_code} {e.response.text.strip()}"
        )

    print(f"rotated the join token of pool {pool_id}")
    print(f"new join token: {new_token}")
    print("the old join token no longer works.")
    print("restart every contributor's agent with the new token:")
    print_agent_invite(args.scheduler, new_token, rotated.get("public_url") or "")


def list_pools(
    scheduler: str, admin_token: str, client: httpx.Client | None = None
) -> list[dict]:
    client = client or httpx.Client(timeout=5)
    r = client.get(f"{scheduler}/pools", headers=profile.bearer(admin_token))
    r.raise_for_status()
    return r.json()


def delete(
    scheduler: str, pool_id: str, admin_token: str, client: httpx.Client | None = None
) -> None:
    client = client or httpx.Client(timeout=5)
    r = client.delete(
        f"{scheduler}/pools/{pool_id}", headers=profile.bearer(admin_token)
    )
    r.raise_for_status()


def find_pool(pools: list[dict], wanted: str) -> dict:
    """The pool whose ID or name is wanted. An ID wins over a name."""
    for p in pools:
        if p["id"] == wanted:
            return p
    named = [p for p in pools if p["name"] == wanted]
    if not named:
        raise SystemExit(f"no pool {wanted} on this scheduler")
    if len(named) > 1:
        ids = ", ".join(p["id"] for p in named)
        raise SystemExit(f"more than one pool is named {wanted}; pass its id: {ids}")
    return named[0]


def run_delete(args) -> None:
    scheduler = create_scheduler(args)
    if not scheduler:
        raise SystemExit(NO_SERVER_HINT)
    admin_token = server_admin_token(args.admin_token)
    client = httpx.Client(timeout=5)

    try:
        p = find_pool(list_pools(scheduler, admin_token, client), args.pool)
        if not args.yes:
            confirm_pool(p["id"], p["name"], "deletion")
        delete(scheduler, p["id"], admin_token, client)
    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        if code == 401:
            raise SystemExit("delete failed: the server admin token was rejected")
        if code == 404:
            raise SystemExit(f"delete failed: no pool {args.pool} on this scheduler")
        raise SystemExit(f"delete failed: {code} {e.response.text.strip()}")

    print(f"deleted pool {p['name']} ({p['id']})")
