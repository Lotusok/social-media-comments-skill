"""Bilibili comment adapter.

Uses the WBI-signed endpoint the web player itself calls
(/x/v2/reply/wbi/main). Bilibili shows guests only a 3-comment preview, so a
SESSDATA cookie is what unlocks full pagination.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Callable

from ..models import Comment, Post
from ..net import Http, ScrapeError
from ..platforms import Target
from ..wbi import Wbi

API = "https://api.bilibili.com"
MODES = {"hot": 3, "time": 2, "like": 3}
PAGE_SIZE = 20


def _ts(epoch: int | None) -> str:
    if not epoch:
        return ""
    return datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")


def _location(reply: dict) -> str:
    raw = ((reply.get("reply_control") or {}).get("location") or "")
    for prefix in ("IP属地：", "IP属地:"):
        if raw.startswith(prefix):
            return raw[len(prefix):].strip()
    return raw.strip()


def _pictures(reply: dict) -> str:
    pics = (reply.get("content") or {}).get("pictures") or []
    return " ".join(p.get("img_src", "") for p in pics if p.get("img_src"))


def _norm(reply: dict, post: Post, root_id: str = "", is_sub: bool = False) -> Comment:
    member = reply.get("member") or {}
    return Comment(
        platform="bilibili",
        post_id=post.id,
        post_url=post.url,
        post_title=post.title,
        comment_id=str(reply.get("rpid_str") or reply.get("rpid") or ""),
        parent_id=str(reply.get("parent_str") or reply.get("parent") or (root_id if is_sub else "")),
        root_id=str(reply.get("root_str") or reply.get("root") or root_id),
        is_sub=is_sub,
        author=member.get("uname", ""),
        author_id=str(member.get("mid", "")),
        text=(reply.get("content") or {}).get("message", ""),
        like_count=reply.get("like"),
        reply_count=reply.get("rcount"),
        created_at=_ts(reply.get("ctime")),
        location=_location(reply),
        media=_pictures(reply),
    )


class _Client:
    """Request helper that keeps the buvid cookie and WBI keys fresh."""

    def __init__(self, http: Http, referer: str):
        self.http = http
        self.referer = referer
        self.wbi = Wbi(http)
        self._buvid = self._fetch_buvid()

    def _fetch_buvid(self) -> str:
        try:
            spi = self.http.get_json(f"{API}/x/frontend/finger/spi", platform="bilibili")
            data = spi.get("data") or {}
            return f"buvid3={data.get('b_3', '')}; buvid4={data.get('b_4', '')}"
        except ScrapeError:
            return ""

    def _headers(self) -> dict[str, str]:
        cookie = self._buvid
        user = self.http.jar.get("bilibili")
        if user:
            cookie = f"{cookie}; {user}" if cookie else user
        return {
            "Cookie": cookie,
            "Referer": self.referer,
            "Origin": "https://www.bilibili.com",
        }

    def get(self, params: dict[str, str | int], endpoint: str = "/x/v2/reply/wbi/main",
            retries: int = 2) -> dict:
        signed = self.wbi.sign(params)
        query = "&".join(f"{k}={_q(v)}" for k, v in signed.items())
        last: dict = {}
        for attempt in range(retries):
            last = self.http.get_json(f"{API}{endpoint}?{query}", platform="bilibili",
                                      headers=self._headers())
            if last.get("code") == 0:
                return last
            if last.get("code") in (-352, -412, -403) and attempt + 1 < retries:
                self.wbi = Wbi(self.http)
                self.wbi.mixin_key(force=True)
                continue
            break
        return last


def _q(value: str) -> str:
    from urllib.parse import quote

    return quote(str(value), safe="")


def fetch(
    target: Target,
    http: Http,
    limit: int = 100,
    sort: str = "hot",
    with_subs: bool = False,
    progress: Callable[[str], None] = lambda _: None,
) -> tuple[Post, list[Comment]]:
    key = target.key
    params = f"bvid={key}" if key.startswith("BV") else f"aid={key}"
    info = http.get_json(f"{API}/x/web-interface/view?{params}", platform="bilibili")
    if info.get("code") != 0:
        raise ScrapeError(
            f"B 站视频信息获取失败：{info.get('message')}",
            hint="视频可能已删除、需要登录（充电专属/地区限制）或链接不完整。",
        )
    d = info["data"]
    aid = d["aid"]
    post = Post(
        platform="bilibili",
        id=d.get("bvid", key),
        url=f"https://www.bilibili.com/video/{d.get('bvid', key)}",
        title=d.get("title", ""),
        author=(d.get("owner") or {}).get("name", ""),
        author_id=str((d.get("owner") or {}).get("mid", "")),
        text=d.get("desc", ""),
        created_at=_ts(d.get("pubdate")),
        like_count=(d.get("stat") or {}).get("like"),
        comment_count=(d.get("stat") or {}).get("reply"),
        extra={"aid": aid, "duration": d.get("duration")},
    )
    if not post.title:
        raise ScrapeError("视频信息为空，可能被风控。", hint="稍后重试，或配置 cookie 后重试。")

    total = post.comment_count or 0
    progress(f"B站《{post.title}》共 {total or '?'} 条评论，开始抓取…")

    client = _Client(http, post.url)
    logged_in = bool(http.jar.get("bilibili"))
    comments: list[Comment] = []
    seen: set[str] = set()
    offset = ""
    mode = MODES.get(sort, 3)
    visited: set[str] = set()
    while len(comments) < limit:
        params = {
            "oid": aid,
            "type": 1,
            "mode": mode,
            "pagination_str": json.dumps({"offset": offset}, separators=(",", ":")),
            "plat": 1,
            "web_location": 1315875,
        }
        data = client.get(params)
        if data.get("code") != 0:
            raise ScrapeError(
                f"B 站评论接口返回：{data.get('message')}（{data.get('code')}）",
                hint="可能触发风控：调大 --delay，稍后再试；登录后可抓更多。",
            )
        payload = data.get("data") or {}
        batch = (payload.get("top_replies") or []) + (payload.get("replies") or [])
        for reply in batch:
            cid = str(reply.get("rpid_str") or reply.get("rpid"))
            if cid in seen:
                continue
            seen.add(cid)
            if len(comments) >= limit:
                break
            comments.append(_norm(reply, post))
            if with_subs and reply.get("rcount"):
                comments.extend(_fetch_subs(reply, post, http, limit - len(comments)))

        cursor = payload.get("cursor") or {}
        if cursor.get("is_end"):
            break
        pagination = cursor.get("pagination_reply") or {}
        nxt = str(pagination.get("next_offset") or "")
        if not nxt:
            nxt = str(cursor.get("next") or "")
        if not nxt or nxt in visited:
            break
        visited.add(nxt)
        offset = nxt

    if not logged_in and total and len(comments) < min(total, 4):
        progress(
            "注意：未登录时 B 站只开放少量评论预览（通常 3 条）。"
            "要完整抓取，请运行 `socialfetch login bilibili` 后重试。"
        )
    progress(f"B站完成：{len(comments)} 条")
    return post, comments[:limit]


def _fetch_subs(reply: dict, post: Post, http: Http, budget: int) -> list[Comment]:
    """Second-level replies of one root comment."""
    out: list[Comment] = []
    root = str(reply.get("rpid"))
    page = 1
    while len(out) < budget:
        url = (
            f"{API}/x/v2/reply/reply?type=1&oid={post.extra.get('aid')}"
            f"&root={root}&pn={page}&ps={PAGE_SIZE}"
        )
        data = http.get_json(url, platform="bilibili")
        if data.get("code") != 0:
            break
        replies = (data.get("data") or {}).get("replies") or []
        if not replies:
            break
        out.extend(_norm(r, post, root_id=root, is_sub=True) for r in replies)
        if len(replies) < PAGE_SIZE:
            break
        page += 1
    return out[:budget]


def _plain(text: str) -> str:
    import html as htmllib
    import re as _re

    return htmllib.unescape(_re.sub(r"<[^>]+>", "", text or "")).strip()


def search(
    keyword: str,
    http: Http,
    limit: int = 10,
    order: str = "totalrank",
    progress: Callable[[str], None] = lambda _: None,
) -> list[Post]:
    """Keyword search -> videos, newest first per B站's own ranking."""
    client = _Client(http, "https://search.bilibili.com/")
    posts: list[Post] = []
    seen: set[str] = set()
    page = 1
    while len(posts) < limit and page <= 10:
        data = client.get(
            {
                "search_type": "video",
                "keyword": keyword,
                "page": page,
                "page_size": 30,
                "order": order,
            },
            endpoint="/x/web-interface/wbi/search/type",
        )
        if data.get("code") != 0:
            raise ScrapeError(
                f"B 站搜索失败：{data.get('message')}（{data.get('code')}）",
                hint="可能触发风控：调大 --delay 或稍后再试。",
            )
        result = (data.get("data") or {}).get("result") or []
        if not result:
            break
        for item in result:
            bvid = str(item.get("bvid") or "")
            if item.get("type") != "video" or not bvid or bvid in seen:
                continue
            seen.add(bvid)
            posts.append(
                Post(
                    platform="bilibili",
                    id=bvid,
                    url=f"https://www.bilibili.com/video/{bvid}",
                    title=_plain(item.get("title", "")),
                    author=item.get("author", ""),
                    author_id=str(item.get("mid", "")),
                    text=item.get("description", "") or item.get("desc", ""),
                    created_at=_ts(item.get("pubdate")),
                    like_count=item.get("like"),
                    comment_count=item.get("review"),
                    extra={"play": item.get("play"), "aid": item.get("aid"), "keyword": keyword},
                )
            )
        progress(f"B站搜索第 {page} 页，累计 {len(posts)} 条")
        if len(result) < 30:
            break
        page += 1
    return posts[:limit]
