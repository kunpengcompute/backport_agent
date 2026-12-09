#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-install entrypoint for backport_agent unified CLI."""

import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backport_agent.cli.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(prog=Path(sys.argv[0]).name))
