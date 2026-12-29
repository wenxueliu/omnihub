# 平台参考

每个平台的来源顺序、专用参数与错误映射。本文由仓库当前状态生成，
已发布版本（PyPI）见文末的版本差异说明。

用 `omnihub explain --platform <id>` 可以随时查看**当前安装**的真实来源顺序，
它永远比本文更新。

## 路由与优先级

优先级数字越小越先尝试。`--platform` 锁定单个平台；`read` 按 URL 域名自动路由，
域名不固定的平台（`rss`、`notebooklm`）必须显式指定。

| 平台 | 优先级 | 动作 |
|---|---|---|
| `web` | 10 | read, search |
| `github` | 100 | read, search |
| `bilibili` | 110 | read, search |
| `v2ex` | 120 | read, search |
| `reddit` | 130 | read, search |
| `youtube` | 140 | read, search |
| `twitter` | 150 | read, search |
| `xueqiu` | 160 | read, search |
| `xiaohongshu` | 170 | read, search |
| `xiaoyuzhou` | 180 | read, search, transcribe |
| `linkedin` | 190 | read, search |
| `deepwiki` | 200 | read |
| `notebooklm` | 210 | read, search |
| `wechat` | 220 | read, search |
| `zhihu` | 230 | read, search |
| `rss` | 240 | read |
| `arxiv` | 250 | download, read, search |
| `hackernews` | 260 | read, search |
| `chatgpt` | 300 | chat |
| `deepseek` | 310 | chat |
| `gemini` | 320 | chat |
| `glm` | 330 | chat |
| `noop` | 999 | read, search |

对话平台（`chatgpt`、`deepseek`、`gemini`、`glm`）只声明 `chat`，因此不会参与
`search` / `read` 的默认路由，必须用 `--platform` 或已有会话选中。

## 平台细节

- `github`：REST 搜索仓库；读取仓库（含 README）、issue、PR。设置
  `GITHUB_TOKEN` 或 `GH_TOKEN` 可提高限额并访问私有仓库。
- `v2ex`：SOV2EX 搜索主题，V2EX 公共 API 读取主题和第一页回复。
- `bilibili`：Exa `site:bilibili.com` 搜索；`read` 通过 kimi-webbridge 在
  已登录浏览器里解析视频 `cid` 和字幕签名地址，再下载 AI/CC 字幕 JSON，
  输出带标题、UP 主、发布时间和逐条字幕正文的 item（存在多语言轨道时每条
  轨道一个 item）。字幕默认以 `.txt` + `.srt` 写入当前目录的 `_raw/`
  （可用 `OMNIHUB_RAW_DIR` 覆盖），文件路径记录在 item 的
  `raw.saved_files`。不需要 `BILIBILI_COOKIE`；daemon 或登录态缺失时
  `read` 记为 `SKIP`，`search` 不受影响。
- `reddit`：Exa `site:reddit.com` 搜索；Exa fetch 读取公开帖子与高赞评论，
  daemon 可用时可用真实浏览器兜底（Reddit 的匿名 JSON 与 Jina 都返回 403）。
- `youtube`：Exa `site:youtube.com` 搜索；Exa fetch 读取页面正文/字幕文本，
  daemon 可用时可用真实浏览器兜底。
- `rss`：`read` 用标准库解析 RSS 2.0 / Atom / RDF 订阅源，按 feed 顺序返回
  条目（标题、链接、作者、发布时间和正文纯文本）。feed 域名不固定，URL
  路由无法识别，需显式指定 `--platform rss`；条目正文只有摘要时，再把
  `url` 交给 `web` 平台读全文。
- `arxiv`：`search` 走公开的 arXiv export API，普通关键词会转成
  `all:"term" AND ...`，可用 `categories`（`cs.AI,cs.LG`）、`date_from` /
  `date_to`、`sort`、`order`、`start` 过滤与分页；`read` 返回论文元数据、
  分类、评论、PDF 链接和摘要；`download` 把 PDF 和/或 LaTeX 源码（外加一份
  `.json` 元数据）写入 `$OMNIHUB_RAW_DIR/arxiv` 或 `./_raw/arxiv`，已存在
  的文件默认复用，路径记录在 `raw.saved_files`。不需要 Key 或浏览器；平台
  按 arXiv 的要求对 API 做了 `min_interval: 3` 的节流。
- `hackernews`：`search` 走公开的 Algolia HN 镜像，按相关度或时间返回故事，
  可用 `tags` 限定 `story` / `ask_hn` / `show_hn` / `poll` / `job`；`read`
  接受 HN item URL/id、原文链接、故事标题，或 `https://news.ycombinator.com/`
  返回首页列表。读取一次给出故事元数据、链接文章正文（Jina Reader 失败后回退
  直连 HTTP 提取，两者都失败只记录在 `raw.article_error`）和嵌套评论树；
  `comments`、`max_depth` 控制评论数量与层级，`include_article=false`
  跳过正文抓取。不需要 Key 或浏览器，评论即使正文抓取失败也会返回。
