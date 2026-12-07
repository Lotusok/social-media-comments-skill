---
name: social-comments
description: 采集小红书、抖音、微博、知乎、微信公众号、快手、B站的正文与评论区内容。支持两种用法：给定内容链接抓正文+评论，或给定检索词跨平台搜索内容再逐条抓正文和评论。输出 JSONL/CSV/Markdown。当用户要抓取/下载评论、留言、讨论，或按关键词做跨平台内容检索与舆情/选题分析时使用。
---

# 社交媒体内容采集

本技能自带一个可运行的工具 `scripts/socialfetch.py`，把 7 个平台的正文与评论区统一成表。
两条主线：**链接模式**（给 URL，抓这一条的正文+评论）和**检索模式**（给关键词，先搜内容再逐条抓）。

## 最快路径：引导式 start

```bash
bash scripts/bootstrap.sh                 # 1) 首次装依赖
.venv/bin/python scripts/socialfetch.py   # 2) 不带参数 = 引导式入口
```

它会依次做四件事：

1. 列出本次要采的平台和登录状态
2. 有未登录的平台 → 依次打开登录页，扫码后回车，自动保存登录态（一次搞定多个平台）
3. 问你要检索词
4. 搜索 → 逐条打开 → 抓正文+评论 → 输出中文表头的 CSV

```bash
# 已经知道关键词、想跳过交互
.venv/bin/python scripts/socialfetch.py start --keyword '考研' --platform bilibili --posts 10 -n 100 --sub
```

## 三条命令

```bash
# 引导式（推荐给人工用）
.venv/bin/python scripts/socialfetch.py start --keyword '人工智能'

# 检索模式：关键词 -> 前 N 条内容 -> 每条抓 M 条评论
.venv/bin/python scripts/socialfetch.py search '人工智能' --platform bilibili --posts 5 -n 100 -o output

# 链接模式
.venv/bin/python scripts/socialfetch.py 'https://www.bilibili.com/video/BV1GJ411x7h7' -n 200 -o output
```

`doctor` 随时可查环境与登录状态。

## 检索模式怎么走

```
关键词 ──搜索接口──▶ 内容列表(标题/作者/正文摘要/点赞/评论数)
                     └─逐条打开──▶ 正文 + 评论区 ──▶ jsonl/csv/md
```

- `--platform` 逗号分隔：`bilibili,weibo,zhihu,xiaohongshu,douyin,kuaishou`，或 `all`
- `--posts` 每个平台取前几条内容（默认 5），`-n/--comments` 每条抓多少评论（默认 50）
- 单个平台失败不会中断整批；最后看 `manifest.json` 和退出码

```bash
# 跨平台；未登录的平台会各自报错并跳过
.venv/bin/python scripts/socialfetch.py search '露营装备' --platform all --posts 3 -n 30 -o output

# 指定多个平台
.venv/bin/python scripts/socialfetch.py search '考研' --platform xiaohongshu,douyin --posts 10 -n 50
```

检索产物：

```
output/
  posts_index.csv            # 搜到的内容清单 + 每条抓了多少评论
  comments/<平台>_<id>.*      # 每条的评论（jsonl/csv/md）+ .post.json 正文元信息
  _all_comments.csv          # --merge 时合并
  manifest.json              # 各平台/各内容的成功失败
```

**公众号没有关键词检索**：搜狗微信已被反爬封死，微信客户端搜索不对外开放。`--platform wechat`
会直接报错并说明；公众号只能按文章 URL 抓（链接模式）。

## 通道选择（决定成败的关键）

| 平台 | 搜索 | 评论 | 是否需要登录 |
|---|---|---|---|
| B站 | 官方搜索 API（WBI 签名） | 官方评论 API | 评论抓全量必须（未登录只给 3 条预览） |
| 微博 | 移动端 container API | `buildComments` 接口 | 必须 |
| 知乎 | 浏览器捕获 search_v3 | 浏览器捕获 | 必须 |
| 小红书 | 浏览器捕获搜索接口 | 浏览器捕获 | 必须，强风控 |
| 抖音 | 浏览器捕获综合搜索 | 浏览器捕获 | 必须 |
| 快手 | 浏览器捕获 GraphQL | 浏览器捕获 | 必须 |
| 微信公众号 | ❌ 无公开检索 | 文章内 `appmsg_comment` | 网页端匿名基本被拦 |

**为什么用浏览器**：小红书 `x-s`、抖音 `a_bogus`、知乎 `x-zse-96` 是每天变的签名，逆向一坏就全废。
本工具直接驱动你已登录的 Chrome，读它自己发出的接口响应，稳定得多。

**B站匿名只有 3 条**是平台行为（接口直接返回 `is_end=true`），不是 bug；脚本会提示。
**公众号留言**匿名请求返回「验证」页，headless 还会被判「环境异常」；脚本会明确报错，不会假装 0 条。

## 登录（除 B站外都要）

```bash
.venv/bin/python scripts/socialfetch.py login xiaohongshu
.venv/bin/python scripts/socialfetch.py login douyin
.venv/bin/python scripts/socialfetch.py login weibo
.venv/bin/python scripts/socialfetch.py login zhihu
.venv/bin/python scripts/socialfetch.py login kuaishou
.venv/bin/python scripts/socialfetch.py login bilibili   # 只抓 3 条就不用登
```

