"""Browser-backed adapters: 小红书 / 抖音 / 知乎 / 快手.

Each spec says which XHR endpoints carry comments and how to map their JSON
into the canonical Comment model. Field names are read defensively because
these sites rename things; `walk_lists` finds the payload wherever it nests.
"""

from __future__ import annotations

import html as htmllib
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from ..browser import BrowserSession, walk_lists
from ..models import Comment, Post
from ..net import ScrapeError
from ..platforms import Target


def _ts(value: Any) -> str:
    try:
        epoch = float(value)
    except (TypeError, ValueError):
        return str(value or "")
    if epoch > 1e11:  # milliseconds
        epoch /= 1000
    if epoch <= 0:
        return ""
    return datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")


def _text(value: Any) -> str:
    raw = str(value or "")
    raw = re.sub(r"<br\s*/?>", "\n", raw)
    raw = re.sub(r"<[^>]+>", "", raw)
    return htmllib.unescape(raw).strip()


def _first(item: dict, *keys: str, default: str = "") -> str:
    for key in keys:
        value = item.get(key)
        if value not in (None, ""):
            return str(value)
    return default


def _user(item: dict, *keys: str) -> tuple[str, str]:
    for key in keys:
        node = item.get(key)
        if isinstance(node, dict):
            name = node.get("nickname") or node.get("name") or node.get("screen_name") or ""
            uid = node.get("user_id") or node.get("id") or node.get("uid") or ""
            return str(name), str(uid)
    return "", ""


# -- per-platform mappers -------------------------------------------------


def _xhs(item: dict, post: Post, parent: str = "") -> Comment:
    name, uid = _user(item, "user_info", "user")
    return Comment(
        platform="xiaohongshu",
        post_id=post.id,
        post_url=post.url,
        post_title=post.title,
        comment_id=_first(item, "id", "comment_id"),
        parent_id=parent,
        root_id=parent,
        is_sub=bool(parent),
        author=name,
        author_id=uid,
        text=_text(item.get("content")),
        like_count=item.get("like_count"),
        reply_count=item.get("sub_comment_count"),
        created_at=_ts(item.get("create_time")),
        location=_first(item, "ip_location"),
    )


def _douyin(item: dict, post: Post, parent: str = "") -> Comment:
    name, uid = _user(item, "user", "author")
    return Comment(
        platform="douyin",
        post_id=post.id,
        post_url=post.url,
        post_title=post.title,
        comment_id=_first(item, "cid", "comment_id", "id"),
        parent_id=parent,
        root_id=parent,
        is_sub=bool(parent),
        author=name,
        author_id=uid,
        text=_text(item.get("text")),
        like_count=item.get("digg_count"),
        reply_count=item.get("reply_comment_total"),
        created_at=_ts(item.get("create_time")),
        location=_first(item, "ip_label"),
    )


def _zhihu(item: dict, post: Post, parent: str = "") -> Comment:
    name, uid = _user(item, "author", "user")
    return Comment(
        platform="zhihu",
        post_id=post.id,
        post_url=post.url,
        post_title=post.title,
        comment_id=_first(item, "id", "comment_id"),
        parent_id=parent or _first(item, "reply_comment_id"),
        root_id=parent,
        is_sub=bool(parent),
        author=name,
        author_id=uid,
        text=_text(item.get("content")),
        like_count=item.get("like_count"),
        reply_count=item.get("reply_count"),
        created_at=_ts(item.get("created_time")),
    )


def _kuaishou(item: dict, post: Post, parent: str = "") -> Comment:
    name, uid = _user(item, "author", "user")
    return Comment(
        platform="kuaishou",
        post_id=post.id,
        post_url=post.url,
        post_title=post.title,
        comment_id=_first(item, "id", "commentId"),
        parent_id=parent,
        root_id=parent,
        is_sub=bool(parent),
        author=name,
        author_id=uid,
        text=_text(item.get("content") or item.get("text")),
        like_count=item.get("likeCount") or item.get("like_count"),
        reply_count=item.get("subCommentCount"),
        created_at=_ts(item.get("createTime") or item.get("create_time")),
    )


@dataclass
class BrowserSpec:
    platform: str
    patterns: list[str]
    list_keys: set[str]
    mapper: Callable[..., Comment]
    detail_keys: tuple[str, ...] = ()


