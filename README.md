# social-comments（社交媒体正文与评论采集）

一个命令行工具 + DSH 技能：按**链接**或**检索词**采集 B站 / 微博 / 知乎 / 小红书 / 抖音 / 快手
的正文与评论区，输出 JSONL、中文表头 CSV、Markdown。

## 安装（3 条命令）

```bash
# 1) 装依赖（macOS/Linux；Windows 用 python scripts\bootstrap.py）
bash scripts/bootstrap.sh

# 2) 自检
.venv/bin/python scripts/socialfetch.py doctor

# 3) 跑起来（不带参数 = 引导式：查登录 → 批量登录 → 问检索词 → 采集）
.venv/bin/python scripts/socialfetch.py
```

Windows 下把 `.venv/bin/python` 换成 `.venv\Scripts\python.exe`。

## 安装成 DSH 技能

DSH 会扫描这几个技能根（优先级从高到低）：

| 位置 | 作用范围 |
|---|---|
| `<项目根>/.dsh/skills/` | 只在该项目（项目根 = 最近含 `.git` 的祖先，没有就用会话 cwd） |
| `<项目根>/.agents/skills/` | 同上，跨 agent 工具通用目录 |
| `~/.dsh/skills/` | 所有项目、所有会话 |
| `~/.agents/skills/` | 同上，跨 agent 工具通用目录 |

安装到全局：

```bash
mkdir -p ~/.dsh/skills
rsync -a --exclude .venv --exclude __pycache__ --exclude output \
  social-comments/ ~/.dsh/skills/social-comments/
cd ~/.dsh/skills/social-comments && bash scripts/bootstrap.sh
```

验证：新开一个会话，问模型"你现在能用哪些技能"，列表里应出现 `social-comments`；
或者直接说"用 social-comments 抓这个链接"。

技能入口是 `SKILL.md`，模型只看得到 `name` 和 `description`。目录名必须和 frontmatter 的
`name` 一致（都是 `social-comments`），否则定义会被拒绝。

## 用法

```bash
# 引导式
.venv/bin/python scripts/socialfetch.py

# 关键词检索
.venv/bin/python scripts/socialfetch.py search '人工智能' --platform bilibili --posts 5 -n 100

# 链接模式
.venv/bin/python scripts/socialfetch.py 'https://www.bilibili.com/video/BV...' -n 200
```

详细说明见 `SKILL.md`，排障见 `references/troubleshooting.md`。

## 注意

- 除 B站（匿名仅 3 条预览）外都要先 `login` 扫码登录
- 公众号没有关键词检索，只能按文章 URL 抓，且匿名拿不到留言
- 登录态存在 `~/.socialfetch/`，**不要把它发给别人**
