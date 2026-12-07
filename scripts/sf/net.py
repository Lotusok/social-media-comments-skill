"""HTTP plumbing: polite pacing, retries, cookie jars."""

from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path
from typing import Any

import requests

from .paths import cookies_file

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


class ScrapeError(RuntimeError):
    """A failure the caller should surface with an actionable hint."""

    def __init__(self, message: str, hint: str = "", status: int | None = None):
        super().__init__(message)
        self.hint = hint
        self.status = status


def _cookie_header(value: Any) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return "; ".join(f"{k}={v}" for k, v in value.items() if v not in (None, ""))
    return ""


class CookieJar:
    """Per-platform cookie strings, loaded once from disk/env."""

    def __init__(self, path: Path | None = None):
        self.path = path or Path(os.environ.get("SOCIALFETCH_COOKIES", cookies_file()))
        self._data: dict[str, str] = {}
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                self._data = {str(k).lower(): _cookie_header(v) for k, v in raw.items()}
            except (json.JSONDecodeError, OSError):
                self._data = {}

    def get(self, platform: str) -> str:
        env = os.environ.get(f"SOCIALFETCH_COOKIE_{platform.upper()}")
        return (env or self._data.get(platform.lower()) or "").strip()

    def has(self, platform: str) -> bool:
        return bool(self.get(platform))

    def platforms(self) -> list[str]:
        return sorted(self._data)

    def save(self, platform: str, header: str) -> None:
        self._data[platform.lower()] = header.strip()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            self.path.chmod(0o600)
        except OSError:
            pass


class Http:
    """Small requests wrapper: one host at a time, jittered, retrying."""

    def __init__(
        self,
        jar: CookieJar | None = None,
        delay: float = 1.2,
        timeout: float = 20.0,
        retries: int = 3,
        proxy: str | None = None,
    ):
        self.jar = jar or CookieJar()
        self.delay = max(0.0, delay)
        self.timeout = timeout
        self.retries = max(1, retries)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": UA,
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Accept": "application/json, text/plain, text/html, */*",
            }
        )
        if proxy:
            self.session.proxies = {"http": proxy, "https": proxy}
        self._last: dict[str, float] = {}

    def _pace(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None and self.delay:
            wait = self.delay - (time.time() - last)
            if wait > 0:
                time.sleep(wait + random.uniform(0, 0.3))
        self._last[host] = time.time()

    def get(
        self,
        url: str,
        *,
        platform: str = "",
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        allow_status: set[int] | None = None,
    ) -> requests.Response:
        from urllib.parse import urlsplit

        host = urlsplit(url).netloc
        hdrs = dict(headers or {})
        cookie = self.jar.get(platform) if platform else ""
        if cookie:
            hdrs.setdefault("Cookie", cookie)
        hdrs.setdefault("Referer", f"https://{host}/")

        last_error: Exception | None = None
        for attempt in range(1, self.retries + 1):
            self._pace(host)
            try:
                resp = self.session.get(url, headers=hdrs, params=params, timeout=self.timeout)
            except requests.RequestException as exc:
                last_error = exc
            else:
                ok = resp.status_code < 400 or (allow_status and resp.status_code in allow_status)
                if ok:
                    return resp
                if resp.status_code not in RETRY_STATUS:
                    raise ScrapeError(
                        f"{host} 返回 HTTP {resp.status_code}",
                        hint=_status_hint(platform, resp.status_code),
                        status=resp.status_code,
                    )
                last_error = ScrapeError(f"{host} 返回 HTTP {resp.status_code}", status=resp.status_code)
                retry_after = resp.headers.get("Retry-After")
                if retry_after and retry_after.isdigit():
                    time.sleep(min(30, int(retry_after)))
            if attempt < self.retries:
                time.sleep(min(20, 1.5 * 2 ** (attempt - 1)) + random.uniform(0, 0.5))
        raise ScrapeError(
            f"{host} 请求失败：{last_error}",
            hint=_status_hint(platform, getattr(last_error, "status", None) or 0),
        )

    def get_json(self, url: str, *, platform: str = "", **kwargs: Any) -> Any:
        resp = self.get(url, platform=platform, **kwargs)
        try:
            return resp.json()
        except ValueError:
            raise ScrapeError(
                f"{url} 未返回 JSON（可能被风控或需要登录）",
                hint=_status_hint(platform, resp.status_code) or "检查 cookie 是否有效；或在浏览器里打开该页面确认能正常访问。",
            )

    def get_text(self, url: str, *, platform: str = "", **kwargs: Any) -> str:
        return self.get(url, platform=platform, **kwargs).text


def _status_hint(platform: str, status: int | None) -> str:
    if status in (401, 403):
        return f"{platform or '该平台'} 拒绝访问：通常是缺 cookie / 登录态失效 / 触发风控。运行 `socialfetch login {platform}` 重新登录。"
    if status == 429:
        return "请求过于频繁：调大 --delay（例如 3~5 秒），或降低 --limit。"
    if status in (404, 410):
        return "内容不存在或已删除，检查链接是否完整。"
    return ""
