"""Keyword search: 关键词 -> 若干条内容 -> 逐条抓评论。

API 型平台直接调搜索接口；签名平台用浏览器打开搜索页，读页面自己的搜索响应。
公众号没有公开的关键词检索接口（搜狗微信已被反爬封死），这里明确报错。
"""

from __future__ import annotations

import html as htmllib
import re
from typing import Any, Callable, Iterator
from urllib.parse import quote

from .browser import BrowserSession, walk_lists
from .models import Post
from .net import Http, ScrapeError
from .platforms import PLATFORM_LABELS, Target

SUPPORTED = ("bilibili", "weibo", "zhihu", "xiaohongshu", "douyin", "kuaishou")
BROWSER_SEARCH = {"zhihu", "xiaohongshu", "douyin", "kuaishou"}
NO_KEYWORD_SEARCH = {
    "wechat": (
        "公众号没有可用的关键词检索接口",
        "搜狗微信搜索已被反爬封锁，微信客户端内的搜索不对外开放。"
        "公众号只能按文章链接抓：把具体文章 URL 直接传给 socialfetch。",
    )
}


def _plain(text: Any) -> str:
    raw = str(text or "")
    raw = re.sub(r"<br\s*/?>", "\n", raw)
    raw = re.sub(r"<[^>]+>", "", raw)
    return htmllib.unescape(raw).strip()


def _iter_dicts(node: Any, depth: int = 0) -> Iterator[dict[str, Any]]:
    if depth > 8:
        return
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_dicts(value, depth + 1)
    elif isinstance(node, list):
        for value in node:
            yield from _iter_dicts(value, depth + 1)


def _posts_from(payloads: list[Any], platform: str, keyword: str) -> list[Post]:
    posts: list[Post] = []
    seen: set[str] = set()
    for payload in payloads:
        for post in _PARSERS[platform](payload, keyword):
            if post.id and post.id not in seen:
                seen.add(post.id)
                posts.append(post)
    return posts


# -- 各平台搜索响应解析 ----------------------------------------------------


def _zhihu(payload: Any, keyword: str) -> list[Post]:
    out: list[Post] = []
    for node in _iter_dicts(payload):
        obj = node.get("object")
        if not isinstance(obj, dict):
            continue
        api_url = str(obj.get("url") or "")
        m = re.search(r"/(answers|articles)/(\d+)", api_url)
        if not m:
            continue
        kind, oid = m.group(1), m.group(2)
        url = (
            f"https://www.zhihu.com/answer/{oid}"
            if kind == "answers"
            else f"https://zhuanlan.zhihu.com/p/{oid}"
        )
        out.append(
            Post(
                platform="zhihu",
                id=oid,
                url=url,
                title=_plain(obj.get("title") or (obj.get("question") or {}).get("name", "")),
                author=(obj.get("author") or {}).get("name", ""),
                text=_plain(obj.get("excerpt", "")),
                created_at=str(obj.get("created_time", "")),
                like_count=obj.get("voteup_count"),
                comment_count=obj.get("comment_count"),
                extra={"keyword": keyword},
            )
        )
    return out


def _xiaohongshu(payload: Any, keyword: str) -> list[Post]:
    out: list[Post] = []
    for card in walk_lists(payload, {"items", "notes"}):
        note = card.get("note_card") if isinstance(card.get("note_card"), dict) else card
        note_id = str(note.get("note_id") or note.get("id") or "")
        if not note_id:
            continue
        interact = note.get("interact_info") or {}
        out.append(
            Post(
                platform="xiaohongshu",
                id=note_id,
                url=f"https://www.xiaohongshu.com/explore/{note_id}",
                title=_plain(note.get("display_title") or note.get("title", "")),
                author=(note.get("user") or {}).get("nickname", ""),
                text=_plain(note.get("desc", "")),
                like_count=_num(interact.get("liked_count")),
                comment_count=_num(interact.get("comment_count")),
                extra={"keyword": keyword},
            )
        )
    return out


def _douyin(payload: Any, keyword: str) -> list[Post]:
    out: list[Post] = []
    for node in _iter_dicts(payload):
        aweme = node.get("aweme_info")
        if not isinstance(aweme, dict):
            continue
        aweme_id = str(aweme.get("aweme_id") or "")
        if not aweme_id:
            continue
        stats = aweme.get("statistics") or {}
        out.append(
            Post(
                platform="douyin",
                id=aweme_id,
                url=f"https://www.douyin.com/video/{aweme_id}",
                title=_plain(aweme.get("desc", ""))[:80],
                author=(aweme.get("author") or {}).get("nickname", ""),
                text=_plain(aweme.get("desc", "")),
                created_at=str(aweme.get("create_time", "")),
                like_count=stats.get("digg_count"),
                comment_count=stats.get("comment_count"),
                extra={"keyword": keyword},
            )
        )
    return out


