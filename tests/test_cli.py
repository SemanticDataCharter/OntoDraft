"""The ``ontodraft`` command, without Docker."""

import re
import stat
import sys
from pathlib import Path

import pytest

from ontodraft import __version__, cli

ROOT = Path(__file__).parent.parent


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("ONTODRAFT_IMAGE", raising=False)
    monkeypatch.setattr(cli, "docker_problem", lambda: None)
    return tmp_path


@pytest.fixture
def ran(monkeypatch):
    """The commands that would have run, with their environment."""
    calls = []

    class Done:
        returncode = 0

    def run(command, env=None, **_):
        calls.append((command, env))
        return Done()

    monkeypatch.setattr(cli.subprocess, "run", run)
    return calls


def test_up_creates_settings_and_runs_this_version(ran, capsys):
    assert cli.main(["up", "--port", "9000"]) == 0
    command, env = ran[0]
    assert command[:4] == ["docker", "compose", "-p", "ontodraft-app"]
    assert command[-3:] == ["up", "--detach", "--wait"]
    assert env["ONTODRAFT_IMAGE"].endswith(f":{__version__}")
    assert env["ONTODRAFT_PORT"] == "9000"
    out = capsys.readouterr().out
    assert "http://localhost:9000" in out and "no language model key" in out


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_only_the_owner_can_read_the_settings(ran):
    cli.main(["settings"])
    assert stat.S_IMODE(cli.settings_path().stat().st_mode) == 0o600


def test_settings_are_never_overwritten_and_the_key_is_not_printed(ran, capsys):
    path = cli.settings_path()
    path.parent.mkdir()
    path.write_text("ONTODRAFT_LLM_API_KEY=mine\n")
    cli.main(["up"])
    assert path.read_text() == "ONTODRAFT_LLM_API_KEY=mine\n"
    out = capsys.readouterr().out
    assert "mine" not in out and "no language model key" not in out


def test_down_keeps_the_data(ran):
    cli.main(["down"])
    assert ran[0][0][-1] == "down"


def test_without_docker_it_says_so(monkeypatch, capsys):
    monkeypatch.setattr(cli, "docker_problem", lambda: "Docker was not found.")
    assert cli.main(["up"]) == 1
    assert "Docker was not found" in capsys.readouterr().err


@pytest.mark.parametrize("port", ["0", "70000", "web"])
def test_a_bad_port_is_refused(port):
    with pytest.raises(SystemExit):
        cli.main(["up", "--port", port])


def test_only_the_page_is_published_and_only_on_this_machine():
    text = (cli.HERE / "compose.yaml").read_text()
    assert re.findall(r'- "([^"]*:\d+)"', text) == ["127.0.0.1:${ONTODRAFT_PORT}:8000"]


@pytest.mark.parametrize(
    ("file", "pattern"),
    [
        ("backend/pyproject.toml", r'^version = "(.+)"'),
        ("backend/app/main.py", r'^    version="(.+)",'),
        ("frontend/package.json", r'^  "version": "(.+)",'),
        ("frontend/package-lock.json", r'^  "version": "(.+)",'),
        ("frontend/src/components/Layout.tsx", r"OntoDraft v([\d.]+)"),
    ],
)
def test_every_part_has_the_same_version(file, pattern):
    assert re.search(pattern, (ROOT / file).read_text(encoding="utf-8"), re.M)[1] == __version__
