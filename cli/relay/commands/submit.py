import argparse
import io
import json
import re
import sys
import tarfile
import time
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

import httpx

from relay import profile
from relay.commands import logs, nodes, status

# The scheduler refuses a bigger bundle with 413, so say so before uploading.
MAX_BUNDLE_BYTES = 50 * 1024 * 1024

# What the agent runs when --entry isn't given: run.sh on Linux and macOS,
# run.ps1 or run.cmd on Windows. The folder needs at least one of them.
DEFAULT_ENTRIES = ("run.sh", "run.ps1", "run.cmd")

# Folders that are never worth sending with a job.
SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules"}

_DURATION_PART = re.compile(r"(\d+(?:\.\d*)?|\.\d+)(s|m|h)")

_SECONDS_PER_UNIT = {
    "s": Decimal(1),
    "m": Decimal(60),
    "h": Decimal(3600),
}

_MAX_JOB_TIMEOUT_SECONDS = 24 * 60 * 60


def parse_job_timeout(value: str) -> int:
    """Convert durations using s, m, h or plain seconds to whole seconds.

    Fractional durations round up because the API stores integer seconds.
    """
    if value.isascii() and value.isdecimal():
        seconds = int(value)
    else:
        total = Decimal(0)
        offset = 0

        while offset < len(value):
            part = _DURATION_PART.match(value, offset)

            if part is None:
                raise argparse.ArgumentTypeError(
                    "--timeout must be seconds or a duration such as 5s, 10m, or 1h30m"
                )

            total += Decimal(part.group(1)) * _SECONDS_PER_UNIT[part.group(2)]
            offset = part.end()

        seconds = int(total.to_integral_value(rounding=ROUND_CEILING))

    if not 1 <= seconds <= _MAX_JOB_TIMEOUT_SECONDS:
        raise argparse.ArgumentTypeError(
            "--timeout must be between 1 second and 24 hours"
        )

    return seconds


_SIZE = re.compile(r"(\d+(?:\.\d*)?|\.\d+)\s*([kmgt]?)i?b?", re.IGNORECASE)

_BYTES_PER_UNIT = {"": None, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40}


def parse_size(value: str, default_unit: str) -> int:
    """Convert a size such as 8G, 512MB or 1.5GiB to bytes. A plain number
    is in default_unit ("m" or "g")."""
    part = _SIZE.fullmatch(value.strip())
    if part is None:
        raise argparse.ArgumentTypeError(
            f"{value!r} is not a size; use something like 512M, 8G or 1.5GB"
        )
    unit = part.group(2).lower() or default_unit
    n = int(Decimal(part.group(1)) * _BYTES_PER_UNIT[unit])
    if n <= 0:
        raise argparse.ArgumentTypeError(f"{value!r} must be more than 0")
    return n


def parse_range(value: str, parse_one) -> tuple[int, int]:
    """Read MIN, MIN-MAX, MIN- or -MAX into (min, max), 0 meaning no limit."""
    low, dash, high = value.partition("-")
    low, high = low.strip(), high.strip()
    if not dash:
        high = ""
    if not low and not high:
        raise argparse.ArgumentTypeError(f"{value!r} needs a number, like 4 or 4-8")
    lo = parse_one(low) if low else 0
    hi = parse_one(high) if high else 0
    if hi and lo > hi:
        raise argparse.ArgumentTypeError(
            f"{value!r}: the minimum is bigger than the maximum"
        )
    return lo, hi


def _count(value: str) -> int:
    if not (value.isascii() and value.isdecimal()) or int(value) < 1:
        raise argparse.ArgumentTypeError(f"{value!r} is not a whole number of cores")
    return int(value)


def cpu_range(value: str) -> tuple[int, int]:
    """--cpus 4, 4-8, 4- or -8."""
    return parse_range(value, _count)


def size_range(value: str) -> tuple[int, int]:
    """--mem and --disk: 8G, 8G-16G, 8G- or -16G. A plain number is GB."""
    return parse_range(value, lambda v: parse_size(v, "g"))


def output_size(value: str) -> int:
    """--max-output 100MB. A plain number is MB."""
    return parse_size(value, "m")


def resource_requires(args) -> dict:
    """The requires fields for --cpus, --mem, --disk, --gpu and
    --max-output."""
    out = {}
    if getattr(args, "gpu", False):
        out["gpu"] = True
    for flag, (lo_key, hi_key) in {
        "cpus": ("min_cpus", "max_cpus"),
        "mem": ("min_mem_bytes", "max_mem_bytes"),
        "disk": ("min_disk_bytes", "max_disk_bytes"),
    }.items():
        picked = getattr(args, flag, None)
        if picked:
            lo, hi = picked
            if lo:
                out[lo_key] = lo
            if hi:
                out[hi_key] = hi
    max_output = getattr(args, "max_output", None)
    if max_output:
        out["max_output_bytes"] = max_output
    retries = getattr(args, "retries", None)
    if retries:
        out["retries"] = retries
    return out


