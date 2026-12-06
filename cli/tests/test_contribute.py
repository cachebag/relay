import argparse
import asyncio
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from textual.widgets import Static

from relay import contribution, profile
from relay.commands import contribute
from relay.commands import jobs as jobs_cmd
from relay.commands import nodes as nodes_cmd
from relay.dash import DashApp

SCHED = "http://test:8080"
SAVED = {
    "scheduler": SCHED,
    "pool_id": "p1",
    "pool_name": "lab",
    "pool_token": "tok",
    "name": "akrm",
}
SECOND = {
    **SAVED,
    "scheduler": "http://other:8080",
    "pool_id": "p2",
    "pool_name": "second",
    "pool_token": "tok2",
}


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    # Keep test PID, log, and profile files away from the real user's config.
    folder = tmp_path / "relay"
    monkeypatch.setattr(profile, "config_dir", lambda: folder)
    monkeypatch.setattr(
        contribution,
        "_agent_cache_dir",
        lambda pool_id: tmp_path / "cache" / "relay" / "agents" / pool_id,
    )
    return folder


def test_agent_cache_dir_uses_the_os_cache_location(tmp_path, monkeypatch):
    if sys.platform == "win32":
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    elif sys.platform == "linux":
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    elif sys.platform == "darwin":
        expected_root = Path.home() / "Library" / "Caches"
        assert contribution._agent_cache_dir("p1") == (
            expected_root / "relay" / "agents" / "p1"
        )
        return
    else:
        pytest.skip("supported OS cache locations only")

    assert contribution._agent_cache_dir("p1") == (tmp_path / "relay" / "agents" / "p1")


def tracked_agent(cfg, pid=4321, pool_id="p1", pool_name="lab", legacy=False):
    cfg.mkdir(parents=True, exist_ok=True)
    prefix = "relay-agent" if legacy else f"relay-agent.{pool_id}"
    (cfg / f"{prefix}.pid").write_text(f"{pid}\n", encoding="utf-8")
    (cfg / f"{prefix}.state.json").write_text(
        json.dumps({"pid": pid, "pool_id": pool_id, "pool_name": pool_name}),
        encoding="utf-8",
    )


