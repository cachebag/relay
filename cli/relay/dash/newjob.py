"""j on the dashboard: send a folder or one script as a job, like
relay submit --dir / --file, and see what will go before it goes."""

import argparse
import os
import shlex
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

import httpx
from rich.markup import escape
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.suggester import Suggester
from textual.widgets import Input, Label, Select, Static
from textual.worker import get_current_worker

from relay.commands import nodes as nodes_cmd
from relay.commands import submit as submit_cmd
from relay.dash import picker

TARGETS = ("any", "linux", "darwin", "windows")
# relay submit --retries: how many more times a job that fails or times out
# runs, on another machine when one fits. A job is placed at most 3 times.
RETRIES = (("no retries", "0"), ("1 retry", "1"), ("2 retries", "2"))
GPU = (("not needed", "no"), ("needs a GPU", "yes"))
# The machine picker's first choice: let the scheduler pick among those that
# meet the job's needs.
ANY_MACHINE = "any"
# The preview stops counting here. A job's own folder is far smaller, and a
# path typed one character at a time passes through ~ on the way.
SCAN_LIMIT = 20_000
SEPARATORS = ("/", os.sep)


class ScanStopped(Exception):
    """The preview this scan was for is no longer wanted."""


class TooManyFiles(Exception):
    pass


def human_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def scan(
    root: Path,
    stop: Callable[[], bool] | None = None,
    limit: int = SCAN_LIMIT,
) -> tuple[int, int]:
    """Files and bytes that would be sent from a folder, skipping the same
    folders build_bundle does without walking into them. Raises ScanStopped
    once stop() is true and TooManyFiles past limit, so a huge folder can't
    keep a thread busy after nobody wants the answer."""
    files = size = 0
    for here, dirs, names in os.walk(root):
        if stop is not None and stop():
            raise ScanStopped
        dirs[:] = [d for d in dirs if d not in submit_cmd.SKIP_DIRS]
        for name in names:
            path = Path(here, name)
            if path.is_symlink() or not path.is_file():
                continue
            files += 1
            if files > limit:
                raise TooManyFiles
            size += path.stat().st_size
    return files, size


def expand(text: str) -> Path:
    """The typed path with ~ expanded. ~name is another user's home, and
    expanduser raises when there is no such user, so ~? stays as typed."""
    try:
        return Path(text).expanduser()
    except RuntimeError:
        return Path(text)


def complete_path(text: str) -> str | None:
    """The typed path extended to the first folder or file that starts with
    its last part, or None when there is nothing to add. Folders get a
    trailing separator. What was typed is kept as typed, ~ included."""
    if text == "~":
        return "~" + os.sep
    cut = max(text.rfind(sep) for sep in SEPARATORS) + 1
    typed_dir, prefix = text[:cut], text[cut:]
    if not prefix:
        return None
    sep = typed_dir[-1] if typed_dir else os.sep
    try:
        with os.scandir(expand(typed_dir or ".")) as entries:
            found = sorted(
                (e.name, e.is_dir()) for e in entries if e.name.startswith(prefix)
            )
    except OSError, ValueError:
        # ValueError is a null byte in the path.
        return None
    for name, is_dir in found:
        done = typed_dir + name + (sep if is_dir else "")
        if done != text:
            return done
    return None


class PathSuggester(Suggester):
    def __init__(self) -> None:
        # Folders change under us, so every keystroke looks again.
        super().__init__(use_cache=False, case_sensitive=True)

    async def get_suggestion(self, value: str) -> str | None:
        return complete_path(value)


