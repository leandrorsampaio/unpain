"""What a person pastes into their AI app so that it can start unpain_mcp.py.

The commands name this installation and this data folder in full. An AI app starts the program from
a folder of its own choosing, so a relative path, or "python", would be somebody else's.
"""
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from .util import ROOT

CODE_ROOT = Path(__file__).resolve().parent.parent
NAME = "unpain"


def _program(executable, frozen):
    """The command that starts the assistant server, as (command, arguments)."""
    executable = Path(executable)
    if frozen:      # the desktop build puts a second program next to the app, see desktop/unpain.spec
        return str(executable.with_name("unpain-mcp" + executable.suffix)), []
    return str(executable), [str(CODE_ROOT / "unpain_mcp.py")]


def _desktop_config(platform):
    """Where Claude Desktop keeps the file its "Edit Config" button opens."""
    if platform == "darwin":
        return "~/Library/Application Support/Claude/claude_desktop_config.json"
    if platform.startswith("win"):
        return r"%APPDATA%\Claude\claude_desktop_config.json"
    return "~/.config/Claude/claude_desktop_config.json"


def describe(executable=None, frozen=None, platform=None, root=None):
    platform = platform or sys.platform
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    command, arguments = _program(executable or sys.executable, frozen)
    environment = {"FA_ROOT": os.path.abspath(root or ROOT)}
    entry = {"command": command, "args": arguments, "env": environment}
    line = ["claude", "mcp", "add", "--env", "FA_ROOT=" + environment["FA_ROOT"], "--transport", "stdio",
            "--scope", "user", NAME, "--", command, *arguments]
    # macOS runs a downloaded app from a random, temporary place until it is moved to Applications.
    temporary = frozen and platform == "darwin" and \
        ("/AppTranslocation/" in command or command.startswith("/Volumes/"))
    return {"name": NAME, "command": command, "args": arguments, "env": environment,
            "claude_code": subprocess.list2cmdline(line) if platform.startswith("win") else shlex.join(line),
            "claude_desktop": json.dumps({"mcpServers": {NAME: entry}}, indent=2, ensure_ascii=False),
            "claude_desktop_file": _desktop_config(platform), "move_app_first": bool(temporary)}
