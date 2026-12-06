# Contribute a machine

You need the scheduler's address and a pool token from your pool admin. Contributing needs nothing but the agent binary.

Release assets are named `relay-agent-<os>-<arch>.tar.gz` (`.exe` on Windows), where `<os>-<arch>` is one of `linux-amd64`, `darwin-arm64`, `darwin-amd64`, `windows-amd64`. The examples below use `linux-amd64`; swap in yours.

The pool token can be provided with the `--pool-token` flag or through the
`RELAY_POOL_TOKEN` environment variable. If both are provided, `--pool-token`
takes precedence.

Your machine earns 1 credit for every minute it's online. The credits go to
the name given with `--owner` or `RELAY_OWNER`, or your username if neither is
set. Run `relay credits` to see the balances in your pool. They are paid in
10-minute blocks while the machine is online, and the rest once the scheduler
sees it go offline, about 30 seconds after its last heartbeat, so `relay
credits` right after `relay contribute stop` doesn't show them yet.

## With the CLI

If you have the `relay` CLI (see [SUBMIT.md](SUBMIT.md)), it downloads the right agent for your machine:

```sh
relay install --agent-only
```

It goes into `relay/bin` under your config folder and puts that folder on your PATH. `relay update` moves it to the latest release later and restarts the agent if it is running. Then log in once with the address and token from your admin, and start contributing:

```sh
relay login --scheduler http://<scheduler address>:8080 --pool-token <pool token> --name <your name>
relay contribute
```

`relay contribute` runs an agent in the background for the current saved
pool, using its token, scheduler, and your saved name. The terminal is free
again while the agent keeps running. Use `relay pools` to list saved logins or
`relay use <pool name or ID>` to change the current pool.

Each pool has its own agent process. Starting a second pool does not stop
the first, and starting the same pool twice reports that it is already
contributing. To choose a saved pool without changing your current login:

```sh
relay contribute --pool <pool name or ID>
```

If an agent exits during its first ten seconds, the command reports the last
line of its log. The scheduler can still refuse contributions to two pools on
the same scheduler; the CLI displays that error rather than overriding the
scheduler's restriction.

### Inspect and stop agents

```sh
relay contribute status                   # all running pools, PIDs, and schedulers
relay contribute stop                     # stop only the current pool's agent
relay contribute stop --pool <pool name>  # stop only the named pool's agent
relay contribute stop --all               # stop all locally tracked agents
relay contribute stop --drain             # finish the running job first (works with --pool and --all)
```

With `--drain`, the agent stops taking new work, finishes and reports its
running job, then stops. The machine stays in the pool, offline, the same as a
plain stop. Press Ctrl+C twice to stop right away instead, which ends the job.

Stopping an agent returns its current job to the queue once the scheduler sees
the machine go offline, about 30 seconds later. Until then it still counts as
online and can be given a new job, which goes back to the queue the same way.
`status` also lists agents whose saved login was removed after they started,
and `stop --all` can stop those processes. A manually launched agent is not managed by these
commands; stop it with Ctrl+C in its own terminal.

In `relay dash`, the `a` key starts or stops only the pool currently shown
in the dashboard. Switching pools leaves other agents running. The top bar
shows `this machine: contributing` for one active current pool, or
`this machine: contributing to 2 pools` when two are running. It also indicates
when another pool is running but the selected pool is not.

Each CLI-managed agent writes separate tracking files in the Relay config
folder (`~/.config/relay` on Linux, `~/Library/Application Support/relay` on
macOS, `%AppData%\relay` on Windows):

| File | Purpose |
| --- | --- |
| `relay-agent.<pool-id>.pid` | Process ID used for status and stopping |
| `relay-agent.<pool-id>.state.json` | Pool and scheduler metadata |
| `relay-agent.<pool-id>.log` | Agent output and startup errors |

An agent started by an older CLI using `relay-agent.pid` is still recognized
until it stops, so upgrading does not silently orphan a running process.

To run the agent directly without the CLI, use the commands below.

## Linux and macOS

```sh
curl -L https://github.com/cachebag/relay/releases/latest/download/relay-agent-linux-amd64.tar.gz | tar xz
./relay-agent --scheduler http://<scheduler address>:8080 --pool-token <pool token>
```

Alternatively, set the pool token as an environment variable:

```sh
export RELAY_POOL_TOKEN="<pool token>"
./relay-agent --scheduler http://<scheduler address>:8080
```

> [!NOTE]
> If you download the binary with a browser instead of `curl`, macOS will refuse to run it
> until you right-click → Open once.

