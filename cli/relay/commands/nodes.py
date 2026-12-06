import sys
from datetime import UTC, datetime

import httpx

from relay import profile


def register(sub) -> None:
    p = sub.add_parser("nodes", help="list nodes in your pool")
    p.set_defaults(func=run)


def fetch(scheduler: str, token: str, client: httpx.Client | None = None) -> list[dict]:
    """List the nodes in the pool the join token belongs to."""
    client = client or httpx.Client(timeout=5)
    r = client.get(f"{scheduler}/nodes", headers=profile.bearer(token))
    r.raise_for_status()
    return r.json()


def seconds_ago(iso: str) -> int:
    seen = datetime.fromisoformat(iso)
    return int((datetime.now(UTC) - seen).total_seconds())


def status(iso: str) -> str:
    return "online" if seconds_ago(iso) < 30 else "offline"


def gib(n: int) -> str:
    """Bytes as GB the way relay submit's --mem and --disk read them."""
    return f"{n / (1 << 30):.1f}".removesuffix(".0") + "GB"


def per_job(n: dict) -> str:
    """The cores and memory one job gets on n, which is what relay submit's
    --cpus and --mem are matched against: the sandbox's cap when the node
    has one (half the machine by default), the whole machine otherwise."""
    cpus, mem = capacity(n)
    return f"{cpus}c {gib(mem)}"


def capacity(n: dict) -> tuple[int, int]:
    """(cores, memory bytes) one job gets on n."""
    cpus = n.get("cpus", 0)
    mem = n.get("mem_bytes", 0)
    if 0 < n.get("job_cpus", 0) < cpus:
        cpus = n["job_cpus"]
    if 0 < n.get("job_mem_bytes", 0) < mem:
        mem = n["job_mem_bytes"]
    return cpus, mem


def free_disk(n: dict) -> str:
    """Free disk where jobs unpack, or - from an agent too old to say."""
    return gib(n["disk_bytes"]) if n.get("disk_bytes") else "-"


def gpu(n: dict) -> str:
    """The node's graphics cards, or - when it reported none."""
    return n.get("gpu") or "-"


def find(rows: list[dict], name: str) -> dict:
    """The node with this ID or hostname. Raises ValueError when there is
    none, or when several machines share the hostname."""
    for n in rows:
        if n["id"] == name:
            return n
    found = [n for n in rows if n.get("hostname") == name]
    if not found:
        raise ValueError(f"no machine {name!r} in this pool; see relay nodes")
    if len(found) > 1:
        ids = ", ".join(n["id"] for n in found)
        raise ValueError(f"several machines are named {name!r}; use an ID: {ids}")
    return found[0]


def unfit(n: dict, requires: dict) -> str | None:
    """Why n can't run a job with these requires fields, the way relayd
    checks them, or None when it can."""
    want_os = requires.get("os")
    if want_os and n.get("os") != want_os:
        return f"not {want_os}"
    if requires.get("gpu") and not n.get("gpu"):
        return "no GPU"
    cpus, mem = capacity(n)
    for have, key, show in (
        (cpus, "cpus", lambda v: f"{v} cores"),
        (mem, "mem_bytes", gib),
        (n.get("disk_bytes", 0), "disk_bytes", lambda v: gib(v) + " free disk"),
    ):
        low = requires.get(f"min_{key}", 0)
        high = requires.get(f"max_{key}", 0)
        if low and have < low:
            return f"under {show(low)}"
        if high and have > high:
            return f"over {show(high)}"
    return None


def run(args) -> None:
    prof = profile.require_login()
    try:
        rows = fetch(args.scheduler, prof["pool_token"])
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 403:
            raise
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
        sys.exit(1)
    print(
        f"{'HOST':<16} {'ID':<12} {'OWNER':<12} {'STATUS':<8} {'OS/ARCH':<14} "
        f"{'CPU':>4} {'MEM':>8}  {'PER JOB':<11} {'DISK':>7}  {'SEEN':>9}  {'POOL':<16} GPU"
    )
    for n in rows:
        gb = n["mem_bytes"] / 1e9
        print(
            f"{n['hostname']:<16} "
            f"{n['id']:<12} "
            f"{n.get('owner') or '-':<12} "
            f"{n.get('status') or status(n['last_seen']):<8} "
            f"{n['os'] + '/' + n['arch']:<14} "
            f"{n['cpus']:>4} "
            f"{gb:>6.1f}GB  "
            f"{per_job(n):<11} "
            f"{free_disk(n):>7}  "
            f"{seconds_ago(n['last_seen']):>4}s ago  "
            f"{n.get('pool_id', ''):<16} "
            f"{gpu(n)}"
        )
