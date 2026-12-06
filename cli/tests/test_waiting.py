import argparse
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from relay.commands import nodes as nodes_command
from relay.commands import status
from relay.commands import submit as submit_command

GB = 1 << 30


def test_per_job_uses_the_sandbox_cap():
    capped = {"cpus": 8, "mem_bytes": 16 * GB, "job_cpus": 4, "job_mem_bytes": 8 * GB}
    assert nodes_command.per_job(capped) == "4c 8GB"
    assert (
        nodes_command.per_job({"cpus": 8, "mem_bytes": int(15.5 * GB)}) == "8c 15.5GB"
    )


def test_free_disk_is_a_dash_from_old_agents():
    assert nodes_command.free_disk({"disk_bytes": 120 * GB}) == "120GB"
    assert nodes_command.free_disk({}) == "-"


def test_relay_nodes_shows_per_job_and_disk(monkeypatch, capsys):
    node = {
        "id": "n1",
        "hostname": "desk",
        "status": "online",
        "os": "linux",
        "arch": "amd64",
        "cpus": 16,
        "mem_bytes": 32 * GB,
        "job_cpus": 8,
        "job_mem_bytes": 16 * GB,
        "disk_bytes": 200 * GB,
        "last_seen": datetime.now(UTC).isoformat(),
    }
    monkeypatch.setattr(nodes_command, "fetch", lambda *_: [node])
    monkeypatch.setattr(
        nodes_command.profile, "require_login", lambda: {"pool_token": "t"}
    )
    nodes_command.run(SimpleNamespace(scheduler="http://s", pool=None))
    header, row = capsys.readouterr().out.splitlines()
    assert "PER JOB" in header and "DISK" in header
    assert "8c 16GB" in row and "200GB" in row


def queued(**extra) -> dict:
    return {
        "id": "abc123",
        "command": ["crunch"],
        "status": "queued",
        "node_id": "",
        "attempts": 0,
        "created_at": "2026-09-23T15:01:03Z",
        "position": 0,
        "timeout_seconds": 3600,
        **extra,
    }


def test_status_says_why_a_job_waits(monkeypatch, capsys):
    monkeypatch.setattr(status.profile, "require_login", lambda: {"pool_token": "t"})
    reason = (
        "no online machine gives a job 8 GB of memory (most: 4 GB of memory on box)"
    )
    monkeypatch.setattr(status, "fetch", lambda *a: queued(waiting=reason))
    status.run(argparse.Namespace(scheduler="http://s", job_id="abc123"))
    assert f"  waiting: {reason}" in capsys.readouterr().out


def test_status_without_a_reason_prints_no_waiting_line(monkeypatch, capsys):
    monkeypatch.setattr(status.profile, "require_login", lambda: {"pool_token": "t"})
    monkeypatch.setattr(status, "fetch", lambda *a: queued())
    status.run(argparse.Namespace(scheduler="http://s", job_id="abc123"))
    assert "waiting:" not in capsys.readouterr().out


def test_submit_warns_when_nothing_could_ever_fit(capsys):
    submit_command.warn_never_fits({"id": "j", "warning": "no windows machine"})
    err = capsys.readouterr().err
    assert err.startswith("relay: warning: no windows machine;")
    assert "waits in the queue until a machine that fits joins" in err
    submit_command.warn_never_fits({"id": "j"})
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("value, want", [("0", 0), ("1", 1), ("2", 2)])
def test_retries_flag(value, want):
    assert submit_command.retry_count(value) == want


@pytest.mark.parametrize("value", ["3", "-1", "two"])
def test_retries_flag_refuses(value):
    with pytest.raises(argparse.ArgumentTypeError):
        submit_command.retry_count(value)


def test_retries_go_in_requires():
    args = argparse.Namespace(retries=2)
    assert submit_command.resource_requires(args) == {"retries": 2}
    assert submit_command.resource_requires(argparse.Namespace(retries=0)) == {}