class PathInput(Input):
    """The folder or script box. Tab takes the completion shown in grey, and
    moves to the next field when there is none."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("tab", "complete", "Complete", show=False),
    ]

    def action_complete(self) -> None:
        done = complete_path(self.value)
        if done is None:
            self.screen.focus_next()
            return
        self.value = done
        self.cursor_position = len(done)


def preview(
    path_text: str, entry: str, stop: Callable[[], bool] | None = None
) -> tuple[bool, str]:
    """(ok, what the job will be) for the path and entry typed so far."""
    if not path_text:
        return False, "pick a folder with a run.sh (or run.ps1, run.cmd), or one script"
    path = expand(path_text)
    if path.is_file():
        if entry:
            return False, "an entry is only for folders; a script runs itself"
        return True, f"script  {path.name}, {human_bytes(path.stat().st_size)}"
    if not path.is_dir():
        return False, f"{path_text} is not a folder or a file"
    try:
        files, size = scan(path, stop)
    except TooManyFiles:
        return False, (
            f"{path_text} has more than {SCAN_LIMIT:,} files; "
            "pick the folder with just the job's files"
        )
    lines = [f"folder  {files} files, {human_bytes(size)} before packing"]
    if entry:
        if not (path / entry).is_file():
            return False, f"{entry} is not in {path_text}"
        lines.append(f"runs    {entry}")
    else:
        found = [n for n in submit_cmd.DEFAULT_ENTRIES if (path / n).is_file()]
        if not found:
            return False, (
                f"{path_text} has no run.sh, run.ps1 or run.cmd; "
                "name the file to run under entry"
            )
        lines.append(f"runs    {', '.join(found)}")
    return True, "\n".join(lines)


# The machine-size fields: (field key, label, placeholder, parser, flag).
# The parsers are relay submit's, so the dash takes the same ranges.
RESOURCE_FIELDS = (
    ("cpus", "cpu cores", "any, 4-8", submit_cmd.cpu_range),
    ("mem", "memory", "any, 8G", submit_cmd.size_range),
    ("disk", "free disk", "any, 20G", submit_cmd.size_range),
    ("max_output", "max out/", "limit, 100MB", submit_cmd.output_size),
)


def parse_resources(fields: dict) -> dict:
    """The requires fields for the machine-size boxes, like relay submit's
    --cpus, --mem, --disk and --max-output. Raises ValueError naming the box
    that's wrong."""
    picked = {}
    for key, label, _, parse in RESOURCE_FIELDS:
        value = fields.get(key, "")
        if not value:
            continue
        try:
            picked[key] = parse(value)
        except argparse.ArgumentTypeError as exc:
            raise ValueError(f"{label}: {exc}") from None
    return submit_cmd.resource_requires(argparse.Namespace(**picked))


def machine_lines(nodes: list[dict], requires: dict, picked: str) -> str:
    """One line of markup per machine: what it has, and whether it meets
    what the job needs. The picked machine is the only candidate, so the
    others are dimmed."""
    if not nodes:
        return "no machines in this pool yet"
    width = max(len(n.get("hostname") or n["id"]) for n in nodes)
    lines = []
    for n in nodes:
        online = nodes_cmd.status(n["last_seen"]) == "online"
        why = nodes_cmd.unfit(n, requires)
        has = (
            f"{escape(n.get('hostname') or n['id']):<{width}}  "
            f"{n.get('os', '?')}/{n.get('arch', '?')}  "
            f"{nodes_cmd.per_job(n)}  disk {nodes_cmd.free_disk(n)}  "
            f"gpu {escape(nodes_cmd.gpu(n))}"
        )
        if picked != ANY_MACHINE and n["id"] != picked:
            lines.append(f"[dim]  {has}[/]")
        elif why:
            lines.append(f"[$error]✗[/] [dim]{has}[/]  [$warning]{why}[/]")
        elif not online:
            lines.append(f"[$warning]·[/] {has}  [$warning]offline, the job waits[/]")
        else:
            lines.append(f"[$success]✓[/] {has}")
    return "\n".join(lines)


