#!/usr/bin/env python3
"""打包成可分享的 zip：排除 .venv / 缓存 / 输出 / cookie。

    python3 scripts/package.py            # 输出到当前目录 social-comments-skill.zip
    python3 scripts/package.py -o /tmp/x.zip
"""

from __future__ import annotations

import argparse
import pathlib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXCLUDE_DIRS = {".venv", "__pycache__", "output", ".socialfetch", "node_modules", ".git"}
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".DS_Store", ".zip"}
EXCLUDE_NAMES = {"cookies.json"}


def iter_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in EXCLUDE_DIRS for part in rel.parts):
            continue
        if path.suffix in EXCLUDE_SUFFIX or path.name in EXCLUDE_NAMES:
            continue
        files.append(path)
    return files


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("-o", "--out", default="social-comments-skill.zip")
    args = parser.parse_args()
    out = pathlib.Path(args.out).expanduser().resolve()

    files = iter_files()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            arc = pathlib.Path("social-comments") / path.relative_to(ROOT)
            zf.write(path, arc.as_posix())

    size_mb = out.stat().st_size / 1024 / 1024
    print(f"已打包 {len(files)} 个文件 → {out}（{size_mb:.1f} MB）")
    print("不含 .venv（对方跑 bootstrap 重建）、不含 cookies.json（里面有你的登录凭证）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