def test_start_without_the_sandbox_tells_the_agent_and_remembers_it(cfg, monkeypatch):
    seen = {}

    class FakeProcess:
        pid = 4321

        def poll(self):
            return None

    def fake_popen(argv, **options):
        seen["argv"] = argv
        return FakeProcess()

    monkeypatch.setattr(contribution.binaries, "find", lambda name: "relay-agent-test")
    monkeypatch.setattr(contribution.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(contribution, "STARTUP_SECONDS", 0)

    contribution.start(SAVED, SCHED, sandbox=False)

    assert seen["argv"][-1] == "--no-sandbox"
    state = json.loads((cfg / "relay-agent.p1.state.json").read_text())
    assert state["sandbox"] is False


def test_start_launches_agent_with_saved_pool(cfg, monkeypatch):
    seen = {}

    class FakeProcess:
        pid = 4321

        def poll(self):
            return None  # The agent is still running.

    def fake_popen(argv, **options):
        seen["argv"] = argv
        seen["options"] = options
        return FakeProcess()

    # The CLI uses the same binary resolver as `relay install`.
    def fake_find(name):
        seen["binary_name"] = name
        return "relay-agent-test"

    monkeypatch.setattr(contribution.binaries, "find", fake_find)
    monkeypatch.setattr(contribution.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(contribution, "STARTUP_SECONDS", 0)

    pid, log_path = contribution.start(SAVED, SCHED)

    assert pid == 4321
    assert seen["binary_name"] == "relay-agent"
    assert seen["argv"] == [
        "relay-agent-test",
        "--scheduler",
        SCHED,
        "--pool-token",
        "tok",
        "--owner",
        "akrm",
        "--cache-dir",
        str(cfg.parent / "cache" / "relay" / "agents" / "p1"),
    ]
    assert seen["options"]["stdin"] == subprocess.DEVNULL
    assert seen["options"]["stderr"] == subprocess.STDOUT
    assert Path(seen["options"]["stdout"].name) == log_path
    assert log_path == cfg / "relay-agent.p1.log"
    assert (cfg / "relay-agent.p1.pid").read_text(encoding="utf-8") == "4321\n"
    state = json.loads((cfg / "relay-agent.p1.state.json").read_text())
    assert state["pool_id"] == "p1" and state["sandbox"] is True

    if sys.platform == "win32":
        assert seen["options"]["creationflags"] == subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        assert seen["options"]["start_new_session"] is True


def test_start_reports_last_log_line_when_agent_exits(cfg, monkeypatch):
    class ExitedProcess:
        pid = 4321

        def poll(self):
            return 1

    def fake_popen(argv, **options):
        # All agent output is redirected into its log file.
        options["stdout"].write("starting agent\ninvalid pool token\n")
        options["stdout"].flush()
        return ExitedProcess()

    monkeypatch.setattr(contribution.binaries, "find", lambda name: "relay-agent-test")
    monkeypatch.setattr(contribution.subprocess, "Popen", fake_popen)

    with pytest.raises(contribution.ContributionError, match="invalid pool token"):
        contribution.start(SAVED, SCHED)

    # Do not leave a PID pointing at a process that already exited.
    assert not (cfg / "relay-agent.p1.pid").exists()
    assert not (cfg / "relay-agent.p1.state.json").exists()


def test_start_rejects_an_existing_agent(cfg, monkeypatch):
    tracked_agent(cfg)
    monkeypatch.setattr(contribution.binaries, "find", lambda name: "relay-agent-test")
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: True)

    with pytest.raises(contribution.ContributionError, match="already contributing"):
        contribution.start(SAVED, SCHED)


def test_status_reads_the_tracked_pool(cfg, monkeypatch):
    tracked_agent(cfg)
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: True)

    assert contribution.status("p1") == {
        "pid": 4321,
        "pool_id": "p1",
        "pool_name": "lab",
        "scheduler": None,
    }


def test_status_removes_stale_pid_and_state(cfg, monkeypatch):
    tracked_agent(cfg)
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: False)

    assert contribution.status("p1") is None
    assert not (cfg / "relay-agent.p1.pid").exists()
    assert not (cfg / "relay-agent.p1.state.json").exists()


def test_stop_signals_the_tracked_process(cfg, monkeypatch):
    tracked_agent(cfg)
    signals = []

    def fake_kill(pid, sig):
        signals.append((pid, sig))

    # Before the signal the process is alive; afterward it has exited.
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: not signals)
    monkeypatch.setattr(contribution.os, "kill", fake_kill)

    stopped = contribution.stop("p1")

    expected_signal = (
        signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGTERM
    )
    assert signals == [(4321, expected_signal)]
    assert stopped["pool_name"] == "lab"
    assert not (cfg / "relay-agent.p1.pid").exists()
    assert not (cfg / "relay-agent.p1.state.json").exists()


def test_windows_stop_falls_back_when_ctrl_break_is_refused(cfg, monkeypatch):
    tracked_agent(cfg)
    monkeypatch.setattr(contribution.sys, "platform", "win32")
    monkeypatch.setattr(signal, "CTRL_BREAK_EVENT", 1, raising=False)
    signals = []

    def fake_kill(pid, sig):
        signals.append((pid, sig))
        if sig == signal.CTRL_BREAK_EVENT:
            raise OSError(22, "[WinError 87] The parameter is incorrect")

    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: len(signals) < 2)
    monkeypatch.setattr(contribution.os, "kill", fake_kill)

    contribution.stop("p1")

    assert signals == [(4321, signal.CTRL_BREAK_EVENT), (4321, signal.SIGTERM)]
    assert not (cfg / "relay-agent.p1.pid").exists()


