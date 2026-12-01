# OmniHub

**One hub for every source your agent needs.**

配置驱动、按平台组织的 Agent 互联网信息中枢：把任意网页与平台统一成
`search` / `read` 结果，交给 Agent 直接消费。

当前完成 **M4** 并进入 **M5**：M0 契约层（目录发现、manifest 校验、两级
优先级路由）+ M1 执行层（HTTP/CLI/OpenCLI 适配器、`web` 公共网页平台）+
M2 平台批次一（`github`、`v2ex`、`bilibili`）+ M3 有状态工具与按需抓取
（kimi-webbridge `daemon` 适配器、`search --enrich N`）+ M4 插件校验与
信任、`explain` 来源明细、`SKILL.md` 生成、平台批次二（`reddit`、
`youtube`）+ M5 平台自声明的 `check` live 回归与统一限流/冷却 + 平台批次三
（`twitter`、`xueqiu`、`xiaohongshu`、`xiaoyuzhou`、`linkedin`，浏览器
`browse` 复合动作）+ 工具型平台（`deepwiki` 公开 MCP、`notebooklm` 本地
CLI）+ 微信公众号（`wechat`：Exa 搜索、Sogou 浏览器兜底、直连 HTTP
读取、浏览器兜底）+ 知乎（`zhihu`：登录态浏览器搜索与问题/回答/专栏读取）+ arXiv
（`arxiv`：论文检索、元数据/摘要读取、PDF 与 LaTeX 源码下载）。CLI 已支持
`platforms`、`doctor`、`explain`、`plugin`、`skill`、`check`、`cooldowns`、
`search`、`read`、`download` 和 `chat`。剩余平台、MCP 适配器详见
`docs/implementation.md`。

## 快速开始