- `twitter` / `xueqiu` / `xiaohongshu` / `linkedin` / `zhihu`：搜索与读取都通过
  kimi-webbridge 在用户已登录的真实浏览器里执行站点 JavaScript。平台目录
  只保存选择器与提取逻辑，`browse` 复合动作负责导航、等待选择器、登录/风控
  标记和结果限流。daemon 不可用时这些平台记为 `degraded`，不会让 `doctor`
  失败。`twitter` 的 `read` 除推文 URL 外还接受 `https://x.com/home`：脚本会
  切回 For You 标签并向下翻页收集首页推荐流，同时把每条的坐标记在 x.com localStorage，
  下次读到上次返回过的坐标就停止（该条带 `raw.previous_position: true`）；
  在 target 后加 `#omnihub-reset` 可清空坐标重新读取。Twitter 另有 Exa
  `site:x.com` 搜索兜底。`zhihu` 读取支持
  `zhihu.com/question/<id>`（返回前三个回答）、
  `zhihu.com/question/<id>/answer/<id>`（只返回指定回答）和
  `zhuanlan.zhihu.com/p/<id>` 专栏文章；配置 `JINA_API_KEY` 时，`read`
  优先走 `https://r.jina.ai`，失败再回退浏览器。
- **标签页生命周期**：每次 `read` / `browse` / `chat` 使用独立 session，结束后
  （成功、失败或超时）都会关闭该 session 的全部标签页；并发查询不会互相关闭
  对方的标签，超时恢复也只接管 `omnihub:` 分组内的标签，不会动用户自己打开
  的页面。`chat` 的会话延续不依赖标签页常驻：下一次用会话 URL 重新打开即可。
- `xiaoyuzhou`：Exa `site:xiaoyuzhoufm.com` 搜索；读取优先 Jina，daemon
  可用时用真实浏览器兜底，最后再走 Exa fetch。`transcribe` 从单集页面
  提取公开音频地址，经 ffmpeg 压缩切片后调用 Whisper 兼容接口（Groq /
  OpenAI）转文字，`--polish` 再让 Groq Llama 补中文标点。需要
  `ffmpeg` 与 `GROQ_API_KEY` 或 `OPENAI_API_KEY`（环境变量或
  `~/.omnihub/secrets.yaml`）；密钥缺失时返回 `NEED_SETUP`，不会影响
  `search` / `read`。
- 小红书的读取链接必须带搜索结果里的 `xsec_token`；token 会过期，因此
  `check` 只对搜索做 live 回归。
- `wechat`：搜索优先走 Exa `site:mp.weixin.qq.com`，直接返回文章原文链接；
  Exa 不可用时回退到 Sogou 微信搜索的浏览器页面（结果为 Sogou 跳转链接，
  只在执行搜索的浏览器 session 内可解析）。`read` 优先走直连 HTTP：公众号
  文章是服务端渲染的，桌面 Chrome UA 一次 GET 即可拿到 `#js_content`，由
  `scripts/parse.py` 提取标题、公众号名、发布时间、正文和图片 URL；遇到
  `wappoc_appmsgcaptcha` 验证页时记为 `UPSTREAM_BROKEN`，回退到
  kimi-webbridge（在轻量标签页应用移动端微信 UA 后加载）再读一次。文章 URL
  可能随时被删除，因此 `check` 只对搜索做 live 回归。
- `deepwiki`：读取公开仓库的 DeepWiki 文档。直接 POST 官方 MCP 端点
  `read_wiki_contents`，无需 Node 或 API Key；接受 `owner/repo`、GitHub
  仓库 URL 或 deepwiki.com URL。未索引的仓库返回 `NOT_FOUND` 并提示先在
  deepwiki.com 打开一次。
- `chatgpt` / `deepseek` / `gemini` / `glm`：每个模型一个对话平台，只声明 `chat`
  动作：把一条 prompt 注入用户已登录的真实浏览器、提交、等待流式输出稳定，
  返回最新一条 assistant 回答。默认每次新建对话；结果 item 的 `url` 是会话
  地址，可用 `--conversation URL` 继续，或用 `--session NAME` 让同一个名字
  自动续聊（`--new` 重开）。命名会话保存在
  `~/.omnihub/state/chat_sessions.json`（`OMNIHUB_STATE_DIR` 可改写，0600），
  只存平台 id、会话 URL/id、轮次和时间戳，不存 prompt 或回答。`--list` /
  `--forget` 管理会话，`--prompt-file` 读取长 prompt。daemon 不可用时平台
  记为 `degraded`；登录墙、验证码、限流和超时会分别映射为
  `NEED_LOGIN`、`PLATFORM_BLOCKED`、`RATE_LIMITED`、`TIMEOUT`。
  `glm` 默认打开 `https://chatglm.cn/miniapp/home?lang=zh`（当前 AgentMore
  构建会跳到 `https://chatglm.cn/?lang=zh`），会话地址形如
  `/chat/general/<chat_id>` 或 `/chat/<claw_id>/<chat_id>`；编辑器是
  `.chat-textarea textarea`，生成中用 `button.send-button--stop` 判断。
  这是 OmniHub 里唯一的“写”动作：它会真的发送消息，不替用户登录，也
  不做多模型编排——需要多个模型时按平台分别调用。
- `notebooklm`：搜索与读取本机 Google NotebookLM。`search` 用
  `notebooklm list --json` 列出并按标题过滤，`read` 用
  `notebooklm summary --json --topics` 返回摘要和建议问题。需要本机安装
  `notebooklm` CLI（`pip install notebooklm-py`）并已完成 `notebooklm
  login`；CLI 缺失时平台标记为 `degraded`，来源自动 `SKIP`。


## 版本差异

PyPI 上已发布的 `omnihub 0.4.0` 包含上表全部 23 个平台。

`omnihub platforms --text` 反映的是**当前安装**的真实清单，以它为准。
