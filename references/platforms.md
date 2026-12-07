# 平台实现细节与已知限制

本文件记录每个平台走哪个接口、字段怎么映射、为什么会有上限。改动适配器前先读这里。

## 状态矩阵

| 平台 | 适配器 | 通道 | 匿名可用 | 已实测 | 关键限制 |
|---|---|---|---|---|---|
| B站 | `adapters/bilibili.py` | WBI 签名 Web API | 是（仅 3 条） | 是 | 未登录 `is_end=true`，只给 3 条 |
| 微博 | `adapters/weibo.py` | `weibo.com/ajax/statuses/buildComments` | 否 | 否 | 需要 SUB/SUBP cookie |
| 知乎 | `adapters/browser_platforms.py` | 浏览器捕获 `/api/v4/*/comments` | 否 | 否 | 需要登录 |
| 小红书 | `adapters/browser_platforms.py` | 浏览器捕获 `/api/sns/web/v2/comment/page` | 否 | 否 | 强风控，建议用日常 Chrome（CDP） |
| 抖音 | `adapters/browser_platforms.py` | 浏览器捕获 `/aweme/v1/web/comment/list` | 否 | 否 | 需要登录 + 正常浏览轨迹 |
| 快手 | `adapters/browser_platforms.py` | 浏览器捕获 GraphQL | 否 | 否 | 需要登录 |
| 公众号 | `adapters/wechat.py` | `mp/appmsg_comment` | 否 | 部分 | 匿名返回「验证」页 |

"未实测"= 代码路径完整、但没有可用账号在本机验证过；首次使用请先 `doctor` + 小 `-n` 试跑。

## B站

- 视频信息：`GET api.bilibili.com/x/web-interface/view?bvid=BV...`
- 评论：`GET api.bilibili.com/x/v2/reply/wbi/main`
  - 参数：`oid`(aid)、`type=1`、`mode`(2 时间 / 3 热度)、`pagination_str={"offset":"..."}`、`plat=1`、`web_location=1315875`
  - 需要 WBI 签名：`wts` + `w_rid = md5(sorted_query + mixin_key)`，mixin key 由 `/x/web-interface/nav` 的 `wbi_img` 两张图名按固定表打乱后取前 32 位
  - 还需要 `buvid3/buvid4` cookie（`/x/frontend/finger/spi` 领取），否则容易被 `-352` 风控
- 二级回复：`GET api.bilibili.com/x/v2/reply/reply?oid=&root=&pn=&ps=`
- 分页：跟着 `data.cursor.pagination_reply.next_offset` 走；`is_end` 表示结束
- **重要**：匿名访问第一页就 `is_end=true`，只返回 3 条（`all_count` 仍是真实总数）。要抓全量必须带
  `SESSDATA`；`login bilibili` 会把它写进 cookies.json

## 微博

- 正文：`GET weibo.com/ajax/statuses/show?id=<mid>`
- 评论：`GET weibo.com/ajax/statuses/buildComments?id=<mid>&is_repost=0&is_asc=0&max_id=&count=20&flow=0`
  - 返回 `data[]` + `max_id`（下一页游标）
  - 二级回复加 `is_child=1&id=<root_cid>&mid=<root_cid>`
- URL 里的 mid 可能是 base62（`weibo.com/uid/ABC123`），`base62_to_mid` 转成数字
- 需要 cookie `SUB`；没有就直接报错，不浪费请求

## 知乎 / 小红书 / 抖音 / 快手（浏览器通道）

共同机制 `sf/browser.py`：

1. `page.on("response")` 监听，按 URL 正则筛选评论接口
2. `goto` 后循环滚动 + 点「展开/更多」，直到响应数量不再增长（`idle_rounds=4`）
3. 每个捕获的 JSON 交给平台的 mapper，统一成 `Comment`

各平台差异在 `sf/adapters/browser_platforms.py` 的 `SPECS`：

| 平台 | 响应正则 | 评论列表键 | mapper 读的关键字段 |
|---|---|---|---|
| 知乎 | `/api/v4/(answers\|articles\|questions)/\d+/comments`、`/api/v4/comment_v2` | `data` | `content`、`author.name`、`like_count`、`created_time` |
| 小红书 | `/api/sns/web/v2/comment/page`、`.../sub/page`、`/api/sns/web/v1/feed` | `comments` | `content`、`user_info.nickname`、`like_count`、`create_time`、`sub_comments` |
| 抖音 | `/aweme/v1/web/comment/list`、`/aweme/v1/web/aweme/detail` | `comments` | `text`、`user.nickname`、`digg_count`、`cid`、`create_time` |
| 快手 | `/graphql`、`/rest/wd/photo/comment` | `comments` | `content`、`author.name`、`likeCount` |

