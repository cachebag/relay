import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from relay import procs, profile, services
from relay.commands import pool, scheduler


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(profile, "config_dir", lambda: tmp_path / "relay")
    monkeypatch.setattr(services, "installed", lambda: False)
    (tmp_path / "relay").mkdir()
    (tmp_path / "relay" / "relay.db").write_bytes(b"db")
    monkeypatch.setenv("RELAYD", str(tmp_path / "relayd"))
    monkeypatch.delenv("RELAY_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("TS_AUTHKEY", raising=False)
    return tmp_path / "relay"


@pytest.fixture(autouse=True)
def no_warm_up(monkeypatch):
    """Never hit the network from tests; record the warm-up calls instead."""
    calls = []
    monkeypatch.setattr(scheduler, "warm_up", lambda url: calls.append(url) or True)
    return calls


@pytest.fixture
def fake_relayd(monkeypatch):
    """procs.start writes what relayd would print and pretends to be alive."""
    calls = []
    alive = {"pid": None}

    def start(name, argv, env=None):
        calls.append((name, argv, env))
        lines = ["relayd listening on :" + argv[argv.index("--port") + 1]]
        if "--public" in argv:
            lines.append("relayd public address: https://relay.tail1234.ts.net")
        if not (profile.config_dir() / "seen-once").exists():
            lines.insert(0, "server admin token: sat123")
            (profile.config_dir() / "seen-once").write_text("")
        with open(procs.log_path(name), "a") as f:
            f.write("\n".join(lines) + "\n")
        alive["pid"] = 4242
        return 4242

    monkeypatch.setattr(procs, "start", start)
    monkeypatch.setattr(procs, "running", lambda name: alive.get("pid"))
    monkeypatch.setattr(
        procs, "stop", lambda name, timeout=5.0: alive.pop("pid", None) is not None
    )
    return calls


def ns(**kw):
    base = {"public": None, "port": None, "name": None}
    base.update(kw)
    return argparse.Namespace(**base)


def test_service_flags_are_registered():
    parser = argparse.ArgumentParser()
    scheduler.register(parser.add_subparsers(dest="command", required=True))
    start = parser.parse_args(["scheduler", "start", "--service", "--public"])
    stop = parser.parse_args(["scheduler", "stop", "--service"])
    assert start.service and start.public and start.func is scheduler.run_start
    assert stop.service and stop.func is scheduler.run_stop


def test_start_saves_token_and_addresses(cfg, fake_relayd, capsys):
    scheduler.run_start(ns())
    out = capsys.readouterr().out
    assert "relayd running (pid 4242)" in out
    assert "http://localhost:8080" in out
    assert "server admin token saved" in out
    assert profile.server()["admin_token"] == "sat123"
    assert profile.server()["address"] == "http://localhost:8080"
    argv = fake_relayd[0][1]
    assert argv[0].endswith("relayd") and argv[1:] == ["--port", "8080"]
    # pool create now needs no flag
    assert pool.server_admin_token(None) == "sat123"


def test_start_moves_stale_log_aside_when_database_is_missing(
    cfg, fake_relayd, capsys
):
    (cfg / "relay.db").unlink()
    procs.log_path("relayd").write_text("server admin token: old-token\n")

    scheduler.run_start(ns())

    out = capsys.readouterr().out
    current = procs.log_path("relayd").read_text()
    assert "server admin token: sat123" in current
    assert "old-token" not in current
    assert profile.server()["admin_token"] == "sat123"
    kept = sorted(cfg.glob("relayd-*.log"))
    assert [log.read_text() for log in kept] == ["server admin token: old-token\n"]
    assert str(kept[0]) in out


def test_log_on_first_start_with_no_database(
    cfg, fake_relayd, capsys
):
    (cfg / "relay.db").unlink()

    scheduler.run_start(ns())

    out = capsys.readouterr().out
    assert list(cfg.glob("relayd-*.log")) == []
    assert "previous log" not in out


def test_start_preserves_log_with_present_database(cfg, fake_relayd, capsys):
    procs.log_path("relayd").write_text("server admin token: old-token\n")

    scheduler.run_start(ns())

    out = capsys.readouterr().out
    assert "old-token" in procs.log_path("relayd").read_text()
    assert list(cfg.glob("relayd-*.log")) == []
    assert "previous log" not in out


def test_start_public_prompts_once_for_the_authkey(
    cfg, fake_relayd, monkeypatch, capsys
):
    monkeypatch.setattr(scheduler, "ask", lambda prompt, secret: "tskey-auth-abc")
    scheduler.run_start(ns(public=True))
    out = capsys.readouterr().out
    assert "Generate auth key" in out
    assert "https://relay.tail1234.ts.net" in out
    assert fake_relayd[0][2]["TS_AUTHKEY"] == "tskey-auth-abc"
    assert profile.server()["ts_authkey"] == "tskey-auth-abc"
    assert profile.server()["public_url"] == "https://relay.tail1234.ts.net"
    # second start: already running, no prompt
    monkeypatch.setattr(
        scheduler, "ask", lambda prompt, secret: pytest.fail("asked again")
    )
    scheduler.run_start(ns(public=True))
    assert "already running" in capsys.readouterr().out


def test_start_without_binary_says_install(cfg, monkeypatch, tmp_path):
    monkeypatch.delenv("RELAYD")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(procs, "running", lambda name: None)
    with pytest.raises(SystemExit) as exc:
        scheduler.run_start(ns())
    assert "run relay install first" in str(exc.value)


def test_start_reports_a_relayd_that_died(cfg, monkeypatch):
    def start(name, argv, env=None):
        with open(procs.log_path(name), "a") as f:
            f.write("flag provided but not defined: -bogus\n")
        return 1

    monkeypatch.setattr(procs, "start", start)
    monkeypatch.setattr(procs, "running", lambda name: None)
    with pytest.raises(SystemExit) as exc:
        scheduler.run_start(ns())
    assert "stopped right away" in str(exc.value) and "-bogus" in str(exc.value)


def test_stop_and_status(cfg, fake_relayd, capsys):
    scheduler.run_status(ns())
    assert "not running" in capsys.readouterr().out
    scheduler.run_start(ns())
    capsys.readouterr()
    scheduler.run_status(ns())
    out = capsys.readouterr().out
    assert "running (pid 4242)" in out and "admin token:     saved" in out
    scheduler.run_stop(ns())
    assert "relayd stopped" in capsys.readouterr().out
    scheduler.run_stop(ns())
    assert "not running" in capsys.readouterr().out


def test_resolve_falls_back_to_this_machines_scheduler():
    from relay.__main__ import resolve

    def pick(prof, server):
        args = argparse.Namespace(scheduler=None)
        resolve(args, {}, prof, server)
        return args.scheduler

    assert (
        pick({}, {"address": "http://localhost:9090", "public_url": "https://r.ts.net"})
        == "https://r.ts.net"
    )
    assert pick({}, {"address": "http://localhost:9090"}) == "http://localhost:9090"
    assert (
        pick({"scheduler": "http://login"}, {"public_url": "https://r.ts.net"})
        == "http://login"
    )


def test_second_start_does_not_wait_for_a_token_line(
    cfg, fake_relayd, monkeypatch, capsys
):
    scheduler.run_start(ns())
    scheduler.run_stop(ns())
    capsys.readouterr()
    slept = []
    monkeypatch.setattr(procs.time, "sleep", lambda s: slept.append(s))
    scheduler.run_start(ns())
    out = capsys.readouterr().out
    assert "relayd running" in out and "already saved" in out
    assert slept == []


def test_restart_recovers_a_lost_token_from_the_log(cfg, fake_relayd, capsys):
    scheduler.run_start(ns())
    scheduler.run_stop(ns())
    profile.save_server(admin_token="")
    capsys.readouterr()
    scheduler.run_start(ns())
    assert "server admin token saved" in capsys.readouterr().out
    assert profile.server()["admin_token"] == "sat123"


def test_restart_keeps_the_saved_token(cfg, fake_relayd, capsys):
    scheduler.run_start(ns())
    scheduler.run_stop(ns())
    profile.save_server(admin_token="replaced")
    scheduler.run_start(ns())
    assert "already saved" in capsys.readouterr().out
    assert profile.server()["admin_token"] == "replaced"


def test_restart_without_a_token_anywhere_says_how_to_get_one(cfg, fake_relayd, capsys):
    (cfg / "seen-once").write_text("")
    scheduler.run_start(ns())
    assert "relayd --new-admin-token" in capsys.readouterr().out
    assert not profile.server().get("admin_token")


def test_start_public_warms_the_certificate(cfg, fake_relayd, no_warm_up, monkeypatch):
    monkeypatch.setenv("TS_AUTHKEY", "tskey-auth-x")
    scheduler.run_start(ns(public=True))
    assert no_warm_up == ["https://relay.tail1234.ts.net"]


def test_start_without_public_line_returns_after_timeout(cfg, monkeypatch, capsys):
    clock = {"t": 0.0}
    monkeypatch.setattr(procs.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(
        procs.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s)
    )
    monkeypatch.setenv("TS_AUTHKEY", "tskey-auth-x")

    alive = {}

    def start(name, argv, env=None):
        with open(procs.log_path(name), "a") as f:
            f.write("relayd listening on :8080\n")
        alive["pid"] = 7
        return 7

    monkeypatch.setattr(procs, "start", start)
    monkeypatch.setattr(procs, "running", lambda name: alive.get("pid"))
    scheduler.run_start(ns(public=True))
    out = capsys.readouterr().out
    assert "starting relayd and joining the tailnet" in out
    assert "not up yet" in out and "still starting" in out
    assert clock["t"] >= 60


def test_ctrl_c_during_the_wait_leaves_relayd_running(cfg, monkeypatch):
    alive = {}
    monkeypatch.setattr(
        procs, "start", lambda name, argv, env=None: alive.setdefault("pid", 7)
    )
    monkeypatch.setattr(procs, "running", lambda name: alive.get("pid"))

    def interrupted(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(procs, "wait_for", interrupted)
    with pytest.raises(SystemExit) as exc:
        scheduler.run_start(ns())
    assert "keeps running" in str(exc.value)


def test_status_reads_a_new_public_address_from_the_log(
    cfg, fake_relayd, monkeypatch, capsys
):
    monkeypatch.setenv("TS_AUTHKEY", "tskey-auth-x")
    profile.save_server(public_url="https://relay-1.tail1234.ts.net")
    scheduler.run_start(ns(public=True))
    capsys.readouterr()
    scheduler.run_status(ns())
    out = capsys.readouterr().out
    assert "https://relay.tail1234.ts.net" in out and "relay-1" not in out
    assert profile.server()["public_url"] == "https://relay.tail1234.ts.net"


def test_service_lifecycle_saves_settings_and_keeps_registration(
    cfg, monkeypatch, capsys
):
    binary = cfg / "relayd"
    binary.write_text("fake binary")
    monkeypatch.setenv("RELAYD", str(binary))
    monkeypatch.setenv("TS_AUTHKEY", "tskey-auth-service")
    monkeypatch.setattr(procs, "running", lambda name: None)
    service = {"installed": False, "state": "inactive", "argv": [], "calls": []}

    def append_log(first):
        lines = [
            "relayd listening on :9123",
            "relayd public address: https://new.example",
        ]
        if first:
            lines.insert(0, "server admin token: service-token")
        with procs.log_path("relayd").open("a") as log:
            log.write("\n".join(lines) + "\n")

    def install(argv, key):
        service["calls"].append(("install", argv, key))
        service.update(installed=True, state="active", argv=argv)
        append_log(True)

    def start():
        service["calls"].append(("start",))
        service["state"] = "active"
        append_log(False)

    def stop():
        service["state"] = "inactive"
        service["calls"].append(("stop",))
        return True

    def remove():
        service["installed"] = False
        service["state"] = "inactive"
        service["calls"].append(("remove",))

    monkeypatch.setattr(services, "installed", lambda: service["installed"])
    monkeypatch.setattr(services, "install", install)
    monkeypatch.setattr(services, "state", lambda: service["state"])
    monkeypatch.setattr(services, "configuration", lambda: service["argv"])
    monkeypatch.setattr(services, "log_offset", lambda: 0)
    monkeypatch.setattr(services, "token_was_captured", lambda token: False)
    monkeypatch.setattr(services, "remember_captured_token", lambda token: None)
    monkeypatch.setattr(services, "start", start)
    monkeypatch.setattr(services, "stop", stop)
    monkeypatch.setattr(services, "remove", remove)

    scheduler.run_start(ns(service=True, public=True, port=9123, name="server"))
    out = capsys.readouterr().out
    assert "service installed" in out and "https://new.example" in out
    assert "tskey-auth-service" not in out and "service-token" not in out
    assert service["calls"][0][1:] == (
        [str(binary), "--port", "9123", "--public", "--name", "server"],
        "tskey-auth-service",
    )
    assert profile.server() == {
        "ts_authkey": "tskey-auth-service",
        "address": "http://localhost:9123",
        "admin_token": "service-token",
        "public_url": "https://new.example",
    }

    scheduler.run_start(ns())
    assert "installed as a service" in capsys.readouterr().out
    assert len(service["calls"]) == 1
    scheduler.run_status(ns())
    assert "service running (installed for startup)" in capsys.readouterr().out

    scheduler.run_stop(ns())
    assert "remains registered" in capsys.readouterr().out
    assert service["installed"]
    scheduler.run_status(ns())
    assert "service stopped (installed for startup)" in capsys.readouterr().out
    scheduler.run_start(ns(service=True))
    assert "saved configuration" in capsys.readouterr().out
    assert profile.server()["address"] == "http://localhost:9123"
    assert service["calls"][-1] == ("start",)

    scheduler.run_stop(ns(service=True))
    assert "service stopped and removed" in capsys.readouterr().out
    assert not service["installed"]


def test_service_start_rotates_log_and_keeps_position(
    cfg, monkeypatch, capsys
):
    binary = cfg / "relayd"
    binary.write_text("fake binary")
    monkeypatch.setenv("RELAYD", str(binary))
    monkeypatch.setattr(procs, "running", lambda name: None)
    (cfg / "relay.db").unlink()
    (cfg / "relayd-service.json").write_text(
        json.dumps(
            {
                "platform": services._platform(),
                "argv": ["relayd", "--port", "8080"],
                "log_offset": 4000,
            }
        )
    )
    procs.log_path("relayd").write_text("x" * 4000 + "server admin token: old-token\n")
    service = {"state": "inactive"}

    def start():
        service["state"] = "active"
        with procs.log_path("relayd").open("a") as log:
            log.write("relayd listening on :8080\nserver admin token: new-token\n")

    monkeypatch.setattr(services, "installed", lambda: True)
    monkeypatch.setattr(services, "state", lambda: service["state"])
    monkeypatch.setattr(services, "start", start)

    scheduler.run_start(ns(service=True))

    out = capsys.readouterr().out
    assert "old-token" not in procs.log_path("relayd").read_text()
    assert list(cfg.glob("relayd-*.log")) != []
    # The new token is only read if status looks from the start of the new log
    assert profile.server()["admin_token"] == "new-token"
    assert services.log_offset() == 0
    assert "previous log" in out


def test_service_restart_recovers_a_lost_token_from_the_log(cfg, monkeypatch):
    (cfg / "relayd-service.json").write_text(
        json.dumps(
            {
                "platform": services._platform(),
                "argv": ["relayd", "--port", "8080"],
                "log_offset": 100,
            }
        )
    )
    procs.log_path("relayd").write_text("server admin token: first-token\n")
    service = {"state": "inactive"}

    def start():
        service["state"] = "active"
        with procs.log_path("relayd").open("a") as log:
            log.write("relayd listening on :8080\n")

    monkeypatch.setattr(services, "installed", lambda: True)
    monkeypatch.setattr(services, "state", lambda: service["state"])
    monkeypatch.setattr(services, "start", start)

    scheduler.run_start(ns(service=True))

    assert profile.server()["admin_token"] == "first-token"


def test_service_install_rotates_stale_log(cfg, monkeypatch, capsys):
    binary = cfg / "relayd"
    binary.write_text("fake binary")
    monkeypatch.setenv("RELAYD", str(binary))
    monkeypatch.setattr(procs, "running", lambda name: None)
    (cfg / "relay.db").unlink()
    procs.log_path("relayd").write_text("server admin token: old-token\n")
    service = {"state": "inactive"}
    at_install = {}

    def install(argv, key):
        at_install["log"] = procs.log_path("relayd").read_text()
        service["state"] = "active"
        with procs.log_path("relayd").open("a") as log:
            log.write("relayd listening on :8080\nserver admin token: new-token\n")

    monkeypatch.setattr(services, "state", lambda: service["state"])
    monkeypatch.setattr(services, "install", install)
    monkeypatch.setattr(services, "configuration", lambda: ["relayd", "--port", "8080"])
    monkeypatch.setattr(services, "token_was_captured", lambda token: False)
    monkeypatch.setattr(services, "remember_captured_token", lambda token: None)

    scheduler.run_start(ns(service=True, port=8080))

    out = capsys.readouterr().out
    assert at_install["log"] == "", "relayd started on the log that was kept"
    assert "old-token" not in procs.log_path("relayd").read_text()
    assert profile.server()["admin_token"] == "new-token"
    assert "previous log" in out


def test_service_install_refuses_a_manual_scheduler(cfg, monkeypatch):
    monkeypatch.setattr(procs, "running", lambda name: 42)
    monkeypatch.setattr(services, "install", lambda *args: pytest.fail("installed"))
    with pytest.raises(SystemExit, match="stop before installing"):
        scheduler.run_start(ns(service=True))


def test_service_install_error_is_reported(cfg, monkeypatch):
    binary = cfg / "relayd"
    binary.write_text("fake binary")
    monkeypatch.setenv("RELAYD", str(binary))
    monkeypatch.setattr(procs, "running", lambda name: None)

    def fail(*args):
        raise services.ServiceError("manager unavailable")

    monkeypatch.setattr(services, "install", fail)
    with pytest.raises(SystemExit, match="manager unavailable"):
        scheduler.run_start(ns(service=True))


@pytest.mark.parametrize(
    "saved, options",
    [
        (["relayd", "--port", "8080"], ["--public"]),
        (["relayd", "--port", "8080"], ["--port", "9123"]),
        (["relayd", "--port", "9123"], ["--port", "8080"]),
        (
            ["relayd", "--port", "8080", "--public", "--name", "server"],
            ["--name", "another"],
        ),
        (
            ["relayd", "--port", "8080", "--public", "--name", "server"],
            ["--name", "relay"],
        ),
    ],
)
def test_existing_service_rejects_conflicting_explicit_flags(
    cfg, monkeypatch, saved, options
):
    parser = argparse.ArgumentParser()
    scheduler.register(parser.add_subparsers(dest="command", required=True))
    args = parser.parse_args(["scheduler", "start", "--service", *options])
    monkeypatch.setattr(services, "installed", lambda: True)
    monkeypatch.setattr(services, "configuration", lambda: saved)
    monkeypatch.setattr(
        services, "state", lambda: pytest.fail("queried before checking flags")
    )
    monkeypatch.setattr(services, "start", lambda: pytest.fail("started service"))
    with pytest.raises(SystemExit) as exc:
        scheduler.run_start(args)
    assert "installed with " + " ".join(saved[1:]) in str(exc.value)
    assert "run relay scheduler stop --service first to change them" in str(exc.value)


@pytest.mark.parametrize("initial_state", ["active", "inactive"])
@pytest.mark.parametrize(
    "options", [[], ["--port", "9123", "--public", "--name", "server"]]
)
def test_existing_service_accepts_omitted_or_matching_flags(
    cfg, monkeypatch, capsys, initial_state, options
):
    parser = argparse.ArgumentParser()
    scheduler.register(parser.add_subparsers(dest="command", required=True))
    args = parser.parse_args(["scheduler", "start", "--service", *options])
    saved = ["relayd", "--port", "9123", "--public", "--name", "server"]
    service = {"state": initial_state, "starts": 0}

    def start():
        service["state"] = "active"
        service["starts"] += 1

    monkeypatch.setattr(services, "installed", lambda: True)
    monkeypatch.setattr(services, "configuration", lambda: saved)
    monkeypatch.setattr(services, "state", lambda: service["state"])
    monkeypatch.setattr(services, "start", start)
    monkeypatch.setattr(scheduler, "run_status", lambda args: None)
    monkeypatch.setattr(scheduler, "capture_service_output", lambda *args: None)
    monkeypatch.setattr(
        procs, "wait_for", lambda *args, **kwargs: {"relayd listening on": "ready"}
    )
    scheduler.run_start(args)
    assert service["starts"] == (1 if initial_state == "inactive" else 0)
    assert "saved configuration" in capsys.readouterr().out
    if initial_state == "inactive":
        assert profile.server()["address"] == "http://localhost:9123"


def test_backup_and_restore_are_registered():
    parser = argparse.ArgumentParser()
    scheduler.register(parser.add_subparsers(dest="command", required=True))

    backup = parser.parse_args(["scheduler", "backup", "--to", "x.db"])
    assert backup.func is scheduler.run_backup
    assert backup.to == Path("x.db")

    restore = parser.parse_args(["scheduler", "restore", "x.db"])
    assert restore.func is scheduler.run_restore
    assert restore.file == Path("x.db")


def test_restore_refuses_running_scheduler(cfg, monkeypatch):
    source = cfg / "backup.db"
    source.write_bytes(b"")

    monkeypatch.setattr(procs, "running", lambda name: 4242)

    parser = argparse.ArgumentParser()
    scheduler.register(parser.add_subparsers(dest="command", required=True))
    args = parser.parse_args(["scheduler", "restore", str(source)])

    with pytest.raises(SystemExit) as exc:
        scheduler.run_restore(args)
    assert "relayd is running" in str(exc.value)


def test_restore_replaces_database_when_stopped(cfg, monkeypatch, capsys):
    source = cfg / "backup.db"
    with closing(sqlite3.connect(source)) as database:
        database.executescript("""
            CREATE TABLE nodes (
                id TEXT, hostname TEXT, os TEXT, arch TEXT,
                cpus INTEGER, mem_bytes INTEGER, last_seen INTEGER
            );
            CREATE TABLE pools (
                id TEXT, name TEXT, token TEXT, created_at INTEGER
            );
            CREATE TABLE jobs (
                id TEXT, command TEXT, status TEXT,
                node_id TEXT, attempts INTEGER, created_at INTEGER
            );
            INSERT INTO pools VALUES ('pool-1', 'lab', 'join-token', 123);
        """)

    (cfg / "relay.db").write_bytes(b"old")
    (cfg / "relay.db-wal").write_bytes(b"wal")
    (cfg / "relay.db-shm").write_bytes(b"shm")

    monkeypatch.setattr(procs, "running", lambda name: None)
    monkeypatch.setattr(services, "installed", lambda: False)

    parser = argparse.ArgumentParser()
    scheduler.register(parser.add_subparsers(dest="command", required=True))
    args = parser.parse_args(["scheduler", "restore", str(source)])

    scheduler.run_restore(args)

    assert (cfg / "relay.db").read_bytes() == source.read_bytes()
    assert not (cfg / "relay.db-wal").exists()
    assert not (cfg / "relay.db-shm").exists()
    assert "database restored" in capsys.readouterr().out


def started_argv(fake_relayd):
    return fake_relayd[-1][1]


def test_max_files_is_remembered_across_stop_and_start(cfg, fake_relayd, capsys):
    scheduler.run_start(ns(max_files=200))
    assert started_argv(fake_relayd)[-2:] == ["--max-files-mb", "200"]
    scheduler.run_stop(ns())
    # A plain start later keeps the owner's limit.
    scheduler.run_start(ns())
    assert started_argv(fake_relayd)[-2:] == ["--max-files-mb", "200"]
    assert profile.server()["max_files_mb"] == 200
    scheduler.run_stop(ns())
    # A new pick replaces it.
    scheduler.run_start(ns(max_files=75))
    assert started_argv(fake_relayd)[-2:] == ["--max-files-mb", "75"]


def test_no_max_files_leaves_relayds_default(cfg, fake_relayd, capsys):
    scheduler.run_start(ns())
    assert "--max-files-mb" not in started_argv(fake_relayd)
    assert "max_files_mb" not in profile.server()


def test_running_flags_carry_max_files(cfg, monkeypatch):
    monkeypatch.setattr(
        procs,
        "argv",
        lambda name: ["relayd", "--port", "8080", "--max-files-mb", "200"],
    )
    assert scheduler.running_flags().max_files == 200
    monkeypatch.setattr(procs, "argv", lambda name: ["relayd", "--port", "8080"])
    assert scheduler.running_flags().max_files is None


def test_start_while_running_says_how_to_change_the_limit(
    cfg, fake_relayd, monkeypatch, capsys
):
    scheduler.run_start(ns())
    capsys.readouterr()
    monkeypatch.setattr(procs, "argv", lambda name: started_argv(fake_relayd))
    scheduler.run_start(ns(max_files=200))
    out = capsys.readouterr().out
    assert "already running" in out
    assert "relay scheduler start --max-files 200MB" in out


def test_existing_service_refuses_a_different_max_files(cfg, monkeypatch):
    parser = argparse.ArgumentParser()
    scheduler.register(parser.add_subparsers(dest="command", required=True))
    saved = ["relayd", "--port", "8080", "--max-files-mb", "200"]
    monkeypatch.setattr(services, "installed", lambda: True)
    monkeypatch.setattr(services, "configuration", lambda: saved)
    monkeypatch.setattr(services, "state", lambda: "active")
    monkeypatch.setattr(scheduler, "run_status", lambda args: None)

    args = parser.parse_args(
        ["scheduler", "start", "--service", "--max-files", "300MB"]
    )
    with pytest.raises(SystemExit) as exc:
        scheduler.run_start(args)
    assert "run relay scheduler stop --service first to change them" in str(exc.value)

    # The same limit, or none given, starts the service as saved.
    for options in (["--max-files", "200MB"], []):
        args = parser.parse_args(["scheduler", "start", "--service", *options])
        scheduler.run_start(args)


def test_existing_service_without_the_flag_has_the_default(cfg, monkeypatch):
    assert scheduler.argv_max_files(["relayd", "--port", "8080"]) == 50
    assert scheduler.argv_max_files(["relayd", "--max-files-mb", "200"]) == 200
    assert scheduler.argv_max_files(["relayd", "--max-files-mb"]) == 50
