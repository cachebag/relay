# Changelog

All notable changes to relay are recorded here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Each entry links the pull request that made the change. Changes that landed
without a pull request link their commit instead.

## [Unreleased]

## [0.4.0] - 2026-12-06

### Added

- **Jobs can ask for a GPU and pick their machine.** `relay submit --gpu`
  sends a job only to a node with a graphics card, which agents now report
  as `gpu` for NVIDIA cards and Apple silicon and `relay nodes` shows in a
  GPU column. `relay submit --node HOST_OR_ID` runs it on one machine with
  no approval from its owner. The pick is on top of the job's needs: the
  machine still has to meet `--os`, `--cpus`, `--mem`, `--disk` and
  `--gpu`, the submit is refused with the reason when it can't, and the job
  waits for that machine instead of running elsewhere. The dashboard's
  new-job screen has both picks and lists every machine with what one job
  gets on it and whether it meets what was asked for.
  ([#230](https://github.com/cachebag/relay/pull/230))
- **Jobs pick the machine size they need.** `relay submit --cpus 4-8
  --mem 8G --disk 20G`, or the new fields on the dashboard's new-job
  screen, send the job only to an online node inside every range, and to
  the smallest one that fits, so big machines stay free. A job nothing
  fits waits in the queue. Agents now report free disk as `disk_bytes`
  and, with the sandbox, what one job gets as `job_cpus` and
  `job_mem_bytes`, so a job asking for 8 cores doesn't land on a machine
  that caps it at 4. ([#228](https://github.com/cachebag/relay/pull/228))
- **The file size limit can be changed.** `relay scheduler start
  --max-files 200MB` (relayd `--max-files-mb`) replaces the 50 MB cap on
  job files and `out/`, and is remembered for later starts and `relay
  update`. `GET /limits` tells the CLI and the dashboard the limit before
  they upload. `relay submit --max-output 100MB` picks a smaller cap for
  one job's `out/`. ([#228](https://github.com/cachebag/relay/pull/228))
- **A waiting job says why.** A queued job that no online machine fits
  gets `waiting` from `GET /jobs/{id}`, such as "no online machine gives a
  job 8 GB of memory (most: 4 GB of memory on akrm-laptop)", shown by
  `relay status` and the dashboard's job view.
  ([#228](https://github.com/cachebag/relay/pull/228))
- **`relay submit` warns when nothing could ever run the job.** When no
  machine in the pool, online or offline, fits, `POST /jobs` returns a
  `warning` that the CLI and the dashboard show. The job still queues.
  ([#228](https://github.com/cachebag/relay/pull/228))
- **`relay nodes` and the dashboard show PER JOB and DISK.** The cores and
  memory one job gets after the sandbox cap, and free disk, which is what
  `--cpus`, `--mem` and `--disk` are matched against.
  ([#228](https://github.com/cachebag/relay/pull/228))
- **Jobs can retry on another machine.** `relay submit --retries 1` or `2`,
  or **if it fails** on the dashboard's new-job screen, runs a job that
  fails or times out again, on a machine it hasn't failed on when one
  fits. A job lost to a machine going offline also avoids that machine
  next time. Only the attempt that finishes a job is billed.
  ([#228](https://github.com/cachebag/relay/pull/228))
- **`relay-agent leave --drain`.** Run it while the agent is still running:
  the agent stops taking new work, finishes its current job and reports the
  result, then leaves the pool and exits. With no job running it leaves at
  once. Pressing Ctrl+C twice leaves right away and puts the job back in the
  queue without using an attempt. The 0.2.0 entry for `relay-agent leave`
  listed `--drain` before it existed.
  ([#229](https://github.com/cachebag/relay/pull/229))
- **`relay contribute stop --drain`.** Each agent finishes and reports its
  running job before it stops, and stays in the pool like a plain stop.
  Works with `--pool` and `--all`; Ctrl+C twice stops right away.
  ([#229](https://github.com/cachebag/relay/pull/229))

## [0.3.5] - 2026-11-29

### Added

- **`relay pool delete <name-or-id>`** deletes a pool that has no machines
  and no unfinished jobs, so an unused pool no longer means deleting
  `relay.db`. It needs the server admin token and calls the new
  `DELETE /pools/{id}`, which answers `409` for a pool that isn't empty.
  ([#202](https://github.com/cachebag/relay/issues/202))
- **`relay-agent uninstall`** removes everything the agent put on the
  machine (FR-29), optionally leaving the pool first, and lists what it
  removed. ([#196](https://github.com/cachebag/relay/issues/196))
- **Sandboxed jobs are capped in CPU and memory.** Each job gets half the
  node's CPUs and half its memory by default, set with `--job-cpus` and
  `--job-memory-mb` (`-1` turns a cap off). Memory is a systemd user scope
  where that works and `prlimit` otherwise, and CPUs are pinned with
  `taskset`. The agent logs which caps are on when it starts.
  ([#195](https://github.com/cachebag/relay/issues/195))
- **An MIT license.**

### Fixed

- **`relay-agent leave` removes this machine's node.** It built a new
  random node ID instead of using the saved one, so the scheduler had no
  such node, the 404 was read as success, and the machine stayed in
  `relay nodes` after "left the pool". It now uses the saved ID, and a
  node the scheduler doesn't have is reported and exits 1.
  ([#194](https://github.com/cachebag/relay/issues/194))
- **The scheduler no longer slows down as finished jobs pile up.** The
  scheduler and agents loaded every stored job, output included, on every
  tick. They now read only active jobs, the dashboard reads its own pool
  without output, and the job tables are indexed.
  ([#193](https://github.com/cachebag/relay/issues/193))
- **`relay status` on an unknown job prints a message, not a traceback.**
  ([#199](https://github.com/cachebag/relay/issues/199))
- **`relay-agent` exits 0 after an admin removes it from the pool.** The
  removal is intentional, but the agent exited 1 like an error. A rejected
  token still exits 1.
- **`relay login` without a join token says a token is required.** It sent
  an empty bearer header and failed with `Illegal header value b'Bearer '`.
- **Every command explains a rotated join token.** After a rotation only
  `relay nodes` said the token was rotated and how to get a new invite.
  `relay jobs`, `credits`, `status`, `logs` and `fetch` printed a traceback
  on the 403, and `relay submit` and `relay-agent leave` were only told the
  token was invalid. Job submit, leave and credits now use the same token
  check as the other endpoints, and the CLI reports a rejected join token
  the same way for every command.
- **`relay scheduler start` finds the server admin token again after a
  stop and start.** `relayd` prints the token only on a database's first
  start, so once it was gone from the relay config no later start could
  see it and `relay pool create` had no token. When none is saved, `start`,
  including `--service`, now reads the last token from `relayd.log`, and
  if the log doesn't have one either it says to run
  `relayd --new-admin-token`. A saved token is never replaced.
  ([#203](https://github.com/cachebag/relay/issues/203))
- **Jobs submitted in the same second keep their order.** The database
  stores `created_at` in whole seconds and broke ties by the random job ID,
  so a submitter's second job could run before their first. Ties now go to
  the job submitted first, including after relayd restarts, and a queued
  job's `position` follows the same order.
- **relayd logs every node that goes offline.** It only noticed a node going
  offline when the node held a job, so an idle node dropped out of the pool
  without a line in `relayd.log`. Each node now logs `node <id> offline`
  once when it drops out.
- **`relayd.log` starts over when `relay.db` is gone.** The same log was opened
  for appending for each database, so deleting a database left an old server admin
  token at the top of `relayd.log`, above the new one and easy to mistake for it.
  `relay scheduler start`, including `--service`, now keeps the old log
  beside the new one as `relayd-<when>.log` and starts `relayd.log` empty,
  so the log in place holds only the token that works. The position the
  startup service reads its token from also moves with the log.
  ([#200](https://github.com/cachebag/relay/issues/200))
- **`relay contribute stop` stops the agent on Windows from any terminal.**
  It sent only Ctrl+Break, which Windows delivers just to processes on the
  same console, so stopping an agent started from another terminal failed
  with `[WinError 87] The parameter is incorrect` and left it running. It
  now falls back to ending the process when Ctrl+Break can't be delivered.
- **A sandboxed job can no longer write outside its folder and `/tmp`.**
  The folders bubblewrap made on the way to the job's folder, such as
  `/home/<user>`, were writable, so `echo x > /home/<user>/file` exited 0
  even though nothing reached the host. The sandbox root is now read-only,
  so such writes fail.
- **`tools/resetdb` deletes the database `relay scheduler start` uses.**
  `-db` defaulted to `relay.db` in the current directory, but the scheduler
  the CLI starts keeps its database in the config folder, so running the
  documented reset from the repo root deleted nothing. `-db` now defaults to
  `relay.db` in the config folder.
- **`relay status` shows a finished job's exit code.** A failed job printed
  `attempts=1` and its command but not the code it exited with; it now
  prints `exit=<code>` too, from a new `exit_code` field in
  `GET /jobs/{id}` for finished jobs. A queued job's count reads `N queued ahead`,
  since it never counted running jobs.
- **`relay nodes` has an `OWNER` column.** The scheduler sends each node's
  owner and the dashboard shows it, but `relay nodes` left it out. It now
  shows it after the node ID, with `-` for a node nobody earns credits from.
- **`relay node remove` no longer claims jobs went back to the queue.** It
  said the machine's unfinished jobs were requeued even when it had none.
  The scheduler doesn't say how many there were, so `relay node remove` and
  the dashboard now say any unfinished jobs it had went back.
- **`relay pool create` works against an older scheduler.** A scheduler from
  before pool admin tokens sends none, and `relay pool create` crashed with
  `KeyError: 'admin_token'` after printing the join token. It now prints the
  rest of the invite and notes that no pool admin token came back.
- **`relay pool rotate-token` says which pool it rotates.** Without `--pool`
  it used the saved login's pool without saying so, and a stale login failed
  with a bare `404 pool not found`. It now names the pool it rotated, and a
  404 says the saved login's pool isn't on that scheduler and to pass
  `--pool` or switch with `relay use`.
- **Prompts read piped stdin.** `relay login`, `relay scheduler start
  --public` and the pool name confirmations used `getpass` and `input`,
  so a token piped in on Windows was never read and the command hung, and
  an empty stdin ended in a traceback. Without a terminal they now read one
  line from stdin, and exit with a message when there is nothing to read.
- `relay-agent` refuses a word it doesn't know instead of ignoring it and
  starting the agent, so `relay-agent uninstall` on an older habit no
  longer contributes the machine. ([#196](https://github.com/cachebag/relay/issues/196))

## [0.3.4] - 2026-11-18

### Added

- **Linux nodes run jobs in a bubblewrap sandbox.** When `bwrap` is
  installed and able to start, every job runs inside it: `/usr` and `/etc`
  read-only, the job's own folder read-write, and no home folder, agent
  files, other jobs' folders or network. Without bubblewrap the agent logs
  one line and runs jobs as before, and `relay contribute --no-sandbox`
  turns it off for pools whose jobs need the network. Nodes report `sandbox` in
  their heartbeat and in `GET /nodes`.
  ([#189](https://github.com/cachebag/relay/pull/189))
- **`o` on a job in the dash opens its fetched files.** After `f` fetches a
  job's output, `o` opens that folder in Finder, File Explorer or the
  desktop's file manager on Linux. Over SSH or Remote Desktop it says where
  the folder is instead.
  ([#187](https://github.com/cachebag/relay/pull/187))
- **The dash's jobs table shows who submitted each job**, in a SUBMITTER
  column.
  ([#187](https://github.com/cachebag/relay/pull/187))
- **The dash's nodes table shows who owns each machine**, in an OWNER
  column, since a hostname often doesn't say whose it is.
  ([#188](https://github.com/cachebag/relay/pull/188))
- **The dash's theme picker is back.** `ctrl+p` opens the command palette,
  and "Change theme" lists the built-in themes. The pick is remembered, and
  node and job states are drawn in the theme's colours.
  ([#187](https://github.com/cachebag/relay/pull/187))

### Changed

- **Picking a folder on Windows opens File Explorer's own dialog** instead
  of the old tree view.
  ([#187](https://github.com/cachebag/relay/pull/187))
- **The job screen lists its keys on one line.** Fetch and open sit beside
  refresh and close at the bottom, and only show when they apply.
  ([#187](https://github.com/cachebag/relay/pull/187))
- **`r` in the dash is in the footer and says "refreshed".** It already
  refetched, but nothing on screen showed it.
  ([#187](https://github.com/cachebag/relay/pull/187))

### Fixed

- **The dash no longer keeps losing a public pool.** Every
  request it made opened a new TLS connection, about one a second, and
  Tailscale Funnel drops new connections that arrive that fast, so the dash
  showed `SSL: UNEXPECTED_EOF_WHILE_READING` on and off. It now keeps one
  connection open and sends everything over it.
  ([#186](https://github.com/cachebag/relay/pull/186))

## [0.3.3] - 2026-11-15

### Added

- **`relay update` moves relayd and relay-agent to the latest release.**
  It downloads the new binaries first, then stops relayd, copies `relay.db`
  to `backups/relay-before-<version>.db`, swaps the binary and starts relayd
  again with the same port and public address, or through the startup
  service if it runs as one. Agents started with `relay contribute` are
  restarted on the new binary. If the new relayd does not answer, the old
  binary and the database copy are put back and the old relayd is started
  again. `--check` only says what would change and `--version` picks a
  release. It also says when the CLI itself is behind.
  ([#183](https://github.com/cachebag/relay/pull/183))
- **The dash's new job screen opens the desktop's file picker.** `ctrl+o`
  picks a folder and `ctrl+f` picks a script, in Finder on macOS, File
  Explorer on Windows, and zenity or kdialog on Linux. The pick lands in
  the path field. The dialog opens on the machine's own screen, so the
  dash refuses to open it over SSH, in a Remote Desktop session, or on
  Linux with no desktop session, and says to type the path. Inside tmux it
  goes by how the attached client connected.
  ([#182](https://github.com/cachebag/relay/pull/182))
- **`relay scheduler backup` and `restore` move the server in one file.**
  `backup` copies `relay.db` through relayd with SQLite's online backup, so
  it works while relayd is running, and writes `relay-<date>.db` in the
  current folder or the file given with `--to`. `restore <file>` refuses
  while relayd is running, checks that the file is a relay database, and
  replaces `relay.db` in the config folder. The pools, join tokens, nodes,
  jobs and credits come over, and the same server admin token keeps
  working. Job files are kept outside the database and are not in the
  backup. `POST /admin/backup` is the endpoint behind it and needs the
  server admin token. `docs/ADMIN.md` covers moving the scheduler to
  another machine.
  ([#176](https://github.com/cachebag/relay/pull/176))
- **The highest credit balance goes first when jobs are waiting.** Queued
  jobs in a pool are ordered by their submitter's balance, highest first.
  Equal balances stay oldest first, and a submitter with no credit history
  counts as 0. `GET /jobs/{id}` returns a `position` for a queued job and
  `relay status` shows it as `queued (2 ahead)`. relayd logs the order of
  a pool each tick while more than one submitter is waiting.
  ([#178](https://github.com/cachebag/relay/pull/178))
- **`go run ./tools/reset` wipes this machine's relay state.** A dev-only
  tool, next to `resetdb`. It stops relayd and every agent the CLI started,
  deletes the pools, logins, tokens, logs and job folders, and gives the
  machine a new node ID. It keeps `bin/`, `tsnet/` and the Tailscale key so
  the public address stays the same; `-tailscale` forgets those too and
  `-y` skips the prompt. It does not stop a relayd installed with
  `--service`.
  ([#177](https://github.com/cachebag/relay/pull/177))

### Changed

- **`relay scheduler start` records the flags it started relayd with.**
  They go in `relayd.argv.json` in the config folder, which `relay update`
  reads to start relayd the same way. For a relayd started by an older CLI
  it works them out from the saved address and the log.
  ([#183](https://github.com/cachebag/relay/pull/183))
- **A job waits in the queue until a node is free.** The scheduler used to
  place a waiting job behind the one already running on the least busy
  node. It now leaves the job queued until a node that fits it is idle, so
  the credit order holds up to the moment a job starts.
  ([#178](https://github.com/cachebag/relay/pull/178))

### Fixed

- **Typing `~?` as the job path no longer crashes the dash.** In the new
  job screen, `~` followed by anything but a slash names another user's
  home folder, and looking up a user that does not exist raised an error
  that took the whole dash down. Such a path is now kept as typed and
  reported as not a folder or a file.
  ([#181](https://github.com/cachebag/relay/pull/181))
- **`relay pool create` works while the public address is still coming
  up.** A new Funnel address can take a minute to answer its first
  request, and `pool create` timed out with a traceback. It now retries on
  this machine's local scheduler address and says so. The invite still
  carries the public address, and an address given with `--scheduler` is
  never swapped.
  ([#175](https://github.com/cachebag/relay/pull/175))
- **Network timeouts print one line instead of a traceback.** Every
  command now reports a timeout or dropped connection as `can't reach
  scheduler at <address>`, and the address is the one the request went to.
  ([#175](https://github.com/cachebag/relay/pull/175))

## [0.3.2] - 2026-11-13

### Added

- **Tab completes the path in the dash's new job screen.** As you type a
  folder or script, the rest of the first match shows in grey and tab
  accepts it, with a trailing slash on folders. With nothing to complete,
  tab moves to the next field as before.
  ([#173](https://github.com/cachebag/relay/pull/173))

### Changed

- **`relay --version` reports the real version from a git install.** The
  version in `pyproject.toml` was a `0.0.0` placeholder that only the
  release workflow replaced. It now tracks the release.
  ([#173](https://github.com/cachebag/relay/pull/173))

### Fixed

- **Quitting the dash no longer hangs after typing a path.** The new job
  screen counts the files under the path on every keystroke, so typing
  `~/Desktop/job` started a count of the whole home folder that nothing
  could stop, and quitting waited on it until ctrl-c. A count now ends when
  the path changes or the screen closes, and gives up past 20,000 files
  with a message to pick the job's own folder.
  ([#173](https://github.com/cachebag/relay/pull/173))
- **`relay install` no longer breaks a running agent's binary on macOS.**
  An upgrade wrote into the existing file, and macOS kills every new launch
  of a binary changed in place while a copy is running, so `relay
  contribute` failed with no output until the file was deleted. The new
  binary is now written beside the old one and renamed over it.
  ([#173](https://github.com/cachebag/relay/pull/173))
- **Ctrl-C exits without a traceback.** ([#173](https://github.com/cachebag/relay/pull/173))
- **`relay scheduler start --service` starts on Linux.** The systemd unit
  wrote `WorkingDirectory` in quotes, which systemd rejects as a path that
  is not absolute, so the service was installed and then refused to start.
  The path is now written bare.
  ([#172](https://github.com/cachebag/relay/pull/172))

## [0.3.1] - 2026-11-13

### Fixed

- **`relay scheduler start --service` works on Linux when lingering is
  already on.** The installer ran `loginctl enable-linger` every time, which
  is refused without admin rights, so it failed even after an admin had
  enabled it. It now checks first, and when it does have to enable lingering
  and is refused, the error gives the `sudo loginctl enable-linger <user>`
  command to run.
  ([#170](https://github.com/cachebag/relay/pull/170))

## [0.3.0] - 2026-11-13

### Added

- **The scheduler can run as a startup service.** `relay scheduler start
  --service` registers relayd to come back after a reboot: a systemd user
  unit with lingering on Linux, a LaunchAgent on macOS and a scheduled task
  on Windows. It takes `--public`, `--port` and `--name` like a normal start
  and uses the same `relay.db` and `relayd.log`. Plain `stop` pauses it and
  `relay scheduler stop --service` removes it.
  ([#162](https://github.com/cachebag/relay/pull/162))
- **`relay contribute` runs one agent per pool.** A machine can contribute
  to several pools at once. `relay contribute --pool <name>` starts the
  agent for a saved pool, `relay contribute status` lists every running
  agent, and `stop` takes `--pool` or `--all`. Each agent has its own pid
  file, log and job cache. The dash's `a` key acts on the pool on screen and
  the top bar says how many pools this machine is contributing to.
  ([#164](https://github.com/cachebag/relay/pull/164))
- **The dash sends a folder or script as a job.** `j` opens a new job
  screen. Type a folder or script and it shows how many files will go and
  what will run, or why it won't, before anything is sent. Arguments, entry,
  OS and time limit are fields on the same screen and are remembered for the
  next job. The CLI and the dash share the same bundle checks.
  ([#166](https://github.com/cachebag/relay/pull/166),
  [#168](https://github.com/cachebag/relay/pull/168))
- **The dash's run box picks the OS a command runs on.** Tab cycles `any`,
  `linux`, `darwin` and `windows`; the pick is sent as `requires.os` and
  stays until changed. The jobs table has a `REQUIRES` column like
  `relay jobs`. ([#165](https://github.com/cachebag/relay/pull/165))
- **`relay fetch` downloads a job's output files.** `relay fetch <job id>`
  unpacks what the job wrote to `out/` into `relay-out/<job id>/`, or the
  folder named with `--to`, and prints each file. Files already there are
  kept unless `--force` is given. In the dash's job view, `f` does the same
  into the default folder.
  ([#167](https://github.com/cachebag/relay/pull/167))

### Changed

- **The agent says what happened when it can't stay in the pool.** Startup
  prints `connecting to` until the scheduler accepts the first heartbeat. An
  agent that was removed or whose token is rejected prints one clear line
  and exits 1, and `relay contribute` shows that line.
  ([#163](https://github.com/cachebag/relay/pull/163))

## [0.2.10] - 2026-11-09

### Added

- **Jobs carry their own files.** `relay submit --dir ./crunch -- <args>`
  packs the folder (50 MB cap, `.git` and the like left out), sends it with
  the job, and the node unpacks it into the job's own folder and runs its
  `run.sh`, `run.ps1` or `run.cmd` there, or the file named with `--entry`.
  `--file script.py` sends one script and runs it. Interpreters come from
  the extension (`.sh`, `.py`, `.ps1`, `.cmd`). Whatever the job writes to
  `out/` comes back with the result, is listed on the job as `output_files`,
  and is served by `GET /jobs/{id}/output/files` for `relay fetch` (#141).
  relayd keeps the bundles in `bundles/` beside `relay.db`; `POST /jobs` and
  `POST /jobs/{id}/result` take a multipart form with the tar, and
  `GET /jobs/{id}/bundle` hands it to the job's node. `relay status`,
  `relay jobs` and the dash show the entry in place of the command, and the
  dash's job view lists the output files.
  ([#161](https://github.com/cachebag/relay/pull/161))
- **Every job has a time limit.** One hour by default, up to 24 hours, set
  with `relay submit --timeout 10m`. The agent kills a job that runs over
  and reports it failed with exit code -1 and `relay: job timed out after
  10m` on stderr. `relay status` shows the limit and, while running, the
  time left. A timed-out job is charged for the time it ran.
  ([#155](https://github.com/cachebag/relay/pull/155))
- **Each job runs in its own empty folder.** `relay/jobs/<job id>` under
  the agent's cache folder, with `HOME` and the temp folder pointed inside
  it, deleted once the result is accepted. Folders left by a crash are
  cleared when the agent next starts. `relay-agent --keep-workdir` keeps
  them for debugging. ([#156](https://github.com/cachebag/relay/pull/156))
- **Linux and macOS release binaries ship as tarballs.** `relay install`
  extracts them and marks them executable, so there is no `chmod` step. The
  Windows `.exe` is unchanged.
  ([#154](https://github.com/cachebag/relay/pull/154))

### Fixed

- **A rotated join token says so.** After `relay pool rotate-token`, an
  agent or command still using the old token gets `pool token was rotated;
  ask the admin for the new invite` instead of `invalid pool token`. The
  agent prints it once and keeps heartbeating, so pasting the new invite is
  the only fix. A token that never existed still gets the old message.
  ([#152](https://github.com/cachebag/relay/pull/152))
- **A removed node can rejoin with a new invite.** Removing a node now
  remembers the join token that was current at the time. The node is
  refused only while that token is still valid and for at most 30 days;
  a heartbeat with a token issued by a later rotate is accepted and the
  record is cleared. ([#160](https://github.com/cachebag/relay/pull/160))
- **Creating a pool uses this machine's scheduler.** `relay pool create`
  and the dash's `n` went to the scheduler you were logged in to, so
  creating a pool while logged in to a friend's pool sent your admin token
  to their server and got it rejected. Both now use the saved server
  settings (public address first), or `--scheduler`, and the dash says
  which server it is creating on.
  ([#158](https://github.com/cachebag/relay/pull/158))
- **A trailing slash on the scheduler address no longer breaks the CLI.**
  `--scheduler`, `RELAY_SCHEDULER` and saved addresses are normalised, so
  the slash chat apps add to links is harmless.
  ([#159](https://github.com/cachebag/relay/pull/159))
- **The dash no longer crashes on exit.** The redraw timer could fire after
  the main screen was gone and raise out of the app; it now returns
  quietly. ([#157](https://github.com/cachebag/relay/pull/157))

## [0.2.9] - 2026-10-28

### Fixed

- **Stopping the agent from the dashboard no longer reports it still running.**
  An agent started with `a` exited on stop but stayed a zombie because the
  dashboard never collected it, so the stop was reported as failed and the
  next `a` refused to start. Exited children are now collected.
  ([#138](https://github.com/cachebag/relay/pull/138))
- **Jobs go to the least-loaded machine.** The scheduler's round-robin
  position reset every 2 seconds, so jobs submitted one at a time all landed
  on the first node in the list and queued behind each other while the rest
  of the pool sat idle. Each job now goes to the online node in its pool with
  the fewest jobs assigned or running, equal nodes take turns across ticks,
  and the placement log line shows the node's load.
  ([#137](https://github.com/cachebag/relay/pull/137))

## [0.2.8] - 2026-10-28

### Added

- **`relay contribute` runs the agent for the current pool.** It starts
  `relay-agent` in the background with the saved scheduler, token and name,
  so contributing is `relay login` then `relay contribute`. `status` and
  `stop` manage it, and `a` in the dashboard does the same with
  `this machine: contributing` in the top bar. An agent that dies in its
  first ten seconds is reported with the last line of its log.
  ([#135](https://github.com/cachebag/relay/pull/135))
- **`relay pool create` prints relayd's public address in the invite.** With
  `relayd --public`, `POST /pools` and `POST /pools/{id}/token` return the
  Funnel URL as `public_url`, and `pool create` and `pool rotate-token` use it
  in the `relay-agent` command, so the invite works without editing even when
  the CLI talks to relayd over localhost. Without `--public`, `public_url` is
  `""` and the invite is unchanged.
  ([#136](https://github.com/cachebag/relay/pull/136))

- **`relay install` puts the binaries on your PATH.** It appends one line to
  your shell's startup file (`~/.zshrc`, `~/.bash_profile` or `~/.bashrc`,
  fish's `config.fish`) or, on Windows, to the user PATH in the registry, and
  says what to do next: restart the shell or `source` the file. Runs again
  without duplicating anything. `--no-path` skips it.
  ([#133](https://github.com/cachebag/relay/pull/133))

### Fixed

- **`relay scheduler start` returns as soon as relayd is up.** It used to
  wait the full timeout on every start after the first, for an admin token
  line that only prints once. With `--public` it now also makes the first
  request itself, so the HTTPS certificate is in place before anyone uses
  the address, and `status` re-reads the public address from the log, so a
  restart under a new name is shown correctly. Ctrl+C during the wait leaves
  relayd running and says so.
  ([#134](https://github.com/cachebag/relay/pull/134))
- **A trailing slash on the scheduler address no longer breaks the agent.**
  Chat apps add one when they turn the address into a link, and the agent
  then asked for `//nodes/heartbeat`, which the scheduler redirected and
  refused, shown as "can't reach scheduler" forever. `relay-agent` and
  `relay-agent leave` strip it. ([#130](https://github.com/cachebag/relay/pull/130))
- **A pool created from the dashboard's join box logs the dashboard in.**
  Before, the pool was made and the login saved, but the dashboard stayed
  logged out until it was restarted.
  ([#131](https://github.com/cachebag/relay/pull/131))
- **The dashboard's jobs table scrolls on its own, newest first.** With
  more jobs than fit on screen, the newest rows were below a clip and could
  not be reached. The table now owns its height and the job just submitted
  is the top row. ([#132](https://github.com/cachebag/relay/pull/132))

## [0.2.7] - 2026-10-26

### Added

- **`relay scheduler start`, `stop`, `status`.** Runs `relayd` in the
  background, with its log and database in the relay config folder, and keeps
  the server admin token it prints on first start, so `relay pool create` and
  the dashboard no longer ask for it. With `--public`, the Tailscale auth key
  is asked for once and saved, and the public address is kept too; with no
  login saved, the CLI and dashboard default to it. `--port` and `--name` pass
  through. A `relayd` that exits right away is reported with the end of its
  log. ([#125](https://github.com/cachebag/relay/pull/125))

### Changed

- **`relay install` shows what it's doing.** A progress bar per binary with
  size and speed, the real release tag instead of `latest`, a skip when that
  version is already installed, and a paste-ready command at the end with the
  path quoted, since it has a space on macOS.
  ([#125](https://github.com/cachebag/relay/pull/125))

## [0.2.6] - 2026-10-26

### Added

- **`relay install`.** Downloads `relayd` and `relay-agent` for this OS and
  arch from the latest release (or `--version v0.2.5`) into `relay/bin` under
  the config folder, sets the executable bit, and prints where they went.
  `--agent-only` for contributors. Every command that starts a binary now
  finds it the same way: `$RELAYD` or `$RELAY_AGENT`, then that folder, then
  `PATH`. Platforms without a release build get a build-from-source hint.
  ([#123](https://github.com/cachebag/relay/pull/123))

## [0.2.5] - 2026-10-25

### Added

- **`relayd --public`: a public HTTPS address through Tailscale.** With the
  flag, `relayd` starts an embedded Tailscale node and serves the same API
  over Funnel, so contributors anywhere can reach it with no port forwarding,
  no domain and no certificate. Only the admin needs a (free) Tailscale
  account; it exits `2` without `TS_AUTHKEY`. `--name` picks the hostname
  (default `relay`). The plain `--port` listener stays up for the LAN, and
  Tailscale state lives in `relay/tsnet` under the user config directory so
  a restart keeps the same address. `relayd` prints
  `relayd public address: https://…ts.net` once it is up. A step-by-step
  guide with screenshots is in `docs/TAILSCALE.md`.
  ([#114](https://github.com/cachebag/relay/pull/114))
- **The dashboard does everything on one screen.** `relay` with no
  subcommand (or `relay dash`) opens it. With no saved login it asks for a
  join token, or creates a pool from the server admin token with Ctrl+N, and
  the first pool no longer needs the CLI. The screen shows the pool, the
  invite line to share (`c` copies it), and the nodes and jobs tables
  refreshing every 2 s, with an ID column for nodes and hostnames for jobs.
  `s` focuses a run box that submits a command. Enter on a job shows its
  status, node, run time, exit code and output, updating while it runs.
  `k` shows credits. `t` rotates the join token and `x` removes the
  highlighted machine, both behind the pool admin token and typing the pool
  name; after a rotate the dashboard switches itself to the new token.
  Ctrl+C copies the highlighted ID, a job's output, or a new invite. One
  theme throughout. The old home menu and `relay home` are gone.
  ([#53](https://github.com/cachebag/relay/pull/53),
  [#118](https://github.com/cachebag/relay/pull/118))
- **Jobs can require an OS.** `relay submit --os linux|darwin|windows`
  sends `"requires": {"os": …}` with the job; anything else is `400`. The
  scheduler only places the job on an online node with that OS, leaves it
  queued when there is none, and only advances the per-pool round-robin when
  a job is actually placed. `relay jobs` gains a `REQUIRES` column and
  `relay status` shows `queued (requires linux)`. Old databases get the
  column on first open. ([#117](https://github.com/cachebag/relay/pull/117))
- **Logged in to several pools at once.** `relay login` with another pool's
  token adds it instead of replacing the saved login. `relay pools` lists
  them, `relay use <name or id>` switches, and `relay logout` drops the
  current pool and moves to the next. In the dashboard `p` opens a pool
  picker. Old single-login files still load.
  ([df4f292](https://github.com/cachebag/relay/commit/df4f292))

### Changed

- **README is a quick start; the details moved to guides.** `docs/ADMIN.md`,
  `docs/CONTRIBUTE.md` and `docs/SUBMIT.md` cover each role, next to
  `docs/TAILSCALE.md` and `docs/api.md`.
  ([0a5130d](https://github.com/cachebag/relay/commit/0a5130d))

### Fixed

- **No duplicate job runs after a scheduler restart.** For the first 30 s
  after `relayd` starts (the node timeout) the scheduler does not treat
  silent nodes as lost, so a job that an agent finished while the scheduler
  was down has its result accepted instead of being requeued and run again.
  ([#116](https://github.com/cachebag/relay/pull/116))

## [0.2.1] - 2026-10-21

### Added

- **Stable node IDs.** `relay-agent` no longer uses the hostname as its node
  ID. It generates a random ID on first run and keeps it in
  `<user cache dir>/relay/node-id`, so a machine keeps the same identity
  across restarts and two machines with the same hostname don't collide. If
  the cache directory can't be used, the agent warns and uses a fresh ID for
  that run. A heartbeat whose node ID already belongs to another pool gets
  `409 Conflict` and nothing is saved; the agent prints
  `node ID already belongs to another pool; leave that pool before joining
  this one` and keeps trying, so `relay-agent leave` on the old pool is
  enough to fix it. `relay nodes` shows an `ID` column.
  ([#105](https://github.com/cachebag/relay/pull/105))

### Fixed

- **Pool invites no longer point at localhost.** When the admin's CLI reached
  `relayd` over `localhost`, `127.x.x.x` or `::1`, `relay pool create` and
  `relay pool rotate-token` printed that address in the `relay-agent` command,
  which on a contributor's machine means their own machine. The command now
  reads `--scheduler http://<your address>:<port>` with the real port kept,
  followed by a hint to fill in an address contributors can reach, such as a
  Tailscale name. Any other address is printed unchanged.
  ([#112](https://github.com/cachebag/relay/pull/112))

## [0.2.0] - 2026-10-18

**Breaking:** every route except `/healthz` now needs a token, and `relayd`
prints a server admin token on first start that `relay pool create` requires.
Update `relayd`, every agent and the CLI together. An old agent against the
new `relayd` gets `403` on every job poll.

### Added

- **Tokens on every route.** The join token is now required for
  `GET /nodes`, `GET /jobs`, `GET /jobs/{id}`, `GET /jobs/{id}/output`,
  `GET /nodes/{id}/jobs/next` and `POST /jobs/{id}/result`, and each of them
  only works within the token's own pool. Reads of another pool's job return
  `404`, the same as a missing job. The `?pool=` filter is gone, since the
  token decides the pool. `relayd` creates a server admin token on first start,
  prints it once and stores only its hash; `POST /pools` and `GET /pools`
  require it (`401` otherwise) and `relayd --new-admin-token` replaces it. The
  agent sends the join token on job polls and results. The CLI sends the token
  from the saved login for `nodes`, `jobs`, `status`, `logs`, `dash` and
  `submit --wait`, and exits with `not logged in, run relay login first` when
  there isn't one. `relay pool create` takes the server admin token from
  `--admin-token` or `RELAY_ADMIN_TOKEN`; `rotate-token` and `node remove`
  confirm with the pool name from the login instead of listing pools.
  ([#108](https://github.com/cachebag/relay/pull/108))
- **Admin removes a machine.** `DELETE /pools/{id}/nodes/{node_id}` with the
  admin token requeues the machine's jobs without using an attempt, deletes
  it, and records a tombstone so its next heartbeat gets `410 Gone`. The agent
  prints `removed from this pool by the admin` and exits `0`.
  `relay node remove <node-id>` calls it, asking for the pool name first
  unless `--yes` is passed. ([#107](https://github.com/cachebag/relay/pull/107))
- **`relay submit --wait`.** Polls the job once a second, prints each state
  change, then prints the output and exits with the job's exit code.
  `--timeout <seconds>` stops waiting with exit `124`; Ctrl-C with `130`.
  Neither cancels the job. ([#106](https://github.com/cachebag/relay/pull/106))
- **Credits: jobs are charged.** Jobs record `started_at` and `finished_at`,
  and the submitter is charged 1 credit for every minute a job ran, rounded
  up, minimum 1. A job the scheduler failed after 3 lost nodes is not charged,
  and neither is one whose command couldn't start. `relay status` shows
  `running for 11s` or `ran 1m01s`; `relay jobs` gains a `TIME` column.
  ([#102](https://github.com/cachebag/relay/pull/102))
- **Credits: ledger and balances.** Each machine has an owner (`--owner`,
  then `RELAY_OWNER`, then the OS username) who earns 1 credit per minute the
  machine is online, written in 10-minute blocks plus the remainder when it
  goes offline. `GET /pools/{id}/credits` and `relay credits` show balances.
  ([#92](https://github.com/cachebag/relay/pull/92))
- **Jobs belong to a pool and record their submitter.** `POST /jobs` requires
  the join token and the submitter's name; the job gets the token's `pool_id`.
  The scheduler only places a job on a node in the same pool. `relay jobs`
  shows a `SUBMITTER` column. ([#86](https://github.com/cachebag/relay/pull/86))
- **`relay-agent leave`.** Removes the machine from its pool right away. Its
  jobs go back in the queue without using an attempt, and the agent deletes
  its local data. `--drain` finishes the current job first.
  `DELETE /nodes/{id}` with the join token.
  ([#85](https://github.com/cachebag/relay/pull/85))
- **CLI login.** `relay login [--scheduler URL] [--pool-token TOKEN]
  [--name NAME]` checks the token with `GET /pools/self` and saves the
  scheduler, pool and name in a file only the user can read. `relay whoami`
  shows it and `relay logout` deletes it. Logged-in commands default to the
  saved scheduler. ([#78](https://github.com/cachebag/relay/pull/78))
- **Pool admin token and rotation.** Each pool gets an admin token on
  creation, shown once with only its hash stored. `POST /pools/{id}/token`
  rotates the join token with it; the old join token stops working at once.
  `relay pool rotate-token` asks for the pool name unless `--yes` is passed.
  Older `relay.db` files are migrated. ([#76](https://github.com/cachebag/relay/pull/76))
- **Agent: clearer startup and errors.** The agent prints the machine's
  hostname, OS, CPUs and memory on start, says when it connects, tells a
  rejected pool token apart from an unreachable scheduler, and takes the token
  from `RELAY_POOL_TOKEN` as well as `--pool-token`.
  ([#75](https://github.com/cachebag/relay/pull/75))
- **Agent: run assigned jobs.** After each heartbeat, `relay-agent` asks the
  scheduler for its next job, runs the command directly on the machine and
  reports the exit code, stdout and stderr. The job runs in the background so
  heartbeats keep going while it runs, and the agent won't take another job
  until the current one is reported. Each output stream is capped at 1 MiB. A
  command that can't be started (or is empty) reports exit code `-1`. Ctrl-C
  or `SIGTERM` stops the running job and leaves it unreported, so the
  scheduler hands it out again. ([#58](https://github.com/cachebag/relay/pull/58))
- **Agent: unreported results survive outages and restarts.** A finished
  result is saved to `<user cache dir>/relay/pending.json` and retried every
  interval until the scheduler accepts it. While a result is waiting, the agent
  doesn't fetch new work. On startup, a saved result is sent before anything
  else. A `409` (the job was reassigned), or any other `4xx`, discards the
  result. A network error or `5xx` keeps it.
  ([#68](https://github.com/cachebag/relay/pull/68))
- **API: hand nodes their work and serve job output.**
  - `GET /nodes/{id}/jobs/next` returns the oldest job assigned to that node
    and moves it from `assigned` to `running`, or `204` if there is none.
  - `GET /jobs/{id}/output` returns a finished job's exit code, stdout and
    stderr, or `409` if the job hasn't finished.
  - `POST /jobs/{id}/result` now requires `exit_code`, stores the output, and
    marks the job `done` (exit code 0) or `failed`. Bodies over the size limit
    get `413`.
  - Job listings no longer include output.

  ([#64](https://github.com/cachebag/relay/pull/64))
- **API: stale results and node status.** `POST /jobs/{id}/result` accepts a
  node's result for its job, and rejects it with `409` if the job is no longer
  active on that node for that attempt. `GET /nodes` now includes a
  server-computed `status` of `online` or `offline`.
  ([#52](https://github.com/cachebag/relay/pull/52))
- **CLI: job visibility.**
  - `relay jobs [--pool <id>]` lists jobs. (`--pool` was removed again in
    [#108](https://github.com/cachebag/relay/pull/108); the login's token
    decides the pool.)
  - `relay logs <id>` prints a job's output and exits with the job's exit
    code. It reports an error if the job hasn't finished or doesn't exist.
  - `relay dash` shows a jobs table alongside the nodes.

  ([#50](https://github.com/cachebag/relay/pull/50))
- **`RELAY_SCHEDULER` environment variable.** `relay` and `relay-agent` take
  the scheduler address from `--scheduler`, then `RELAY_SCHEDULER`, then
  `http://localhost:8080`. When the scheduler can't be reached, the CLI prints
  `relay: can't reach scheduler at <url>` instead of a Python traceback.
  ([#65](https://github.com/cachebag/relay/pull/65))
- **The CLI ships with each release.** Tagging a release builds the `relay` CLI
  as a Python wheel, stamped with the tag's version, and attaches it to the
  GitHub release. Release builds of `relayd` and `relay-agent` now report their
  real version too, and `relay-agent` gains `--version`. CI installs the built
  wheel and smoke-tests it on Ubuntu and Windows.
  ([#66](https://github.com/cachebag/relay/pull/66))
- **`tools/resetdb`, a developer-only tool** that deletes the local `relay.db`
  and its WAL/SHM files. It isn't part of any release binary or the CLI.
  ([#67](https://github.com/cachebag/relay/pull/67))

### Changed

- **This changelog.** Added, covering v0.1.0 through unreleased.
  ([#74](https://github.com/cachebag/relay/pull/74))
- **Pools and jobs persist in SQLite.** Nodes, pools and jobs now share one
  SQLite database, so `relayd` keeps all of its state across a restart.
  Creating a pool whose ID or token already exists returns an error.
  ([#54](https://github.com/cachebag/relay/pull/54))
- **README quickstart for contributors, admins and submitters.** Added the
  first role-by-role quickstart ([#66](https://github.com/cachebag/relay/pull/66)),
  then switched downloads to `curl` and installing the CLI to
  `uv tool install "git+https://github.com/cachebag/relay#subdirectory=cli"`
  ([#73](https://github.com/cachebag/relay/pull/73)).

### Fixed

- **`relay submit` no longer crashes.** It had been broken since
  [#78](https://github.com/cachebag/relay/pull/78) because the subparser's
  `dest` collided with submit's positional `command`.
  ([#102](https://github.com/cachebag/relay/pull/102))
- **`database is locked` (`SQLITE_BUSY`) under concurrent writes.** Heartbeats
  and scheduler updates could fail when they hit the database at the same
  time. SQLite now runs in WAL mode with a 5 s busy timeout
  ([986b097](https://github.com/cachebag/relay/commit/986b097), in
  [#54](https://github.com/cachebag/relay/pull/54)), and uses a single
  connection, so writes queue in `relayd` instead of colliding in SQLite
  ([#69](https://github.com/cachebag/relay/pull/69)).

## [0.1.1] - 2026-09-28

### Added

- **Jobs.** A `Job` type, `JobStore` interface and in-memory store. Jobs move
  through `queued`, `assigned`, `running`, `done` and `failed`. The store
  copies `Command` so callers can't change a stored job, lists jobs in a stable
  order, and rejects duplicate creates and updates to missing jobs.
  ([#31](https://github.com/cachebag/relay/pull/31))
- **Job endpoints.** `POST /jobs` queues a command and returns its 12-character
  ID. `GET /jobs/{id}` and `GET /jobs` read jobs back.
  ([#38](https://github.com/cachebag/relay/pull/38))
- **Scheduler loop.** Every 2 seconds, `relayd` assigns queued jobs to online
  nodes, oldest job first, spread round-robin across nodes. Offline nodes get
  nothing. ([#39](https://github.com/cachebag/relay/pull/39))
- **Requeue from offline nodes.** A job on a node that stops heartbeating goes
  back in the queue and can be placed on another node in the same tick. After
  3 placements it is marked `failed` instead. A job on a node that was never
  registered counts as lost. `Job.Attempts` counts placements, and
  `relay status` shows `attempts=N`. "Online" now has one definition, a
  heartbeat within the last 30 s (`store.NodeTimeout`).
  ([#48](https://github.com/cachebag/relay/pull/48))
- **CLI: `relay submit -- <command>` and `relay status <id>`.**
  ([#47](https://github.com/cachebag/relay/pull/47))
- **CLI: pools.** `relay pool create <name>` prints a join token,
  `relay nodes --pool <id>` filters by pool, and `relay nodes` shows an
  online/offline column. ([#36](https://github.com/cachebag/relay/pull/36))
- **CLI: `relay dash`,** a live terminal dashboard of nodes, built with
  Textual. ([#37](https://github.com/cachebag/relay/pull/37))
- **`relayd --port`.** The listen port was fixed at 8080. It can now be set,
  values outside 0–65535 are rejected, and `0` lets the OS pick a free port.
  ([#46](https://github.com/cachebag/relay/pull/46))

### Changed

- **README: "Contribute a machine" section** with run instructions for the
  agent binaries. ([#35](https://github.com/cachebag/relay/pull/35); the rest
  of that PR shipped in 0.1.0.)

## [0.1.0] - 2026-09-19

First release, published as the `v0.1.0-beta` pre-release. `v0.1.0` and
`v0.1.0-beta` point at the same commit.

### Added

- **Project scaffold.** Go module with `cmd/relayd`, `cmd/relay-agent` and
  `internal/*` packages, a Python CLI managed with `uv`, a setup guide, and a
  task issue template. ([#1](https://github.com/cachebag/relay/pull/1))
- **README** with the project description and banner.
  ([7d26e84](https://github.com/cachebag/relay/commit/7d26e84),
  [a5a9aad](https://github.com/cachebag/relay/commit/a5a9aad))
- **CI.** GitHub Actions on every pull request and push to `main`, on Ubuntu
  and Windows. Go: `build`, `vet`, `test`. CLI: `uv sync`, `ruff`, `pytest`.
  ([#13](https://github.com/cachebag/relay/pull/13),
  renamed in [#26](https://github.com/cachebag/relay/pull/26))
- **`GET /healthz`** on `relayd`. ([#14](https://github.com/cachebag/relay/pull/14))
- **`--version`** for the CLI ([#15](https://github.com/cachebag/relay/pull/15))
  and `relayd` ([#17](https://github.com/cachebag/relay/pull/17)).
- **Node registry.** A `Node` type, a `Registry` interface and an in-memory
  store ([#16](https://github.com/cachebag/relay/pull/16)), then a SQLite store
  in `relay.db` so registered nodes survive a restart
  ([#18](https://github.com/cachebag/relay/pull/18)).
- **Heartbeat and node list endpoints.** `POST /nodes/heartbeat` registers or
  updates a node, and `GET /nodes` lists them. Invalid JSON or a missing `id`
  gets `400`. ([#19](https://github.com/cachebag/relay/pull/19))
- **CLI: `relay nodes`** lists the nodes the scheduler knows about.
  ([#20](https://github.com/cachebag/relay/pull/20))
- **Pools.** A `pool.py` type, `PoolStore` interface and in-memory store, with
  generated IDs and join tokens. Nodes belong to a pool.
  ([#32](https://github.com/cachebag/relay/pull/32))
- **Pool endpoints.** `POST /pools` creates a pool and returns its join token.
  `GET /pools` lists pools without their tokens. A heartbeat must carry a valid
  `pool_token`, or it gets `403`, and the server assigns the node's pool from
  the token. `GET /nodes?pool=<id>` filters by pool. API reference added in
  `docs/api.md`. ([#34](https://github.com/cachebag/relay/pull/34))
- **Agent heartbeats.** `relay-agent` collects the machine's hostname, OS,
  architecture, CPU count and memory and sends a heartbeat every 10 seconds.
  ([#33](https://github.com/cachebag/relay/pull/33))
- **Agent pool tokens and release binaries.** `relay-agent` takes
  `--scheduler` and a required `--pool-token`. Pushing a `v*` tag publishes
  `relay-agent` and `relayd` for `linux-amd64`, `darwin-arm64`,
  `darwin-amd64` and `windows-amd64`.
  ([#35](https://github.com/cachebag/relay/pull/35); this release was tagged
  from that PR's branch before it merged.)

[Unreleased]: https://github.com/cachebag/relay/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/cachebag/relay/compare/v0.3.5...v0.4.0
[0.3.5]: https://github.com/cachebag/relay/compare/v0.3.4...v0.3.5
[0.3.4]: https://github.com/cachebag/relay/compare/v0.3.3...v0.3.4
[0.3.3]: https://github.com/cachebag/relay/compare/v0.3.2...v0.3.3
[0.3.2]: https://github.com/cachebag/relay/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/cachebag/relay/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/cachebag/relay/compare/v0.2.10...v0.3.0
[0.2.10]: https://github.com/cachebag/relay/compare/v0.2.9...v0.2.10
[0.2.9]: https://github.com/cachebag/relay/compare/v0.2.8...v0.2.9
[0.2.8]: https://github.com/cachebag/relay/compare/v0.2.7...v0.2.8
[0.2.7]: https://github.com/cachebag/relay/compare/v0.2.6...v0.2.7
[0.2.6]: https://github.com/cachebag/relay/compare/v0.2.5...v0.2.6
[0.2.5]: https://github.com/cachebag/relay/compare/v0.2.1...v0.2.5
[0.2.1]: https://github.com/cachebag/relay/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/cachebag/relay/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/cachebag/relay/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/cachebag/relay/commits/v0.1.0
