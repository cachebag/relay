"""relay scheduler start | stop | status: run relayd without a terminal."""

import argparse
import os
import re
import shlex
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from relay import binaries, procs, profile, services
from relay.commands.submit import parse_size
from relay.prompt import ask

NAME = "relayd"
TAILSCALE_STEPS = (
    "relayd --public needs a Tailscale auth key. One-time setup at "
    "https://login.tailscale.com/admin:\n"
    "  1. DNS: MagicDNS and HTTPS Certificates on.\n"
    "  2. Settings > Keys > Generate auth key, with Reusable on.\n"
    "The key is kept in your relay config so you only paste it once."
)


def register(sub) -> None:
    p = sub.add_parser("scheduler", help="run relayd in the background")
    ps = p.add_subparsers(dest="scheduler_command", required=True)

    st = ps.add_parser("start", help="start relayd, keep its admin token and address")
    st.add_argument(
        "--public",
        action="store_true",
        default=None,
        help="also serve a public https address through Tailscale",
    )
    st.add_argument("--port", type=int, default=None, help="local port (default 8080)")
    st.add_argument(
        "--name",
        default=None,
        help="Tailscale hostname for --public (default relay)",
    )
    st.add_argument(
        "--max-files",
        type=max_files_mb,
        default=None,
        metavar="SIZE",
        help="largest job files or job output to accept, e.g. 200MB (default 50MB)",
    )
    st.add_argument(
        "--service",
        action="store_true",
        help="install or start the startup service",
    )
    st.set_defaults(func=run_start)

    sp = ps.add_parser("stop", help="stop relayd")
    sp.add_argument(
        "--service",
        action="store_true",
        help="stop and remove the startup service",
    )
    sp.set_defaults(func=run_stop)

    ss = ps.add_parser("status", help="is relayd running, and where")
    ss.set_defaults(func=run_status)

    bk = ps.add_parser("backup", help="copy relay.db with SQLite's online backup")
    bk.add_argument(
        "--to",
        type=Path,
        default=None,
        help="destination file (default relay-<date>.db in the current folder)",
    )
    bk.set_defaults(func=run_backup)

    rs = ps.add_parser("restore", help="replace relay.db with a backup file")
    rs.add_argument("file", type=Path, help="database file to restore")
    rs.set_defaults(func=run_restore)


def max_files_mb(value: str) -> int:
    """--max-files 200MB, 1G or a plain number of MB, as whole MB."""
    mb = parse_size(value, "m") // (1 << 20)
    if mb < 1:
        raise argparse.ArgumentTypeError("--max-files must be at least 1MB")
    return mb


DEFAULT_MAX_FILES_MB = 50


def saved_max_files() -> int | None:
    """The --max-files picked on an earlier start, in MB, if any."""
    mb = profile.server().get("max_files_mb")
    return mb if isinstance(mb, int) and mb > 0 else None


def max_files_argv(args) -> list[str]:
    """relayd's --max-files-mb: the --max-files given now, which is saved
    for later starts, or else the one saved by an earlier start, so a plain
    stop and start, or relay update, keeps the owner's limit. Nothing when
    neither was ever picked, which leaves relayd's 50 MB default."""
    mb = getattr(args, "max_files", None)
    if mb:
        profile.save_server(max_files_mb=mb)
    else:
        mb = saved_max_files()
    return ["--max-files-mb", str(mb)] if mb else []


def argv_max_files(argv: list[str]) -> int:
    """The --max-files-mb in a relayd command line, or the 50 MB default."""
    if "--max-files-mb" in argv:
        try:
            return int(argv[argv.index("--max-files-mb") + 1])
        except IndexError, ValueError:
            pass
    return DEFAULT_MAX_FILES_MB


def authkey() -> str:
    """TS_AUTHKEY from the environment, the saved settings, or a prompt."""
    key = os.environ.get("TS_AUTHKEY") or profile.server().get("ts_authkey", "")
    if key:
        return key
    print(TAILSCALE_STEPS)
    key = ask("Tailscale auth key (tskey-auth-...): ", secret=True).strip()
    if not key:
        raise SystemExit("no auth key given; nothing started")
    profile.save_server(ts_authkey=key)
    return key