```bash
cd services/omnihub
python -m pytest -q

# 列出发现的平台（JSON 是默认输出）
python -m omnihub.cli platforms

# 解释一次请求会走哪些平台
python -m omnihub.cli explain --platform web --action search
python -m omnihub.cli explain --url https://www.example.com/a --action read

# 搜索与按需读取
python -m omnihub.cli search "yt-dlp github" --platform web --limit 3
python -m omnihub.cli read https://example.com --platform web

# 指定公共网页搜索后端（auto = Exa → Bing → Google）
python -m omnihub.cli search "yt-dlp github" --platform web --engine bing --limit 3
python -m omnihub.cli search "yt-dlp github" --platform web --engine google --limit 3

# 搜索后自动补正文（失败隔离，失败项进 meta.enrich_errors）
python -m omnihub.cli search "example domain" --limit 3 --enrich 2

# 站点平台
python -m omnihub.cli search "flask" --platform github --limit 3
python -m omnihub.cli read https://github.com/pallets/flask/issues/42 --text
python -m omnihub.cli search "python 限流" --platform v2ex --limit 3
python -m omnihub.cli read https://www.v2ex.com/t/1 --text
python -m omnihub.cli search "rust 教程" --platform bilibili --limit 3
python -m omnihub.cli read https://www.bilibili.com/video/BV1S1dPBYEG9 --text
python -m omnihub.cli search "asyncio" --platform reddit --limit 3
python -m omnihub.cli read https://www.reddit.com/r/Python/comments/j531n0/an_introduction_to_async_programming_python/ --text
python -m omnihub.cli search "asyncio tutorial" --platform youtube --limit 3
python -m omnihub.cli read https://www.youtube.com/watch?v=oAkLSJNr5zY --text

# 登录态平台（需要本机 kimi-webbridge daemon 与浏览器登录）
python -m omnihub.cli read https://www.bilibili.com/video/BV1S1dPBYEG9 --text
python -m omnihub.cli search "openai" --platform twitter --limit 3
python -m omnihub.cli read https://x.com/user/status/1 --text
python -m omnihub.cli search "茅台" --platform xueqiu --limit 3
python -m omnihub.cli search "咖啡" --platform xiaohongshu --limit 3
python -m omnihub.cli search "科技" --platform xiaoyuzhou --limit 3
python -m omnihub.cli transcribe https://www.xiaoyuzhoufm.com/episode/6adcced4c96c8942ec11a649 --text
python -m omnihub.cli search "python" --platform linkedin --limit 3
python -m omnihub.cli read https://www.linkedin.com/jobs/view/4379639599/ --text
python -m omnihub.cli search "人工智能" --platform wechat --limit 3
python -m omnihub.cli read https://mp.weixin.qq.com/s/nN5HH8JGVH9IQvuM5m-bIw --text
python -m omnihub.cli search "人工智能" --platform zhihu --limit 3
python -m omnihub.cli read https://www.zhihu.com/question/2091313900331479158 --text
python -m omnihub.cli read https://zhuanlan.zhihu.com/p/2097443010631955992 --text

# 对话平台（需要本机 kimi-webbridge daemon 与浏览器登录）
# 默认每次新建对话；结果 item 的 url 就是后续可复用的会话地址
python -m omnihub.cli chat "用三句话解释 RAG" --platform deepseek --text
python -m omnihub.cli chat "继续展开第二点" --platform deepseek --conversation "https://chat.deepseek.com/a/chat/s/xxxxxxxx" --text
python -m omnihub.cli chat "智谱清言怎么看？" --platform glm --text

# 命名会话：第一次创建，之后同一个名字自动续聊；--new 重新开一个
python -m omnihub.cli chat "评审这份架构方案" --platform chatgpt --session design-review --text
python -m omnihub.cli chat "那数据库层呢？" --platform chatgpt --session design-review --text
python -m omnihub.cli chat "换个话题" --platform chatgpt --session design-review --new --text
python -m omnihub.cli chat --list
python -m omnihub.cli chat --forget design-review

# arXiv 论文检索、读取与下载（文件默认落在 ./_raw/arxiv）
python -m omnihub.cli search "retrieval augmented generation" --platform arxiv --limit 5 --text
python -m omnihub.cli search "diffusion" --platform arxiv --param categories=cs.CV,cs.LG --param date_from=2026-01-01 --text
python -m omnihub.cli read https://arxiv.org/abs/1706.03762 --platform arxiv --text
python -m omnihub.cli download 1706.03762 --platform arxiv --format pdf --text
python -m omnihub.cli download 1706.03762 --platform arxiv --format both --param output_dir=/tmp/papers --text

# 工具型平台
python -m omnihub.cli read facebook/react --platform deepwiki --text
python -m omnihub.cli search "asyncio" --platform notebooklm --limit 3
python -m omnihub.cli read nbb0987654321 --platform notebooklm --text

# 检查工具、适配器、凭据与登录提示（不发起网络请求）
python -m omnihub.cli doctor --text

# 平台自声明的 live 回归（--dry-run 只列出计划，不联网）
python -m omnihub.cli check --dry-run --text
python -m omnihub.cli check --platform github --platform reddit --text

# 查看 / 清除本地冷却账本（显式操作，不会自动绕过限流）
python -m omnihub.cli cooldowns --text
python -m omnihub.cli cooldowns reset --platform github --text

# 第三方插件：只校验、不执行；生成给 Agent 用的 SKILL.md
python -m omnihub.cli plugin validate ~/.omnihub/plugins
python -m omnihub.cli plugin list --text
python -m omnihub.cli skill --output SKILL.md

# 离线契约示例平台
python -m omnihub.cli search hello --platform noop --limit 2 --text

# 安装后也可用 omnihub 命令
pip install -e .
omnihub platforms --text
```

### 小红书 kimi-webbridge CLI

除了平台化的 `search/read`，仓库还提供了一个可独立使用的小红书 CLI。它在
用户已登录的真实浏览器里执行搜索、捕获笔记的 `xsec_token`、再读取正文，
并提供作者主页兜底与 token 缓存：

```bash
# 安装后使用 xiaohongshu-cli；未安装则用 python -m
python -m omnihub.platforms.xiaohongshu.scripts.xiaohongshu_cli login-status
python -m omnihub.platforms.xiaohongshu.scripts.xiaohongshu_cli search "西安 红叶" --limit 5
python -m omnihub.platforms.xiaohongshu.scripts.xiaohongshu_cli read 6addcd87000000002c00cb5a
python -m omnihub.platforms.xiaohongshu.scripts.xiaohongshu_cli read <note-id> --author-url "<作者主页 URL>"
```

输出统一为 `{"ok": true, "data": ...}`，错误时为
`{"ok": false, "error": {"code", "message"}}` 并以非零码退出。token 缓存在
`$XDG_CACHE_HOME/xiaohongshu-cli/notes.json`（0600，不保存查询词）。平台技能入口
见 [`omnihub/platforms/xiaohongshu/SKILL.md`](omnihub/platforms/xiaohongshu/SKILL.md)，
CLI 的完整参数与错误码见
[`references/xiaohongshu-cli.md`](omnihub/platforms/xiaohongshu/references/xiaohongshu-cli.md)。

