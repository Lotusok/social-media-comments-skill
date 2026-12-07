"""Playwright driver: capture the JSON the site itself loads for comments.

Why a browser: 小红书/抖音/知乎/快手 sign their API requests (x-s, a_bogus,
x-zse-96, ...). Re-implementing those signatures is brittle and is what
breaks first. Driving the real logged-in Chrome and reading the responses it
already receives is far more stable.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from .net import ScrapeError
from .paths import chrome_profile

DEFAULT_CDP = "http://127.0.0.1:9222"
MORE_LABELS = re.compile(r"(展开更多|查看更多|加载更多|点击展开|展开\d*条|查看全部)")
LOGIN_URLS = {
    "xiaohongshu": "https://www.xiaohongshu.com/explore",
    "douyin": "https://www.douyin.com/",
    "zhihu": "https://www.zhihu.com/signin",
    "kuaishou": "https://www.kuaishou.com/",
    "weibo": "https://weibo.com/login.php",
    "bilibili": "https://passport.bilibili.com/login",
}
COOKIE_DOMAINS = {
    "xiaohongshu": ("xiaohongshu.com",),
    "douyin": ("douyin.com",),
    "zhihu": ("zhihu.com",),
    "kuaishou": ("kuaishou.com",),
    "weibo": ("weibo.com", "weibo.cn"),
    "bilibili": ("bilibili.com",),
}


@dataclass
class Captured:
    url: str
    body: dict[str, Any]


class BrowserSession:
    """One Chrome session, either attached over CDP or launched from a profile."""

    def __init__(
        self,
        mode: str = "auto",
        cdp_url: str = DEFAULT_CDP,
        headless: bool = False,
        profile_dir: Path | None = None,
        debug: bool = False,
    ):
        self.mode = mode
        self.cdp_url = cdp_url
        self.headless = headless
        self.profile_dir = profile_dir or chrome_profile()
        self.debug = debug
        self._pw = None
        self._browser = None
        self._ctx = None
        self.page = None

    # -- lifecycle ---------------------------------------------------------
    def __enter__(self) -> "BrowserSession":
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        if self.mode == "auto":
            self.mode = "cdp" if self._cdp_alive() else "launch"
        if self.mode == "cdp":
            self._browser = self._pw.chromium.connect_over_cdp(self.cdp_url, timeout=15000)
            self._ctx = self._browser.contexts[0] if self._browser.contexts else self._browser.new_context()
            self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        else:
            try:
                self.profile_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ScrapeError(
                    f"无法创建浏览器配置目录：{self.profile_dir}",
                    hint="换一个可写目录：设置环境变量 SOCIALFETCH_HOME，或运行时加 --profile <目录>。",
                ) from exc
            self._ctx = self._launch()
            self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        return self

    def _launch(self):
        """Prefer the user's real Chrome; fall back to Edge / Playwright chromium."""
        errors: list[str] = []
        for extra in ({"channel": "chrome"}, {"channel": "msedge"}, {}):
            try:
                return self._pw.chromium.launch_persistent_context(
                    str(self.profile_dir),
                    headless=self.headless,
                    locale="zh-CN",
                    timezone_id="Asia/Shanghai",
                    viewport={"width": 1280, "height": 900},
                    args=["--disable-blink-features=AutomationControlled"],
                    **extra,
                )
            except Exception as exc:  # noqa: BLE001 - try the next browser
                errors.append(f"{extra.get('channel') or 'playwright-chromium'}: {exc}")
        raise ScrapeError(
            "启动浏览器失败",
            hint="安装 Chrome/Edge，或运行 `playwright install chromium` 后重试。已尝试：" + "；".join(errors[:2]),
        )

    def __exit__(self, *exc: object) -> None:
        try:
            if self.mode == "launch" and self._ctx:
                self._ctx.close()
        except Exception:
            pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass

    def _cdp_alive(self) -> bool:
        import urllib.request

        try:
            with urllib.request.urlopen(f"{self.cdp_url}/json/version", timeout=2) as resp:
                return resp.status == 200
        except Exception:
            return False

    # -- capture -----------------------------------------------------------
    def capture(
        self,
        url: str,
        patterns: Iterable[str],
        limit: int,
        max_scrolls: int = 40,
        idle_rounds: int = 4,
        settle: float = 1.2,
    ) -> list[Captured]:
        regexes = [re.compile(p) for p in patterns]
        captured: list[Captured] = []

        def on_response(resp: Any) -> None:
            try:
                target = resp.url
            except Exception:
                return
            if not any(r.search(target) for r in regexes):
                return
            try:
                body = resp.json()
            except Exception:
                return
            if self.debug:
                print(f"[debug] captured {target[:140]}")
            captured.append(Captured(target, body))

        self.page.on("response", on_response)
        try:
            self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
            self.page.wait_for_timeout(int(settle * 1000))

            idle = 0
            last = len(captured)
            for _ in range(max_scrolls):
                try:
                    self._click_more()
                    self.page.evaluate(
                        "() => { const el = document.scrollingElement || document.documentElement;"
                        " window.scrollTo(0, el ? el.scrollHeight : 10000); }"
                    )
                    self.page.wait_for_timeout(int(settle * 1000))
                except Exception:
                    break
                if len(captured) == last:
                    idle += 1
                    if idle >= idle_rounds:
                        break
                else:
                    idle = 0
                    last = len(captured)
                if last >= limit:
                    break
        finally:
            try:
                self.page.remove_listener("response", on_response)
            except Exception:
                pass
        return captured

    def _click_more(self) -> None:
        for _ in range(2):
            try:
                locator = self.page.get_by_text(MORE_LABELS).first
                if locator.is_visible(timeout=400):
                    locator.click(timeout=800)
                    self.page.wait_for_timeout(600)
            except Exception:
                return

    # -- login -------------------------------------------------------------
    def login(self, platform: str, timeout: float = 300.0) -> str:
        """Open the site, let the human log in, then export a cookie header."""
        url = LOGIN_URLS.get(platform, "https://www.baidu.com/")
        self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        print(f"浏览器已打开 {url}")
        print("请完成登录（扫码/密码），登录后回到终端按 Enter 继续…")
        try:
            input()
        except EOFError:
            print("（非交互环境，不等待，直接读取当前登录态）")
        return self.export_cookies(platform)

    def export_cookies(self, platform: str) -> str:
        assert self._ctx is not None
        domains = COOKIE_DOMAINS.get(platform, ())
        pairs: dict[str, str] = {}
        for cookie in self._ctx.cookies():
            if any(d in cookie.get("domain", "") for d in domains):
                pairs[cookie["name"]] = cookie["value"]
        return "; ".join(f"{k}={v}" for k, v in pairs.items())


def walk_lists(node: Any, keys: set[str], depth: int = 0) -> list[dict[str, Any]]:
    """Find every list stored under one of `keys` anywhere in a JSON payload."""
    found: list[dict[str, Any]] = []
    if depth > 6:
        return found
    if isinstance(node, dict):
        for key, value in node.items():
            if key in keys and isinstance(value, list):
                found.extend(item for item in value if isinstance(item, dict))
            else:
                found.extend(walk_lists(value, keys, depth + 1))
    elif isinstance(node, list):
        for item in node:
            found.extend(walk_lists(item, keys, depth + 1))
    return found


def load_storage_state(path: Path) -> dict[str, Any] | None:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None
    return None