def warm_up(public_url: str) -> bool:
    """A fresh Tailscale node has no HTTPS certificate until its first
    request, which can take half a minute. Make that request here so the
    first pool create or dashboard call doesn't time out."""
    try:
        httpx.get(f"{public_url}/healthz", timeout=60)
        return True
    except httpx.HTTPError:
        return False


def after(line: str | None, prefix: str) -> str:
    return line.split(prefix, 1)[1].strip() if line else ""


def database_path() -> Path:
    """Path to the database relayd opens."""
    return profile.config_dir() / "relay.db"


def start_fresh_log() -> Path | None:
    """Clears relayd.log when relay.db does not exist.

    The old log is still kept beside the new one, stamped with
    when it last saw output, and relayd.log starts empty. Returns the copy
    kept, or `None` if relay.db is in place.
    """
    if database_path().exists():
        return None
    return procs.rotate(NAME)


def logged_admin_token() -> str:
    """The last server admin token in relayd.log, or "" if there is none.

    relayd prints it only on a database's first start, and the log is moved
    aside when relay.db is gone, so this is the token of the database in use.
    """
    try:
        text = procs.log_path(NAME).read_text(errors="replace")
    except OSError:
        return ""
    tokens = re.findall(r"server admin token: (\S+)", text)
    return tokens[-1] if tokens else ""


def run_start(args) -> None:
    try:
        managed = services.installed()
        if managed:
            if getattr(args, "service", False):
                start_service(args, existing=True)
            else:
                print("relayd is installed as a service; use relay scheduler status")
            return
        # Keep omitted flags distinct until an existing service has been checked.
        args.public = bool(args.public)
        args.port = 8080 if args.port is None else args.port
        args.name = "relay" if args.name is None else args.name
        if getattr(args, "service", False):
            start_service(args, existing=False)
            return
    except services.ServiceError as exc:
        raise SystemExit(f"relay scheduler: {exc}") from exc

    pid = procs.running(NAME)
    if pid:
        print(f"relayd is already running (pid {pid})")
        wanted = getattr(args, "max_files", None)
        if wanted and wanted != argv_max_files(procs.argv(NAME) or []):
            print(
                f"  its file limit is unchanged; run relay scheduler stop, then "
                f"relay scheduler start --max-files {wanted}MB"
            )
        run_status(args)
        return
    try:
        binary = binaries.find(NAME)
    except binaries.MissingBinary as exc:
        raise SystemExit(f"relay scheduler: {exc}")

    rotated = start_fresh_log()

    argv = [str(binary), "--port", str(args.port)] + max_files_argv(args)
    env = dict(os.environ)
    if args.public:
        argv += ["--public", "--name", args.name]
        env["TS_AUTHKEY"] = authkey()

    start_at = (
        procs.log_path(NAME).stat().st_size if procs.log_path(NAME).exists() else 0
    )
    procs.start(NAME, argv, env)
    address = f"http://localhost:{args.port}"
    profile.save_server(address=address)

    # The admin token line only appears on relayd's very first start, so it
    # is read from whatever arrived rather than waited for.
    want = ["relayd listening on"]
    if args.public:
        want.append("relayd public address:")
        print("starting relayd and joining the tailnet, up to a minute...")
    try:
        found = procs.wait_for(NAME, want, 60 if args.public else 15, start_at)
    except KeyboardInterrupt:
        raise SystemExit(
            "stopped waiting; relayd keeps running in the background. "
            "relay scheduler status shows where it got to."
        )

    if procs.running(NAME) is None:
        raise SystemExit(
            "relayd stopped right away. Last lines of its log:\n" + procs.tail(NAME)
        )

    token = after(
        procs.wait_for(NAME, ["server admin token:"], 0, start_at).get(
            "server admin token:"
        ),
        "server admin token:",
    )
    if not token and not profile.server().get("admin_token"):
        token = logged_admin_token()
    if token:
        profile.save_server(admin_token=token)
    public_url = after(found.get("relayd public address:"), "relayd public address:")
    if public_url:
        profile.save_server(public_url=public_url)
        ready = warm_up(public_url)

    print(f"relayd running (pid {procs.running(NAME)})")
    print(f"  local address:   {address}")
    if args.public:
        if public_url and ready:
            print(f"  public address:  {public_url}")
        elif public_url:
            print(
                f"  public address:  {public_url} (not answering yet; give it a minute)"
            )
        else:
            print(
                "  public address:  not up yet; check relay scheduler status in a minute"
            )
    if token:
        print("  server admin token saved; relay pool create and the dashboard use it")
    elif profile.server().get("admin_token"):
        print("  server admin token: already saved")
    else:
        print(
            "  server admin token: not saved and not in the log; "
            f"run relayd --new-admin-token in {profile.config_dir()} for a new one"
        )
    print(f"  log: {procs.log_path(NAME)}")
    if rotated is not None:
        print(f"  previous log:    {rotated}")
    if not want_all_found(found, want):
        print("  (relayd is still starting; relay scheduler status shows the rest)")