登录态存在同一个 Chrome 用户目录，之后采集直接复用；cookie 同步写进
`~/.socialfetch/cookies.json` 供 API 通道用。换目录用 `SOCIALFETCH_HOME=/path`。

更稳的方式是接管你日常的 Chrome（风控最松）：

```bash
# 先完全退出 Chrome，再用调试端口启动并手动登录各平台
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --remote-debugging-port=9222 \
  --user-data-dir="$HOME/.socialfetch/cdp-profile"
# 采集时加 --browser cdp
.venv/bin/python scripts/socialfetch.py search '关键词' --platform xiaohongshu --browser cdp
```

## 常用参数

| 参数 | 作用 |
|---|---|
| `start` | 引导式：检查/批量登录 → 输入检索词 → 采集 |
| `--keyword` | `start` 用：直接给检索词，跳过交互提问 |
| `--no-login` | `start` 用：跳过登录引导（自动化/无 TTY 时） |
| `-n, --limit` / `--comments` | 每条内容最多抓多少评论（链接模式默认 100，检索模式默认 50） |
| `--posts` | 检索模式：每个平台取前几条内容（默认 5） |
| `-o, --out` | 输出目录，默认 `./output` |
| `--sub` | 同时抓二级回复（子评论） |
| `--sort hot\|time` | B站排序；增量采集用 `time` 更稳 |
| `--delay` | 请求间隔秒数，默认 1.2；被限流调到 3~5 |
| `--browser auto\|cdp\|launch\|off` | `auto` 优先连 9222，没有就自己开 Chrome |
| `--merge` | 多目标时额外合并成 `_all_comments.csv` |
| `--no-resume` | 忽略已有 jsonl，重新抓 |
| `--debug` | 打印捕获到的请求，排查"抓不到"时先开它 |
| `--platform` + 纯 ID | 没有链接时用，例如 `--platform douyin 7600...` |

## 输出字段

CSV 是中文表头（Excel 直接开）：

`平台, 内容ID, 内容标题, 内容链接, 评论ID, 楼层, 层级, 父评论ID, 根评论ID, 回复对象, 评论类型,
作者, 作者ID, 评论内容, 点赞数, 回复数, 发布时间, IP属地, 图片链接, 采集时间`

根评论和子评论的关系看这四列：

- **楼层**：同一条内容里根评论的序号（1,2,3…），子评论继承其根评论的楼层
- **层级**：`1`=根评论，`2`=子评论（回复某条评论）
- **回复对象**：子评论回复的那个人（根评论的回复就是根评论作者，楼中楼就是上一层作者）
- **父评论ID / 根评论ID**：机器可读的精确关系

CSV 按线程排序：根评论，紧跟它的所有子评论，再下一条根评论。`--sub` 才会采子评论。

JSONL 保留英文键（便于程序处理）：`platform, post_id, post_url, post_title, comment_id,
parent_id, root_id, is_sub, author, author_id, text, like_count, reply_count, created_at,
location, media, collected_at`，其中 `is_sub=1` 表示子评论。

正文：`*.post.json` 里有 `title, author, text, created_at, like_count, comment_count`，
检索结果另见 `posts_index.csv`（同为中文表头）。

## 交付前必须做的事

1. 看退出码和 `manifest.json`：`ok:false` 的目标不能当成抓到了。
2. 抽查 1~2 条 jsonl，确认 `text` 非空、`comment_id` 唯一。
3. 如实汇报条数、平台、失败原因；不要用"大概""应该有"糊弄。
4. B站未登录只会给 3 条，要主动说明；公众号拿不到留言要直说。

## 合规与尺度

只抓公开可见内容，用于个人研究/选题分析；控制频率（默认 1.2s/请求已经比较客气），
不要绕过登录、验证码或付费墙，不要把用户昵称/ID 批量用于画像或再分发。
平台条款和《个人信息保护法》都适用，商用前先确认授权。

## 在 DSH 里长期复用

默认安装位置是项目级（`<项目根>/.dsh/skills/`），换个工作目录就看不到了。想全局可用，把目录放到
`~/.dsh/skills/`（DSH_HOME 下的用户技能根，所有会话都扫）。详见 `README.md` 的「装成全局技能」。

沙箱会话（只能写工作区）里跑采集时，记得加 `SOCIALFETCH_HOME=.socialfetch`，否则写
`~/.socialfetch` 会被拒绝。

## 复用与分享

`SKILL.md` 只是说明书，**单独发它没用**：工具在 `scripts/`，细节在 `references/`，少了就跑不起来。

分享整个目录：

```bash
python3 scripts/package.py        # 生成 social-comments-skill.zip（不含 .venv 和 cookie）
```

对方拿到 zip 后三步：解压 → `bash scripts/bootstrap.sh` → `.venv/bin/python scripts/socialfetch.py doctor`。
Windows 用 `python scripts\bootstrap.py`，解释器换 `.venv\Scripts\python.exe`。

想让它变成"任何会话都能用"的技能：把 `social-comments/` 放进 `~/.dsh/skills/`（全局）
或 `<项目>/.dsh/skills/`（单项目），重载会话即可。用 git 管理也一样，`.venv` 已被 `.gitignore` 排除。

**不要分享** `~/.socialfetch/cookies.json` 和 `chrome-profile/`——里面是你的登录凭证。

## 出问题先看

- `references/troubleshooting.md` — 按报错查：没登录、被风控、搜索 0 条、浏览器起不来
- `references/platforms.md` — 各平台搜索/评论接口、字段、已知限制、加新平台的方法