def test_windows_stop_uses_ctrl_break_when_it_is_delivered(cfg, monkeypatch):
    tracked_agent(cfg)
    monkeypatch.setattr(contribution.sys, "platform", "win32")
    monkeypatch.setattr(signal, "CTRL_BREAK_EVENT", 1, raising=False)
    signals = []

    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: not signals)
    monkeypatch.setattr(contribution.os, "kill", lambda pid, sig: signals.append(sig))

    contribution.stop("p1")

    assert signals == [signal.CTRL_BREAK_EVENT]


@pytest.mark.parametrize(
    ("legacy", "log_name"),
    [(False, "relay-agent.p1.log"), (True, "relay-agent.log")],
)
def test_stop_timeout_points_to_correct_log(cfg, monkeypatch, legacy, log_name):
    tracked_agent(cfg, legacy=legacy)
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(contribution.os, "kill", lambda pid, sig: None)
    monkeypatch.setattr(contribution, "STOP_SECONDS", 0)

    with pytest.raises(contribution.ContributionError) as exc:
        contribution.stop("p1")

    assert str(cfg / log_name) in str(exc.value)


def test_two_pools_run_independently(cfg, monkeypatch):
    second = {
        **SAVED,
        "scheduler": "http://other:8080",
        "pool_id": "p2",
        "pool_name": "second",
        "pool_token": "tok2",
    }
    next_pid = iter([4321, 5678])

    class FakeProcess:
        def __init__(self):
            self.pid = next(next_pid)

        def poll(self):
            return None

    monkeypatch.setattr(contribution.binaries, "find", lambda name: "relay-agent-test")
    launched = []

    def fake_popen(argv, **options):
        launched.append(argv)
        return FakeProcess()

    monkeypatch.setattr(contribution.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(contribution, "STARTUP_SECONDS", 0)

    pid1, log1 = contribution.start(SAVED, SCHED)
    pid2, log2 = contribution.start(second, second["scheduler"])

    assert (pid1, pid2) == (4321, 5678)
    assert log1 == cfg / "relay-agent.p1.log"
    assert log2 == cfg / "relay-agent.p2.log"
    assert launched[0][-2:] == [
        "--cache-dir",
        str(cfg.parent / "cache" / "relay" / "agents" / "p1"),
    ]
    assert launched[1][-2:] == [
        "--cache-dir",
        str(cfg.parent / "cache" / "relay" / "agents" / "p2"),
    ]
    assert {state["pool_id"] for state in contribution.statuses()} == {"p1", "p2"}
    assert {state["pid"] for state in contribution.statuses()} == {4321, 5678}

    with pytest.raises(contribution.ContributionError, match="already contributing"):
        contribution.start(SAVED, SCHED)


def test_stopping_one_pool_keeps_the_other(cfg, monkeypatch):
    tracked_agent(cfg, pid=4321)
    tracked_agent(cfg, pid=5678, pool_id="p2", pool_name="second")
    stopped_pids = set()
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: pid not in stopped_pids)
    monkeypatch.setattr(contribution.os, "kill", lambda pid, sig: stopped_pids.add(pid))

    assert contribution.stop("p1")["pid"] == 4321
    assert contribution.status("p1") is None
    assert contribution.status("p2")["pid"] == 5678
    assert (cfg / "relay-agent.p2.pid").exists()


def test_stale_pool_tracking_does_not_clear_other_pools(cfg, monkeypatch):
    tracked_agent(cfg, pid=4321)
    tracked_agent(cfg, pid=5678, pool_id="p2", pool_name="second")
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: pid == 5678)

    assert [agent["pool_id"] for agent in contribution.statuses()] == ["p2"]
    assert not (cfg / "relay-agent.p1.pid").exists()
    assert not (cfg / "relay-agent.p1.state.json").exists()
    assert (cfg / "relay-agent.p2.pid").exists()


def test_stop_all_attempts_other_pools_if_one_stop_fails(cfg, monkeypatch):
    tracked_agent(cfg, pid=4321)
    tracked_agent(cfg, pid=5678, pool_id="p2", pool_name="second")
    stopped = set()
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: pid not in stopped)

    def fake_kill(pid, sig):
        if pid == 4321:
            raise PermissionError("permission denied")
        stopped.add(pid)

    monkeypatch.setattr(contribution.os, "kill", fake_kill)

    with pytest.raises(
        contribution.ContributionError, match="could not stop every agent"
    ):
        contribution.stop_all()

    assert stopped == {5678}
    assert [agent["pool_id"] for agent in contribution.statuses()] == ["p1"]