def running_flags() -> argparse.Namespace:
    """The flags the running relayd was started with, in the shape run_start
    takes, so it can be started again the same way."""
    argv = procs.argv(NAME) or []
    if "--port" in argv:
        return argparse.Namespace(
            port=int(argv[argv.index("--port") + 1]),
            public="--public" in argv,
            name=argv[argv.index("--name") + 1] if "--name" in argv else "relay",
            service=False,
            max_files=argv_max_files(argv) if "--max-files-mb" in argv else None,
        )
    # Started by a CLI that did not record its flags. The saved address has
    # the port, and the log has the public address if there is one.
    port = urlsplit(profile.server().get("address", "")).port or 8080
    public = re.findall(
        r"relayd public address: https://([^.\s]+)", procs.tail(NAME, 200)
    )
    return argparse.Namespace(
        port=port,
        public=bool(public),
        name=public[-1] if public else "relay",
        service=False,
        max_files=None,
    )


def start_service(args, existing: bool) -> None:
    start_at = (
        procs.log_path(NAME).stat().st_size if procs.log_path(NAME).exists() else 0
    )
    rotated = None
    if existing:
        argv = services.configuration()
        saved = {
            "port": int(argv[argv.index("--port") + 1]),
            "public": "--public" in argv,
            "name": argv[argv.index("--name") + 1] if "--name" in argv else "relay",
            "max_files": argv_max_files(argv),
        }
        if any(
            getattr(args, name, None) is not None and getattr(args, name) != value
            for name, value in saved.items()
        ):
            raise services.ServiceError(
                f"relayd service is installed with {shlex.join(argv[1:])}; "
                "run relay scheduler stop --service first to change them"
            )
        if services.state() in {"active", "activating"}:
            print("relayd service is already running with its saved configuration")
            run_status(args)
            return
        rotated = start_fresh_log()
        if rotated is not None:
            start_at = 0
            services.reset_log_offset()
        services.start()
        print("starting relayd service with its saved configuration")
    else:
        if procs.running(NAME):
            raise services.ServiceError(
                "relayd is already running outside the service; "
                "run relay scheduler stop before installing it"
            )
        try:
            binary = binaries.find(NAME)
        except binaries.MissingBinary as exc:
            raise services.ServiceError(str(exc)) from exc
        argv = [str(binary), "--port", str(args.port)] + max_files_argv(args)
        key = None
        if args.public:
            argv += ["--public", "--name", args.name]
            key = authkey()
            profile.save_server(ts_authkey=key)
        rotated = start_fresh_log()
        if rotated is not None:
            start_at = 0
        services.install(argv, key)
        print("relayd service installed and starting")

    port = argv[argv.index("--port") + 1]
    public = "--public" in argv
    address = f"http://localhost:{port}"
    if public:
        profile.save_server(address=address)
    else:
        profile.save_server(address=address, public_url="")
    want = ["relayd listening on"]
    if public:
        want.append("relayd public address:")
        print("joining the tailnet, up to a minute...")
    initial_deadline = time.monotonic() + 5

    def service_is_starting() -> bool:
        state = services.state()
        return state in {"active", "activating"} or (
            state == "inactive" and time.monotonic() < initial_deadline
        )

    try:
        found = procs.wait_for(
            NAME,
            want,
            60 if public else 15,
            start_at,
            is_running=service_is_starting,
        )
    except KeyboardInterrupt:
        raise SystemExit(
            "stopped waiting; the service remains installed. "
            "relay scheduler status shows where it got to."
        )

    state = services.state()
    if state in {"inactive", "failed"}:
        raise services.ServiceError(
            "service did not start; check its log and the service manager"
        )
    capture_service_output(start_at)
    if not profile.server().get("admin_token"):
        token = logged_admin_token()
        if token:
            profile.save_server(admin_token=token)
    public_url = after(found.get("relayd public address:"), "relayd public address:")
    print(f"  local address:   {address}")
    if public_url:
        ready = warm_up(public_url)
        suffix = "" if ready else " (not answering yet; give it a minute)"
        print(f"  public address:  {public_url}{suffix}")
    elif public:
        print("  public address:  not up yet; check relay scheduler status")
    if not want_all_found(found, want):
        print("  service is still starting or retrying; check relay scheduler status")
    print(f"  log: {procs.log_path(NAME)}")
    if rotated is not None:
        print(f"  previous log:    {rotated}")