`web` 是公共网页兜底平台：搜索默认按 Exa hosted MCP（无需 Key）→ Bing
（经 Jina Reader）→ Google（kimi-webbridge 真实浏览器）依次尝试，可用
`--engine exa|bing|google` 指定单一后端；读取依次
尝试 Jina Reader、kimi-webbridge 真实浏览器（daemon 可用时）、Exa。它的
默认优先级是 10，因此普通 `search` 默认走公共网页；站点平台（`github`
100、`bilibili` 110、`v2ex` 120、`reddit` 130、`youtube` 140、`twitter`
150、`xueqiu` 160、`xiaohongshu` 170、`xiaoyuzhou` 180、`linkedin` 190、
`deepwiki` 200、`notebooklm` 210、`wechat` 220、`zhihu` 230、`rss` 240、
`arxiv` 250）通过 `--platform`，或
routing 里自定义的 `intents` 使用。`read` 按 URL 域名
先选站点平台，再自动把 `web` 作为最后一个来源。对话平台
（`chatgpt` 300、`deepseek` 310、`gemini` 320、`glm` 330）只声明 `chat`，
因此不会参与 `search` / `read` 的默认路由，必须用 `--platform`（或已有
会话）选中。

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
- `twitter` / `xueqiu` / `xiaohongshu` / `linkedin` / `zhihu`：搜索与读取都通过
  kimi-webbridge 在用户已登录的真实浏览器里执行站点 JavaScript。平台目录
  只保存选择器与提取逻辑，`browse` 复合动作负责导航、等待选择器、登录/风控
  标记和结果限流。daemon 不可用时这些平台记为 `degraded`，不会让 `doctor`
  失败。Twitter 另有 Exa `site:x.com` 搜索兜底。`zhihu` 读取支持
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

## 目录

```
omnihub/
  cli.py                 # platforms / doctor / explain / check / cooldowns / search / read / download / transcribe / chat
  transcribe.py          # ffmpeg 压缩切片 + Groq/OpenAI Whisper 音频转写
  core/
    config.py            # 分层 routing 配置
    chat_sessions.py     # chat --session 的命名会话账本（0600，原子写）
    context.py           # 子进程、HTTP、secret；超时/输出上限
    doctor.py            # 工具/适配器/凭据/登录态体检（不联网）
    normalize.py         # item 归一、URL 规范化、聚合去重
    pipeline.py          # 路由 → 来源降级 → 解析 → envelope
    policy.py            # 超时、输出上限、URL 安全、错误分类
    registry.py          # 扫描/校验/索引 platform.yaml
    result.py            # Item / envelope / error codes（复用 Agent-Reach）
    router.py            # 显式平台 / URL / intent / priority
    schema/              # JSON Schema
    template.py          # ${param} / ${secret:NAME} / 过滤器模板
    enrich.py            # search --enrich N：并发补正文、失败隔离
    plugins.py           # 第三方插件校验（不执行代码）
    skill.py             # 由 registry 生成 SKILL.md
  adapters/
    base.py              # Adapter / ToolCall / RawResult 协议
    builtin.py           # 平台目录内可信 Python hooks
    http.py / cli.py / opencli.py
    daemon.py            # kimi-webbridge：/status、session、cursor 分页、browse 站点脚本、chat 交互
  parse/
    generic.py           # JSON / YAML / OpenCLI / text 解析链
    web.py               # 共享 Exa / Jina / Bing 解析器
    daemon.py            # 浏览器读取结果 → 统一 item
  platforms/noop/        # 最小离线平台（契约测试/示例）
  platforms/web/         # Exa / Bing / Google 搜索 + Jina 公共网页读取
  platforms/github/      # GitHub 搜索、仓库/issue/PR 读取
  platforms/v2ex/        # SOV2EX 搜索、主题与回复读取
  platforms/bilibili/    # Exa 搜索、浏览器解析 + 字幕 JSON 读取
  platforms/reddit/      # Exa 搜索与帖子读取、浏览器兜底
  platforms/youtube/     # Exa 搜索与视频页/字幕读取、浏览器兜底
  platforms/twitter/     # 登录态浏览器搜索与推文读取（Exa 搜索兜底）
  platforms/xueqiu/      # 登录态浏览器讨论搜索与状态读取
  platforms/xiaohongshu/ # 登录态浏览器笔记搜索与读取；scripts/xiaohongshu_cli.py + references/
  platforms/xiaoyuzhou/  # Exa 搜索、Jina/浏览器/Exa 读取、Whisper 转写
  platforms/linkedin/    # 浏览器内 guest API 职位搜索与职位详情
  platforms/wechat/      # Exa/Sogou 搜索、直连 HTTP 读取公众号文章（浏览器兜底）
  platforms/deepwiki/    # 公开 MCP 读取仓库 DeepWiki 文档
  platforms/notebooklm/  # 本地 notebooklm CLI：笔记本搜索与摘要
  platforms/arxiv/       # arXiv API 检索、元数据/摘要读取、PDF/源码下载
  platforms/chatgpt/     # ChatGPT 对话（daemon chat：新建/续聊）
  platforms/deepseek/    # DeepSeek 对话（daemon chat：新建/续聊）
  platforms/gemini/      # Gemini 对话（daemon chat：新建/续聊）
  platforms/glm/         # 智谱 GLM/ChatGLM 对话（daemon chat：新建/续聊）
  utils/                 # URL、文本脱敏、子进程环境（复用 Agent-Reach）
```