def test_scheduler_refusal_is_reported_without_stopping_other_pool(cfg, monkeypatch):
    tracked_agent(cfg, pid=4321)
    second = {**SECOND, "scheduler": SCHED}  # same scheduler, different pool

    class RefusedProcess:
        pid = 5678

        def poll(self):
            return 1

    def fake_popen(argv, **options):
        options["stdout"].write("cannot join two pools on this scheduler\n")
        options["stdout"].flush()
        return RefusedProcess()

    monkeypatch.setattr(contribution.binaries, "find", lambda name: "relay-agent-test")
    monkeypatch.setattr(contribution.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: pid == 4321)

    with pytest.raises(
        contribution.ContributionError,
        match="cannot join two pools on this scheduler",
    ):
        contribution.start(second, SCHED)

    assert contribution.status("p1")["pid"] == 4321
    assert contribution.status("p2") is None
    assert not (cfg / "relay-agent.p2.pid").exists()


def test_older_single_agent_remains_visible_and_stoppable(cfg, monkeypatch):
    tracked_agent(cfg, legacy=True)
    stopped_pids = set()
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: pid not in stopped_pids)
    monkeypatch.setattr(contribution.os, "kill", lambda pid, sig: stopped_pids.add(pid))

    assert contribution.status("p1")["pid"] == 4321
    assert [state["pid"] for state in contribution.statuses()] == [4321]
    assert contribution.stop("p1")["pid"] == 4321
    assert not (cfg / "relay-agent.pid").exists()
    assert not (cfg / "relay-agent.state.json").exists()


def test_cli_without_login_exits_with_hint(cfg, capsys):
    with pytest.raises(SystemExit) as exc:
        contribute.run_start(argparse.Namespace(scheduler=SCHED))

    assert exc.value.code == 1
    assert "relay login" in capsys.readouterr().err


def test_cli_contribute_uses_saved_login(cfg, monkeypatch, capsys):
    profile.save(SAVED)
    seen = []

    def fake_start(prof, scheduler):
        seen.append((prof, scheduler))
        return 4321, cfg / "relay-agent.p1.log"

    monkeypatch.setattr(contribution, "start", fake_start)

    contribute.run_start(argparse.Namespace(scheduler=SCHED))

    assert seen == [(SAVED, SCHED)]
    assert "contributing to lab (PID 4321)" in capsys.readouterr().out


def test_cli_contribute_status_and_stop(cfg, monkeypatch, capsys):
    profile.save(SAVED)
    state = {"pid": 4321, "pool_name": "lab", "pool_id": "p1"}
    monkeypatch.setattr(contribution, "statuses", lambda: [state])
    monkeypatch.setattr(
        contribution, "stop", lambda pool_id: state if pool_id == "p1" else None
    )

    contribute.run_status(argparse.Namespace())
    assert "contributing to lab (p1)" in capsys.readouterr().out

    contribute.run_stop(argparse.Namespace())
    assert "stopped contributing to lab (p1)" in capsys.readouterr().out


def test_cli_named_pool_uses_its_scheduler_without_switching(cfg, monkeypatch, capsys):
    profile.save(SAVED)
    profile.save(SECOND)
    started = []

    def fake_start(prof, scheduler):
        started.append((prof["pool_id"], scheduler, prof["pool_token"]))
        return 4321, cfg / "relay-agent.p1.log"

    monkeypatch.setattr(contribution, "start", fake_start)
    contribute.run_start(
        argparse.Namespace(
            scheduler=SECOND["scheduler"], pool="lab", scheduler_given=False
        )
    )

    assert started == [("p1", SCHED, "tok")]
    assert profile.load()["pool_id"] == "p2"
    assert "contributing to lab" in capsys.readouterr().out


