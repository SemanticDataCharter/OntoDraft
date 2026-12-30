"""The ``ontodraft`` command. It runs OntoDraft on this machine with Docker Compose."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from ontodraft import __version__

PROJECT = "ontodraft-app"  # not "ontodraft": a clone of the repository uses that name
IMAGE = f"ghcr.io/semanticdatacharter/ontodraft:{__version__}"
DEFAULT_PORT = 8642
HERE = Path(__file__).parent


def settings_path() -> Path:
    """Where the user's settings are, on this system."""
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "ontodraft" / "settings.env"


def ensure_settings() -> bool:
    """Write the settings file if there is none, readable by its owner only."""
    path = settings_path()
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write((HERE / "settings.env").read_bytes())
    return True


def has_key() -> bool:
    for line in settings_path().read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "ONTODRAFT_LLM_API_KEY":
            return bool(value.strip())
    return False


def compose(*args: str, port: int = DEFAULT_PORT) -> int:
    """Run ``docker compose`` on the packaged file, and return its exit code."""
    env = {
        **os.environ,
        "ONTODRAFT_IMAGE": os.environ.get("ONTODRAFT_IMAGE", IMAGE),
        "ONTODRAFT_PORT": str(port),
        "ONTODRAFT_SETTINGS": str(settings_path()),
    }
    command = ["docker", "compose", "-p", PROJECT, "-f", str(HERE / "compose.yaml"), *args]
    return subprocess.run(command, env=env).returncode


def docker_problem() -> str | None:
    """What is missing to run Docker Compose, or None."""
    if shutil.which("docker") is None:
        return "Docker was not found. Install it from https://docs.docker.com/get-docker/"
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if subprocess.run(["docker", "compose", "version"], **quiet).returncode:
        return "Docker Compose 2 was not found: https://docs.docker.com/compose/install/"
    if subprocess.run(["docker", "info"], **quiet).returncode:
        return "Docker is not running, or you may not use it. Start it and try again."
    return None


def up(port: int) -> int:
    if ensure_settings():
        print(f"Created your settings file: {settings_path()}")
    code = compose("up", "--detach", "--wait", port=port)
    if code:
        print("OntoDraft did not start. `ontodraft logs` may say why.", file=sys.stderr)
        return code
    print(f"\nOntoDraft {__version__} is running at http://localhost:{port}")
    if not has_key():
        print(
            "There is no language model key yet, so it cannot draft from documents.\n"
            f"Add one to {settings_path()} and run `ontodraft up` again."
        )
    return 0


def port_number(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 65535:
        raise argparse.ArgumentTypeError("a port is between 1 and 65535")
    return number


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="ontodraft",
        description="Draft an ontology from your documents, then finish it in a graph editor.",
    )
    top.add_argument("--version", action="version", version=f"ontodraft {__version__}")
    commands = top.add_subparsers(dest="command", required=True)
    start = commands.add_parser("up", help="start OntoDraft, or restart it with new settings")
    start.add_argument(
        "--port", type=port_number, default=DEFAULT_PORT, help="default: %(default)s"
    )
    commands.add_parser("down", help="stop OntoDraft and keep your ontologies")
    commands.add_parser("status", help="show what is running")
    logs = commands.add_parser("logs", help="show the logs")
    logs.add_argument("--follow", action="store_true", help="keep showing new lines")
    commands.add_parser("settings", help="print where the settings file is")
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "settings":
        ensure_settings()
        print(settings_path())
        return 0
    problem = docker_problem()
    if problem:
        print(problem, file=sys.stderr)
        return 1
    if args.command == "up":
        return up(args.port)
    ensure_settings()  # Compose reads the file for every command
    if args.command == "down":
        return compose("down")
    if args.command == "status":
        return compose("ps")
    return compose("logs", "--tail", "200", *(["--follow"] if args.follow else []))
