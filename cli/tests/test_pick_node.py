import argparse
from datetime import UTC, datetime

import pytest
from textual.widgets import Input, Select

from relay import profile
from relay.commands import nodes
from relay.commands.submit import resource_requires
from relay.dash.app import DashApp
from relay.dash.newjob import ANY_MACHINE, NewJobModal, machine_lines
from tests.test_dash_app import (
    SAVED,
    SCHED,
    calls,  # noqa: F401
    capture,
    cfg,  # noqa: F401
    drive,
    folder,
    settle,
    text,
    type_into,
)

GB = 1 << 30
MINI = {
    "id": "n1",
    "hostname": "mini",
    "os": "linux",
    "arch": "amd64",
    "cpus": 8,
    "mem_bytes": 16 * GB,
    "job_cpus": 4,
    "job_mem_bytes": 8 * GB,
    "disk_bytes": 100 * GB,
    "last_seen": "2026-01-01T00:00:00+00:00",
}
RIG = {
    **MINI,
    "id": "n2",
    "hostname": "rig",
    "cpus": 16,
    "job_cpus": 0,
    "job_mem_bytes": 0,
    "gpu": "NVIDIA GeForce RTX 3060",
}


def test_find_takes_an_id_or_a_hostname():
    assert nodes.find([MINI, RIG], "n2") is RIG
    assert nodes.find([MINI, RIG], "mini") is MINI
    with pytest.raises(ValueError, match="no machine 'gone'"):
        nodes.find([MINI, RIG], "gone")
    with pytest.raises(ValueError, match="use an ID: n1, n3"):
        nodes.find([MINI, {**MINI, "id": "n3"}], "mini")


@pytest.mark.parametrize(
    "requires, why",
    [
        ({}, None),
        ({"os": "linux", "min_cpus": 4, "min_mem_bytes": 8 * GB}, None),
        ({"os": "darwin"}, "not darwin"),
        ({"gpu": True}, "no GPU"),
        # The sandbox gives a job half of mini, which is what is matched.
        ({"min_cpus": 8}, "under 8 cores"),
        ({"max_cpus": 2}, "over 2 cores"),
        ({"min_mem_bytes": 16 * GB}, "under 16GB"),
        ({"min_disk_bytes": 200 * GB}, "under 200GB free disk"),
    ],
)
def test_unfit_says_why_a_machine_cant_run_the_job(requires, why):
    assert nodes.unfit(MINI, requires) == why


def test_gpu_flag_goes_in_requires():
    assert resource_requires(argparse.Namespace(gpu=True)) == {"gpu": True}
    assert resource_requires(argparse.Namespace(gpu=False)) == {}


def test_machine_lines_mark_who_fits():
    # A node counts as online for 30 seconds after its last heartbeat.
    now = datetime.now(UTC).isoformat()
    rig, mini = {**RIG, "last_seen": now}, {**MINI, "last_seen": now}
    fits, lacks = machine_lines([rig, mini], {"gpu": True}, ANY_MACHINE).split("\n")
    assert "✓" in fits and "NVIDIA GeForce RTX 3060" in fits
    assert "✗" in lacks and "no GPU" in lacks

    # With a machine picked, the others are no longer candidates.
    other, picked = machine_lines([rig, mini], {}, "n1").split("\n")
    assert "✓" not in other and "✓" in picked

    assert "offline, the job waits" in machine_lines([MINI], {}, ANY_MACHINE)
    assert machine_lines([], {}, ANY_MACHINE) == "no machines in this pool yet"


def test_j_sends_the_picked_machine_and_gpu(cfg, calls, monkeypatch, tmp_path):  # noqa: F811
    profile.save(SAVED)
    sent = capture(monkeypatch)
    root = folder(tmp_path)
    app = DashApp(SCHED)
    app.notify = lambda msg, **kw: None

    async def steps(pilot):
        await settle(pilot)
        await pilot.press("j")
        assert isinstance(app.screen, NewJobModal)
        machines = app.screen.query_one("#job-machines")
        assert "✓" in text(machines) or "offline" in text(machines)
        await type_into(pilot, "#job-path", str(root))
        app.screen.query_one("#job-gpu", Select).value = "yes"
        app.screen.query_one("#job-node", Select).value = "n1"
        await settle(pilot)
        # The test pool's one machine has no GPU, and the list says so.
        assert "no GPU" in text(machines)
        app.screen.query_one("#job-path", Input).focus()
        await pilot.press("enter")
        await settle(pilot)

    drive(app, steps)
    assert len(sent) == 1
    assert sent[0]["resources"] == {"gpu": True, "node_id": "n1"}
    assert sent[0]["os"] is None