`walk_lists()` 会递归找列表，所以接口外层结构变了也不至于立刻失效。字段名再变的时候，
改对应 mapper 的 `_first(item, "新字段", "旧字段")` 即可，不用动引擎。

**风控经验**：headless + 全新 profile 基本秒挂。优先 `--browser cdp` 接管日常 Chrome；
其次 `login` 出来的持久 profile，且保持有头模式。频率别超过 1 次/2 秒。

## 微信公众号

- 文章 HTML 里有：`var biz`、`var mid`、`var idx`、`var comment_id`
- 留言接口：`GET mp.weixin.qq.com/mp/appmsg_comment?action=getcomment&__biz=&appmsgid=&idx=&comment_id=&offset=&limit=`
  - 正常返回 `window.cgiData = {...}`，取 `elected_comment[]`、`elected_comment_total_cnt`
  - 匿名请求目前返回「验证」页（`<title>验证</title>`），headless 浏览器则被判「环境异常」
- 也就是说：**网页端匿名抓留言基本不可行**。文章没开留言时 `comment_id` 为空，返回 0 条是正常的；
  接口被拦时脚本会抛错，不会假装 0 条
- 真要做的话：用登录了微信网页版/开平 API 的 cookie（`pass_ticket`、`key`、`appmsg_token`），
  或走「公众号文章导出+人工」的合规路径

## 加一个新平台

1. `sf/platforms.py`：加 URL 识别分支 + `PLATFORM_LABELS`
2. API 型 → 写 `sf/adapters/xxx.py`，实现 `fetch(target, http, limit, ...) -> (Post, list[Comment])`
3. 浏览器型 → 在 `sf/adapters/browser_platforms.py` 的 `SPECS` 加一条 + 一个 mapper
4. `sf/cli.py`：`fetch_target` 里分派；`BROWSER_PLATFORMS` 或 API 分支
5. 用 `-n 5 --debug` 跑通，再补本文件的状态矩阵

## 关键词检索实现

检索模式先跑搜索接口拿内容列表，再复用上面的评论适配器逐条抓。搜索层在 `sf/search.py`。

| 平台 | 搜索入口 | 关键参数 | 解析 |
|---|---|---|---|
| B站 | `GET /x/web-interface/wbi/search/type` | `search_type=video, keyword, page, page_size=30, order` | `data.result[]`，取 `bvid/author/title/desc/review/like`；过滤 `type!=video` 和空 bvid |
| 微博 | `GET m.weibo.cn/api/container/getIndex` | `containerid=100103type=1&q=<kw>`, `page_type=searchall`, `page` | `data.cards[].mblog` |
| 知乎 | 浏览器打开 `/search?type=content&q=` | 捕获 `/api/v4/search_v3` | `data[].object.url` 里的 answer/article id |
| 小红书 | 浏览器打开 `/search_result?keyword=&type=51` | 捕获 `/api/sns/web/v1/search/notes` | `items[].note_card` |
| 抖音 | 浏览器打开 `/search/<kw>?type=general` | 捕获 `/aweme/v1/web/general/search/single` | `data[].aweme_info` |
| 快手 | 浏览器打开 `/search/video?searchKey=` | 捕获 `/graphql` | 递归找带 `caption` + `photoId` 的节点 |
| 公众号 | 无 | — | 搜狗微信已被反爬封锁；只能按文章 URL 抓 |

注意点：

- B站搜索同样要 WBI 签名 + `buvid3`，和评论共用 `_Client`
- 微博搜索匿名返回 432，必须带 cookie
- 浏览器搜索用 `BrowserSession.capture()`，和评论捕获是同一套引擎；搜索页一般滚 3~5 屏就够
- 解析器对字段做了多别名兜底（`_first`/`_iter_dicts`），平台改字段名时先改 `sf/search.py` 里对应的
  `_zhihu/_xiaohongshu/_douyin/_kuaishou`
- `scripts/tests/test_search_parsers.py` 用合成 JSON 覆盖了四个解析器，改完先跑它
