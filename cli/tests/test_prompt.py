import io

import pytest

from relay import prompt


def test_piped_secret_is_read_from_stdin_not_getpass(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("tok123\r\nnext\n"))
    monkeypatch.setattr(
        prompt.getpass, "getpass", lambda p: pytest.fail("getpass used")
    )

    assert prompt.ask("pool token: ", secret=True) == "tok123"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "pool token: "


def test_piped_stdin_at_eof_exits_instead_of_waiting(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))

    with pytest.raises(SystemExit) as exc:
        prompt.ask("pool token: ", secret=True)

    assert "stdin ended before an answer to 'pool token:'" in str(exc.value)


def test_terminal_secret_uses_getpass(monkeypatch):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr("sys.stdin", Terminal())
    monkeypatch.setattr(prompt.getpass, "getpass", lambda p: "typed")

    assert prompt.ask("pool token: ", secret=True) == "typed"
