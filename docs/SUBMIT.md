# Install the CLI and run a job

The `relay` CLI needs [uv](https://docs.astral.sh/uv/getting-started/installation/).

## Install

```sh
uv tool install "git+https://github.com/cachebag/relay#subdirectory=cli"
```

After install, `relay` works from any directory. `relay install` then downloads `relayd` and `relay-agent` for this machine if you need them (`--agent-only` for just the agent, `--version v0.2.5` to pin one), and `relay update` moves them to the latest release. Update or remove the CLI itself with:

```sh
uv tool upgrade relay
uv tool uninstall relay
```

## Scheduler address

`relay` finds the scheduler the same way the agent does: the `--scheduler` flag
if you pass it, otherwise the `RELAY_SCHEDULER` environment variable, otherwise
`http://localhost:8080`. Once you log in, the saved login is used too, so you
usually only pass `--scheduler` once.

```sh
export RELAY_SCHEDULER="http://<scheduler address>:8080"    # Linux and macOS
```

```powershell
$env:RELAY_SCHEDULER="http://<scheduler address>:8080"     # Windows PowerShell
```

## Log in

Log in using the pool token from your admin:

```sh
relay login --scheduler http://<scheduler>:8080 --pool-token <pool-token> --name <your-name>
```

Every command after that works on the pool you are logged in to. `relay whoami` shows the saved login and `relay logout` forgets it.

You can be logged in to more than one pool. `relay login` with another pool's token adds it, `relay pools` lists them, and `relay use <name>` switches. `relay logout` drops the current pool and moves you to the next one. In the dashboard, `p` does the same.

## Run a job

Submit a job and wait for it to finish:

```sh
relay submit --wait -- uname -n
```

The CLI checks the job's status once per second, prints each status change, then displays the job's output and exits with the job's exit code.

To stop waiting after a certain number of seconds, use `--wait-timeout`:

```sh
relay submit --wait --wait-timeout 30 -- uname -n
```

If the timeout expires, the CLI exits with code `124`. Pressing Ctrl+C while waiting exits with code `130`. In both cases, the submitted job continues running and can be checked later.

`relay status <job id>` checks a job later. A queued job shows how many queued jobs are ahead of it, as `queued (2 queued ahead)`; running jobs don't count. A finished job shows its exit code:

```text
40ca4109f082  failed    node=node-1  attempts=1  exit=7  limit=1h  ran 0s  sh -c exit 7
```

> [!NOTE]
> From **Git Bash** on Windows, Git Bash rewrites a single-slash argument after `--` into a Windows path before `relay` even starts, so `relay submit --wait -- cmd /c echo hello` submits `cmd C:/ echo hello` and the job "succeeds" with no output. Either double the slash, exempt that one command from the rewrite, or run `relay` from a shell that passes arguments unchanged:
>
> ```sh
> relay submit --wait -- cmd //c echo hello                          # Git Bash
> MSYS2_ARG_CONV_EXCL='*' relay submit --wait -- cmd /c echo hello   # Git Bash
> ```
>
> ```powershell
> relay submit --wait -- cmd /c echo hello                           # PowerShell or cmd.exe
> ```

### Job execution timeouts

Jobs have a one-hour execution limit by default, up to a maximum of 24 hours.
Set a different limit with `--timeout`:

```sh
relay submit --timeout 10m -- uname -n
```

Jobs that exceed their limit are killed and marked `failed`. The timeout
message (for example, `relay: job timed out after 10m`) appears in `relay logs`.

## Send files with a job

A job can carry its own files, so the machine that runs it doesn't need anything installed up front except the interpreter. Put what the job needs in a folder with a `run.sh` (Linux and macOS) or `run.ps1` or `run.cmd` (Windows) at the top, and submit the folder:

```text
crunch/
  run.sh
  crunch.py
  data.csv
```

```sh
# run.sh
python3 crunch.py data.csv "$@"
```

```python
# crunch.py: add up the numbers in a CSV, scaled by the first argument
import csv, os, sys

rows = list(csv.reader(open(sys.argv[1])))
total = sum(int(x) for row in rows for x in row) * int(sys.argv[2])
os.makedirs("out", exist_ok=True)
with open("out/result.csv", "w") as f:
    f.write(f"total,{total}\n")
print("wrote out/result.csv")
```

```sh
relay submit --wait --dir ./crunch -- 10
```

The folder is packed, sent with the job, and unpacked into the job's own empty folder on the node. `run.sh` runs there with the arguments after `--`. Anything the job writes to `out/` comes back with the result: `relay status` and the dashboard list the files, and `relay fetch` downloads them. Folders are capped at 50 MB packed unless the scheduler owner picked another limit with `relay scheduler start --max-files 200MB`, and `.git`, `__pycache__`, `.venv` and `node_modules` are left out.

Once the job has finished, get its files with the job id:

```sh
relay fetch 40ca4109f082
```

They land in `relay-out/<job id>/` in the current folder, or in the folder named with `--to`. Files that are already there are left alone unless you add `--force`. In the dashboard, open the job with enter and press `f`. Once the files are there, `o` opens that folder in Finder, File Explorer or the desktop's file manager on Linux.

For one script, `--file` sends just that file and runs it:

```sh
relay submit --wait --file crunch.py -- data.csv 10
```

To run something other than `run.*`, name it with `--entry`:

```sh
relay submit --dir ./crunch --entry crunch.py -- data.csv 10
```

The node picks the interpreter from the file's extension: `.sh` with `sh`, `.py` with `python3` (`python` on Windows), `.ps1` with PowerShell, `.cmd` with `cmd`, and anything else is run as a program. Add `--os linux` if the job only works on one operating system.

In `relay dash`, `j` does the same without the flags: type the folder or script, and it shows how many files will go and what will run before you send it. As you type, the rest of a matching folder or file name appears in grey and tab accepts it. `ctrl+o` opens the desktop's own file dialog to pick a folder (Finder, File Explorer, or zenity or kdialog on Linux) and `ctrl+f` does the same for a script. The dialog opens on the machine's own screen, so over SSH or Remote Desktop the dash says to type the path instead. Arguments, entry, OS, time limit, retries (**if it fails**: no retries, 1 retry or 2 retries) and the machine size (cpu cores, memory, free disk and max out/, which take the same ranges as the flags below) are fields on the same screen, and it remembers them for the next job. The **arguments** field is split like a shell command line but never handed to a shell, so Git Bash's rewrite doesn't apply: `cmd /c echo hello` is sent as `cmd`, `/c`, `echo`, `hello`. Quotes group words and a backslash escapes the next character, so put Windows paths in that field with forward slashes (`C:/data/in.csv`) or inside single quotes.

Linux nodes with the sandbox show a job only `/usr`, `/etc`, `/tmp`, `/dev`, `/proc` and its own folder, with no network. Anything the job runs has to be installed under `/usr` on the node or sent with the job in `--dir` or `--file`; programs in `/opt` or a home folder aren't there. See [CONTRIBUTE.md](CONTRIBUTE.md#where-jobs-run).

## Pick the machine size

Tell the scheduler how big a machine the job needs, as a range. Each one is `MIN`, `MIN-MAX`, `MIN-` (at least) or `-MAX` (at most):

```sh
relay submit --cpus 4-8 --mem 8G --disk 20G --dir ./crunch -- 10
```

- `--cpus` is CPU cores.
- `--mem` is RAM, such as `8G` or `512M`. A plain number is GB.
- `--disk` is free disk space on the node. A plain number is GB.

The job goes to an online machine inside every range, and when there's a choice, the smallest one, so big machines stay free for jobs that need them. If no online machine fits, the job waits in the queue until one does. On a Linux node with the sandbox, cores and memory mean what one job gets there, which is half the machine unless its owner changed it, so `--cpus 8` needs a 16-core machine with the default cap.

Add `--gpu` for a job that needs a graphics card. It only goes to a machine with something in the GPU column of `relay nodes`, which agents fill in for NVIDIA cards (through `nvidia-smi`) and Apple silicon. On Linux the sandbox doesn't pass the card through yet, so a GPU job there needs a node contributing with `--no-sandbox`.

`--node` runs the job on one machine, by hostname or ID, without that machine's owner having to approve it:

```
relay submit --node rig --gpu --dir ./train
```

The pick is on top of what the job needs, not instead of it: the machine still has to meet `--os`, `--cpus`, `--mem`, `--disk` and `--gpu`, and `relay submit` refuses the job with the reason when it can't. A picked machine that is busy or offline makes the job wait for it rather than run somewhere else. The dashboard's new-job screen has the same two picks, and lists every machine with what one job gets on it and whether it meets what you asked for.

If nothing in the pool could ever run the job, even counting machines that are offline, `relay submit` warns right away, like `relay: warning: no machine gives a job 16 cores (most: 8 cores on desk); the job waits in the queue until a machine that fits joins`. While a job waits because no online machine fits, `relay status` says why on a second line:

```text
40ca4109f082  queued (0 queued ahead) node=-  attempts=0  limit=1h  crunch
  waiting: no online machine gives a job 8 GB of memory (most: 4 GB of memory on akrm-laptop)
```

To see what will fit before you submit, `relay nodes` and the dashboard's nodes table have a **PER JOB** column, the cores and memory one job gets on that machine (`4c 8GB`), and **DISK**, its free space. CPU and MEM are still the whole machine.

`--max-output 100MB` caps how much `out/` the job may send back. It can only be smaller than the scheduler's limit; a bigger `out/` is left on the node, and the job's stderr says why.

## Retry a job that fails

By default a job that fails or runs out of time is marked `failed` right away. `--retries 1` or `--retries 2` runs it again, on a different machine when another one fits, so a machine that's the problem doesn't fail it twice:

```sh
relay submit --retries 2 --dir ./crunch -- 10
```

A job is placed at most 3 times in all, counting machines that went offline mid-job. `relay status` shows the attempt it's on. In `relay dash`, pick it under **if it fails** on the new-job screen.

## Change the file size limit

Whoever runs the scheduler picks the most a job's files, or its `out/`, may be packed:

```sh
relay scheduler start --max-files 200MB
```

It's remembered, so a later `relay scheduler start` or `relay update` keeps it. Give `--max-files` again to change it; to change it on a scheduler installed with `--service`, run `relay scheduler stop --service` first, then `relay scheduler start --service --max-files 200MB`.

## See what's in the pool

```sh
relay nodes       # machines and whether they're online
relay jobs        # every job, who submitted it, how long it ran
relay credits     # credit balances in your pool
relay dash        # live dashboard
```