## 平台即插件

每个平台是一个目录，`platform.yaml` 是唯一必需文件。删除目录即下线，
不需要改核心代码。`platform.yaml` 只放配置，不放实现：

- 需要代码时，实现文件放在平台的 `scripts/` 下，并由 YAML 显式引用：
  `builtin` 来源写 `script: scripts/search.py`，`daemon` 的 `browse` 来源写
  `script: scripts/search.js`，自定义解析器写顶层 `parse_script: scripts/parse.py`。
- 脚本路径必须是 `scripts/` 下的相对路径；`..`、绝对路径、反斜杠和符号
  链接逃逸在加载期即报错。
- 每个平台都有一个手写 `SKILL.md`，封装本平台的触发场景、命令、参数、
  来源顺序与错误码。平台因此既能单独作为 Skill 使用，也能通过 OmniHub
  与其他平台协作完成多源搜索与内容提取。
- 未声明 `script` 的第三方插件仍按旧约定回退到平台根目录的同名文件；
  内置平台全部使用 `scripts/` 布局，并由测试禁止内联 JavaScript。

```yaml
id: example
description: Example platform
level: default            # default | optional | experimental
priority: 20              # 数字越小越优先
domains: [example.com]

actions:
  search:
    params:
      query: {type: str, required: true}
      limit: {type: int, default: 5}
    sources:
      - adapter: cli
        name: example-cli
        tool: example
        call: search
        args: {query: "${query}", limit: "${limit}"}
        parse: json_items
        priority: 10
```

来源按 `priority` 升序尝试；`disabled: true` 可单独关闭一个来源。
平台级和来源级优先级互相独立。`first_success` 遇到空结果或非终态错误会
继续下一个来源；`NEED_LOGIN`、`RATE_LIMITED`、`PLATFORM_BLOCKED`、
`BAD_INPUT` 等终态错误会立即停止。

`search` / `read` / `download` 都支持重复的 `--param NAME=VALUE`，用于传递
平台专用参数（例如 arxiv 的 `categories`、`date_from`、`output_dir`）；
参数清单以 `omnihub explain --platform <id>` 的 JSON 输出为准。未在 manifest
里声明的参数会原样交给平台脚本，声明式来源不会使用它们，第三方平台可以据此
自行扩展。

可选来源用 `when: secret:NAME`、`when: tool:NAME`、
`when: adapter:NAME` 或 `when: param:NAME=VALUE` 声明：条件不满足时记为
`SKIP`，不会让整个平台失败。`param:` 支持 `|` 分隔的多个允许值，多个条件用
逗号连接表示必须同时满足，例如 `web` 的 Google 来源：
`param:engine=auto|google,adapter:daemon`。`adapter:daemon` 表示“该适配器的
健康探针通过才运行”。平台的 `auth.secret` 表示“可选登录凭据”，缺失时
`doctor` 提示但仍使用公共来源；`requires.secrets` 则表示必需凭据。

### 第三方插件

