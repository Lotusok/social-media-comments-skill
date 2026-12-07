"""WeChat Official Account (公众号) article comment adapter.

Comments on 公众号 articles are served by mp.weixin.qq.com/mp/appmsg_comment.
The article HTML carries the ids needed for that call, but anonymous requests
are answered with a verification page in most regions, so this adapter works
only when a valid WeChat web session cookie is present. It fails loudly rather
than reporting a fake zero when blocked.
"""

from __future__ import annotations

import html as htmllib
import json
import re
from datetime import datetime
from typing import Callable

from ..models import Comment, Post
from ..net import Http, ScrapeError
from ..platforms import Target

COMMENT_API = "https://mp.weixin.qq.com/mp/appmsg_comment"
PAGE = 50

_VAR = lambda name: re.compile(rf"var\s+{name}\s*=\s*['\"]([^'\"]*)['\"]")


def _clean(raw: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", raw or "")
    text = re.sub(r"<[^>]+>", "", text)
    return htmllib.unescape(text).strip()


def _ts(epoch: str | int | None) -> str:
    try:
        value = int(epoch or 0)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    return datetime.fromtimestamp(value).astimezone().isoformat(timespec="seconds")


def _pick(pattern: str, text: str, default: str = "") -> str:
    m = re.search(pattern, text)
    return m.group(1) if m else default


def _cgi_json(text: str) -> dict:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}


def fetch(
    target: Target,
    http: Http,
    limit: int = 100,
    progress: Callable[[str], None] = lambda _: None,
    **_: object,
) -> tuple[Post, list[Comment]]:
    page = http.get_text(target.url, platform="wechat", headers={"Referer": "https://mp.weixin.qq.com/"})
    if len(page) < 6000 and "未知错误" in page:
        raise ScrapeError(
            "公众号返回「未知错误」：链接可能失效、需要从微信内打开，或该 IP 被限制",
            hint="在电脑浏览器里打开这篇图文能正常显示时再重试；也可先在浏览器登录一次。",
        )
    if "环境异常" in page[:3000]:
        raise ScrapeError("公众号文章被拦截（环境异常/需要验证）", hint="在浏览器中打开该文章一次，或配置 cookie 后重试。")
    if "该内容已被发布者删除" in page or "此内容因违规无法查看" in page:
        raise ScrapeError("文章已被删除或无法查看")

    biz = _pick(r'var\s+biz\s*=\s*["\']([^"\']+)["\']', page) or _pick(r"__biz=([A-Za-z0-9=+/]+)", page)
    mid = _pick(r'var\s+mid\s*=\s*["\']([^"\']+)["\']', page) or _pick(r"appmsgid=(\d+)", page)
    idx = _pick(r'var\s+idx\s*=\s*["\']([^"\']+)["\']', page) or _pick(r"[?&]idx=(\d+)", page) or "1"
    comment_id = _pick(r'var\s+comment_id\s*=\s*["\']([^"\']*)["\']', page)
    title = _clean(_pick(r'var\s+msg_title\s*=\s*["\']([^"\']*)["\']', page))
    title = re.sub(r"\.html\(.*\)$", "", title).strip()
    title = title or _clean(_pick(r"<title>(.*?)</title>", page))
    author = _clean(_pick(r'var\s+nickname\s*=\s*["\']([^"\']*)["\']', page)) or _clean(
        _pick(r'var\s+nickname\s*=\s*htmlDecode\(["\']([^"\']*)["\']\)', page)
    )
    publish = _pick(r'var\s+ct\s*=\s*"(\d+)"', page) or _pick(r'var\s+ct\s*=\s*"(\d+)"', page) or _pick(
        r'id="publish_time"[^>]*>([^<]+)<', page
    )

    post = Post(
        platform="wechat",
        id=mid or target.key,
        url=target.url,
        title=title,
        author=author,
        created_at=_ts(publish) if publish.isdigit() else publish,
        extra={"biz": biz, "mid": mid, "idx": idx, "comment_id": comment_id},
    )

    if not (biz and mid and comment_id):
        progress("该文章未开启留言 / 无精选留言，返回空结果。")
        return post, []

    progress(f"公众号《{title}》开始抓取留言…")
    comments: list[Comment] = []
    offset = 0
    while len(comments) < limit:
        params = (
            f"action=getcomment&__biz={biz}&appmsgid={mid}&idx={idx}"
            f"&comment_id={comment_id}&offset={offset}&limit={PAGE}"
            "&uin=&key=&pass_ticket=&wxtoken=&devicetype=&clientversion=&appmsg_token=&x5=0"
        )
        resp = http.get_text(f"{COMMENT_API}?{params}", platform="wechat", headers={"Referer": target.url})
        data = _cgi_json(resp)
        if not data:
            if "验证" in resp[:600] or "环境异常" in resp:
                raise ScrapeError(
                    "公众号留言接口被风控拦截（返回验证页）",
                    hint=(
                        "公众号网页端匿名访问拿不到留言：请先在浏览器里打开这篇文章、"
                        "确认能看到留言，再配置 cookie 重试；手机微信客户端内的留言无法直接抓取。"
                    ),
                )
            raise ScrapeError("公众号留言接口返回了非预期内容", hint="确认文章链接有效后重试。")
        elected = data.get("elected_comment") or []
        if not elected:
            break
        for item in elected:
            if len(comments) >= limit:
                break
            cid = str(item.get("id") or item.get("comment_id") or f"c{offset}-{len(comments)}")
            comments.append(
                Comment(
                    platform="wechat",
                    post_id=post.id,
                    post_url=post.url,
                    post_title=post.title,
                    comment_id=cid,
                    author=item.get("nick_name", ""),
                    text=_clean(item.get("content", "")),
                    like_count=item.get("like_num"),
                    reply_count=len(item.get("reply") or []),
                    created_at=_ts(item.get("create_time")),
                )
            )
            for sub in item.get("reply") or []:
                if len(comments) >= limit:
                    break
                comments.append(
                    Comment(
                        platform="wechat",
                        post_id=post.id,
                        post_url=post.url,
                        post_title=post.title,
                        comment_id=f"{cid}_r{len(comments)}",
                        parent_id=cid,
                        root_id=cid,
                        is_sub=True,
                        author=sub.get("nick_name", ""),
                        text=_clean(sub.get("content", "")),
                        like_count=sub.get("like_num"),
                        created_at=_ts(sub.get("create_time")),
                    )
                )
        total = data.get("elected_comment_total_cnt") or 0
        offset += PAGE
        if total and offset >= total:
            break
        if len(elected) < PAGE:
            break
    progress(f"公众号完成：{len(comments)} 条")
    return post, comments
