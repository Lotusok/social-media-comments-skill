"""Where cookies and the Chrome profile live."""

from __future__ import annotations

import os
from pathlib import Path


def home() -> Path:
    """SOCIALFETCH_HOME overrides ~/.socialfetch (useful in sandboxes)."""
    return Path(os.environ.get("SOCIALFETCH_HOME") or Path.home() / ".socialfetch").expanduser()


def cookies_file() -> Path:
    return home() / "cookies.json"


def chrome_profile() -> Path:
    return home() / "chrome-profile"
