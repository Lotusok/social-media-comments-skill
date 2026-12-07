#!/usr/bin/env python3
"""Create .venv next to this skill and install the two dependencies.

Cross-platform: macOS / Linux / Windows. Safe to re-run.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import venv

ROOT = pathlib.Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def deps_ok(python: pathlib.Path) -> bool:
    if not python.exists():
        return False
    result = subprocess.run(
        [str(python), "-c", "import playwright, requests"], capture_output=True
    )
    return result.returncode == 0


def main() -> int:
    print(f"技能目录：{ROOT}")
    if deps_ok(PYTHON):
        print(f"依赖已就绪：{PYTHON}")
        return 0
    if not PYTHON.exists():
        print("创建虚拟环境 .venv …")
        venv.EnvBuilder(with_pip=True, clear=False).create(VENV)
    print("安装 playwright / requests …")
    subprocess.check_call(
        [str(PYTHON), "-m", "pip", "install", "-q", "--disable-pip-version-check",
         "-r", str(ROOT / "scripts" / "requirements.txt")]
    )
    print(f"完成：{PYTHON}")
    print(f"下一步：{PYTHON} {ROOT / 'scripts' / 'socialfetch.py'} doctor")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