def never_fits_message(job: dict) -> str | None:
    """What to tell the submitter when relayd says no machine in the pool,
    online or not, could ever run the job. None when one could."""
    warning = job.get("warning")
    if not warning:
        return None
    return f"{warning}; the job waits in the queue until a machine that fits joins"


def warn_never_fits(job: dict) -> None:
    message = never_fits_message(job)
    if message:
        print(f"relay: warning: {message}", file=sys.stderr)


def retry_count(value: str) -> int:
    """--retries: 0 to 2, since a job is placed at most 3 times."""
    if not (value.isascii() and value.isdecimal()) or not 0 <= int(value) <= 2:
        raise argparse.ArgumentTypeError(f"{value!r} must be 0, 1 or 2")
    return int(value)


def fetch_limit(scheduler: str, client: httpx.Client | None = None) -> int:
    """How big job files may be on this scheduler. An older relayd without
    GET /limits, or one that can't be reached right now, gets the default;
    the upload itself will say if that was wrong."""
    client = client or httpx.Client(timeout=5)
    try:
        r = client.get(f"{scheduler.rstrip('/')}/limits")
        r.raise_for_status()
        limit = r.json().get("max_bundle_bytes")
    except httpx.HTTPError, ValueError, AttributeError:
        return MAX_BUNDLE_BYTES
    return limit if isinstance(limit, int) and limit > 0 else MAX_BUNDLE_BYTES


def register(sub) -> None:
    p = sub.add_parser("submit", help="submit a job to the pool")

    # Allows users to wait for a submitted job to finish.
    p.add_argument(
        "--wait",
        action="store_true",
        help="wait for the job to finish and print its output",
    )

    # Set the time limit enforced by the agent for each job attempt.
    p.add_argument(
        "--timeout",
        type=parse_job_timeout,
        metavar="DURATION",
        help="job time limit (default: 1h; e.g. 5s, 10m, 1h30m, or plain seconds)",
    )

    # Local waiting has a separate timeout; it never cancels the remote job.
    p.add_argument(
        "--wait-timeout",
        type=float,
        metavar="SECONDS",
        help="stop waiting after this many seconds without cancelling the job (requires --wait)",
    )

    # Restrict the job to run only on nodes with the specified
    # operating system.
    p.add_argument(
        "--os",
        choices=["linux", "darwin", "windows"],
        help="required operating system for the job",
    )

    # What the job needs. The scheduler sends it to the smallest online
    # machine inside every range; nothing fits means it waits in the queue.
    p.add_argument(
        "--cpus",
        type=cpu_range,
        metavar="RANGE",
        help="CPU cores the machine needs: 4, 4-8, 4- (at least) or -8 (at most)",
    )
    p.add_argument(
        "--mem",
        type=size_range,
        metavar="RANGE",
        help="RAM the machine needs, e.g. 8G or 8G-16G (plain numbers are GB)",
    )
    p.add_argument(
        "--disk",
        type=size_range,
        metavar="RANGE",
        help="free disk space the machine needs, e.g. 20G (plain numbers are GB)",
    )
    p.add_argument(
        "--gpu",
        action="store_true",
        help="the machine needs a GPU (see the GPU column of relay nodes)",
    )
    # Picking a machine is on top of the needs above, not instead of them.
    p.add_argument(
        "--node",
        metavar="HOST_OR_ID",
        help="run on this machine only; it still has to meet --os, --cpus, "
        "--mem, --disk and --gpu, and the job waits for it if it's busy or offline",
    )
    p.add_argument(
        "--max-output",
        type=output_size,
        metavar="SIZE",
        help="largest out/ to send back, e.g. 100MB; at most the scheduler's limit",
    )
    p.add_argument(
        "--retries",
        type=retry_count,
        metavar="N",
        help="run again up to N times (0-2) if the job fails or times out, "
        "on another machine when one fits (default 0)",
    )

    # A job can carry its own files: a whole folder, or one script.
    p.add_argument(
        "--dir",
        metavar="FOLDER",
        help="send this folder with the job and run its run.sh, run.ps1 or run.cmd (or --entry)",
    )
    p.add_argument(
        "--file",
        metavar="SCRIPT",
        help="send this one file with the job and run it",
    )
    p.add_argument(
        "--entry",
        metavar="NAME",
        help="the file inside --dir to run, such as crunch.py",
    )

    p.add_argument(
        "command",
        nargs="*",
        help="command to run, after --; with --dir or --file, the arguments to pass",
    )
    p.set_defaults(func=run)


