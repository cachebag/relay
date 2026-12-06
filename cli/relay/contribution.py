"""Manage independently running relay-agent processes for saved pools."""

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from relay import binaries, profile

STARTUP_SECONDS = 10
STOP_SECONDS = 10
DRAIN_ACK_SECONDS = 25
DRAIN_POLL_SECONDS = 0.2


class ContributionError(RuntimeError):
    """A user-facing error while starting or managing the agent."""


class AgentExitedError(ContributionError):
    """relay-agent exited during startup; ``line`` is the last thing it printed."""

    def __init__(self, line: str) -> None:
        super().__init__(f"relay-agent exited during startup: {line}")
        self.line = line


def _pid_alive(pid: int) -> bool:
    """Check a PID without sending it a termination signal on Windows."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return False
        try:
            return kernel.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
        finally:
            kernel.CloseHandle(handle)
    # If the agent is our own child, collect it once it has exited. Otherwise
    # it lingers as a zombie, which os.kill(pid, 0) still reports as alive,
    # and the dashboard would think a stopped agent is running forever.
    try:
        reaped, _ = os.waitpid(pid, os.WNOHANG)
        if reaped == pid:
            return False
    except ChildProcessError:
        pass  # not our child, for example started by an earlier CLI run
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _last_log_line(log_path: Path, start: int) -> str:
    with log_path.open("r", encoding="utf-8", errors="replace") as log:
        log.seek(start)
        lines = [line.strip() for line in log if line.strip()]
    return lines[-1] if lines else "no error output was written"


def _tracking_paths(pool_id: str) -> tuple[Path, Path]:
    """Keep each pool's PID and state separate from every other pool."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", pool_id):
        raise ContributionError(f"invalid pool ID: {pool_id!r}")
    directory = profile.config_dir()
    prefix = f"relay-agent.{pool_id}"
    return directory / f"{prefix}.pid", directory / f"{prefix}.state.json"


def _agent_cache_dir(pool_id: str) -> Path:
    """Keep job data per pool in the same user cache root as the Go agent."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "relay" / "agents" / pool_id


def _legacy_tracking_paths() -> tuple[Path, Path]:
    """Older CLI versions kept a single process in these two files."""
    directory = profile.config_dir()
    return directory / "relay-agent.pid", directory / "relay-agent.state.json"


def _clear_tracking(paths: tuple[Path, Path]) -> None:
    pid_path, state_path = paths
    pid_path.unlink(missing_ok=True)
    state_path.unlink(missing_ok=True)


def _read_running(paths: tuple[Path, Path], pool_id: str | None) -> dict | None:
    """Read one tracked process, cleaning up only that process if it is stale."""
    pid_path, state_path = paths
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
    except FileNotFoundError:
        return None
    except ValueError:
        _clear_tracking(paths)
        return None
    except OSError as exc:
        raise ContributionError(f"could not read agent PID: {exc}") from exc

    if not _pid_alive(pid):
        _clear_tracking(paths)
        return None

    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        state = {}
    if not isinstance(state, dict) or state.get("pid") != pid:
        state = {}

    return {
        "pid": pid,
        "pool_id": state.get("pool_id") or pool_id,
        "pool_name": state.get("pool_name"),
        "scheduler": state.get("scheduler"),
    }


def _running_with_paths() -> list[tuple[dict, tuple[Path, Path]]]:
    """Find every tracked agent, retaining its files for targeted shutdown."""
    directory = profile.config_dir()
    running = []
    known_pids = set()
    for pid_path in sorted(directory.glob("relay-agent.*.pid")):
        pool_id = pid_path.name[len("relay-agent.") : -len(".pid")]
        paths = (pid_path, directory / f"relay-agent.{pool_id}.state.json")
        state = _read_running(paths, pool_id)
        if state is not None:
            running.append((state, paths))
            known_pids.add(state["pid"])

    old_paths = _legacy_tracking_paths()
    old = _read_running(old_paths, None)
    if old is not None and old["pid"] not in known_pids:
        running.append((old, old_paths))
    return running


def statuses() -> list[dict]:
    """List all live agents, including agents started by an older CLI."""
    return [state for state, _ in _running_with_paths()]


def _find_running(pool_id: str) -> tuple[dict | None, tuple[Path, Path]]:
    paths = _tracking_paths(pool_id)
    running = _read_running(paths, pool_id)
    if running is not None:
        return running, paths

    # Do not start a duplicate when an agent from a previous CLI version is
    # still running for this pool. It can also be stopped normally.
    old_paths = _legacy_tracking_paths()
    old = _read_running(old_paths, None)
    if old is not None and old["pool_id"] == pool_id:
        return old, old_paths
    return None, paths


def status(pool_id: str | None = None) -> dict | None:
    """Describe the current (or selected) pool's local agent."""
    if pool_id is None:
        pool_id = profile.load().get("pool_id")
    if not pool_id:
        return None
    running, _ = _find_running(pool_id)
    return running


