import argparse
import json

import httpx
import pytest

from relay.commands import submit as submit_command
from relay.commands.submit import (
    cpu_range,
    resource_requires,
    size_range,
    submit,
)

GB = 1 << 30
MB = 1 << 20


@pytest.mark.parametrize(
    "value, want",
    [
        ("4", (4, 0)),
        ("4-8", (4, 8)),
        ("4-", (4, 0)),
        ("-8", (0, 8)),
        (" 2 - 16 ", (2, 16)),
    ],
)
def test_cpu_range(value, want):
    assert cpu_range(value) == want


@pytest.mark.parametrize("value", ["", "-", "eight", "8-4", "0", "2.5"])
def test_cpu_range_refuses(value):
    with pytest.raises(argparse.ArgumentTypeError):
        cpu_range(value)


@pytest.mark.parametrize(
    "value, want",
    [
        ("8", (8 * GB, 0)),
        ("8G", (8 * GB, 0)),
        ("8GB-16GB", (8 * GB, 16 * GB)),
        ("512M-", (512 * MB, 0)),
        ("-1.5GiB", (0, int(1.5 * GB))),
        ("1t", (1 << 40, 0)),
    ],
)
def test_size_range(value, want):
    assert size_range(value) == want


@pytest.mark.parametrize("value", ["lots", "16G-8G", "0G", "8X"])
def test_size_range_refuses(value):
    with pytest.raises(argparse.ArgumentTypeError):
        size_range(value)


def test_resource_requires_only_sends_what_was_picked():
    args = argparse.Namespace(cpus=(4, 8), mem=(8 * GB, 0), disk=None)
    assert resource_requires(args) == {
        "min_cpus": 4,
        "max_cpus": 8,
        "min_mem_bytes": 8 * GB,
    }
    assert resource_requires(argparse.Namespace()) == {}


def test_submit_sends_resources_with_os():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"id": "j1", "status": "queued"})

    submit(
        "http://scheduler",
        ["crunch"],
        "tok",
        "alice",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        os="linux",
        resources={"min_cpus": 4, "min_disk_bytes": 20 * GB},
    )
    assert seen["body"]["requires"] == {
        "os": "linux",
        "min_cpus": 4,
        "min_disk_bytes": 20 * GB,
    }


def test_submit_flags_parse():
    parser = argparse.ArgumentParser()
    submit_command.register(parser.add_subparsers())
    args = parser.parse_args(
        [
            "submit",
            "--cpus",
            "4-8",
            "--mem",
            "8G",
            "--disk",
            "20G-",
            "--",
            "crunch",
        ]
    )
    assert args.cpus == (4, 8)
    assert args.mem == (8 * GB, 0)
    assert args.disk == (20 * GB, 0)
