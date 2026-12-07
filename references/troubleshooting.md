# 排障

按报错对号入座。改完先 `-n 5 --debug` 小流量验证，别直接上大任务。

## 起步阶段

**`ModuleNotFoundError: playwright`**
依赖没装或装错解释器。用技能自带的 venv：
```bash
bash scripts/bootstrap.sh
.venv/bin/python scripts/socialfetch.py doctor
```

**`无法创建浏览器配置目录 ... Operation not permitted`**
沙箱/权限不允许写 `~/.socialfetch`。设 `SOCIALFETCH_HOME` 到可写目录：
```bash
SOCIALFETCH_HOME=./.socialfetch .venv/bin/python scripts/socialfetch.py '<url>' -n 20
```

**`Executable doesn't exist ... chrome`**
没装 Chrome 或 Playwright 找不到它。装了 Chrome 仍报错时，用 CDP 模式接管系统 Chrome（见下）。

**`doctor` 里某平台 HTTP 000 / 超时**
网络或代理问题。加 `--proxy http://127.0.0.1:7890`，或先确认浏览器能打开该站。

## "抓到了但只有几条"

**B站只出 3 条**
匿名访问被限制，返回的 `is_end=true` 是平台行为，不是 bug。`login bilibili` 后重试。

**微信返回 0 条**
先分清两种情况：
- 文章没开留言：`comment_id` 为空，0 条正常
- 接口被拦：会报「公众号留言接口被风控拦截（返回验证页）」，这是匿名访问的上限，换 cookie 也未必行，如实告知用户

**其他平台只抓到一屏**
页面是虚拟列表 / 需要点「展开」。先 `--debug` 看捕获了哪些响应：
- 一个都没捕获 → 没登录或选择器/接口变了
- 捕获了但条数少 → 加大 `--delay`，或手动在浏览器里滚一遍确认有更多

## 被风控

报错含 `-352`、`-412`、`403`、`429`、`访问频繁`：

1. `--delay 3`（甚至 5），`-n` 先降到 50
2. 换 `--browser cdp` 用日常 Chrome（带真实浏览历史，风控最松）
3. 停 10~30 分钟再试；不要换 IP 硬刷
4. 微博/小红书连续失败时，先在浏览器里正常刷几分钟再采集

**不要**为了绕过验证去接打码平台或伪造设备指纹——超出本技能范围，也有合规风险。

## 浏览器相关

**Chrome 起不来 / 闪退**
- 关掉所有 Chrome 再试（profile 目录被占用）
- 换目录：`--profile ./chrome-profile`
- macOS 上用系统 Chrome：确认 `/Applications/Google Chrome.app` 存在

**想接管已登录的 Chrome（推荐）**
```bash
# 彻底退出 Chrome 后
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --remote-debugging-port=9222 --user-data-dir="$HOME/.socialfetch/cdp-profile"
# 在打开的窗口里登录各平台，然后
.venv/bin/python scripts/socialfetch.py '<url>' --browser cdp -n 200
```
注意：调试端口开着时，本机任何程序都能控制这个浏览器，用完关掉。

**页面卡在登录/验证**
`login <platform>` 用的是持久 profile，登录一次后一直有效；过期了重新 login。

## 数据不对

**`text` 里带 HTML 标签**
mapper 只做了简单去标签。遇到漏网的，把该平台 mapper 的 `_text()` 换成更严的正则，或在导出后清洗。

**评论重复 / 条数比预期多**
`dedupe()` 按 `platform:post_id:comment_id` 去重；若平台把同一条评论放在不同页，仍会保留第一条。
`--sub` 会把二级回复也算进 `-n` 的预算。

**断点续采重复**
默认按已有 jsonl 里的 `comment_id` 跳过。要重抓就 `--no-resume`（并先删旧文件，否则会追加）。

## 性能

- `-n 1000` 在 B站约 50 页 × 1.2s ≈ 1 分钟；浏览器通道更慢（每屏 1.2s + 渲染）
- 多目标串行执行，浏览器只开一个；不要并行跑多个进程抢同一个 profile
- 大任务建议 `--sort time` 增量采，配合定时任务每天补新评论

## 检索模式

**`search` 一条都没搜到**
先看是哪个平台失败：
- 报「需要登录态」→ `login <platform>`
- 报「搜索没有拿到结果」→ 加 `--debug`，看浏览器捕获了哪些响应；大概率未登录或风控
- 公众号 → 本来就没有关键词检索，改用文章 URL

**只搜到几条 / 翻页不动**
B站搜索默认按相关度，`--posts` 只是截断，不会自动翻很多页；要更多就调大 `--posts`。
微博第 2 页开始可能返回空 cards，属正常限流。

**搜索到了但评论全失败**
搜索和评论是两步：搜索用登录态，评论还要各自平台的权限。看 `manifest.json` 里
`stage: "comments"` 的条目，多半是评论接口被风控或该内容关闭了评论。

**检索模式跑得慢**
每条内容都要打开一次页面（浏览器通道），10 条大约 2~4 分钟。先用 `--posts 3 -n 20` 试水。