def _signal_stop(pid: int) -> None:
    if sys.platform != "win32":
        os.kill(pid, signal.SIGTERM)
        return
    # Ctrl+Break reaches the agent's os.Interrupt handler, but Windows only
    # delivers it to a process on the caller's console. An agent started from
    # another terminal fails with WinError 87, so fall back to SIGTERM, which
    # is TerminateProcess on Windows.
    try:
        os.kill(pid, signal.CTRL_BREAK_EVENT)
    except OSError:
        os.kill(pid, signal.SIGTERM)


def _stop_running(running: dict, paths: tuple[Path, Path]) -> dict:
    """Shut down one known agent without altering any other tracking files."""
    pid = running["pid"]
    try:
        _signal_stop(pid)
    except OSError as exc:
        if not _pid_alive(pid):
            _clear_tracking(paths)
            return running
        raise ContributionError(f"could not stop agent PID {pid}: {exc}") from exc

    deadline = time.monotonic() + STOP_SECONDS
    while time.monotonic() < deadline and _pid_alive(pid):
        time.sleep(0.1)

    if _pid_alive(pid):
        raise ContributionError(
            f"sent stop signal to PID {pid}, but it is still running; "
            f"check {paths[0].with_suffix('.log')} and try status again"
        )

    _clear_tracking(paths)
    return running


def stop(pool_id: str | None = None) -> dict | None:
    """Stop only the current (or selected) pool's agent."""
    if pool_id is None:
        pool_id = profile.load().get("pool_id")
    if not pool_id:
        return None
    running, paths = _find_running(pool_id)
    return _stop_running(running, paths) if running is not None else None


def stop_all() -> list[dict]:
    """Stop all tracked agents, continuing even if one fails to shut down."""
    stopped = []
    errors = []
    for running, paths in _running_with_paths():
        try:
            stopped.append(_stop_running(running, paths))
        except ContributionError as exc:
            errors.append(str(exc))
    if errors:
        raise ContributionError("could not stop every agent: " + "; ".join(errors))
    return stopped


def _drain_request_path(token: str) -> Path:
    identity_dir = _agent_cache_dir("pool").parents[1]
    digest = hashlib.sha256(token.encode()).digest()[:8].hex()
    return identity_dir / f"drain-{digest}"


def _clear_drain(path: Path) -> None:
    for p in (
        path,
        path.with_name(path.name + ".ack"),
        path.with_name(path.name + ".tmp"),
    ):
        p.unlink(missing_ok=True)


def _login_token(pool_id: str | None) -> str | None:
    for login in profile.logins():
        if pool_id and login.get("pool_id") == pool_id:
            return login.get("pool_token")
    return None


