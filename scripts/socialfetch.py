#!/usr/bin/env python3
"""Entry point. `python3 scripts/socialfetch.py --help`."""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from sf.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
