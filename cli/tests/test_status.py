import argparse

import httpx
import pytest

from relay.commands import status
from relay.commands.status import fetch


def test_fetch_returns_job():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/jobs/abc123"
        assert request.headers["Authorization"] == "Bearer tok"
        return httpx.Response(
            200,
            json={
                "id": "abc123",
                "command": ["echo", "hi"],
                "status": "queued",
                "node_id": "",
                "attempts": 0,
                "created_at": "2026-09-23T15:01:03.320292Z",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    job = fetch("http://scheduler", "abc123", "tok", client=client)
    assert job["status"] == "queued"
    assert job["command"] == ["echo", "hi"]


def test_requires_os_displayed():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/jobs/abc123"
        assert request.headers["Authorization"] == "Bearer tok"
        return httpx.Response(
            200,
            json={
                "id": "abc123",
                "command": ["echo", "hi"],
                "status": "done",
                "node_id": "node-1",
                "attempts": 1,
                "created_at": "2026-09-23T15:01:03.320292Z",
                "requires": {"os": "linux"},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    job = fetch("http://scheduler", "abc123", "tok", client=client)
    assert job["requires"]["os"] == "linux"


def test_no_os_requirement():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/jobs/abc123"
        assert request.headers["Authorization"] == "Bearer tok"
        return httpx.Response(
            200,
            json={
                "id": "abc123",
                "command": ["echo", "hi"],
                "status": "done",
                "node_id": "node-1",
                "attempts": 1,
                "created_at": "2026-09-23T15:01:03.320292Z",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    job = fetch("http://scheduler", "abc123", "tok", client=client)
    assert "requires" not in job


def test_status_prints_the_requirement(monkeypatch, capsys):
    """A queued job that needs an OS says so, so a stuck job explains itself."""
    monkeypatch.setattr(status.profile, "require_login", lambda: {"pool_token": "tok"})
    monkeypatch.setattr(
        status,
        "fetch",
        lambda scheduler, job_id, token: {
            "id": "abc123",
            "command": ["uname", "-a"],
            "status": "queued",
            "node_id": "",
            "attempts": 0,
            "created_at": "2026-09-23T15:01:03.320292Z",
            "requires": {"os": "linux"},
            "timeout_seconds": 3600,
        },
    )
    status.run(argparse.Namespace(scheduler="http://scheduler", job_id="abc123"))
    assert "queued (requires linux)" in capsys.readouterr().out


def test_status_prints_queued_position(monkeypatch, capsys):
    """A queued job shows how many queued jobs are ahead of it in its pool."""
    monkeypatch.setattr(status.profile, "require_login", lambda: {"pool_token": "tok"})
    monkeypatch.setattr(
        status,
        "fetch",
        lambda scheduler, job_id, token: {
            "id": "abc123",
            "command": ["echo", "hi"],
            "status": "queued",
            "node_id": "",
            "attempts": 0,
            "created_at": "2026-09-23T15:01:03.320292Z",
            "position": 1,
            "timeout_seconds": 3600,
        },
    )
    status.run(argparse.Namespace(scheduler="http://scheduler", job_id="abc123"))
    assert "queued (1 queued ahead)" in capsys.readouterr().out


def finished_job(status_name: str, **extra) -> dict:
    return {
        "id": "abc123",
        "command": ["sh", "-c", "exit 7"],
        "status": status_name,
        "node_id": "node-1",
        "attempts": 1,
        "created_at": "2026-09-23T15:01:03.320292Z",
        "started_at": "2026-09-23T15:01:04Z",
        "finished_at": "2026-09-23T15:01:05Z",
        "timeout_seconds": 3600,
        **extra,
    }


def test_status_prints_the_exit_code_of_a_finished_job(monkeypatch, capsys):
    """A finished job shows the exit code its node reported."""
    monkeypatch.setattr(status.profile, "require_login", lambda: {"pool_token": "tok"})
    monkeypatch.setattr(status, "fetch", lambda *a: finished_job("failed", exit_code=7))
    status.run(argparse.Namespace(scheduler="http://scheduler", job_id="abc123"))
    assert "attempts=1  exit=7  " in capsys.readouterr().out


def test_status_leaves_out_an_exit_code_the_scheduler_did_not_send(monkeypatch, capsys):
    """An older scheduler sends no exit_code, so none is printed."""
    monkeypatch.setattr(status.profile, "require_login", lambda: {"pool_token": "tok"})
    monkeypatch.setattr(status, "fetch", lambda *a: finished_job("done"))
    status.run(argparse.Namespace(scheduler="http://scheduler", job_id="abc123"))
    out = capsys.readouterr().out
    assert "done" in out
    assert "exit=" not in out


def test_status_exits_one_for_unknown_job(monkeypatch, capsys):
    """A 404 from the scheduler prints 'no such job' to stderr and exits 1."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/jobs/nope"
        assert request.headers["Authorization"] == "Bearer tok"
        return httpx.Response(404)

    real_fetch = status.fetch
    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(status.profile, "require_login", lambda: {"pool_token": "tok"})
    monkeypatch.setattr(
        status,
        "fetch",
        lambda scheduler, job_id, token: real_fetch(
            scheduler, job_id, token, client=client
        ),
    )

    with pytest.raises(SystemExit) as exc:
        status.run(argparse.Namespace(scheduler="http://scheduler", job_id="nope"))

    captured = capsys.readouterr()
    assert exc.value.code == 1
    assert captured.out == ""
    assert captured.err == "no such job\n"


def test_status_reraises_other_http_errors(monkeypatch, capsys):
    """Non-404 HTTP errors from the scheduler still propagate."""
    real_fetch = status.fetch
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(500))
    )
    monkeypatch.setattr(status.profile, "require_login", lambda: {"pool_token": "tok"})
    monkeypatch.setattr(
        status,
        "fetch",
        lambda scheduler, job_id, token: real_fetch(
            scheduler, job_id, token, client=client
        ),
    )

    with pytest.raises(httpx.HTTPStatusError) as exc:
        status.run(argparse.Namespace(scheduler="http://scheduler", job_id="abc123"))

    captured = capsys.readouterr()
    assert exc.value.response.status_code == 500
    assert captured.out == ""
    assert captured.err == ""