def test_cli_explicit_scheduler_overrides_selected_pool(cfg, monkeypatch):
    profile.save(SAVED)
    started = []
    monkeypatch.setattr(
        contribution,
        "start",
        lambda prof, scheduler: (started.append(scheduler) or 4321, cfg / "agent.log"),
    )
    contribute.run_start(
        argparse.Namespace(
            scheduler="http://override:8080", scheduler_given=True, pool="lab"
        )
    )
    assert started == ["http://override:8080"]


def test_cli_status_lists_every_pool(cfg, monkeypatch, capsys):
    states = [
        {"pid": 4321, "pool_name": "lab", "pool_id": "p1", "scheduler": SCHED},
        {
            "pid": 5678,
            "pool_name": "second",
            "pool_id": "p2",
            "scheduler": SECOND["scheduler"],
        },
    ]
    monkeypatch.setattr(contribution, "statuses", lambda: states)
    contribute.run_status(argparse.Namespace())
    output = capsys.readouterr().out
    assert "contributing to lab (p1) (PID 4321) at http://test:8080" in output
    assert "contributing to second (p2) (PID 5678) at http://other:8080" in output


def test_cli_stop_named_pool_without_changing_current(cfg, monkeypatch, capsys):
    profile.save(SAVED)
    profile.save(SECOND)
    tracked_agent(cfg, pid=4321)
    tracked_agent(cfg, pid=5678, pool_id="p2", pool_name="second")
    stopped = set()
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: pid not in stopped)
    monkeypatch.setattr(contribution.os, "kill", lambda pid, sig: stopped.add(pid))

    contribute.run_stop(argparse.Namespace(pool="lab", all=False))

    assert stopped == {4321}
    assert contribution.status("p2")["pid"] == 5678
    assert profile.load()["pool_id"] == "p2"
    assert "stopped contributing to lab (p1)" in capsys.readouterr().out


def test_cli_stop_all_includes_agents_without_saved_logins(cfg, monkeypatch, capsys):
    tracked_agent(cfg, pid=4321)
    tracked_agent(cfg, pid=5678, pool_id="p2", pool_name="second")
    stopped = set()
    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: pid not in stopped)
    monkeypatch.setattr(contribution.os, "kill", lambda pid, sig: stopped.add(pid))

    contribute.run_stop(argparse.Namespace(all=True))

    assert stopped == {4321, 5678}
    assert contribution.statuses() == []
    output = capsys.readouterr().out
    assert "stopped contributing to lab (p1)" in output
    assert "stopped contributing to second (p2)" in output


def test_cli_unknown_or_ambiguous_pool_is_reported(cfg, monkeypatch, capsys):
    profile.save(SAVED)
    profile.save({**SECOND, "pool_name": "lab"})
    monkeypatch.setattr(contribution, "start", lambda *args: pytest.fail("started"))

    with pytest.raises(SystemExit) as error:
        contribute.run_start(argparse.Namespace(scheduler=SCHED, pool="lab"))
    assert error.value.code == 1
    assert "ambiguous" in capsys.readouterr().err

    with pytest.raises(SystemExit) as error:
        contribute.run_start(argparse.Namespace(scheduler=SCHED, pool="missing"))
    assert error.value.code == 1
    assert "not saved" in capsys.readouterr().err


def test_cli_contribute_argument_parsing():
    parser = argparse.ArgumentParser()
    contribute.register(parser.add_subparsers(dest="command"))
    assert parser.parse_args(["contribute", "--pool", "lab"]).pool == "lab"
    assert parser.parse_args(["contribute", "status"]).func == contribute.run_status
    args = parser.parse_args(["contribute", "stop", "--pool", "lab"])
    assert args.pool == "lab" and args.all is False
    args = parser.parse_args(["contribute", "stop", "--all"])
    assert args.all is True
    with pytest.raises(SystemExit):
        parser.parse_args(["contribute", "stop", "--all", "--pool", "lab"])


