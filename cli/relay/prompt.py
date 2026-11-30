"""Ask the user for a line, from the terminal or from piped stdin."""

import getpass
import sys


def ask(prompt: str, secret: bool = False) -> str:
    """One line of input without its newline.

    Without a terminal the line is read straight from stdin: getpass on
    Windows reads the console and never sees a pipe. Exits instead of
    waiting when stdin has nothing left to read.
    """
    if sys.stdin.isatty():
        return getpass.getpass(prompt) if secret else input(prompt)
    print(prompt, end="", file=sys.stderr, flush=True)
    line = sys.stdin.readline()
    if not line:
        print(file=sys.stderr)
        raise SystemExit(f"relay: stdin ended before an answer to {prompt.strip()!r}")
    return line.rstrip("\r\n")
