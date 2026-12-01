import argparse
import json

import httpx
import pytest

from relay.commands import scheduler as scheduler_command
from relay.commands import submit as submit_command
from relay.commands.submit import (
    cpu_range,
    fetch_limit,
    make_bundle,
    output_size,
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


def test_output_size_plain_number_is_mb():
    assert output_size("100") == 100 * MB
    assert output_size("1G") == GB


def test_resource_requires_only_sends_what_was_picked():
    args = argparse.Namespace(
        cpus=(4, 8), mem=(8 * GB, 0), disk=None, max_output=100 * MB
    )
    assert resource_requires(args) == {
        "min_cpus": 4,
        "max_cpus": 8,
        "min_mem_bytes": 8 * GB,
        "max_output_bytes": 100 * MB,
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
            "--max-output",
            "100MB",
            "--",
            "crunch",
        ]
    )
    assert args.cpus == (4, 8)
    assert args.mem == (8 * GB, 0)
    assert args.disk == (20 * GB, 0)
    assert args.max_output == 100 * MB


def test_fetch_limit_reads_the_scheduler():
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"max_bundle_bytes": 200 * MB})
        )
    )
    assert fetch_limit("http://scheduler", client) == 200 * MB


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404, text="404 page not found"),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"max_bundle_bytes": "big"}),
    ],
)
def test_fetch_limit_falls_back_for_older_schedulers(response):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: response))
    assert fetch_limit("http://scheduler", client) == submit_command.MAX_BUNDLE_BYTES


def test_fetch_limit_falls_back_when_unreachable():
    def handler(request):
        raise httpx.ConnectError("refused")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert fetch_limit("http://scheduler", client) == submit_command.MAX_BUNDLE_BYTES


def test_make_bundle_uses_the_schedulers_limit(tmp_path):
    (tmp_path / "run.sh").write_text("echo hi\n" * 1000)
    bundle, _ = make_bundle(str(tmp_path), None, None, limit=10 * MB)
    assert bundle
    with pytest.raises(submit_command.BundleError, match="the limit is 0 MB"):
        make_bundle(str(tmp_path), None, None, limit=10)


@pytest.mark.parametrize("value, want", [("200MB", 200), ("1G", 1024), ("75", 75)])
def test_scheduler_max_files(value, want):
    assert scheduler_command.max_files_mb(value) == want


def test_scheduler_max_files_refuses_under_a_megabyte():
    with pytest.raises(argparse.ArgumentTypeError):
        scheduler_command.max_files_mb("500K")


def test_scheduler_passes_max_files_to_relayd(tmp_path, monkeypatch):
    from relay import profile

    monkeypatch.setattr(profile, "config_dir", lambda: tmp_path)
    assert scheduler_command.max_files_argv(argparse.Namespace(max_files=200)) == [
        "--max-files-mb",
        "200",
    ]
    # Later starts without the flag keep the saved limit.
    assert scheduler_command.max_files_argv(argparse.Namespace()) == [
        "--max-files-mb",
        "200",
    ]


def test_scheduler_without_max_files_ever_sends_nothing(tmp_path, monkeypatch):
    from relay import profile

    monkeypatch.setattr(profile, "config_dir", lambda: tmp_path)
    assert scheduler_command.max_files_argv(argparse.Namespace()) == []
