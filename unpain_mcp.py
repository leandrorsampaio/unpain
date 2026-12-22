#!/usr/bin/env python3
"""Connects an AI assistant to UnPAIN. The assistant's app starts this; you do not.

Settings › AI assistant shows what to paste where. The guide is docs/AI-ASSISTANT.md.
The data folder is FA_ROOT, else the one .data-folder names, else this folder.
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    if not os.environ.get("FA_ROOT") and (HERE / ".data-folder").exists():
        os.environ["FA_ROOT"] = (HERE / ".data-folder").read_text(encoding="utf-8").strip()
    root = Path(os.environ.get("FA_ROOT") or HERE)
    if not root.is_dir():
        sys.exit("The data folder does not exist: %s (set in FA_ROOT or .data-folder)" % root)
    sys.path.insert(0, str(HERE))
    from pipeline import mcp_server     # after FA_ROOT: pipeline.util reads it at import
    return mcp_server.serve()


if __name__ == "__main__":
    sys.exit(main())
