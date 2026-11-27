# -*- coding: utf-8 -*-
"""Support `python3 -m backport_agent ...` zero-install execution."""

import sys

from backport_agent.cli.app import main

if __name__ == "__main__":
    sys.exit(main())
