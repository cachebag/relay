"""Finds the scheduler's server admin token without asking the admin for it.

Does this by first reading `admin-token`, which `relayd` writes beside `relay.db`
when it makes the token. If that doesnt work (legacy databases), will look for the
token line in `relayd.log` or in one of the `relayd-<when>.log` copies.

Both are only ever candidates. A candidate is returned only when its SHA-256
matches the hash in relay.db, which is what relayd compares against on
every admin request.
"""

import hashlib
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from relay import procs, profile

TOKEN_FILE = "admin-token"
TOKEN_LINE = re.compile(r"server admin token: (\S+)")


def database_path() -> Path:
    """Path to the relay.db the scheduler in this profile opens."""
    return profile.config_dir() / "relay.db"


def token_path() -> Path:
    """Path to the admin-token file that belongs to this profile's database."""
    return profile.config_dir() / TOKEN_FILE


def stored_hash(database: Path | None = None) -> str:
    """The server admin token hash relay.db holds, or "" if there is none."""
    path = database or database_path()
    if not path.exists():
        return ""
    uri = f"{path.resolve().as_uri()}?mode=ro"
    try:
        return _read_hash(uri)
    except (sqlite3.Error, OSError):
        pass
    try:
        return _read_hash(str(path.resolve()), uri=False, timeout=0.5)
    except (sqlite3.Error, OSError):
        return ""


def _read_hash(target: str, *, uri: bool = True, timeout: float = 0.0) -> str:
    with closing(sqlite3.connect(target, uri=uri, timeout=timeout)) as database:
        row = database.execute(
            "SELECT value FROM server WHERE key = ?", ("admin_token_hash",)
        ).fetchone()
    if row is None or not isinstance(row[0], str):
        return ""
    return row[0]


def _hash_matches(token: str, want: str) -> bool:
    return bool(token and want) and hashlib.sha256(token.encode()).hexdigest() == want


def matches(token: str, database: Path | None = None) -> bool:
    """Checks whether a candidate token is valid."""
    return _hash_matches(token, stored_hash(database))


def from_token_file(
    database: Path | None = None, *, want: str | None = None
) -> str:
    """The token in relayd's token file, if this database still accepts it."""
    want = stored_hash(database) if want is None else want
    if not want:
        return ""
    try:
        token = token_path().read_text(errors="replace").strip()
    except OSError:
        return ""
    return token if _hash_matches(token, want) else ""


def logs() -> list[Path]:
    """Every scheduler log, current one first, then the kept copies newest
    first. Same names `procs.rotate` writes."""
    log = procs.log_path("relayd")
    found = [log] if log.exists() else []
    copies = sorted(
        log.parent.glob(f"{log.stem}-*.log"), key=lambda path: path.name, reverse=True
    )
    return found + copies


def from_logs(
    database: Path | None = None, *, want: str | None = None
) -> tuple[str, str]:
    """Looks for the newest token in the logs that the databse accepts.
    Also returns which log has that token."""
    want = stored_hash(database) if want is None else want
    if not want:
        return "", ""
    for log in logs():
        try:
            text = log.read_text(errors="replace")
        except OSError:
            continue
        for line in reversed(text.splitlines()):
            found = TOKEN_LINE.search(line)
            if found and _hash_matches(found.group(1), want):
                return found.group(1), f"the log ({log.name})"
    return "", ""


def recover(database: Path | None = None) -> tuple[str, str]:
    """Returns server admin token for this profile's database, and where
    it came from."""
    want = stored_hash(database)
    if not want:
        return "", ""
    token = from_token_file(database, want=want)
    if token:
        return token, f"the token file ({TOKEN_FILE})"
    return from_logs(database, want=want)


def needs_recovery(saved: str, database: Path | None = None) -> bool:
    """Checks whether a saved token should be replaced from relayd's
    token file or logs."""
    if not saved:
        return True
    want = stored_hash(database)
    return bool(want) and not _hash_matches(saved, want)


def saved_or_recover(database: Path | None = None) -> str:
    """Returns the saved server admin token, recovering it from disk if missing
    or stale against this profile's relay.db."""
    saved = profile.server().get("admin_token") or ""
    if needs_recovery(saved, database):
        found, _ = recover(database)
        if found:
            profile.save_server(admin_token=found)
            return found
    return saved


def drop_stale_token_file(database: Path | None = None) -> bool:
    """Deletes a stale token file. Called after `relay scheduler restore`,
    which replaces relay.db."""
    path = token_path()
    database = database or database_path()
    try:
        token = path.read_text(errors="replace").strip()
    except OSError:
        return False
    if matches(token, database):
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True