def _kuaishou(payload: Any, keyword: str) -> list[Post]:
    out: list[Post] = []
    for node in _iter_dicts(payload):
        caption = node.get("caption")
        pid = node.get("photoId") or node.get("id")
        if not caption or not pid or "photoId" not in node and "manifest" not in node:
            continue
        out.append(
            Post(
                platform="kuaishou",
                id=str(pid),
                url=f"https://www.kuaishou.com/short-video/{pid}",
                title=_plain(caption)[:80],
                author=(node.get("user") or {}).get("name", "") or node.get("userName", ""),
                text=_plain(caption),
                like_count=node.get("likeCount"),
                comment_count=node.get("commentCount"),
                extra={"keyword": keyword},
            )
        )
    return out


def _num(value: Any) -> int | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if text.endswith("万"):
        try:
            return int(float(text[:-1]) * 10000)
        except ValueError:
            return None
    try:
        return int(float(text))
    except ValueError:
        return None


_PARSERS: dict[str, Callable[[Any, str], list[Post]]] = {
    "zhihu": _zhihu,
    "xiaohongshu": _xiaohongshu,
    "douyin": _douyin,
    "kuaishou": _kuaishou,
}

SEARCH_SPECS: dict[str, dict[str, Any]] = {
    "zhihu": {
        "url": "https://www.zhihu.com/search?type=content&q={kw}",
        "patterns": [r"/api/v4/search_v3", r"/api/v4/search"],
    },
    "xiaohongshu": {
        "url": "https://www.xiaohongshu.com/search_result?keyword={kw}&type=51",
        "patterns": [r"/api/sns/web/v1/search/notes", r"/api/sns/web/v1/search/onebox"],
    },
    "douyin": {
        "url": "https://www.douyin.com/search/{kw}?type=general",
        "patterns": [r"/aweme/v1/web/general/search/single", r"/aweme/v1/web/search/item"],
    },
    "kuaishou": {
        "url": "https://www.kuaishou.com/search/video?searchKey={kw}",
        "patterns": [r"/graphql", r"/rest/wd/search"],
    },
}


def search(
    platform: str,
    keyword: str,
    limit: int = 10,
    http: Http | None = None,
    browser: BrowserSession | None = None,
    progress: Callable[[str], None] = lambda _: None,
) -> list[Post]:
    if platform in NO_KEYWORD_SEARCH:
        message, hint = NO_KEYWORD_SEARCH[platform]
        raise ScrapeError(message, hint=hint)
    if platform not in SUPPORTED:
        raise ScrapeError(f"该平台暂不支持关键词搜索：{platform}")

    if platform == "bilibili":
        assert http is not None
        from .adapters import bilibili

        return bilibili.search(keyword, http, limit=limit, progress=progress)
    if platform == "weibo":
        assert http is not None
        from .adapters import weibo

        return weibo.search(keyword, http, limit=limit, progress=progress)

    if browser is None:
        raise ScrapeError(
            f"{PLATFORM_LABELS[platform]}搜索需要浏览器",
            hint="不要加 --browser off；默认会自动连接或启动 Chrome。",
        )

    spec = SEARCH_SPECS[platform]
    progress(f"{PLATFORM_LABELS[platform]}：搜索「{keyword}」…")
    captured = browser.capture(
        spec["url"].format(kw=quote(keyword, safe="")),
        spec["patterns"],
        limit=10,
        max_scrolls=10,
        idle_rounds=3,
    )
    posts = _posts_from([c.body for c in captured], platform, keyword)
    if not posts:
        raise ScrapeError(
            "搜索没有拿到结果",
            hint=(
                "多半是未登录或触发风控。先 `socialfetch login "
                f"{platform}`，或用 --browser cdp 接管日常 Chrome，再加 --debug 看捕获了什么。"
            ),
        )
    return posts[:limit]


def parse_search_payloads(payloads: list[Any], platform: str, keyword: str) -> list[Post]:
    """Exposed for tests: turn captured search JSON into Posts."""
    return _posts_from(payloads, platform, keyword)


def target_for(post: Post) -> Target:
    return Target(post.platform, post.url, post.id, "post")