插件放在 `$OMNIHUB_PLUGIN_PATH`、`~/.omnihub/plugins/<id>/` 或
`./.omnihub/plugins/<id>/`，同名覆盖内置平台。纯清单插件直接加载；
带 Python/JavaScript 实现的插件（`scripts/*.py`、`scripts/*.js`，或遗留的
根目录 `search.py` / `read.py` / `parse.py` / `transcribe.py`）是在用户权限下执行，
因此必须声明 `capabilities`（`http` / `exec` / `browser`，纯计算写 `[]`）
并且显式信任：

```bash
python -m omnihub.cli plugin validate ~/.omnihub/plugins
python -m omnihub.cli search "query" --trust-plugin my-plugin
# 或 OMNIHUB_TRUSTED_PLUGINS=my-plugin
```

未信任时插件仍会出现在 `platforms` 里，但运行其代码会返回 `NEED_SETUP`；
`plugin validate` 会给出提醒。`explain` 会列出每个平台的来源顺序、
`adapter`、`when` 与 `parse`，`skill` 从 registry 生成文档，两者都不会
输出凭据或来源 `args`。

### 限流与冷却

失败会写入跨进程的冷却账本，下一次请求在真正发出网络/命令调用前就会跳过：

| 错误码 | 范围 | 默认时长 |
|---|---|---|
| `RATE_LIMITED` | 整个平台（所有来源与动作） | 300s，优先使用 `Retry-After`，上限 6h |
| `PLATFORM_BLOCKED` | 整个平台 | 900s |
| `TIMEOUT` / `UPSTREAM_BROKEN` / `NEED_SETUP` | 单个来源 | 60s / 120s / 60s |

`PLATFORM_BLOCKED` 表示验证码或风控，`RATE_LIMITED` 是终止码：不会切到
下一个平台。单来源暂停只跳过该来源，同平台其他来源和其他平台仍可继续。
被跳过的尝试在 `meta.attempts[]` 里带 `result: SKIP`、`reason` 和
`retry_after_seconds`；最终错误也会在 `error.retry_after_seconds` 中给出
剩余秒数。成功调用会清除该来源的暂停；平台冷却只会自然过期。

账本位于 `~/.omnihub/state/rate_limits.json`（目录 0700、文件 0600），
可用 `OMNIHUB_STATE_DIR` 改写位置。文件只保存平台/来源名与时间戳，不保存
查询、URL 或凭据；损坏或不可写时直接忽略，不会阻塞请求。

`doctor` 会在对应平台下输出 `cooling` 行；`cooldowns` 命令列出全部未过期
条目，`cooldowns reset [--platform ID]` 在确认上游已恢复后显式清除。重置
不影响 `min_interval` 的 pacing 时间戳，也不会自动绕过限流。`check` 把只被
账本跳过（没有真正发起调用）的项标为 `cooling`，不计入失败；网络返回的
429 仍记为失败。

平台可在来源上声明 `min_interval`（秒），用于连续调用同一来源时的最小
间隔；核心把它限制在 10s 以内，超出的部分只会等待，不会报错：

```yaml
sources:
  - adapter: http
    name: exa
    min_interval: 1.5
```

## 路由配置

按以下顺序合并，后者覆盖前者：

1. 内置默认值
2. `~/.omnihub/config/routing.yaml`
3. `./.omnihub/config/routing.yaml`
4. `$OMNIHUB_ROUTING`
5. `--routing FILE`

```yaml
version: 1
mode: first_success        # first_success | aggregate

intents:
  code: [github, web]

platforms:
  github: {enabled: true, priority: 5}

aggregate:
  top: 3
  per_platform_limit: 5
  dedupe: true
```

安全策略（超时上限、输出上限、URL 白名单与 DNS 解析校验）不在 routing
配置里，平台不能通过 YAML 放宽这些限制。发起 HTTP 前会拒绝解析到
loopback/私网地址的公网域名，重定向后同样复检。凭据通过 `${secret:NAME}` 从环境变量或
`~/.omnihub/secrets.yaml` 注入，不写进 manifest 输出。

## 设计文档

- [`docs/implementation.md`](docs/implementation.md) — 完整设计、契约、迁移计划
- [`docs/migration.md`](docs/migration.md) — 从旧 channel 迁移、新增/删除平台
- [`docs/release.md`](docs/release.md) — 发布记录（0.3.0 / 0.2.0 / 0.1.1 / 0.1.0）与已知限制
- [`THIRD_PARTY.md`](THIRD_PARTY.md) — 复用代码与许可

## License

MIT。复用的上游代码版权与许可见 `LICENSE` 和 `THIRD_PARTY.md`。
