"""Platform detection: turn a pasted URL into a typed target."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import requests

from .net import UA, ScrapeError


@dataclass
class Target:
    platform: str
    url: str
    key: str
    kind: str = "post"


_SHORT_HOSTS = {
    "b23.tv": "bilibili",
    "xhslink.com": "xiaohongshu",
    "v.douyin.com": "douyin",
    "v.kuaishou.com": "kuaishou",
}


def _host(url: str) -> str:
    return urlsplit(url).netloc.lower().split(":")[0]


def resolve_short(url: str, timeout: float = 15.0) -> str:
    host = _host(url)
    if host not in _SHORT_HOSTS:
        return url
    try:
        resp = requests.get(url, headers={"User-Agent": UA}, timeout=timeout, allow_redirects=True)
        if resp.url and resp.url != url:
            return resp.url
    except requests.RequestException:
        pass
    return url


def detect(url: str) -> Target:
    """Classify a URL. Raises ScrapeError for unsupported links."""
    original = url
    url = resolve_short(url)
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    path = parts.path
    qs = parse_qs(parts.query)

    if "bilibili.com" in host:
        if m := re.search(r"/video/(BV[0-9A-Za-z]{10})", path):
            return Target("bilibili", url, m.group(1), "video")
        if m := re.search(r"/video/av(\d+)", path, re.I):
            return Target("bilibili", url, m.group(1), "video")
        if m := re.search(r"/read/cv(\d+)", path):
            return Target("bilibili", url, m.group(1), "article")
        raise ScrapeError("无法识别的 B 站链接", hint="支持 /video/BVxxxx 或 /video/avxxxx。")

    if "weibo.com" in host or "weibo.cn" in host:
        if m := re.search(r"/(?:detail|status)/([0-9A-Za-z]+)", path):
            return Target("weibo", url, m.group(1), "status")
        if m := re.search(r"/\d+/([0-9A-Za-z]{6,})", path):
            return Target("weibo", url, m.group(1), "status")
        raise ScrapeError("无法识别的微博链接", hint="支持 weibo.com/<uid>/<mid>、/detail/<mid>、m.weibo.cn/detail/<mid>。")

    if "zhihu.com" in host:
        if m := re.search(r"/answer/(\d+)", path):
            return Target("zhihu", url, m.group(1), "answer")
        if m := re.search(r"/p/(\d+)", path):
            return Target("zhihu", url, m.group(1), "article")
        if m := re.search(r"/question/(\d+)", path):
            return Target("zhihu", url, m.group(1), "question")
        raise ScrapeError("无法识别的知乎链接", hint="支持 /answer/<id>、/question/<id>、zhuanlan.zhihu.com/p/<id>。")

    if "xiaohongshu.com" in host:
        if m := re.search(r"/(?:explore|discovery/item|item)/([0-9a-fA-F]{16,32})", path):
            return Target("xiaohongshu", url, m.group(1), "note")
        raise ScrapeError("无法识别的小红书链接", hint="支持 /explore/<note_id> 或 /discovery/item/<note_id>。")

    if "douyin.com" in host:
        if m := re.search(r"/video/(\d+)", path):
            return Target("douyin", url, m.group(1), "video")
        if m := re.search(r"/note/(\d+)", path):
            return Target("douyin", url, m.group(1), "note")
        raise ScrapeError("无法识别的抖音链接", hint="支持 /video/<aweme_id>（分享链接里的 v.douyin.com 会自动展开）。")

    if "kuaishou.com" in host:
        if m := re.search(r"/short-video/([0-9A-Za-z_-]+)", path):
            return Target("kuaishou", url, m.group(1), "video")
        if m := re.search(r"/photo/([0-9A-Za-z_-]+)", path):
            return Target("kuaishou", url, m.group(1), "photo")
        raise ScrapeError("无法识别的快手链接", hint="支持 /short-video/<id> 或 /photo/<id>。")

    if "mp.weixin.qq.com" in host:
        if "__biz" in qs or path.startswith("/s"):
            return Target("wechat", url, qs.get("sn", [path.rsplit("/", 1)[-1]])[0], "article")
        raise ScrapeError("无法识别的公众号链接", hint="需要 mp.weixin.qq.com/s/... 形式的文章链接。")

    raise ScrapeError(
        f"不支持的链接：{original}",
        hint="支持：bilibili / weibo / zhihu / xiaohongshu / douyin / kuaishou / mp.weixin。",
    )


PLATFORM_LABELS = {
    "bilibili": "B站",
    "weibo": "微博",
    "zhihu": "知乎",
    "xiaohongshu": "小红书",
    "douyin": "抖音",
    "kuaishou": "快手",
    "wechat": "微信公众号",
}