def test_dashboard_a_starts_and_stops_agent(cfg, monkeypatch):
    profile.save(SAVED)
    monkeypatch.setattr(nodes_cmd, "fetch", lambda scheduler, token, client: [])
    monkeypatch.setattr(jobs_cmd, "fetch", lambda scheduler, token, client: [])

    state = {"running": False}
    calls = []

    def fake_status(pool_id):
        assert pool_id == "p1"
        return (
            {"pid": 4321, "pool_id": "p1", "pool_name": "lab"}
            if state["running"]
            else None
        )

    def fake_statuses():
        return [fake_status("p1")] if state["running"] else []

    def fake_start(prof, scheduler):
        calls.append(("start", prof["pool_token"], scheduler))
        state["running"] = True
        return 4321, cfg / "relay-agent.p1.log"

    def fake_stop(pool_id):
        calls.append(("stop", pool_id))
        state["running"] = False
        return {"pid": 4321, "pool_name": "lab"}

    monkeypatch.setattr(contribution, "status", fake_status)
    monkeypatch.setattr(contribution, "statuses", fake_statuses)
    monkeypatch.setattr(contribution, "start", fake_start)
    monkeypatch.setattr(contribution, "stop", fake_stop)

    app = DashApp(SCHED)

    async def run():
        async with app.run_test(size=(150, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            indicator = app.query_one("#contribution", Static)
            assert "not contributing" in str(indicator.render())

            # Pressing A uses contribution.start() from the CLI layer.
            await pilot.press("a")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert "this machine: contributing" in str(indicator.render())
            assert indicator.has_class("running")

            # Pressing A a second time uses contribution.stop().
            await pilot.press("a")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert "not contributing" in str(indicator.render())
            assert not indicator.has_class("running")

    asyncio.run(run())
    assert calls == [("start", "tok", SCHED), ("stop", "p1")]


def test_dashboard_a_only_controls_selected_pool_and_shows_total(cfg, monkeypatch):
    profile.save(SAVED)
    profile.save(SECOND)
    monkeypatch.setattr(nodes_cmd, "fetch", lambda scheduler, token, client: [])
    monkeypatch.setattr(jobs_cmd, "fetch", lambda scheduler, token, client: [])

    # Pool A is already contributing when the dashboard opens on pool B.
    running = {"p1": {"pid": 4321, "pool_id": "p1", "pool_name": "lab"}}
    calls = []

    def fake_status(pool_id):
        return running.get(pool_id)

    def fake_start(prof, scheduler):
        pool_id = prof["pool_id"]
        calls.append(("start", pool_id, scheduler))
        running[pool_id] = {
            "pid": 5678,
            "pool_id": pool_id,
            "pool_name": prof["pool_name"],
        }
        return 5678, cfg / f"relay-agent.{pool_id}.log"

    def fake_stop(pool_id):
        calls.append(("stop", pool_id))
        return running.pop(pool_id)

    monkeypatch.setattr(contribution, "statuses", lambda: list(running.values()))
    monkeypatch.setattr(contribution, "status", fake_status)
    monkeypatch.setattr(contribution, "start", fake_start)
    monkeypatch.setattr(contribution, "stop", fake_stop)

    app = DashApp(SECOND["scheduler"])

    async def run():
        async with app.run_test(size=(180, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            indicator = app.query_one("#contribution", Static)
            assert "1 other pool active" in str(indicator.render())

            # A starts B, leaving A alone; the top bar now counts both.
            await pilot.press("a")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert set(running) == {"p1", "p2"}
            assert "contributing to 2 pools" in str(indicator.render())

            # Switching to A then pressing A must stop A, not the former B.
            app.use_profile(profile.use("p1"))
            await pilot.pause()
            await pilot.press("a")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert set(running) == {"p2"}
            assert "1 other pool active" in str(indicator.render())

            # The remaining pool is still correctly shown when selected.
            app.use_profile(profile.use("p2"))
            await pilot.pause()
            assert "this machine: contributing" in str(indicator.render())

    asyncio.run(run())
    assert calls == [
        ("start", "p2", SECOND["scheduler"]),
        ("stop", "p1"),
    ]


def test_dashboard_ignores_toggle_while_busy(cfg, monkeypatch):
    profile.save(SAVED)
    monkeypatch.setattr(nodes_cmd, "fetch", lambda scheduler, token, client: [])
    monkeypatch.setattr(jobs_cmd, "fetch", lambda scheduler, token, client: [])
    calls = []
    monkeypatch.setattr(contribution, "status", lambda pool_id: None)
    monkeypatch.setattr(contribution, "statuses", list)
    monkeypatch.setattr(contribution, "start", lambda *args: calls.append("start"))

    app = DashApp(SCHED)

    async def run():
        async with app.run_test(size=(150, 40)):
            await app.workers.wait_for_complete()
            app._contribution_busy = True
            app.action_toggle_contribution()

    asyncio.run(run())
    assert calls == []


@pytest.mark.skipif(sys.platform == "win32", reason="zombies are a POSIX thing")
def test_pid_alive_reaps_an_exited_child():
    """A child that exited but was never waited on is a zombie. os.kill(pid, 0)
    still succeeds on it, so _pid_alive has to collect it and report dead."""
    import time

    proc = subprocess.Popen(["true"], start_new_session=True)
    # Wait for it to exit without reaping it: ps shows state Z for a zombie.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        out = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(proc.pid)],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        if out.startswith("Z") or not out:
            break
        time.sleep(0.05)
    os.kill(proc.pid, 0)  # still visible to the kernel
    assert contribution._pid_alive(proc.pid) is False
    assert contribution._pid_alive(proc.pid) is False  # and stays dead


REMOVED_LINE = "relay-agent: removed from this pool by the admin; ask for a new invite after the token is rotated"


def test_start_keeps_the_agents_final_line(cfg, monkeypatch):
    class ExitedProcess:
        pid = 4321

        def poll(self):
            return 1

    def fake_popen(argv, **options):
        options["stdout"].write(
            "relay-agent 0.2.9: host connecting to http://test:8080 as akrm\n"
            "2026/11/04 15:00:00 removed from this pool by the admin\n"
            f"{REMOVED_LINE}\n"
        )
        options["stdout"].flush()
        return ExitedProcess()

    monkeypatch.setattr(contribution.binaries, "find", lambda name: "relay-agent-test")
    monkeypatch.setattr(contribution.subprocess, "Popen", fake_popen)

    with pytest.raises(contribution.AgentExitedError) as exc:
        contribution.start(SAVED, SCHED)

    assert exc.value.line == REMOVED_LINE


def test_cli_contribute_shows_agent_exit_line_verbatim(cfg, monkeypatch, capsys):
    profile.save(SAVED)

    def fake_start(prof, scheduler):
        raise contribution.AgentExitedError(REMOVED_LINE)

    monkeypatch.setattr(contribution, "start", fake_start)

    with pytest.raises(SystemExit) as exc:
        contribute.run_start(argparse.Namespace(scheduler=SCHED))

    assert exc.value.code == 1
    err_lines = capsys.readouterr().err.splitlines()
    assert err_lines[-1] == REMOVED_LINE


def test_drain_request_file_matches_the_go_agent(cfg, tmp_path):
    path = contribution._drain_request_path("tok")
    assert path == tmp_path / "cache" / "relay" / "drain-1a7674eb4ee78df7"


class FakeAgent:
    def __init__(self, monkeypatch, ack=True, exits_after=3):
        self.polls = 0
        self.alive = True
        self.ack = ack
        self.exits_after = exits_after
        self.request = contribution._drain_request_path("tok")
        self.killed = []
        self.seen = None
        monkeypatch.setattr(contribution, "_pid_alive", lambda pid: self.alive)
        monkeypatch.setattr(contribution.time, "sleep", self.sleep)
        monkeypatch.setattr(contribution.os, "kill", self.kill)

    def sleep(self, seconds):
        self.polls += 1
        if self.seen is None and self.request.exists():
            self.seen = self.request.read_text(encoding="utf-8")
        if self.ack and self.polls == 1:
            self.request.with_name(self.request.name + ".ack").touch()
        if self.exits_after and self.polls >= self.exits_after:
            self.request.unlink(missing_ok=True)
            self.alive = False

    def kill(self, pid, sig):
        self.killed.append(sig)
        self.alive = False


def test_stop_drain_waits_for_the_job(cfg, monkeypatch, capsys):
    profile.save(SAVED)
    tracked_agent(cfg)
    agent = FakeAgent(monkeypatch)

    stopped = contribution.drain_stop_pool("p1")

    assert agent.seen == "stop"
    assert agent.killed == []
    assert [s["pid"] for s in stopped] == [4321]
    assert not (cfg / "relay-agent.p1.pid").exists()
    out = capsys.readouterr().out
    assert "waiting for lab's running job to finish, then stopping" in out
    assert "press Ctrl+C twice" in out


def test_stop_drain_stops_an_old_agent_now(cfg, monkeypatch, capsys):
    profile.save(SAVED)
    tracked_agent(cfg)
    agent = FakeAgent(monkeypatch, ack=False, exits_after=0)
    monkeypatch.setattr(contribution, "DRAIN_ACK_SECONDS", 0)

    contribution.drain_stop_pool("p1")

    assert agent.killed, "the old agent wasn't stopped"
    assert not agent.request.exists()
    assert "didn't answer the drain request" in capsys.readouterr().out


def test_stop_drain_second_ctrl_c_stops_now(cfg, monkeypatch, capsys):
    profile.save(SAVED)
    tracked_agent(cfg)
    agent = FakeAgent(monkeypatch, exits_after=0)
    presses = iter([KeyboardInterrupt, KeyboardInterrupt])

    def sleep(seconds):
        agent.sleep(seconds)
        raise next(presses)

    monkeypatch.setattr(contribution.time, "sleep", sleep)
    contribution.drain_stop_pool("p1")

    out = capsys.readouterr().out
    assert "press Ctrl+C again to stop now" in out
    assert "stopping now" in out
    assert agent.killed
    assert not agent.request.exists()


def test_stop_drain_without_a_saved_login_stops_now(cfg, monkeypatch, capsys):
    tracked_agent(cfg)
    agent = FakeAgent(monkeypatch, exits_after=0)

    contribution.drain_stop_pool("p1")

    assert agent.killed
    assert "no saved login for lab" in capsys.readouterr().out


def test_stop_drain_all_waits_for_every_pool(cfg, monkeypatch):
    profile.save(SAVED)
    profile.save(SECOND)
    tracked_agent(cfg, pid=1, pool_id="p1", pool_name="lab")
    tracked_agent(cfg, pid=2, pool_id="p2", pool_name="second")
    alive = {1: True, 2: True}
    requests = {
        "tok": contribution._drain_request_path("tok"),
        "tok2": contribution._drain_request_path("tok2"),
    }
    polls = []

    def sleep(seconds):
        polls.append(1)
        for path in requests.values():
            if path.exists():
                path.with_name(path.name + ".ack").touch()
        if len(polls) == 2:
            alive[1] = False
        if len(polls) == 4:
            alive[2] = False

    monkeypatch.setattr(contribution, "_pid_alive", lambda pid: alive[pid])
    monkeypatch.setattr(contribution.time, "sleep", sleep)
    monkeypatch.setattr(contribution.os, "kill", lambda *a: pytest.fail("killed"))

    stopped = contribution.drain_stop_all()

    assert sorted(s["pid"] for s in stopped) == [1, 2]


def test_contribute_stop_drain_flag(cfg, monkeypatch, capsys):
    parser = argparse.ArgumentParser()
    contribute.register(parser.add_subparsers(dest="command"))
    called = []
    monkeypatch.setattr(
        contribution,
        "drain_stop_all",
        lambda: called.append("all") or [{"pid": 7, "pool_name": "lab"}],
    )
    monkeypatch.setattr(
        contribution, "stop_all", lambda: pytest.fail("plain stop was used")
    )

    args = parser.parse_args(["contribute", "stop", "--drain", "--all"])
    args.func(args)

    assert called == ["all"]
    assert "stopped contributing to lab (PID 7)" in capsys.readouterr().out
