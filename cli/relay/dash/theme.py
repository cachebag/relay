"""The dashboard's own palette, which it starts in, and what the other
themes in the picker need from it."""

from textual.theme import Theme

# The theme colour each node and job state is drawn in, so the tables
# follow whichever theme is picked.
STATE_COLORS = {
    "online": "success",
    "offline": "error",
    "queued": "warning",
    "assigned": "primary",
    "running": "primary",
    "done": "success",
    "failed": "error",
}

RELAY = Theme(
    name="relay",
    primary="#7fb4e6",  # rules under titles, table cursor, focused input
    secondary="#8aa3b8",
    accent="#f0b35a",  # the relay wordmark and the invite line
    foreground="#e6e9ef",
    background="#0e1116",
    surface="#151a21",
    panel="#1b222b",
    success="#7bd88f",
    warning="#f0b35a",
    error="#ff6b6b",
    dark=True,
    variables={
        "footer-key-foreground": "#f0b35a",
        "footer-description-foreground": "#8aa3b8",
        "footer-background": "#151a21",
        "input-cursor-background": "#7fb4e6",
        "block-cursor-background": "#7fb4e6",
        "block-cursor-foreground": "#0e1116",
    },
)

# Shared rules. Titles get a thin line under them instead of boxes around
# everything, so the eye has one kind of edge to follow.
CSS = """
Screen { background: $background; }

#topbar {
    height: 1;
    background: $surface;
    padding: 0 1;
}
#topbar .wordmark { color: $accent; text-style: bold; width: auto; }
#topbar .where { color: $text; width: 1fr; padding: 0 1; }
#topbar .totals { color: $text-muted; width: auto; }
/* Local contribution status is green while the tracked agent is running. */
#topbar .contribution { color: $text-muted; width: auto; padding-left: 1; }
#topbar .contribution.running { color: $success; text-style: bold; }

#invite-bar { height: 1; padding: 0 1; }
#invite-bar .key { color: $text-muted; width: auto; padding-right: 1; }
#invite-bar .invite { color: $accent; width: 1fr; }

.title {
    height: 2;
    margin: 1 1 0 1;
    color: $text;
    text-style: bold;
    border-bottom: solid $primary;
}

DataTable { background: $background; margin: 0 1; }
#nodes { height: auto; max-height: 40%; }
#jobs { height: 1fr; }
DataTable > .datatable--header { background: $background; color: $text-muted; text-style: bold; }
DataTable > .datatable--cursor { background: $primary 25%; }

.empty { height: auto; margin: 0 1; color: $text-muted; }
#error { height: auto; margin: 0 1; color: $error; }

#body { height: 1fr; }
#submit-bar { height: 3; margin: 0 1; }
#submit-bar .key { width: auto; height: 3; content-align: left middle; color: $text-muted; padding-right: 1; }
#target { width: 9; height: 3; content-align: left middle; color: $accent; text-style: bold; }
#submit { width: 1fr; border: tall $panel; background: $panel; }
#submit:focus { border: tall $primary; }

#job-modal { width: 110; }
#newjob-modal .row { height: auto; }
#newjob-modal .row > Vertical { height: auto; width: 1fr; }
#newjob-modal .row > Vertical:first-of-type { margin-right: 2; }
#newjob-modal #job-size-row > Vertical { margin-right: 1; }
#newjob-modal #job-retries-box { margin-left: 2; }
#newjob-modal #job-size-row > Vertical:last-of-type { margin-right: 0; }
/* Scroll the new-job screen when the terminal is shorter than it. */
#newjob-modal { max-height: 100%; overflow-y: auto; }
#newjob-modal Select > SelectCurrent { border: tall $panel; background: $panel; }
#newjob-modal Select:focus > SelectCurrent { border: tall $primary; }
#job-status.failed { color: $error; }
#job-output { height: auto; max-height: 24; margin-top: 1; background: $panel; padding: 0 1; }
#job-output .stderr { color: $warning; }
#credits, #pools { height: auto; max-height: 20; background: $surface; margin: 0; }

ModalScreen { align: center middle; background: $background 60%; }
.modal {
    width: 90;
    max-width: 100%;
    height: auto;
    background: $surface;
    border: solid $primary;
    padding: 1 2;
}
.modal .title { margin: 0 0 1 0; }
.modal .hint { color: $text-muted; height: auto; margin-bottom: 1; }
.modal .label { color: $text-muted; height: 1; margin-top: 1; }
.modal Input { border: tall $panel; background: $panel; }
.modal Input:focus { border: tall $primary; }
.modal .error { color: $error; height: auto; margin-top: 1; }
.modal .result { height: auto; margin-top: 1; }
.modal .keys { color: $text-muted; height: 1; margin-top: 1; }
"""