def capture_service_output(start_at: int | None = None) -> None:
    if start_at is None:
        start_at = services.log_offset()
    public = "--public" in services.configuration()
    token = ""
    public_url = ""
    try:
        with procs.log_path(NAME).open("rb") as log:
            log.seek(0, os.SEEK_END)
            log.seek(start_at if start_at <= log.tell() else 0)
            for raw_line in log:
                line = raw_line.decode(errors="replace")
                token_match = re.search(r"server admin token: (\S+)", line)
                if token_match:
                    token = token_match.group(1)
                if public:
                    url_match = re.search(r"relayd public address: (\S+)", line)
                    if url_match:
                        public_url = url_match.group(1)
    except FileNotFoundError:
        return
    srv = profile.server()
    updates = {}
    new_token = token and not services.token_was_captured(token)
    if new_token and token != srv.get("admin_token"):
        updates["admin_token"] = token
    if public_url and public_url != srv.get("public_url"):
        updates["public_url"] = public_url
    if updates:
        profile.save_server(**updates)
    if new_token:
        services.remember_captured_token(token)


def want_all_found(found: dict, want: list[str]) -> bool:
    return all(w in found for w in want)


def run_stop(args) -> None:
    try:
        managed = services.installed()
        if getattr(args, "service", False):
            if managed:
                services.remove()
                print("relayd service stopped and removed")
            else:
                print("relayd service is not installed")
            return
        if managed:
            if services.stop():
                print("relayd service stopped; it remains registered for startup")
            else:
                print(
                    "relayd service is not running; it remains registered for startup"
                )
            return
    except services.ServiceError as exc:
        raise SystemExit(f"relay scheduler: {exc}") from exc
    if procs.stop(NAME):
        print("relayd stopped")
    else:
        print("relayd is not running")


def run_status(args) -> None:
    try:
        if services.installed():
            state = services.state()
            capture_service_output()
            srv = profile.server()
            labels = {
                "active": "running",
                "activating": "starting or retrying",
                "reloading": "reloading",
                "deactivating": "stopping",
                "inactive": "stopped",
                "failed": "failed",
            }
            print(f"relayd service {labels[state]} (installed for startup)")
            if srv.get("address"):
                print(f"  local address:   {srv['address']}")
            if srv.get("public_url"):
                print(f"  public address:  {srv['public_url']}")
            print(
                f"  admin token:     {'saved' if srv.get('admin_token') else 'not saved'}"
            )
            print(f"  log: {procs.log_path(NAME)}")
            return
    except services.ServiceError as exc:
        raise SystemExit(f"relay scheduler: {exc}") from exc
    pid = procs.running(NAME)
    srv = profile.server()
    if pid is None:
        print("relayd is not running")
    else:
        print(f"relayd running (pid {pid})")
    if srv.get("address"):
        print(f"  local address:   {srv['address']}")
    if pid:
        # The log is the truth for the public address: a restart can come up
        # under a different name than the one saved last time.
        lines = re.findall(r"relayd public address: (\S+)", procs.tail(NAME, 200))
        public_url = lines[-1] if lines else srv.get("public_url", "")
        if public_url and public_url != srv.get("public_url"):
            profile.save_server(public_url=public_url)
        if public_url:
            print(f"  public address:  {public_url}")
    print(f"  admin token:     {'saved' if srv.get('admin_token') else 'not saved'}")
    print(f"  log: {procs.log_path(NAME)}")


