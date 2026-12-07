#!/usr/bin/env bash
# macOS / Linux wrapper. Windows: run `python scripts\bootstrap.py`.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$here/bootstrap.py"