def build_bundle(root: Path, only: Path | None = None) -> bytes:
    """Gzipped tar of root's contents, with paths relative to root and
    forward slashes. With only, just that one file at the top level."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        if only is not None:
            tar.add(only, arcname=only.name)
        else:
            for path in sorted(root.rglob("*")):
                rel = path.relative_to(root)
                if any(part in SKIP_DIRS for part in rel.parts):
                    continue
                if path.is_symlink() or not (path.is_file() or path.is_dir()):
                    continue
                tar.add(path, arcname=rel.as_posix(), recursive=False)
    return buf.getvalue()


class BundleError(ValueError):
    """What's wrong with the files picked for a job, in words for the user."""


def make_bundle(
    dir_arg: str | None,
    file_arg: str | None,
    entry: str | None,
    limit: int | None = None,
) -> tuple[bytes | None, str | None]:
    """The bundle and entry for a folder or one script, or (None, None) for
    neither. Raises BundleError on a bad combination, a missing file or a
    bundle over limit, the scheduler's cap. The CLI and the dash share this."""
    if dir_arg and file_arg:
        raise BundleError("use --dir or --file, not both")
    if entry and not dir_arg:
        raise BundleError("--entry needs --dir")
    if not dir_arg and not file_arg:
        return None, None

    if file_arg:
        script = Path(file_arg)
        if not script.is_file():
            raise BundleError(f"{file_arg} is not a file")
        bundle = build_bundle(script.parent, only=script)
        entry = script.name
    else:
        root = Path(dir_arg)
        if not root.is_dir():
            raise BundleError(f"{dir_arg} is not a folder")
        if entry:
            if not (root / entry).is_file():
                raise BundleError(f"{entry} is not in {dir_arg}")
        elif not any((root / name).is_file() for name in DEFAULT_ENTRIES):
            raise BundleError(
                f"{dir_arg} has no run.sh, run.ps1 or run.cmd; "
                "name the file to run with --entry"
            )
        bundle = build_bundle(root)

    if limit is None:
        limit = MAX_BUNDLE_BYTES
    if len(bundle) > limit:
        raise BundleError(
            f"job files are {len(bundle) / (1024 * 1024):.1f} MB packed, "
            f"the limit is {limit // (1024 * 1024)} MB"
        )
    return bundle, entry


def bundle_from_args(args, limit: int | None = None) -> tuple[bytes | None, str | None]:
    """make_bundle for --dir, --file and --entry. Exits with the message."""
    try:
        return make_bundle(
            getattr(args, "dir", None),
            getattr(args, "file", None),
            getattr(args, "entry", None),
            limit,
        )
    except BundleError as exc:
        print(f"relay: {exc}", file=sys.stderr)
        sys.exit(2)


def submit(
    scheduler: str,
    command: list[str],
    token: str,
    submitter: str,
    client: httpx.Client | None = None,
    os: str | None = None,
    timeout_seconds: int | None = None,
    bundle: bytes | None = None,
    entry: str | None = None,
    resources: dict | None = None,
) -> dict:
    """Submit a job using the logged-in pool token and user name. With a
    bundle, the job's files go along as a multipart upload and command is
    the arguments for the entry."""
    # Uploads can be 50 MB, so give them longer than a plain request.
    client = client or httpx.Client(timeout=5 if bundle is None else 300)

    body = {
        "command": command,
        "submitter": submitter,
    }

    if os is not None:
        body["requires"] = {"os": os}

    # CPU, RAM and disk ranges and the out/ limit go in requires too.
    if resources:
        body.setdefault("requires", {}).update(resources)

    if timeout_seconds is not None:
        body["timeout_seconds"] = timeout_seconds

    if entry:
        body["entry"] = entry

    url = f"{scheduler.rstrip('/')}/jobs"
    headers = {"Authorization": f"Bearer {token}"}
    if bundle is None:
        r = client.post(url, headers=headers, json=body)
    else:
        r = client.post(
            url,
            headers=headers,
            data={"job": json.dumps(body)},
            files={"bundle": ("job.tgz", bundle, "application/gzip")},
        )

    r.raise_for_status()
    return r.json()


def _job_state(job: dict) -> tuple:
    """Track changes in status, assigned node, or attempt count."""
    return job["status"], job.get("node_id") or "", job.get("attempts", 0)


def _format_state(job: dict) -> str:
    """Format a short progress line, including retries and assigned nodes."""
    state, node, attempts = _job_state(job)

    # Show when a job has been requeued after a previous attempt.
    if state == "queued" and attempts > 0:
        return f"requeued, attempt {attempts + 1}"

    # Include the assigned node and attempt count when available.
    line = state
    if state in ("assigned", "running") and node:
        line += f" on {node}"
    if attempts > 1:
        line += f", attempt {attempts}"
    return line