def run_backup(args) -> None:
    server = profile.server()
    token = os.environ.get("RELAY_ADMIN_TOKEN") or server.get("admin_token")
    if not token:
        raise SystemExit(
            "relay scheduler backup: no server admin token saved; "
            "run relay scheduler start or set RELAY_ADMIN_TOKEN"
        )

    scheduler_url = args.scheduler
    if not getattr(args, "scheduler_given", True):
        scheduler_url = (
            server.get("public_url") or server.get("address") or args.scheduler
        )

    dest = (
        args.to
        if args.to is not None
        else Path(f"relay-{time.strftime('%Y-%m-%d')}.db")
    )
    if dest.exists():
        raise SystemExit(f"relay scheduler backup: {dest} already exists")

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f"{dest.name}.part"
    client = httpx.Client(timeout=300)

    try:
        with client.stream(
            "POST",
            f"{scheduler_url.rstrip('/')}/admin/backup",
            headers=profile.bearer(token),
        ) as response:
            if not response.is_success:
                response.read()
            response.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in response.iter_bytes():
                    f.write(chunk)
        tmp.replace(dest)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            raise SystemExit(
                "relay scheduler backup: the server admin token was rejected"
            )
        raise SystemExit(
            f"relay scheduler backup: {exc.response.status_code} "
            f"{exc.response.text.strip()}"
        )
    finally:
        client.close()
        tmp.unlink(missing_ok=True)

    print(f"database copied to {dest}")


def _validate_backup(path: Path) -> None:
    # Validate a standalone snapshot without creating or using WAL sidecars.
    uri = f"{path.resolve().as_uri()}?mode=ro&immutable=1"
    required_columns = {
        "nodes": {"id", "hostname", "os", "arch", "cpus", "mem_bytes", "last_seen"},
        "pools": {"id", "name", "token", "created_at"},
        "jobs": {"id", "command", "status", "node_id", "attempts", "created_at"},
    }
    try:
        # Connection's own context manager does not close it on exit.
        with closing(sqlite3.connect(uri, uri=True)) as database:
            if database.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("SQLite integrity check failed")
            tables = {
                row[0]
                for row in database.execute(
                    "SELECT name FROM sqlite_schema WHERE type = 'table'"
                )
            }
            for table, required in required_columns.items():
                if table not in tables:
                    raise ValueError(f"missing Relay table: {table}")
                columns = {
                    row[0]
                    for row in database.execute(
                        "SELECT name FROM pragma_table_info(?)", (table,)
                    )
                }
                if not required <= columns:
                    raise ValueError(f"missing Relay columns in {table}")
    except (sqlite3.Error, ValueError) as exc:
        raise SystemExit(f"relay scheduler restore: invalid backup: {exc}") from exc


def run_restore(args) -> None:
    if procs.running(NAME) is not None:
        raise SystemExit(
            "relay scheduler restore: relayd is running; "
            "stop it first with relay scheduler stop"
        )

    try:
        if services.installed() and services.state() in {
            "active",
            "activating",
            "reloading",
            "deactivating",
        }:
            raise SystemExit(
                "relay scheduler restore: relayd service is running; stop it first"
            )
    except services.ServiceError as exc:
        raise SystemExit(f"relay scheduler restore: {exc}") from exc

    source = args.file.expanduser()
    if not source.is_file():
        raise SystemExit(f"relay scheduler restore: {args.file} is not a file")

    dest = database_path()
    if source.resolve() == dest.resolve():
        raise SystemExit(
            "relay scheduler restore: source and relay.db are the same file"
        )

    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.parent / "relay.db.restoring"
    temporary.unlink(missing_ok=True)

    try:
        shutil.copyfile(source, temporary)
        _validate_backup(temporary)
        os.replace(temporary, dest)
    finally:
        temporary.unlink(missing_ok=True)

    # Stale WAL sidecars would otherwise belong to the old database.
    for suffix in ("-wal", "-shm"):
        side = Path(f"{dest}{suffix}")
        if side.exists():
            side.unlink()

    print(f"database restored from {source} to {dest}")
