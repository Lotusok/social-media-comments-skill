"""Canonical data model shared by every platform adapter."""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


# Stable column order for every exported table.
COMMENT_FIELDS = [
    "platform",
    "post_id",
    "post_url",
    "post_title",
    "comment_id",
    "parent_id",
    "root_id",
    "is_sub",
    "author",
    "author_id",
    "text",
    "like_count",
    "reply_count",
    "created_at",
    "location",
    "media",
    "collected_at",
]


NUMERIC_FIELDS = {"like_count", "reply_count"}


@dataclass
class Post:
    """The thing whose comment section we are harvesting."""

    platform: str
    id: str
    url: str
    title: str = ""
    author: str = ""
    author_id: str = ""
    text: str = ""
    created_at: str = ""
    like_count: int | None = None
    comment_count: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Comment:
    platform: str
    post_id: str
    post_url: str
    post_title: str
    comment_id: str
    text: str
    author: str = ""
    author_id: str = ""
    parent_id: str = ""
    root_id: str = ""
    is_sub: bool = False
    like_count: int | None = None
    reply_count: int | None = None
    created_at: str = ""
    location: str = ""
    media: str = ""
    collected_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    )

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Comment":
        data = {k: row.get(k) for k in COMMENT_FIELDS}
        data["is_sub"] = str(data.get("is_sub", "0")) in ("1", "子评论", "True", "true")
        for key in ("like_count", "reply_count"):
            value = data.get(key)
            if isinstance(value, str):
                data[key] = int(value) if value.strip().lstrip("-").isdigit() else None
        return cls(**data)

    def to_row(self) -> dict[str, Any]:
        row = asdict(self)
        row["media"] = " ".join(self.media) if isinstance(self.media, (list, tuple)) else self.media
        row["is_sub"] = "1" if self.is_sub else "0"
        out: dict[str, Any] = {}
        for key in COMMENT_FIELDS:
            value = row.get(key)
            # 数字列保持 int/None，别在 clean_text 里变成字符串
            out[key] = value if key in NUMERIC_FIELDS else clean_text(value)
        return out


_WS = re.compile(r"[ \t\u3000]+")
_NL = re.compile(r"\n{3,}")


def clean_text(value: Any) -> str:
    """Flatten whitespace so CSV/Markdown rows stay one physical line."""
    if value is None:
        return ""
    text = str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _WS.sub(" ", text)
    text = _NL.sub("\n\n", text)
    return text.strip()


def dedupe(comments: Iterable[Comment]) -> list[Comment]:
    seen: set[str] = set()
    out: list[Comment] = []
    for c in comments:
        key = f"{c.platform}:{c.post_id}:{c.comment_id}"
        if c.comment_id and key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            n += 1
    return n


CSV_COLUMNS: list[tuple[str, str]] = [
    ("platform", "平台"),
    ("post_id", "内容ID"),
    ("post_title", "内容标题"),
    ("post_url", "内容链接"),
    ("comment_id", "评论ID"),
    ("floor", "楼层"),
    ("level", "层级"),
    ("parent_id", "父评论ID"),
    ("root_id", "根评论ID"),
    ("reply_to", "回复对象"),
    ("is_sub", "评论类型"),
    ("author", "作者"),
    ("author_id", "作者ID"),
    ("text", "评论内容"),
    ("like_count", "点赞数"),
    ("reply_count", "回复数"),
    ("created_at", "发布时间"),
    ("location", "IP属地"),
    ("media", "图片链接"),
    ("collected_at", "采集时间"),
]


def thread_rows(comments: Iterable[Comment]) -> list[dict[str, Any]]:
    """Order comments as threads and add human-readable parent links.

    Root comments get 楼层 = 1,2,3...; their replies inherit the floor and get
    层级 = 2 plus 回复对象 = the author they answered. Orphan replies (parent
    was not captured) are promoted to their own root so nothing is lost.
    """
    items = dedupe(comments)
    by_id = {c.comment_id: c for c in items}
    roots = [c for c in items if not c.is_sub]
    groups: dict[str, list[Comment]] = {c.comment_id: [] for c in roots}
    for c in items:
        if not c.is_sub:
            continue
        rid = c.root_id or c.parent_id
        if rid in groups:
            groups[rid].append(c)
        else:
            roots.append(c)
            groups[c.comment_id] = []

    rows: list[dict[str, Any]] = []
    for floor, root in enumerate(roots, 1):
        row = root.to_row()
        row.update(floor=floor, level=1, reply_to="", is_sub="根评论")
        rows.append(row)
        for sub in groups.get(root.comment_id, []):
            srow = sub.to_row()
            parent = by_id.get(sub.parent_id)
            srow.update(floor=floor, level=2, reply_to=parent.author if parent else "", is_sub="子评论")
            rows.append(srow)
    return rows


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    """Write the Chinese-headed table. `rows` should come from thread_rows()."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([label for _, label in CSV_COLUMNS])
        for row in rows:
            writer.writerow(["" if row.get(key) is None else row.get(key) for key, _ in CSV_COLUMNS])


def enrich_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Re-apply thread ordering to already-serialized (English-keyed) rows."""
    comments = [Comment.from_row(r) for r in rows]
    return thread_rows(comments)


def load_jsonl_ids(path: Path) -> set[str]:
    """Existing comment ids, for resume."""
    if not path.exists():
        return set()
    ids: set[str] = set()
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                ids.add(str(json.loads(line).get("comment_id", "")))
            except json.JSONDecodeError:
                continue
    return ids


def write_markdown(path: Path, post: Post, rows: list[dict[str, Any]], limit: int = 50) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    roots = [r for r in rows if r.get("level") == 1]
    lines = [
        f"# {post.title or post.id}",
        "",
        f"- 平台：{post.platform}",
        f"- 链接：{post.url}",
        f"- 作者：{post.author}",
        f"- 正文：{(post.text or '')[:200]}",
        f"- 采集：{len(roots)} 条根评论、{len(rows) - len(roots)} 条子评论",
        "",
        "| 楼层 | 层级 | 作者 | 点赞 | 评论内容 |",
        "|---|---|---|---|---|",
    ]
    shown = 0
    for row in rows:
        if shown >= limit:
            break
        shown += 1
        author = str(row.get("author", "")).replace("|", "\\|")
        text = str(row.get("text", "")).replace("|", "\\|").replace("\n", " ")
        if len(text) > 110:
            text = text[:110] + "…"
        if row.get("level") == 2:
            target = str(row.get("reply_to") or "").replace("|", "\\|")
            text = f"└ 回复 @{target}：{text}" if target else f"└ {text}"
            floor = ""
        else:
            floor = str(row.get("floor", ""))
        lines.append(f"| {floor} | {'根' if row.get('level') == 1 else '子'} | {author} | {row.get('like_count') or ''} | {text} |")
    if len(rows) > limit:
        lines.append(f"\n> 仅显示前 {limit} 条，完整数据见 CSV/JSONL。")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
