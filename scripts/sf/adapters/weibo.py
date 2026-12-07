"""Weibo comment adapter (cookie-based; needs a logged-in account)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Callable

from ..models import Comment, Post
from ..net import Http, ScrapeError
from ..platforms import Target

BASE62 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
PAGE = 20


def base62_to_mid(token: str) -> str:
    if token.isdigit():
        return token
    num = 0
    for ch in token:
        num = num * 62 + BASE62.index(ch)
    return str(num)


def _clean(text: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", text or "")
    text = re.sub(r"<[^>]+>", "", text)
    return text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").strip()


def _ts(raw: str) -> str:
    if not raw:
        return ""
    for fmt in ("%a %b %d %H:%M:%S %z %Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(raw, fmt).astimezone().isoformat(timespec="seconds")
        except ValueError:
            continue
    return raw


def fetch(
    target: Target,
    http: Http,
    limit: int = 100,
    with_subs: bool = False,
    progress: Callable[[str], None] = lambda _: None,
    **_: object,
) -> tuple[Post, list[Comment]]:
    mid = base62_to_mid(target.key)
    if not http.jar.has("weibo"):
        raise ScrapeError(
            "微博需要登录态",
            hint="先运行 `socialfetch login weibo` 扫码登录，或把浏览器 Cookie 写入 cookies.json 的 weibo 字段。",
        )

    meta = http.get_json(
        f"https://weibo.com/ajax/statuses/show?id={mid}",
        platform="weibo",
        headers={"Referer": f"https://weibo.com/{mid}", "X-Requested-With": "XMLHttpRequest"},
    )
    data = meta.get("data") or meta
    if not data.get("id") and not data.get("text_raw"):
        raise ScrapeError("微博正文读取失败（登录态可能已过期）", hint="重新运行 `socialfetch login weibo`。")
    post = Post(
        platform="weibo",
        id=str(data.get("id") or mid),
        url=f"https://m.weibo.cn/detail/{mid}",
        title="",
        author=(data.get("user") or {}).get("screen_name", ""),
        author_id=str((data.get("user") or {}).get("id", "")),
        text=_clean(data.get("text_raw") or data.get("text", "")),
        created_at=_ts(data.get("created_at", "")),
        like_count=data.get("attitudes_count"),
        comment_count=data.get("comments_count"),
    )
    post.title = (post.text or "").replace("\n", " ")[:60]

    progress(f"微博 @{post.author} 共 {post.comment_count} 条评论，开始抓取…")
    comments: list[Comment] = []
    max_id = "0"
    while len(comments) < limit:
        url = (
            f"https://weibo.com/ajax/statuses/buildComments?id={mid}&is_repost=0"
            f"&is_asc=0&max_id={max_id}&count={PAGE}&flow=0"
        )
        payload = http.get_json(
            url, platform="weibo", headers={"Referer": f"https://weibo.com/{mid}", "X-Requested-With": "XMLHttpRequest"}
        )
        batch = payload.get("data") or []
        if not batch:
            break
        for item in batch:
            if len(comments) >= limit:
                break
            comments.append(_norm(item, post))
            if with_subs and item.get("total_number"):
                comments.extend(_fetch_subs(item, post, http, limit - len(comments)))
        new_max = payload.get("max_id") or payload.get("max_id_str")
        if not new_max or str(new_max) == str(max_id):
            break
        max_id = str(new_max)
    progress(f"微博完成：{len(comments)} 条")
    return post, comments


def _norm(item: dict, post: Post, parent_id: str = "", is_sub: bool = False) -> Comment:
    user = item.get("user") or {}
    return Comment(
        platform="weibo",
        post_id=post.id,
        post_url=post.url,
        post_title=post.title,
        comment_id=str(item.get("id") or item.get("idstr") or ""),
        parent_id=parent_id,
        root_id=parent_id,
        is_sub=is_sub,
        author=user.get("screen_name", ""),
        author_id=str(user.get("id", "")),
        text=_clean(item.get("text_raw") or item.get("text", "")),
        like_count=item.get("like_counts") or item.get("like_count"),
        reply_count=item.get("total_number"),
        created_at=_ts(item.get("created_at", "")),
        location=item.get("ip_location", ""),
    )


def _fetch_subs(root: dict, post: Post, http: Http, budget: int) -> list[Comment]:
    out: list[Comment] = []
    root_id = str(root.get("id"))
    max_id = "0"
    while len(out) < budget:
        url = (
            f"https://weibo.com/ajax/statuses/buildComments?is_repost=0&is_asc=0&flow=0"
            f"&id={root_id}&mid={root_id}&max_id={max_id}&count={PAGE}&theme=dark&is_child=1"
        )
        payload = http.get_json(url, platform="weibo", headers={"Referer": post.url})
        batch = payload.get("data") or []
        if not batch:
            break
        out.extend(_norm(item, post, parent_id=root_id, is_sub=True) for item in batch)
        new_max = payload.get("max_id")
        if not new_max or str(new_max) == str(max_id):
            break
        max_id = str(new_max)
    return out[:budget]


def search(
    keyword: str,
    http: Http,
    limit: int = 10,
    progress: Callable[[str], None] = lambda _: None,
) -> list[Post]:
    """Keyword search through the mobile container API (cookie required)."""
    from urllib.parse import quote

    if not http.jar.has("weibo"):
        raise ScrapeError(
            "微博搜索需要登录态",
            hint="先运行 `socialfetch login weibo` 扫码登录后再搜索。",
        )
    posts: list[Post] = []
    seen: set[str] = set()
    page = 1
    while len(posts) < limit and page <= 10:
        container = quote(f"100103type=1&q={keyword}")
        url = (
            f"https://m.weibo.cn/api/container/getIndex?containerid={container}"
            f"&page_type=searchall&page={page}"
        )
        data = http.get_json(url, platform="weibo", headers={"Referer": "https://m.weibo.cn/"})
        cards = (data.get("data") or {}).get("cards") or []
        if not cards:
            break
        for card in cards:
            mblog = card.get("mblog") or {}
            mid = str(mblog.get("id") or "")
            if not mid or mid in seen:
                continue
            seen.add(mid)
            user = mblog.get("user") or {}
            posts.append(
                Post(
                    platform="weibo",
                    id=mid,
                    url=f"https://m.weibo.cn/detail/{mid}",
                    title=_clean(mblog.get("text", ""))[:60],
                    author=user.get("screen_name", ""),
                    author_id=str(user.get("id", "")),
                    text=_clean(mblog.get("text", "")),
                    created_at=_ts(mblog.get("created_at", "")),
                    like_count=mblog.get("attitudes_count"),
                    comment_count=mblog.get("comments_count"),
                    extra={"keyword": keyword},
                )
            )
        progress(f"微博搜索第 {page} 页，累计 {len(posts)} 条")
        if len(cards) < 10:
            break
        page += 1
    return posts[:limit]
