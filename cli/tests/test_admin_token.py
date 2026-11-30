import hashlib
import sqlite3
from contextlib import closing

import pytest

from relay import admintoken, procs, profile

TOKEN = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
OLD_TOKEN = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
OTHER_TOKEN = "cccccccccccccccccccccccccccccccc"


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    folder = tmp_path / "relay"
    folder.mkdir()
    monkeypatch.setattr(profile, "config_dir", lambda: folder)
    return folder


def make_database(folder, token=None, wal=False, path=None):
    """A relay.db holding a server admin token hash."""
    path = path or folder / "relay.db"
    with closing(sqlite3.connect(path)) as database:
        if wal:
            database.execute("PRAGMA journal_mode = WAL")
        database.execute(
            "CREATE TABLE IF NOT EXISTS server ("
            "key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        if token:
            database.execute(
                "INSERT INTO server (key, value) VALUES (?, ?)",
                (admintoken.ADMIN_HASH_KEY, hashlib.sha256(token.encode()).hexdigest()),
            )
        database.commit()
    return path


def write_token_file(token):
    """The file relayd writes beside relay.db, token plus a newline."""
    path = admintoken.token_path()
    path.write_text(f"{token}\n")
    return path


def write_log(text, name="relayd.log"):
    """Writes a scheduler log."""
    path = (
        procs.log_path(admintoken.SCHEDULER)
        if name == "relayd.log"
        else profile.config_dir() / name
    )
    path.write_text(text)
    return path


def test_stored_hash_reads_what_relayd_stored(cfg):
    make_database(cfg, TOKEN)
    assert admintoken.stored_hash() == hashlib.sha256(TOKEN.encode()).hexdigest()


def test_stored_hash_of_database_with_no_token_yet(cfg):
    make_database(cfg)
    assert admintoken.stored_hash() == ""


def test_stored_hash_says_nothing_about_file_it_cannot_read(cfg):
    (cfg / "relay.db").write_bytes(b"not a database at all")
    assert admintoken.stored_hash() == ""


def test_stored_hash_without_database(cfg):
    assert admintoken.stored_hash() == ""


def test_stored_hash_reads_database_another_process_has_open(cfg):
    make_database(cfg, TOKEN, wal=True)
    with closing(sqlite3.connect(cfg / "relay.db")) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO server (key, value) VALUES ('other', 'x')")
        assert admintoken.stored_hash() == hashlib.sha256(TOKEN.encode()).hexdigest()


def test_matches_only_the_token_the_database_accepts(cfg):
    make_database(cfg, TOKEN)
    assert admintoken.matches(TOKEN)
    assert not admintoken.matches(OLD_TOKEN)
    assert not admintoken.matches("")


def test_no_hash_matches_no_token_at_all(cfg):
    """Databases with no token can exist (hasn't created token yet),
    so no valid tokens can be found in a log or an old token file."""
    make_database(cfg)
    write_token_file(TOKEN)
    write_log(f"server admin token: {TOKEN}\n")
    assert not admintoken.matches(TOKEN)
    assert admintoken.recover() == ("", "")


def test_token_file_is_read_when_database_accepts_it(cfg):
    make_database(cfg, TOKEN)
    write_token_file(TOKEN)
    assert admintoken.from_token_file() == TOKEN
    token, source = admintoken.recover()
    assert token == TOKEN
    assert admintoken.TOKEN_FILE in source


def test_token_file_is_optional(cfg):
    make_database(cfg, TOKEN)
    write_log(f"server admin token: {TOKEN}\n")
    assert admintoken.from_token_file() == ""
    assert admintoken.recover()[1].startswith("the log")


def test_token_file_of_another_database_is_ignored(cfg):
    """After a restore, or a deleted database, the file left beside relay.db
    will hold a token that no longer works."""
    make_database(cfg, TOKEN)
    write_token_file(OLD_TOKEN)
    assert admintoken.from_token_file() == ""
    assert admintoken.recover() == ("", "")


def test_token_file_is_only_read_as_one_line(cfg):
    make_database(cfg, TOKEN)
    admintoken.token_path().write_text(f"  {TOKEN}  \nleftover noise\n")
    assert admintoken.from_token_file() == ""


def test_log_scan_finds_legacy_databases_token(cfg):
    make_database(cfg, TOKEN)
    write_log(
        "server admin token: " + TOKEN + "\n"
        "warning: the server admin token is shown only once. Save it now.\n"
        "relayd listening on :8080\n"
    )
    token, source = admintoken.from_logs()
    assert token == TOKEN
    assert "relayd.log" in source


def test_log_scan_prefers_newest_token_line(cfg):
    make_database(cfg, TOKEN)
    write_log(
        f"server admin token: {OLD_TOKEN}\n"
        "relayd listening on :8080\n"
        f"server admin token: {TOKEN}\n"
    )
    assert admintoken.from_logs()[0] == TOKEN


def test_log_scan_reads_kept_copies_too(cfg):
    make_database(cfg, TOKEN)
    write_log("relayd listening on :8080\n")
    (cfg / "relayd-20261129-101010.log").write_text(f"server admin token: {TOKEN}\n")
    token, source = admintoken.from_logs()
    assert token == TOKEN
    assert "relayd-20261129-101010.log" in source


def test_log_scan_prefers_current_log_over_copies(cfg):
    make_database(cfg, TOKEN)
    write_log(f"server admin token: {TOKEN}\n")
    (cfg / "relayd-20261129-101010.log").write_text(f"server admin token: {TOKEN}\n")
    assert admintoken.from_logs()[1].endswith("(relayd.log)")


def test_log_scan_ignores_tokens_that_do_not_verify(cfg):
    make_database(cfg, TOKEN)
    write_log(f"server admin token: {OLD_TOKEN}\n")
    (cfg / "relayd-20261129-101010.log").write_text(
        f"server admin token: {OTHER_TOKEN}\n"
    )
    assert admintoken.from_logs() == ("", "")


def test_log_scan_survives_log_it_cannot_read(cfg):
    make_database(cfg, TOKEN)
    procs.log_path(admintoken.SCHEDULER).write_bytes(b"\xff\xfe not text at all\n")
    assert admintoken.from_logs() == ("", "")


def test_no_logs_present(cfg):
    make_database(cfg, TOKEN)
    assert admintoken.logs() == []
    assert admintoken.recover() == ("", "")


def test_recover_prefers_token_file_over_logs(cfg):
    make_database(cfg, TOKEN)
    write_log(f"server admin token: {TOKEN}\n")
    write_token_file(TOKEN)
    assert admintoken.recover() == (TOKEN, f"the token file ({admintoken.TOKEN_FILE})")


def test_recover_falls_back_to_log_for_legacy_database(cfg):
    make_database(cfg, TOKEN)
    write_log(f"server admin token: {TOKEN}\n")
    assert admintoken.recover() == (TOKEN, "the log (relayd.log)")


def test_drop_stale_token_file_removes_correct_file(cfg):
    make_database(cfg, TOKEN)
    path = write_token_file(OLD_TOKEN)
    assert admintoken.drop_stale_token_file() is True
    assert not path.exists()


def test_drop_stale_token_file_keeps_correct_file(cfg):
    make_database(cfg, TOKEN)
    path = write_token_file(TOKEN)
    assert admintoken.drop_stale_token_file() is False
    assert path.exists()


def test_drop_stale_token_file_with_no_file(cfg):
    make_database(cfg, TOKEN)
    assert admintoken.drop_stale_token_file() is False


def test_skips_reading_logs_when_database_has_no_hash(cfg, monkeypatch):
    """With no a hash in relay.db, there is no reason to open log files."""
    write_log(f"server admin token: {TOKEN}\n")
    monkeypatch.setattr(
        admintoken, "logs", lambda: pytest.fail("should not scan logs without a DB hash")
    )
    assert admintoken.from_logs() == ("", "")
    assert admintoken.recover() == ("", "")


def test_saved_or_recover_updates_missing_or_stale_token(cfg):
    make_database(cfg, TOKEN)
    write_token_file(TOKEN)
    assert admintoken.saved_or_recover() == TOKEN
    assert profile.server()["admin_token"] == TOKEN

    profile.save_server(admin_token=OLD_TOKEN)
    assert admintoken.saved_or_recover() == TOKEN
    assert profile.server()["admin_token"] == TOKEN