SPECS: dict[str, BrowserSpec] = {
    "xiaohongshu": BrowserSpec(
        platform="xiaohongshu",
        patterns=[r"/api/sns/web/v2/comment/page", r"/api/sns/web/v2/comment/sub/page", r"/api/sns/web/v1/feed"],
        list_keys={"comments"},
        mapper=_xhs,
        detail_keys=("note_card",),
    ),
    "douyin": BrowserSpec(
        platform="douyin",
        patterns=[r"/aweme/v1/web/comment/list", r"/aweme/v1/web/aweme/detail"],
        list_keys={"comments"},
        mapper=_douyin,
        detail_keys=("aweme_detail",),
    ),
    "zhihu": BrowserSpec(
        platform="zhihu",
        patterns=[r"/api/v4/(answers|articles|questions)/\d+/comments", r"/api/v4/comment_v2"],
        list_keys={"data"},
        mapper=_zhihu,
    ),
    "kuaishou": BrowserSpec(
        platform="kuaishou",
        patterns=[r"/graphql", r"/rest/wd/photo/comment", r"/rest/wd/photo/info"],
        list_keys={"comments", "commentList"},
        mapper=_kuaishou,
    ),
}


def _find_detail(payloads: list[Any], keys: tuple[str, ...]) -> dict[str, Any]:
    """Locate a nested detail object such as xhs `note_card` / douyin `aweme_detail`."""
    stack = list(payloads)
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            for key in keys:
                if isinstance(node.get(key), dict):
                    return node[key]
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return {}


def _post_meta(target: Target, payloads: list[Any], page_title: str) -> dict[str, str]:
    detail = _find_detail(payloads, SPECS[target.platform].detail_keys)
    if target.platform == "xiaohongshu":
        return {
            "title": detail.get("display_title") or detail.get("title") or page_title,
            "author": (detail.get("user") or {}).get("nickname", ""),
            "text": detail.get("desc", ""),
        }
    if target.platform == "douyin":
        return {
            "title": (detail.get("desc", "") or page_title).split("\n")[0][:80],
            "author": (detail.get("author") or {}).get("nickname", ""),
            "text": detail.get("desc", ""),
        }
    return {"title": page_title, "author": "", "text": ""}


def fetch(
    target: Target,
    session: BrowserSession,
    limit: int = 100,
    progress: Callable[[str], None] = lambda _: None,
    debug: bool = False,
) -> tuple[Post, list[Comment]]:
    spec = SPECS.get(target.platform)
    if spec is None:
        raise ScrapeError(f"暂不支持浏览器采集：{target.platform}")

    max_scrolls = max(8, min(60, limit // 8 + 5))
    progress(f"{target.platform}：打开页面并滚动加载（最多 {max_scrolls} 屏）…")
    captured = session.capture(
        target.url,
        spec.patterns,
        limit=max_scrolls,
        max_scrolls=max_scrolls,
        idle_rounds=4,
    )
    if not captured:
        raise ScrapeError(
            "没有捕获到评论接口数据",
            hint=(
                "可能原因：未登录 / 触发风控 / 页面结构变化。先运行 "
                f"`socialfetch login {target.platform}` 在同一个 Chrome 配置里登录；"
                "或加 --debug 看捕获了哪些请求。"
            ),
        )

    payloads = [c.body for c in captured]
    page_title = ""
    try:
        page_title = session.page.title()
    except Exception:
        pass
    meta = _post_meta(target, payloads, page_title)

    post = Post(
        platform=target.platform,
        id=target.key,
        url=target.url,
        title=meta.get("title", "") or target.key,
        author=meta.get("author", ""),
        text=meta.get("text", ""),
    )

    comments: list[Comment] = []
    for payload in payloads:
        for bucket in walk_lists(payload, spec.list_keys):
            for item in bucket:
                comment = spec.mapper(item, post)
                if not comment.comment_id:
                    continue
                comments.append(comment)
                for sub in item.get("sub_comments") or item.get("reply_comment") or []:
                    if isinstance(sub, dict):
                        child = spec.mapper(sub, post, parent=comment.comment_id)
                        if child.comment_id:
                            comments.append(child)

    # Keep insertion order, drop duplicates across paginated payloads.
    seen: set[str] = set()
    unique = [c for c in comments if not (c.comment_id in seen or seen.add(c.comment_id))]
    if debug:
        progress(f"捕获 {len(captured)} 个响应，解析 {len(unique)} 条评论")
    return post, unique[:limit]