## Windows

From PowerShell:

```powershell
curl.exe -LO https://github.com/cachebag/relay/releases/latest/download/relay-agent-windows-amd64.exe
.\relay-agent-windows-amd64.exe --scheduler http://<scheduler address>:8080 --pool-token <pool token>
```

Alternatively, set the pool token as an environment variable:

```powershell
$env:RELAY_POOL_TOKEN="<pool token>"
.\relay-agent-windows-amd64.exe --scheduler http://<scheduler address>:8080
```

> Use `curl.exe`, not `curl`: in Windows PowerShell, `curl` is an alias for a different command.

> [!NOTE]
> `relay submit -- cmd /c …` reaches the node as `cmd C:/ …`, because Git Bash turns `/c` into a path before `relay` runs. Submit those jobs from PowerShell, or double the slash (`//c`). See [SUBMIT.md](SUBMIT.md#run-a-job).

## Where jobs run

Each job runs in its own empty folder under your user cache directory (`~/.cache` on Linux, `~/Library/Caches` on macOS, `%LocalAppData%` on Windows). A manually started agent uses `relay/jobs/<job id>`; `relay contribute` uses `relay/agents/<pool id>/jobs/<job id>` so different pools cannot remove each other's work. The machine's `relay/node-id` remains shared. `HOME` and the temp folder point inside the job folder, which is deleted once the result is reported. Any folders left by a crash are cleaned up when that pool's agent next starts. Jobs still run as your user, so this keeps their files tidy but doesn't stop a job reading yours.

A job submitted with `relay submit --dir` or `--file` has its files unpacked into that folder first, and whatever it writes to `out/` there (up to the job's output limit, 50 MB packed unless the submitter or the scheduler owner picked another) is sent back to the scheduler with the result for the submitter to fetch.

On Linux with bubblewrap installed (`apt install bubblewrap`, `pacman -S bubblewrap`), the agent runs every job inside a sandbox. The job sees `/usr` and `/etc` read-only, its own folder, a fresh `/tmp`, a minimal `/dev` and its own `/proc`, and nothing else: not your home folder, not the agent's files, not another job's folder, and no network. The agent says which it is when it starts, and logs `no bubblewrap found, jobs will run without a sandbox` when there is none. A job that needs the network, for example one that installs a package, fails in the sandbox; run `relay contribute --no-sandbox` for a pool that runs such jobs (`relay update` keeps that choice). macOS and Windows have no sandbox, and jobs there run as your own user.

To look at what a job left behind, start the agent with `--keep-workdir`. It keeps every job's folder and logs where it is.

## Scheduler address

`relay-agent` finds the scheduler the same way the CLI does: the `--scheduler` flag
if you pass it, otherwise the `RELAY_SCHEDULER` environment variable, otherwise
`http://localhost:8080`. Setting the variable once saves typing `--scheduler` every time:

```sh
export RELAY_SCHEDULER="http://<scheduler address>:8080"    # Linux and macOS
```

```powershell
$env:RELAY_SCHEDULER="http://<scheduler address>:8080"     # Windows PowerShell
```

## Leave a pool

Stop the agent first (Ctrl-C), then run `leave` with the same scheduler and token:

```sh
./relay-agent leave --scheduler http://<scheduler address>:8080 --pool-token <pool token>
```

The machine disappears from `relay nodes` right away, any job it was running goes to another machine, and the agent deletes the files it kept on this machine. If the agent is still running, its next heartbeat joins the pool again.

To let the running agent finish its current job first, leave it running and add `--drain`: it stops taking new work, reports the job's result, then leaves the pool and exits. Press Ctrl+C twice to leave right away instead, which puts the job back in the queue.

## Uninstall the agent

`uninstall` removes everything the agent put on this machine. Give it the scheduler and token to leave the pool at the same time:

```sh
./relay-agent uninstall --scheduler http://<scheduler address>:8080 --pool-token <pool token>
```

It stops the agents `relay contribute` started (on Linux), then deletes the agent's cache folder (`~/.cache/relay` on Linux, `~/Library/Caches/relay` on macOS, `%LocalAppData%\relay` on Windows), the per-job temp folders (`relay-jobs` in the system temp folder), the `relay-agent.*` files next to the `relay` login, and any `relay-agent` service entry. It lists each thing it removed, and finally prints where the agent file itself is so you can delete it. The `relay` command's login and the scheduler's files are left alone. On macOS and Windows, run `relay contribute stop --all` first.