def drain_stop(targets: list[tuple[dict, tuple[Path, Path]]], say=print) -> list[dict]:
    stopped: list[dict] = []
    waiting: list[tuple[dict, tuple[Path, Path], Path]] = []
    for running, paths in targets:
        token = _login_token(running.get("pool_id"))
        if not token:
            say(f"no saved login for {_label(running)}, so stopping it now")
            stopped.append(_stop_running(running, paths))
            continue
        request = _drain_request_path(token)
        try:
            request.parent.mkdir(parents=True, exist_ok=True)
            tmp = request.with_name(request.name + ".tmp")
            tmp.write_text("stop", encoding="utf-8")
            tmp.replace(request)
        except OSError as exc:
            say(f"can't ask {_label(running)} to drain ({exc}), so stopping it now")
            stopped.append(_stop_running(running, paths))
            continue
        waiting.append((running, paths, request))
        say(f"waiting for {_label(running)}'s running job to finish, then stopping")
    if not waiting:
        return stopped
    say("press Ctrl+C twice to stop now instead (that ends the running jobs)")

    started = time.monotonic()
    presses = 0
    while waiting:
        try:
            time.sleep(DRAIN_POLL_SECONDS)
            for item in list(waiting):
                running, paths, request = item
                if not _pid_alive(running["pid"]):
                    _clear_tracking(paths)
                    _clear_drain(request)
                    stopped.append(running)
                    waiting.remove(item)
                    continue
                acked = request.with_name(request.name + ".ack").exists()
                if not acked and time.monotonic() - started > DRAIN_ACK_SECONDS:
                    _clear_drain(request)
                    say(
                        f"{_label(running)}'s relay-agent didn't answer the drain "
                        "request (it may be older than --drain), so stopping it now"
                    )
                    stopped.append(_stop_running(running, paths))
                    waiting.remove(item)
        except KeyboardInterrupt:
            presses += 1
            if presses == 1:
                say(
                    "still waiting; press Ctrl+C again to stop now (that ends the running jobs)"
                )
                continue
            say("stopping now")
            for running, paths, request in waiting:
                _clear_drain(request)
                stopped.append(_stop_running(running, paths))
            waiting = []
    return stopped


def _label(state: dict) -> str:
    return state.get("pool_name") or state.get("pool_id") or "the agent"


def drain_stop_pool(pool_id: str | None = None, say=print) -> list[dict]:
    if pool_id is None:
        pool_id = profile.load().get("pool_id")
    if not pool_id:
        return []
    running, paths = _find_running(pool_id)
    return drain_stop([(running, paths)], say) if running is not None else []


def drain_stop_all(say=print) -> list[dict]:
    return drain_stop(_running_with_paths(), say)


def start(prof: dict, scheduler: str, sandbox: bool = True) -> tuple[int, Path]:
    """Start one pool's agent without disturbing agents in other pools.
    sandbox=False passes --no-sandbox, for pools whose jobs need the network."""
    token = prof.get("pool_token")
    owner = prof.get("name")
    if not token or not owner:
        raise ContributionError("not logged in, run relay login first")
    pool_id = prof.get("pool_id")
    if not pool_id:
        raise ContributionError("saved login is missing a pool ID")

    # Use the shared resolver so RELAY_AGENT and newly installed binaries in
    # Relay's own bin folder work even before the user's PATH is refreshed.
    try:
        agent = str(binaries.find("relay-agent"))
    except binaries.MissingBinary as exc:
        raise ContributionError(str(exc)) from exc
    directory = profile.config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    pid_path, state_path = _tracking_paths(pool_id)
    log_path = directory / f"relay-agent.{pool_id}.log"

    already_running = status(pool_id)
    if already_running is not None:
        raise ContributionError(
            f"already contributing to this pool (PID {already_running['pid']})"
        )

    argv = [
        agent,
        "--scheduler",
        scheduler,
        "--pool-token",
        token,
        "--owner",
        owner,
        "--cache-dir",
        str(_agent_cache_dir(pool_id)),
    ]
    if not sandbox:
        argv.append("--no-sandbox")
    if sys.platform == "win32":
        options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        options = {"start_new_session": True}

    with log_path.open("a+", encoding="utf-8") as log:
        log.seek(0, 2)
        log_start = log.tell()
        try:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                close_fds=True,
                **options,
            )
        except OSError as exc:
            raise ContributionError(f"could not launch relay-agent: {exc}") from exc

        pid_path.write_text(f"{process.pid}\n", encoding="utf-8")
        state_path.write_text(
            json.dumps(
                {
                    "pid": process.pid,
                    "pool_id": prof.get("pool_id"),
                    "pool_name": prof.get("pool_name"),
                    "scheduler": scheduler,
                    "sandbox": sandbox,
                }
            ),
            encoding="utf-8",
        )

        deadline = time.monotonic() + STARTUP_SECONDS
        while time.monotonic() < deadline and process.poll() is None:
            time.sleep(0.1)
        exited = process.poll() is not None

    if exited:
        _clear_tracking((pid_path, state_path))
        detail = _last_log_line(log_path, log_start)
        raise AgentExitedError(detail)
    return process.pid, log_path
