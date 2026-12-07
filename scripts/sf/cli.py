"""Command line entry point.

  socialfetch <url>...                 # 按链接抓评论
  socialfetch search "关键词" ...       # 按关键词搜索 -> 正文 + 评论
  socialfetch login <platform>
  socialfetch doctor
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path
from typing import Any

from . import search as search_mod
from .adapters import bilibili, browser_platforms, wechat, weibo
from .browser import DEFAULT_CDP, LOGIN_URLS, BrowserSession
from .models import Comment, Post, dedupe, enrich_rows, load_jsonl_ids, write_csv, write_jsonl, write_markdown
from .net import CookieJar, Http, ScrapeError
from .paths import chrome_profile
from .platforms import PLATFORM_LABELS, Target, detect

BROWSER_PLATFORMS = {"xiaohongshu", "douyin", "zhihu", "kuaishou"}
ID_URL = {
    "bilibili": "https://www.bilibili.com/video/{id}",
    "weibo": "https://m.weibo.cn/detail/{id}",
    "zhihu": "https://www.zhihu.com/answer/{id}",
    "xiaohongshu": "https://www.xiaohongshu.com/explore/{id}",
    "douyin": "https://www.douyin.com/video/{id}",
    "kuaishou": "https://www.kuaishou.com/short-video/{id}",
    "wechat": "https://mp.weixin.qq.com/s/{id}",
}
POST_COLUMNS: list[tuple[str, str]] = [
    ("platform", "平台"),
    ("post_id", "内容ID"),
    ("title", "标题"),
    ("author", "作者"),
    ("url", "链接"),
    ("created_at", "发布时间"),
    ("like_count", "点赞数"),
    ("comment_count", "评论总数"),
    ("comments_collected", "已采集评论数"),
    ("file", "评论文件"),
]
POST_ZH = {label: key for key, label in POST_COLUMNS}
LOGIN_COOKIE_KEYS = {
    "bilibili": ("SESSDATA",),
    "weibo": ("SUB",),
    "zhihu": ("z_c0",),
    "xiaohongshu": ("web_session",),
    "douyin": ("sessionid", "sessionid_ss"),
    "kuaishou": ("kuaishou.server.web_st", "userId"),
}


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _platforms(raw: str) -> list[str]:
    items = [p.strip().lower() for p in (raw or "").split(",") if p.strip()]
    if not items or "all" in items:
        return list(search_mod.SUPPORTED)
    return items


def _safe(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)[:60]


def _read_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.exists():
        return rows
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return rows


def emit_post(
    out_dir: Path,
    post: Post,
    comments: list[Comment],
    formats: set[str],
    no_resume: bool,
    subdir: str = "",
) -> tuple[int, int, Path]:
    """Write one post: jsonl (append), csv/md (rebuilt), post meta. Returns (total, new, jsonl)."""
    base = out_dir / subdir if subdir else out_dir
    base.mkdir(parents=True, exist_ok=True)
    stem = f"{post.platform}_{_safe(post.id)}"
    jsonl_path = base / f"{stem}.jsonl"
    seen = set() if no_resume else load_jsonl_ids(jsonl_path)
    fresh = [c.to_row() for c in dedupe(comments) if c.comment_id not in seen]
    write_jsonl(jsonl_path, fresh)

    rows = _read_rows(jsonl_path)
    threaded = enrich_rows(rows)
    if "csv" in formats:
        write_csv(base / f"{stem}.csv", threaded)
    if "md" in formats:
        write_markdown(base / f"{stem}.md", post, threaded)
    (base / f"{stem}.post.json").write_text(
        json.dumps(post.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return len(rows), len(fresh), jsonl_path


# -- URL mode --------------------------------------------------------------


def build_targets(urls: list[str], platform: str | None) -> tuple[list[Target], list[dict[str, Any]]]:
    """Parse every input; a bad link is recorded and skipped, not fatal for the batch."""
    targets: list[Target] = []
    errors: list[dict[str, Any]] = []
    for item in urls:
        try:
            if item.startswith(("http://", "https://")):
                targets.append(detect(item))
            elif platform:
                if platform not in ID_URL:
                    raise ScrapeError(f"未知平台：{platform}", hint="可选：" + "、".join(ID_URL))
                targets.append(
                    Target(
                        platform,
                        ID_URL[platform].format(id=item),
                        item,
                        {"bilibili": "video", "wechat": "article"}.get(platform, "post"),
                    )
                )
            else:
                raise ScrapeError(f"无法识别输入：{item}", hint="给完整链接，或同时提供 --platform 与纯 ID。")
        except ScrapeError as exc:
            errors.append({"platform": platform or "?", "key": item, "ok": False, "error": str(exc)})
    return targets, errors


def fetch_target(
    target: Target,
    http: Http,
    browser: BrowserSession | None,
    args: argparse.Namespace,
) -> tuple[Post, list[Comment]]:
    limit = args.limit
    progress = (lambda _: None) if getattr(args, "quiet", False) else _log

    if target.platform == "bilibili":
        return bilibili.fetch(target, http, limit=limit, sort=args.sort, with_subs=args.sub, progress=progress)
    if target.platform == "weibo":
        return weibo.fetch(target, http, limit=limit, with_subs=args.sub, progress=progress)
    if target.platform == "wechat":
        return wechat.fetch(target, http, limit=limit, progress=progress)
    if target.platform in BROWSER_PLATFORMS:
        if browser is None:
            raise ScrapeError(
                f"{PLATFORM_LABELS[target.platform]}需要浏览器采集",
                hint="不要加 --browser off；默认会自动连接或启动 Chrome。",
            )
        return browser_platforms.fetch(target, browser, limit=limit, progress=progress, debug=args.debug)
    raise ScrapeError(f"未实现的平台：{target.platform}")


def _make_http(args: argparse.Namespace) -> Http:
    jar = CookieJar(Path(args.cookie_file).expanduser() if args.cookie_file else None)
    return Http(jar=jar, delay=args.delay, proxy=args.proxy)


def run(args: argparse.Namespace) -> int:
    targets, bad = build_targets(args.urls, args.platform)
    for item in bad:
        _log(f"跳过无法识别的输入：{item['key']}（{item['error']}）")
    if not targets:
        raise ScrapeError("没有可采集的目标", hint="检查链接格式；或运行 `socialfetch --help`。")

    out_dir = Path(args.out).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    http = _make_http(args)
    formats = {f.strip().lower() for f in args.formats.split(",") if f.strip()}

    browser: BrowserSession | None = None
    if args.browser != "off" and any(t.platform in BROWSER_PLATFORMS for t in targets):
        browser = BrowserSession(mode=args.browser, cdp_url=args.cdp, headless=args.headless, debug=args.debug)

    started = time.time()
    results: list[dict[str, Any]] = list(bad)
    failures = len(bad)
    try:
        if browser is not None:
            browser.__enter__()
        for target in targets:
            _log(f"\n=== {PLATFORM_LABELS[target.platform]} · {target.key} ===")
            try:
                post, comments = fetch_target(target, http, browser, args)
            except ScrapeError as exc:
                failures += 1
                _log(f"失败：{exc}")
                if exc.hint:
                    _log(f"提示：{exc.hint}")
                results.append({"platform": target.platform, "key": target.key, "ok": False, "error": str(exc)})
                continue

            total, new, path = emit_post(out_dir, post, comments, formats, args.no_resume)
            results.append(
                {
                    "platform": post.platform,
                    "key": post.id,
                    "title": post.title,
                    "total": total,
                    "new": new,
                    "ok": True,
                    "file": str(path),
                }
            )
            _log(f"完成：新增 {new} 条，累计 {total} 条 → {path}")
    finally:
        if browser is not None:
            browser.__exit__()

    if args.merge and len([r for r in results if r.get("ok")]) > 1:
        merged: list[dict[str, Any]] = []
        for result in results:
            if result.get("ok") and result.get("file"):
                merged.extend(_read_rows(Path(result["file"])))
        if merged:
            write_csv(out_dir / "_all_comments.csv", merged)
            _log(f"\n合并输出：{out_dir / '_all_comments.csv'}（{len(merged)} 条）")

    elapsed = time.time() - started
    (out_dir / "manifest.json").write_text(
        json.dumps(
            {"mode": "url", "when": time.strftime("%Y-%m-%d %H:%M:%S"), "elapsed_s": round(elapsed, 1), "results": results},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    ok = [r for r in results if r.get("ok")]
    _log(f"\n共 {len(ok)}/{len(results)} 个目标成功，用时 {elapsed:.1f}s，输出目录：{out_dir}")
    return 1 if failures else 0


# -- search mode -----------------------------------------------------------


def cmd_search(args: argparse.Namespace) -> int:
    out_dir = Path(args.out).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "comments").mkdir(exist_ok=True)

    platforms = _platforms(args.platform)

    http = _make_http(args)
    formats = {f.strip().lower() for f in args.formats.split(",") if f.strip()}
    args.limit = args.comments  # fetch_target reads args.limit

    browser: BrowserSession | None = None
    need_browser = any(p in search_mod.BROWSER_SEARCH for p in platforms)
    if args.browser != "off" and need_browser:
        browser = BrowserSession(mode=args.browser, cdp_url=args.cdp, headless=args.headless, debug=args.debug)

    started = time.time()
    posts: list[Post] = []
    results: list[dict[str, Any]] = []
    failures = 0

    try:
        if browser is not None:
            browser.__enter__()
        for platform in platforms:
            try:
                found = search_mod.search(
                    platform, args.keyword, limit=args.posts, http=http, browser=browser, progress=_log
                )
            except ScrapeError as exc:
                failures += 1
                _log(f"{PLATFORM_LABELS.get(platform, platform)} 搜索失败：{exc}")
                if exc.hint:
                    _log(f"提示：{exc.hint}")
                results.append({"platform": platform, "ok": False, "stage": "search", "error": str(exc)})
                continue
            _log(f"{PLATFORM_LABELS.get(platform, platform)}：搜到 {len(found)} 条内容")
            posts.extend(found)

        if not posts:
            _log("没有搜到任何内容。" if not failures else "所有平台的搜索都失败了，详见上面的提示。")
        for post in posts:
            _log(f"\n--- {PLATFORM_LABELS[post.platform]} · {post.title[:36] or post.id} ---")
            try:
                target = search_mod.target_for(post)
                detail, comments = fetch_target(target, http, browser, args)
            except ScrapeError as exc:
                failures += 1
                _log(f"评论抓取失败：{exc}")
                if exc.hint:
                    _log(f"提示：{exc.hint}")
                _write_post_row(out_dir, post, 0, "")
                results.append(
                    {
                        "platform": post.platform,
                        "key": post.id,
                        "title": post.title,
                        "ok": False,
                        "stage": "comments",
                        "error": str(exc),
                    }
                )
                continue

            if not detail.text:
                detail.text = post.text
            total, new, path = emit_post(
                out_dir, detail, comments, formats, args.no_resume, subdir="comments"
            )
            _write_post_row(out_dir, detail, total, str(path))
            results.append(
                {
                    "platform": post.platform,
                    "key": post.id,
                    "title": detail.title,
                    "total": total,
                    "new": new,
                    "ok": True,
                    "file": str(path),
                }
            )
            _log(f"评论：新增 {new} 条，累计 {total} 条")
    finally:
        if browser is not None:
            browser.__exit__()

    if args.merge:
        merged: list[dict[str, Any]] = []
        for result in results:
            if result.get("ok") and result.get("file"):
                merged.extend(_read_rows(Path(result["file"])))
        if merged:
            write_csv(out_dir / "_all_comments.csv", merged)
            _log(f"\n合并评论：{out_dir / '_all_comments.csv'}（{len(merged)} 条）")

    elapsed = time.time() - started
    (out_dir / "manifest.json").write_text(
        json.dumps(
            {
                "mode": "search",
                "keyword": args.keyword,
                "platforms": platforms,
                "when": time.strftime("%Y-%m-%d %H:%M:%S"),
                "elapsed_s": round(elapsed, 1),
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    ok = [r for r in results if r.get("ok")]
    _log(f"\n关键词「{args.keyword}」：{len(ok)} 条内容抓取成功，用时 {elapsed:.1f}s，输出目录：{out_dir}")
    return 0 if ok else 1


def _write_post_row(out_dir: Path, post: Post, collected: int, file: str) -> None:
    """Append/update the Chinese-headed posts index."""
    path = out_dir / "posts_index.csv"
    existing: dict[str, dict[str, Any]] = {}
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader, [])
            zh = header and header[0] == "平台"
            for values in reader:
                if not values:
                    continue
                if zh:
                    row = {POST_ZH.get(h, h): v for h, v in zip(header, values)}
                else:
                    row = dict(zip(header, values))
                existing[f"{row.get('platform')}:{row.get('post_id')}"] = row

    key = f"{post.platform}:{post.id}"
    previous = existing.get(key, {})
    existing[key] = {
        "platform": post.platform,
        "post_id": post.id,
        "title": (post.title or "").replace("\n", " ")[:120],
        "author": post.author,
        "url": post.url,
        "created_at": post.created_at,
        "like_count": post.like_count if post.like_count is not None else "",
        "comment_count": post.comment_count if post.comment_count is not None else "",
        "comments_collected": collected or previous.get("comments_collected", 0),
        "file": file or previous.get("file", ""),
    }
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([label for _, label in POST_COLUMNS])
        for row in existing.values():
            writer.writerow(["" if row.get(k) is None else row.get(k, "") for k, _ in POST_COLUMNS])


# -- start wizard ----------------------------------------------------------


def _has_login(jar: CookieJar, platform: str) -> bool:
    header = jar.get(platform)
    return bool(header) and any(f"{key}=" in header for key in LOGIN_COOKIE_KEYS.get(platform, ()))


def cmd_start(args: argparse.Namespace) -> int:
    """引导式入口：检查登录 -> 批量登录 -> 输入检索词 -> 采集。"""
    platforms = _platforms(args.platform)
    jar = CookieJar(Path(args.cookie_file).expanduser() if args.cookie_file else None)

    print("本次采集平台：" + "、".join(PLATFORM_LABELS.get(p, p) for p in platforms))
    status = {p: _has_login(jar, p) for p in platforms}
    for platform in platforms:
        label = PLATFORM_LABELS.get(platform, platform)
        note = "" if platform != "bilibili" else "（未登录只能抓 3 条预览）"
        print(f"  {label:<6} {'已登录' if status[platform] else '未登录'}{note}")
    missing = [p for p in platforms if not status[p]]

    if args.browser == "cdp" and missing:
        print("\n使用 --browser cdp：假定你已在那个 Chrome 里登录，跳过登录引导。")
        missing = []
        interactive = False
    interactive = sys.stdin.isatty() and not args.no_login
    if missing and interactive:
        answer = input(f"\n有 {len(missing)} 个平台未登录，现在依次登录？[Y/n] ").strip().lower()
        if answer not in ("n", "no", "否", "不"):
            with BrowserSession(
                mode="launch",
                headless=False,
                profile_dir=Path(args.profile).expanduser() if args.profile else chrome_profile(),
            ) as session:
                for index, platform in enumerate(missing, 1):
                    label = PLATFORM_LABELS.get(platform, platform)
                    print(f"\n[{index}/{len(missing)}] {label}：即将打开登录页，扫码/输入完成后回到终端按 Enter")
                    header = session.login(platform)
                    if header and any(f"{k}=" in header for k in LOGIN_COOKIE_KEYS.get(platform, ())):
                        jar.save(platform, header)
                        print(f"  ✓ {label} 登录态已保存")
                    else:
                        print(f"  ! 没有检测到 {label} 的登录 cookie，稍后采集该平台可能失败")
        missing = [p for p in platforms if not _has_login(jar, p)]
    elif missing:
        print("\n未登录平台：" + "、".join(PLATFORM_LABELS.get(p, p) for p in missing))
        print("（非交互模式或已加 --no-login，跳过登录；这些平台采集时可能失败）")

    keyword = args.keyword
    if not keyword:
        if not sys.stdin.isatty():
            raise ScrapeError("缺少检索词", hint="加 --keyword '关键词'，或在终端里交互运行。")
        keyword = input("\n请输入检索词：").strip()
    if not keyword:
        raise ScrapeError("检索词为空")

    print(f"\n开始采集「{keyword}」：每个平台 {args.posts} 条内容，每条最多 {args.comments} 条评论…")
    args.keyword = keyword
    args.platform = ",".join(platforms)
    return cmd_search(args)


# -- subcommands -----------------------------------------------------------


def cmd_login(args: argparse.Namespace) -> int:
    platform = args.platform
    jar = CookieJar(Path(args.cookie_file).expanduser() if args.cookie_file else None)
    with BrowserSession(
        mode="launch",
        headless=False,
        profile_dir=Path(args.profile).expanduser() if args.profile else chrome_profile(),
    ) as session:
        header = session.login(platform)
    if not header:
        _log("没有读到 cookie：登录可能未完成，或该平台使用非 cookie 凭证。")
        return 1
    jar.save(platform, header)
    _log(f"已保存 {platform} 的 {len(header.split(';'))} 个 cookie → {jar.path}")
    return 0


def _find_chrome() -> str:
    """Best-effort Chrome lookup on macOS / Windows / Linux."""
    import os
    import shutil

    if sys.platform == "darwin":
        path = "/Applications/Google Chrome.app"
        return path if Path(path).exists() else ""
    if sys.platform.startswith("win"):
        for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
            if not base:
                continue
            exe = Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if exe.exists():
                return str(exe)
        return ""
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def cmd_doctor(args: argparse.Namespace) -> int:

    print("== 环境 ==")
    print(f"python: {sys.version.split()[0]}")
    try:
        import playwright  # noqa: F401

        print("playwright: 已安装")
    except ImportError:
        print("playwright: 缺失 → bash scripts/bootstrap.sh")
    chrome = _find_chrome()
    print(f"Chrome: {chrome if chrome else '未找到（可运行 `playwright install chromium` 安装内置内核）'}")

    jar = CookieJar(Path(args.cookie_file).expanduser() if args.cookie_file else None)
    print(f"cookie 文件: {jar.path}（已配置：{', '.join(jar.platforms()) or '无'}）")

    print("\n== 平台连通性 ==")
    http = Http(jar=jar, delay=0.5, retries=1)
    checks = {
        "bilibili": "https://api.bilibili.com/x/web-interface/view?bvid=BV1GJ411x7h7",
        "weibo": "https://weibo.com/",
        "zhihu": "https://www.zhihu.com/",
        "xiaohongshu": "https://www.xiaohongshu.com/explore",
        "douyin": "https://www.douyin.com/",
        "kuaishou": "https://www.kuaishou.com/",
        "wechat": "https://mp.weixin.qq.com/",
    }
    for name, url in checks.items():
        try:
            resp = http.get(url, platform=name, allow_status={301, 302, 401, 403})
            print(f"{PLATFORM_LABELS[name]:<6} HTTP {resp.status_code}")
        except ScrapeError as exc:
            print(f"{PLATFORM_LABELS[name]:<6} 失败：{exc}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="socialfetch",
        description="采集 小红书/抖音/微博/知乎/公众号/快手/B站 的正文与评论。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  socialfetch 'https://www.bilibili.com/video/BV1GJ411x7h7' -n 300\n"
            "  socialfetch search '人工智能' --platform bilibili --posts 5 -n 100\n"
            "  socialfetch search '露营装备' --platform xiaohongshu,douyin --posts 10\n"
            "  socialfetch login xiaohongshu\n"
            "  socialfetch doctor\n"
        ),
    )
    parser.add_argument("urls", nargs="*", help="内容链接（可多个）")
    parser.add_argument("-n", "--limit", type=int, default=100, help="每条内容最多采集多少条评论（默认 100）")
    parser.add_argument("-o", "--out", default="output", help="输出目录（默认 ./output）")
    parser.add_argument("--formats", default="jsonl,csv,md", help="输出格式，逗号分隔（默认全部）")
    parser.add_argument("--sort", default="hot", choices=["hot", "time", "like"], help="B站评论排序（默认 hot）")
    parser.add_argument("--sub", action="store_true", help="同时采集二级回复（子评论）")
    parser.add_argument("--delay", type=float, default=1.2, help="请求之间的最小间隔秒数（默认 1.2）")
    parser.add_argument("--proxy", default=None, help="HTTP(S) 代理，如 http://127.0.0.1:7890")
    parser.add_argument("--cookie-file", default=None, help="cookies.json 路径（默认 ~/.socialfetch/cookies.json）")
    parser.add_argument("--browser", default="auto", choices=["auto", "cdp", "launch", "off"], help="浏览器模式")
    parser.add_argument("--cdp", default=DEFAULT_CDP, help=f"CDP 地址（默认 {DEFAULT_CDP}）")
    parser.add_argument("--profile", default=None, help="Chrome 用户目录（默认 ~/.socialfetch/chrome-profile）")
    parser.add_argument("--headless", action="store_true", help="无头模式（更容易触发风控，不建议）")
    parser.add_argument("--platform", default=None, help="配合纯 ID 使用，如 --platform douyin 7600000000000000000")
    parser.add_argument("--no-resume", action="store_true", help="忽略已有结果，重新采集")
    parser.add_argument("--merge", action="store_true", help="多目标时额外合并为 _all_comments.csv")
    parser.add_argument("--debug", action="store_true", help="打印捕获的请求，便于排查")
    parser.add_argument("--quiet", action="store_true", help="只输出错误")
    return parser


def build_search_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="socialfetch search",
        description="按关键词搜索内容，并抓取正文 + 评论区。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  socialfetch search '人工智能' --platform bilibili --posts 5 -n 100\n"
            "  socialfetch search '露营' --platform xiaohongshu,douyin --posts 10 -n 50\n"
            "  socialfetch search '考研' --platform all --posts 3 -n 30\n"
        ),
    )
    parser.add_argument("keyword", help="检索词")
    parser.add_argument(
        "--platform",
        default="all",
        help="逗号分隔：bilibili,weibo,zhihu,xiaohongshu,douyin,kuaishou,all（默认 all）",
    )
    parser.add_argument("--posts", type=int, default=5, help="每个平台取前几条内容（默认 5）")
    parser.add_argument("-n", "--comments", type=int, default=50, help="每条内容最多抓多少评论（默认 50）")
    parser.add_argument("-o", "--out", default="output", help="输出目录（默认 ./output）")
    parser.add_argument("--formats", default="jsonl,csv,md", help="输出格式，逗号分隔（默认全部）")
    parser.add_argument("--sort", default="hot", choices=["hot", "time", "like"], help="B站评论排序")
    parser.add_argument("--sub", action="store_true", help="同时采集二级回复")
    parser.add_argument("--delay", type=float, default=1.2, help="请求间隔秒数（默认 1.2）")
    parser.add_argument("--proxy", default=None, help="HTTP(S) 代理")
    parser.add_argument("--cookie-file", default=None, help="cookies.json 路径")
    parser.add_argument("--browser", default="auto", choices=["auto", "cdp", "launch", "off"], help="浏览器模式")
    parser.add_argument("--cdp", default=DEFAULT_CDP, help=f"CDP 地址（默认 {DEFAULT_CDP}）")
    parser.add_argument("--profile", default=None, help="Chrome 用户目录")
    parser.add_argument("--headless", action="store_true", help="无头模式（不建议）")
    parser.add_argument("--no-resume", action="store_true", help="忽略已有结果重新抓")
    parser.add_argument("--merge", action="store_true", help="额外合并为 _all_comments.csv")
    parser.add_argument("--debug", action="store_true", help="打印捕获的请求")
    parser.add_argument("--quiet", action="store_true", help="只输出错误")
    return parser


def build_start_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="socialfetch start",
        description="引导式入口：检查/批量登录 -> 输入检索词 -> 搜索并抓取正文与评论。",
    )
    parser.add_argument("--keyword", default=None, help="检索词；不填则交互式询问")
    parser.add_argument("--platform", default="all", help="逗号分隔的平台，默认 all")
    parser.add_argument("--posts", type=int, default=5, help="每个平台取前几条内容（默认 5）")
    parser.add_argument("-n", "--comments", type=int, default=50, help="每条内容最多抓多少评论（默认 50）")
    parser.add_argument("-o", "--out", default="output", help="输出目录（默认 ./output）")
    parser.add_argument("--formats", default="jsonl,csv,md", help="输出格式，逗号分隔")
    parser.add_argument("--sort", default="hot", choices=["hot", "time", "like"], help="B站评论排序")
    parser.add_argument("--sub", action="store_true", help="同时采集二级回复")
    parser.add_argument("--delay", type=float, default=1.2, help="请求间隔秒数（默认 1.2）")
    parser.add_argument("--proxy", default=None, help="HTTP(S) 代理")
    parser.add_argument("--cookie-file", default=None, help="cookies.json 路径")
    parser.add_argument("--browser", default="auto", choices=["auto", "cdp", "launch", "off"], help="浏览器模式")
    parser.add_argument("--cdp", default=DEFAULT_CDP, help=f"CDP 地址（默认 {DEFAULT_CDP}）")
    parser.add_argument("--profile", default=None, help="Chrome 用户目录")
    parser.add_argument("--headless", action="store_true", help="无头模式（不建议）")
    parser.add_argument("--no-login", action="store_true", help="跳过登录引导（自动化用）")
    parser.add_argument("--no-resume", action="store_true", help="忽略已有结果重新抓")
    parser.add_argument("--merge", action="store_true", help="额外合并为 _all_comments.csv")
    parser.add_argument("--debug", action="store_true", help="打印捕获的请求")
    parser.add_argument("--quiet", action="store_true", help="只输出错误")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        try:
            return cmd_start(build_start_parser().parse_args([]))
        except ScrapeError as exc:
            _log(f"错误：{exc}")
            if exc.hint:
                _log(f"提示：{exc.hint}")
            return 1
    if argv[0] == "start":
        args = build_start_parser().parse_args(argv[1:])
        try:
            return cmd_start(args)
        except ScrapeError as exc:
            _log(f"错误：{exc}")
            if exc.hint:
                _log(f"提示：{exc.hint}")
            return 1
        except KeyboardInterrupt:
            _log("\n已中断。")
            return 130
    if argv and argv[0] == "search":
        args = build_search_parser().parse_args(argv[1:])
        try:
            return cmd_search(args)
        except ScrapeError as exc:
            _log(f"错误：{exc}")
            if exc.hint:
                _log(f"提示：{exc.hint}")
            return 1
        except KeyboardInterrupt:
            _log("\n已中断。")
            return 130
    if argv and argv[0] == "login":
        sub = argparse.ArgumentParser(prog="socialfetch login")
        sub.add_argument("platform", choices=sorted(LOGIN_URLS))
        sub.add_argument("--cookie-file", default=None)
        sub.add_argument("--profile", default=None)
        return cmd_login(sub.parse_args(argv[1:]))
    if argv and argv[0] == "doctor":
        sub = argparse.ArgumentParser(prog="socialfetch doctor")
        sub.add_argument("--cookie-file", default=None)
        return cmd_doctor(sub.parse_args(argv[1:]))

    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.urls:
        parser.print_help()
        return 2
    try:
        return run(args)
    except ScrapeError as exc:
        _log(f"错误：{exc}")
        if exc.hint:
            _log(f"提示：{exc.hint}")
        return 1
    except KeyboardInterrupt:
        _log("\n已中断。")
        return 130