class NewJobModal(ModalScreen[dict | None]):
    """Dismisses with the submitted job, or None on cancel."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "cancel", "Cancel", priority=True),
        Binding("ctrl+o", "browse('folder')", "Pick a folder", priority=True),
        Binding("ctrl+f", "browse('file')", "Pick a script", priority=True),
    ]

    def __init__(
        self, last: dict | None = None, nodes: list[dict] | None = None
    ) -> None:
        super().__init__()
        # The dashboard remembers the last job's fields so a rerun is one key.
        self.last = last or {}
        self.nodes = nodes or []

    def compose(self) -> ComposeResult:
        last = self.last
        with Vertical(classes="modal", id="newjob-modal"):
            yield Static("NEW JOB", classes="title")
            yield Static(
                "Send a folder or one script with the job. Whatever it writes "
                "to out/ comes back with the result. Arguments are split like a "
                "shell command line, not passed through one: write Windows "
                "paths with / or in single quotes.",
                classes="hint",
            )
            yield Static("folder or script", classes="label")
            yield PathInput(
                last.get("path", ""),
                placeholder="./crunch or analyze.py",
                suggester=PathSuggester(),
                id="job-path",
            )
            yield Static("", id="job-preview", classes="result")
            with Horizontal(classes="row"):
                with Vertical():
                    yield Static("entry (folders only)", classes="label")
                    yield Input(
                        last.get("entry", ""),
                        placeholder="run.sh, run.ps1 or run.cmd",
                        id="job-entry",
                    )
                with Vertical():
                    yield Static("arguments", classes="label")
                    yield Input(last.get("args", ""), placeholder="none", id="job-args")
            with Horizontal(classes="row"):
                with Vertical():
                    yield Static("runs on", classes="label")
                    yield Select(
                        [(t, t) for t in TARGETS],
                        value=last.get("target", "any"),
                        allow_blank=False,
                        id="job-target",
                    )
                with Vertical():
                    yield Static("time limit", classes="label")
                    yield Input(
                        last.get("timeout", ""),
                        placeholder="1h, up to 24h",
                        id="job-timeout",
                    )
                with Vertical(id="job-retries-box"):
                    yield Static("if it fails", classes="label")
                    yield Select(
                        RETRIES,
                        value=last.get("retries", "0"),
                        allow_blank=False,
                        id="job-retries",
                    )
            # The machine the job needs, on one row: the scheduler sends it
            # to the smallest online machine inside every range.
            with Horizontal(classes="row", id="job-size-row"):
                for key, label, placeholder, _ in RESOURCE_FIELDS:
                    with Vertical():
                        yield Static(label, classes="label")
                        yield Input(
                            last.get(key, ""),
                            placeholder=placeholder,
                            id=f"job-{key.replace('_', '-')}",
                        )
            # Picking a machine is on top of the needs above: the one picked
            # still has to meet them, and the list below says which do.
            machines = [("any machine that fits", ANY_MACHINE)] + [
                (f"{n.get('hostname') or n['id']}  {n['id']}", n["id"])
                for n in self.nodes
            ]
            picked = last.get("node", ANY_MACHINE)
            if picked not in [value for _, value in machines]:
                picked = ANY_MACHINE
            with Horizontal(classes="row"):
                with Vertical():
                    yield Static("gpu", classes="label")
                    yield Select(
                        GPU,
                        value=last.get("gpu", "no"),
                        allow_blank=False,
                        id="job-gpu",
                    )
                with Vertical():
                    yield Static("machine", classes="label")
                    yield Select(
                        machines, value=picked, allow_blank=False, id="job-node"
                    )
            yield Static("machines, what one job gets on each", classes="label")
            yield Static("", id="job-machines", classes="result")
            yield Label("", id="job-status", classes="result", markup=False)
            yield Static(
                "enter send   tab complete   ctrl+o pick a folder   "
                "ctrl+f pick a script   esc cancel",
                classes="keys",
            )

    def on_mount(self) -> None:
        self.query_one("#job-path", Input).focus()
        self.refresh_preview()
        self.refresh_machines()

    def fields(self) -> dict:
        return {
            "path": self.query_one("#job-path", Input).value.strip(),
            "entry": self.query_one("#job-entry", Input).value.strip(),
            "args": self.query_one("#job-args", Input).value,
            "target": str(self.query_one("#job-target", Select).value),
            "timeout": self.query_one("#job-timeout", Input).value.strip(),
            "retries": str(self.query_one("#job-retries", Select).value),
            "gpu": str(self.query_one("#job-gpu", Select).value),
            "node": str(self.query_one("#job-node", Select).value),
            **{
                key: self.query_one(
                    f"#job-{key.replace('_', '-')}", Input
                ).value.strip()
                for key, *_ in RESOURCE_FIELDS
            },
        }

    def say(self, msg: str, error: bool = False) -> None:
        status = self.query_one("#job-status", Label)
        status.update(msg)
        status.set_class(error, "failed")

    def requires(self, f: dict) -> dict:
        """The requires fields for everything picked about the machine, like
        relay submit's --os, --cpus, --mem, --disk, --gpu and --node. Raises
        ValueError naming the box that's wrong."""
        out = parse_resources(f)
        if f["target"] != "any":
            out["os"] = f["target"]
        if f["gpu"] == "yes":
            out["gpu"] = True
        if f["node"] != ANY_MACHINE:
            out["node_id"] = f["node"]
        return out

    @on(Input.Changed, "#job-cpus, #job-mem, #job-disk")
    @on(Select.Changed, "#job-target, #job-gpu, #job-node")
    def refresh_machines(self) -> None:
        f = self.fields()
        try:
            requires = self.requires(f)
        except ValueError:
            # A range still being typed: show the machines against the rest.
            requires = self.requires({**f, "cpus": "", "mem": "", "disk": ""})
        self.query_one("#job-machines", Static).update(
            machine_lines(self.nodes, requires, f["node"])
        )

    @on(Input.Changed, "#job-path, #job-entry")
    def refresh_preview(self) -> None:
        f = self.fields()
        self.show_preview(f["path"], f["entry"])

    @work(exclusive=True, thread=True, group="preview")
    def show_preview(self, path: str, entry: str) -> None:
        # A big folder takes a moment to count, so it happens off the UI. The
        # count gives up as soon as a newer path or closing the screen cancels
        # this worker; a thread left walking ~ would hold up quitting the dash.
        worker = get_current_worker()
        try:
            ok, text = preview(path, entry, stop=lambda: worker.is_cancelled)
        except ScanStopped:
            return
        except OSError as exc:
            ok, text = False, str(exc)
        if worker.is_cancelled:
            return
        markup = escape(text) if ok else f"[$warning]{escape(text)}[/]"
        self.app.call_from_thread(self.apply_preview, path, entry, markup)

    def apply_preview(self, path: str, entry: str, markup: str) -> None:
        # A slow count for an older path mustn't land over a newer one.
        f = self.fields()
        if (f["path"], f["entry"]) == (path, entry):
            self.query_one("#job-preview", Static).update(markup)

    def action_browse(self, kind: str) -> None:
        self.say("waiting for the file picker…")
        self.browse(kind)

    @work(exclusive=True, thread=True, group="browse")
    def browse(self, kind: str) -> None:
        # The dialog is another program, so it is waited on off the UI. It is
        # closed when this worker is cancelled, the same as the preview count.
        worker = get_current_worker()
        try:
            path = picker.pick(kind, stop=lambda: worker.is_cancelled)
        except picker.PickerUnavailable as exc:
            if not worker.is_cancelled:
                self.app.call_from_thread(self.say, str(exc), True)
            return
        if not worker.is_cancelled:
            self.app.call_from_thread(self.take_pick, path)

    def take_pick(self, path: str | None) -> None:
        self.say("")
        if path is None:
            return
        box = self.query_one("#job-path", Input)
        box.value = path
        box.cursor_position = len(path)
        box.focus()

    @on(Input.Submitted)
    def on_submit(self) -> None:
        f = self.fields()
        if not f["path"]:
            # Path("") is ".", which would send whatever folder relay dash runs in.
            self.say("pick a folder or a script first", error=True)
            return
        try:
            args = shlex.split(f["args"])
        except ValueError as exc:
            self.say(f"can't parse the arguments: {exc}", error=True)
            return
        timeout = None
        if f["timeout"]:
            try:
                timeout = submit_cmd.parse_job_timeout(f["timeout"])
            except argparse.ArgumentTypeError as exc:
                self.say(str(exc).replace("--timeout", "time limit"), error=True)
                return
        try:
            resources = self.requires(f)
            # send passes the OS on its own, as relay submit --os does.
            resources.pop("os", None)
        except ValueError as exc:
            self.say(str(exc), error=True)
            return
        # Retries ride along with the sizes in requires, like --retries.
        if f["retries"] in ("1", "2"):
            resources["retries"] = int(f["retries"])
        path = expand(f["path"])
        is_file = path.is_file()
        self.say("packing…")
        # Remember the pick for next time, even if the send fails.
        self.app.last_job = f
        self.send(
            f,
            str(path) if not is_file else None,
            str(path) if is_file else None,
            f["entry"] or None,
            args,
            timeout,
            resources,
        )

    @work(exclusive=True, thread=True, group="send")
    def send(
        self,
        fields: dict,
        dir_arg: str | None,
        file_arg: str | None,
        entry: str | None,
        args: list[str],
        timeout: int | None,
        resources: dict | None = None,
    ) -> None:
        app = self.app
        # Check the files against this scheduler's own limit, like the CLI.
        limit = submit_cmd.fetch_limit(app.scheduler)
        try:
            bundle, entry = submit_cmd.make_bundle(dir_arg, file_arg, entry, limit)
        except (submit_cmd.BundleError, OSError) as exc:
            # The CLI's words name its flags; here they're fields.
            msg = str(exc).replace("--entry", "an entry").replace("--dir", "a folder")
            app.call_from_thread(self.say, msg, True)
            return
        app.call_from_thread(self.say, f"sending {human_bytes(len(bundle))}…")
        prof = app.prof
        try:
            job = submit_cmd.submit(
                app.scheduler,
                args,
                prof["pool_token"],
                prof.get("name", ""),
                os=None if fields["target"] == "any" else fields["target"],
                timeout_seconds=timeout,
                bundle=bundle,
                entry=entry,
                resources=resources or None,
            )
        except httpx.HTTPStatusError as exc:
            # The scheduler says what was wrong with the files.
            text = exc.response.text.strip() or str(exc.response.status_code)
            app.call_from_thread(self.say, f"submit failed: {text}", True)
            return
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            app.call_from_thread(self.say, f"submit failed: {exc}", True)
            return
        app.call_from_thread(self.dismiss, {"job": job, "fields": fields})

    def action_cancel(self) -> None:
        self.dismiss(None)