def _print_wait_hint(job_id: str) -> None:
    """Explain how to check a job after waiting stops."""
    print(
        f"still running, check later with relay status {job_id}",
        file=sys.stderr,
    )


def wait_for_job(
    scheduler: str,
    job_id: str,
    token: str,
    client: httpx.Client | None = None,
    poll_interval: float = 1.0,
    initial_job: dict | None = None,
    timeout: float | None = None,
) -> int:
    """Wait for completion without cancelling a job on timeout or Ctrl+C."""

    # Remember the previous state to avoid printing duplicate updates.
    last_state = _job_state(initial_job) if initial_job is not None else None

    # Use a monotonic clock so system clock changes cannot affect the timeout.
    deadline = time.monotonic() + timeout if timeout is not None else None

    while True:
        try:
            # Stop polling once the timeout expires, leaving the job running.
            if deadline is not None and time.monotonic() >= deadline:
                _print_wait_hint(job_id)
                return 124

            # Request the latest job information from the scheduler.
            job = status.fetch(scheduler, job_id, token, client=client)
            current_state = _job_state(job)

            # Only print an update when the job's state has changed.
            if current_state != last_state:
                print(_format_state(job), flush=True)
                last_state = current_state

            # Stop waiting once the job finishes.
            if job["status"] in ("done", "failed"):
                break

            # Sleep no longer than the remaining timeout before polling again.
            if deadline is not None:
                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    _print_wait_hint(job_id)
                    return 124

                time.sleep(min(poll_interval, remaining))
            else:
                time.sleep(poll_interval)

        # Ctrl+C stops local polling without cancelling the remote job.
        except KeyboardInterrupt:
            _print_wait_hint(job_id)
            return 130

    # Print the output and return the job's exit code, just like relay logs.
    return logs.print_job_output(scheduler, job_id, token, client=client)


def run(args) -> None:
    """Submit a job using the saved login profile."""

    # Argparse already validated and converted the job limit to seconds.
    timeout_seconds = getattr(args, "timeout", None)

    wait_timeout = getattr(args, "wait_timeout", None)

    if wait_timeout is not None:
        if not getattr(args, "wait", False):
            print("relay: --wait-timeout requires --wait", file=sys.stderr)
            sys.exit(2)

        if not 0 < wait_timeout < float("inf"):
            print(
                "relay: --wait-timeout must be a positive number of seconds",
                file=sys.stderr,
            )
            sys.exit(2)

    # Check the folder against this scheduler's own limit, which its owner
    # may have changed from 50 MB.
    limit = None
    if getattr(args, "dir", None) or getattr(args, "file", None):
        limit = fetch_limit(args.scheduler)
    bundle, entry = bundle_from_args(args, limit)
    if bundle is None and not args.command:
        print("relay: command is required, after --", file=sys.stderr)
        sys.exit(2)

    prof = profile.load()

    token = prof.get("pool_token")
    name = prof.get("name")

    # A saved pool token and user name are required.
    if (
        not isinstance(token, str)
        or not token.strip()
        or not isinstance(name, str)
        or not name.strip()
    ):
        print("relay: not logged in. Run 'relay login' first.", file=sys.stderr)
        sys.exit(1)

    resources = resource_requires(args)
    try:
        if getattr(args, "node", None):
            rows = nodes.fetch(args.scheduler.rstrip("/"), token)
            try:
                resources["node_id"] = nodes.find(rows, args.node)["id"]
            except ValueError as exc:
                print(f"relay: {exc}", file=sys.stderr)
                sys.exit(1)
        job = submit(
            args.scheduler,
            args.command,
            token,
            name,
            os=getattr(args, "os", None),
            timeout_seconds=timeout_seconds,
            bundle=bundle,
            entry=entry,
            resources=resources,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 403:
            if "pool token was rotated" in exc.response.text.lower():
                print(
                    "relay: pool token was rotated; ask the admin for the new invite. "
                    "Run 'relay login' with the new token.",
                    file=sys.stderr,
                )
            else:
                print(
                    "relay: invalid pool token. Run 'relay login' again.",
                    file=sys.stderr,
                )
        elif exc.response.status_code in (400, 413, 503):
            # The scheduler says what was wrong with the files.
            print(f"relay: {exc.response.text.strip()}", file=sys.stderr)
        else:
            print(f"relay: job submission failed: {exc}", file=sys.stderr)
        sys.exit(1)

    print(f"{job['id']}  {job['status']}", flush=True)
    warn_never_fits(job)

    # Wait for completion if requested, using only the local polling timeout.
    # Otherwise, return immediately after submitting the job.
    if getattr(args, "wait", False):
        sys.exit(
            wait_for_job(
                args.scheduler,
                job["id"],
                token,
                initial_job=job,
                timeout=wait_timeout,
            )
        )
