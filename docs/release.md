# 发布记录

## 0.4.0（2026-12-29）

- **版本**：`0.4.0`（`pyproject.toml`、`omnihub.__version__`）
- **范围**：新增 `hackernews` 平台与 DeepSeek Harness 组合包；`twitter` 的
  `read` 支持首页 For You 推荐流翻页与坐标续读；补齐 PyPI 元数据并刷新
  README、开发与平台参考文档。

### 变更

| 位置 | 变更 |
|---|---|
| `platforms/hackernews/` | 新平台（priority 260）：Algolia HN 镜像搜索与读取；`read` 接受 HN item URL/id、原文 URL、故事标题或 HN 首页，返回故事元数据、链接文章正文（Jina 直连失败回退）与嵌套评论树 |
| `platforms/hackernews/scripts/hackernews.py`、`fixtures/`、`SKILL.md` | 搜索/读取实现、离线 fixture 与平台技能文档 |
| `tests/test_hackernews_platform.py` | 26 项离线契约与解析用例 |
| `platforms/twitter/scripts/read.js`、`platform.yaml`、`SKILL.md` | `read https://x.com/home` 自动切回 For You、向下翻页采集推荐流；每条记录 `raw.coordinate`，坐标保存到 x.com localStorage，遇到上次读过的坐标即停止并标记 `raw.previous_position`；`#omnihub-reset` 清空坐标；解析链支持多条 `json_items:entries` |
| `tests/test_twitter_feed_script.py`、`tests/test_browser_platforms.py` | 推荐流翻页/坐标停止的脚本级测试与平台解析用例 |
| `dsh/` | DeepSeek Harness 组合包：`omnihub_search` / `omnihub_read` / `omnihub_doctor` / `omnihub_platforms` 四个工具，手写运行技能与由 registry 生成的平台参考技能；包含 Node 纯函数测试与配置文档 |
| `pyproject.toml` | 补充 keywords、classifiers 与 project.urls 元数据 |
| `README.md`、`docs/development.md`、`docs/platforms.md`、`docs/implementation.md` | 用户安装、平台总表、开发者指南、DSH 组合包与实现记录 |
| `core/result.py` | `BAD_INPUT` 的恢复提示改为 `omnihub platforms` |

### 验收

- **离线**：干净工作树中 `python -m pytest` → 565 passed；`cd dsh && npm test`
  → 40 passed。
- **真实网络**（2026-12-29）：`omnihub check --platform hackernews --text` →
  search/read 均 `ok`（hn-algolia，约 0.4s / 1.3s）。Twitter 首页推荐流已用
  kimi-webbridge 真实登录态验证：翻页读取 7 条、切换 For You 标签、按已保存
  坐标停止并标记边界。
- **限制**：X 每次打开 `/home` 会重新生成推荐，旧坐标可能不在新 feed 中；此时
  会读到本次 feed 末尾并更新坐标。推荐流坐标保存于浏览器 x.com localStorage，
  按浏览器 profile 生效。工作区的 `omnihub/platforms/weread/` 仍是未完成的
  本地草稿，不包含在本次发布中。
- **发布**：tag `v0.4.0`；PyPI `omnihub 0.4.0` 的 wheel 与 sdist 已上传。

## 0.3.0（2026-12-01）

- **版本**：`0.3.0`（`pyproject.toml`、`omnihub.__version__`）
- **范围**：新增 `chatgpt` / `deepseek` / `gemini` / `glm` 四个 chat 平台与
  `omnihub chat` 子命令（daemon `chat` 复合动作、命名会话存储）；`wechat`
  平台的 `read` 新增直连 HTTP 来源与解析器，浏览器读取降为兜底。

### 变更

| 位置 | 变更 |
|---|---|
| `platforms/chatgpt/`、`deepseek/`、`gemini/`、`glm/` | 四个 chat 平台的 manifest（priority 300–330）与 SKILL.md：站点导航、提示注入、提交、等待回答稳定的选择器与失败诊断 |
| `adapters/daemon.py` | `chat` 复合动作：导航 → 注入一次提示 → 提交 → 等待回答稳定 → 返回会话 URL |
| `cli.py` | `chat` 子命令：默认新会话、显式会话 URL、命名可续会话、`--list` / `--forget` |
| `core/chat_sessions.py` | 会话表 `~/.omnihub/state/chat_sessions.json`（0600、原子写、加锁），不保存提示与回答 |
| `parse/daemon.py`、`parse/generic.py` | `daemon_chat` 解析；通用解析的小调整 |
| `core/skill.py` | 生成的 skill 增加 chat 段落 |
| `docs/implementation.md`、`README.md` | chat 契约、CLI 与会话说明 |
| `tests/test_chat_platforms.py`、`tests/test_daemon_chat.py` | chat 平台契约、适配器、解析器、会话表与 CLI 的用例 |
| `platforms/wechat/platform.yaml` | 顶层 `parse_script: scripts/parse.py`；`read` 新增 `http` 来源 `direct-http`（priority 5、GET `${target}`、桌面 Chrome UA、`parse: wechat_article`、timeout 30、min_interval 2）；浏览器来源的注释改为兜底语义 |
| `platforms/wechat/scripts/parse.py` | 直连解析器：从 `msg_title` / `nickname` / `author` / `ct` 读元数据，DOM 兜底；`#js_content` 子树转段落文本，保留 `**加粗**`、`*斜体*` 与图片 Markdown 链接；验证页映射 `UPSTREAM_BROKEN`（仅在无正文时按文案判定，正文提到「环境异常」不影响），删除/违规/参数错误映射 `NOT_FOUND`，无 `#js_content` 映射 `UPSTREAM_BROKEN` 以便回退浏览器 |
| `platforms/wechat/fixtures/article.html` | 直连解析测试用的裁剪文章页 |
| `platforms/wechat/SKILL.md` | 来源顺序改为 direct-http → exa → kimi-browser read → kimi-browser search；Requires 与错误码表同步 |
| `tests/test_wechat_read_http.py`、`tests/test_browser_platforms.py` | 新增 10 例直连解析与路由测试；浏览器用例改为「直连被拦截后回退」 |

### 验收

- **离线**：干净克隆中 `python -m pytest -q` → 537 passed。工作区里未跟踪的
  `omnihub/platforms/weread/`（没有 `platform.yaml`）会让两个「每个平台目录都要
  有 manifest 与平台版 SKILL.md」的全目录断言失败（535 passed / 2 failed），
  与 0.2.0 一致，本次未触碰该目录。
- **真实网络**（2026-12-01）：
  - `read https://mp.weixin.qq.com/s/6uhawCTYXboElZolUQmQRg --platform wechat`
    → `ok`，backend `direct-http`，标题、公众号「帮小忙工具箱」、发布时间
    `2024-11-05T14:58:00Z`、418 字正文与图片 URL 均正确。首次请求被重定向到
    `wappoc_appmsgcaptcha` 验证页时返回 `UPSTREAM_BROKEN` 并转浏览器来源
    （本机扩展未连接，整次读为 `NEED_SETUP`）；重置冷却后重试即成功。
  - `check --platform wechat --timeout 90 --text` → `search ok`（exa，约 0.5s）。
- **限制**：chat 平台依赖 kimi-webbridge 的登录态扩展；本机扩展当前未连接，
  四个 chat 平台只做了离线契约与适配器测试，未做 live 会话验收。直连读取依赖
  微信当前的服务端渲染与桌面 UA 放行，被风控时回退浏览器。`check` 仍只覆盖
  wechat 搜索（文章 URL 可能随时被删除）。
- **发布**：tag `v0.3.0`；PyPI `omnihub 0.3.0` 的 wheel 与 sdist 已上传。

## 0.2.0（2026-11-24）

- **版本**：`0.2.0`（`pyproject.toml`、`omnihub.__version__`）
- **范围**：新增 `arxiv` 平台（`search` / `read` / `download`）、`omnihub download`
  子命令与通用参数入口 `--param NAME=VALUE`；核心新增 `Context.http_bytes` 与
  `RawResult.body`，让平台脚本可以原样保存二进制文件。

### 变更

| 位置 | 变更 |
|---|---|
| `platforms/arxiv/` | 新平台：`platform.yaml`（优先级 250）、`scripts/arxiv.py`、`SKILL.md`、`fixtures/search.xml` + `fixtures/paper.xml` |
| `platforms/arxiv/scripts/arxiv.py` | 复用 arxiv-research-assistant 的查询构造（`cat:` 过滤、`submittedDate` 区间、关键词）与论文字段；改为标准库直接调用 export API，新增 id/URL 解析、Atom 解析、PDF/LaTeX 下载与 `<id>.json` 元数据 |
| `adapters/base.py` | `RawResult.body` 保存原始字节；Context Protocol 增加 `http_bytes` |
| `core/context.py` | 抽出 `_open` / `_raise_status`；新增 `http_bytes`，沿用同一套公网校验、重定向凭据丢弃与体积上限 |
| `cli.py` | 新增 `download` 子命令（`--format`）；`search` / `read` / `download` 支持重复的 `--param NAME=VALUE` |
| `tests/` | `test_arxiv_platform.py`（31 例）、`http_bytes` 用例、CLI `download`/`--param` 用例；`test_platform_skill.py` 的 CLI 白名单加入 `download` |

### 验收

- **离线**：`python -m pytest -q` → 498 passed。另有 2 个失败来自工作区中
  **未跟踪**的 `omnihub/platforms/weread/` 目录：它没有 `platform.yaml`，
  使「每个平台目录都要有 manifest 与平台版 SKILL.md」的两个全目录断言失败；
  本次改动未触碰该目录，`git status` 也显示它是既有未跟踪内容。
- **干净克隆**：`git clone` 后 `python -m pytest` → 500 passed；构建出的
  wheel/sdist 只包含已提交文件（无 `weread/`、无 `.remember/`），版本元数据为
  `0.2.0`，在独立 venv 中安装后 `omnihub explain --platform arxiv` 正常。
- **真实网络**（2026-11-24）：
  - `search "retrieval augmented generation" --platform arxiv --limit 3` → 3 篇论文（标题、abs 链接、摘要）。
  - `search "diffusion model" --platform arxiv --param categories=cs.CV --param date_from=2026-01-01 --param sort=submitted` → 2026 年 cs.CV 结果。
  - `read https://arxiv.org/abs/1706.03762 --platform arxiv` → 作者、分类、Comment、PDF 链接与摘要。
  - `download 1706.03762 --format both` → PDF 2,215,244 B + LaTeX 源码 1,150,988 B + JSON 元数据；再次执行复用已有 PDF（`reused: true`）。
  - `check --platform arxiv --text` → `search` / `read` 均 `ok`。
- **限制**：`read` 只返回元数据与摘要，不做 PDF 全文抽取；AI 总结与研究 idea
  生成属于调用方 Agent，不再是平台职责；无 e-print 的论文 `format=src` 返回
  `NOT_FOUND`；单次 `search` 最多 100 条（arXiv API 上限）。
- **发布**：tag `v0.2.0`；PyPI `omnihub 0.2.0` 的 wheel（228,242 B）与 sdist
  （253,736 B）已上传。

## 0.1.1（2026-10-26）

- **版本**：`0.1.1`（`pyproject.toml`、`omnihub.__version__`）
- **范围**：`web` 搜索新增 Bing 与 Google 两个后端。默认行为不变：`auto`
  仍先走 Exa，失败后才尝试 Bing、Google。

### 变更

| 位置 | 变更 |
|---|---|
| `platforms/web/platform.yaml` | `search` 新增 `engine` 参数（`auto` / `exa` / `bing` / `google`，默认 `auto`）；新增 `bing` 来源（http + Jina Reader，priority 20）与 `google` 来源（daemon 浏览器，priority 30，`when: adapter:daemon`） |
| `platforms/web/scripts/search_google.js` | 在登录态浏览器里从 Google 结果页 DOM 提取标题/链接/摘要；风控页与同意页返回 blocked 标记 |
| `omnihub/parse/web.py` | 新增 `bing_search`：解析 Jina 转出的 Markdown 结果，解开 `bing.com/ck/a` 的 base64 跳转得到真实 URL；验证码页映射 `PLATFORM_BLOCKED`，无法识别的输出映射 `UPSTREAM_BROKEN` |
| `omnihub/core/pipeline.py` | `when` 支持逗号分隔的 AND 条件，以及 `param:NAME=VALUE`（`|` 分隔可选项、裸 `param:NAME` 判断真值） |
| `omnihub/cli.py` | `search` 新增 `--engine auto|exa|bing|google` |

### 验收

- **离线**：`python -m pytest -q` → 456 passed。
- **真实网络**（2026-10-26，kimi-webbridge 在线）：
  - `search "python asyncio" --platform web --engine bing --limit 3` →
    Bing 结果（docs.python.org / realpython / geeksforgeeks）。
  - `--engine google` → Google 结果。
  - 默认 `auto` 与 `--engine exa` → 与 0.1.0 一致，均走 Exa。
  - `explain --platform web --action search` → 10 exa / 20 bing / 30 google，
    `when` 与预期一致。
- **限制**：Bing 直连 HTML 与 RSS 在当前出口 IP 下不可靠，因此经 Jina
  Reader 访问；Google 必须真实浏览器，daemon 不可用时该来源被
  `when: adapter:daemon` 跳过（不报错）。

## 0.1.0（2026-10-25）

- **日期**：2026-10-25
- **版本**：`0.1.0`（`pyproject.toml`）
- **范围**：M0 契约层、M1 执行层与 `web`、M2 平台批次一、M3 daemon 与
  `--enrich`、M4 插件信任 / `explain` / `skill` / 平台批次二、M5 `check`
  与统一限流冷却、登录态平台批次三（daemon `browse`）、知乎平台（2026-10-26）。
- **环境**：Linux 6.8，Python 3.12.3；真实网络可用。

### 1. 离线验收

```bash
python -m pytest -q
# 451 tests
```

覆盖：schema 与 manifest 契约、目录删除隔离、路由与聚合、模板与解析器、
HTTP/CLI/OpenCLI/daemon/builtin 适配器、daemon `browse`（选择器等待、JSON
解码、登录/风控/未找到标记、导航超时后的标签恢复）、`check` 聚合与
cooling/failed 区分、插件信任、冷却账本（查询 / 清除 / pacing）、
`Retry-After` 解析、DNS 解析校验、真实 loopback HTTP server 与 fake binary。

安全相关用例：

| 项 | 结果 |
|---|---|
| 私有/loopback/带 userinfo 的 URL 被拒 | 通过 |
| 公网域名解析到私网地址时请求被拒（含重定向） | 通过 |
| 跨域重定向移除 `Authorization` / `Cookie` | 通过 |
| CLI 使用 argv 数组、禁止 `shell=True` | 通过 |
| 超时杀进程组、输出截断且排空管道 | 通过 |
| daemon 仅允许 loopback、地址来自本地配置 | 通过 |
| 未信任插件执行 Python 返回 `NEED_SETUP` | 通过 |
| 未信任平台调用 `browse`（浏览器内任意 JS）返回 `NEED_SETUP` | 通过 |
| `browse` 目标 URL 复检私有地址（浏览器内重定向不在本层复检） | 通过 |
| 冷却账本目录 0700、文件 0600、拒绝 symlink 写入 | 通过 |

### 2. 静态体检

```bash
python -m omnihub.cli doctor --text
# 16 platform(s), 0 error(s), 1 degraded
```

| 平台 | 动作 | 必需适配器 | 可选凭据 / 浏览器 |
|---|---|---|---|
| `web` | search, read | http | daemon 可选 |
| `github` | search, read | builtin, http | `GITHUB_TOKEN`（缺省用公共来源） |
| `bilibili` | search, read | builtin, http | daemon（浏览器登录态，读取字幕；默认写入 `_raw/`）；搜索走公开 WBI API，Exa 兜底 |
| `v2ex` | search, read | builtin, http | — |
| `reddit` | search, read | http | daemon 可选 |
| `youtube` | search, read | http | daemon 可选 |
| `twitter` | search, read | http | daemon 可选（Exa 搜索兜底） |
| `xueqiu` | search, read | — | daemon 可选 |
| `xiaohongshu` | search, read | — | daemon 可选 |
| `xiaoyuzhou` | search, read | http | daemon 可选 |
| `linkedin` | search, read | — | daemon 可选 |
| `wechat` | search, read | http | daemon（移动端微信 UA 读取文章）；搜索优先 Exa，Sogou 浏览器兜底 |
| `zhihu` | search, read | http | `JINA_API_KEY`（可选，配置后读取优先 Jina Reader）；daemon（登录态浏览器搜索与读取） |
| `deepwiki` | read | builtin | —（公开 MCP，无凭据） |
| `notebooklm` | search, read | builtin | `notebooklm` CLI 可选（缺失时 degraded） |
| `noop` | search, read | builtin | —（离线示例） |

`kimi-webbridge v2.0.23` 在本机运行。`twitter` / `xueqiu` / `xiaohongshu` /
`linkedin` / `zhihu` 的搜索与读取（`zhihu` 配置 `JINA_API_KEY` 时读取优先
Jina），以及 `wechat` 的文章读取依赖它；daemon 未运行时这些
平台在 `doctor` 中为 `degraded`（来源被 `when: adapter:daemon` 跳过），不会
把整体健康检查判为失败。`notebooklm` 依赖本机的 `notebooklm` CLI（`pip install notebooklm-py`）；
本机未安装，因此 `doctor` 显示 `degraded`，来源被 `when: tool:notebooklm`
跳过。`deepwiki` 只走公开 HTTP MCP 端点，不需要登录或凭据。

### 3. 真实网络验收

```bash
python -m omnihub.cli check --timeout 90 --text
# 26 check(s), 1 failed, 2 skipped
```

> 下表的 24 项来自 2026-10-25 全量运行；`zhihu` 的 search/read 于
> 2026-10-26 通过 `check --platform zhihu` 单独验证为 `ok`（search 约 4.3s、
> read 约 5.8s），未重跑其余 24 项。

| 平台 | 动作 | 实际 backend | 结果 |
|---|---|---|---|
| web | search | exa | ok |
| web | read | jina | ok |
| github | search | github-api | ok |
| github | read | github-api | ok |
| bilibili | search | bilibili-api（exa 兜底） | ok |
| bilibili | read | kimi-browser | ok |
| v2ex | search | sov2ex | ok |
| v2ex | read | v2ex-api | ok |
| reddit | search | — | failed（NEED_LOGIN：浏览器未登录） |
| reddit | read | kimi-browser | ok |
| youtube | search | exa | ok |
| youtube | read | exa | ok |
| twitter | search | kimi-browser | ok |
| twitter | read | kimi-browser | ok |
| xueqiu | search | kimi-browser | ok |
| xueqiu | read | kimi-browser | ok |
| xiaohongshu | search | kimi-browser | ok |
| xiaoyuzhou | search | exa | ok |
| xiaoyuzhou | read | jina | ok |
| linkedin | search | kimi-browser | ok |
| linkedin | read | kimi-browser | ok |
| deepwiki | read | deepwiki-mcp | ok |
| notebooklm | search | — | skipped（本机未安装 CLI） |
| wechat | search | exa | ok |
| zhihu | search | kimi-browser | ok（2026-10-26 单独验证） |
| zhihu | read | kimi-browser | ok（2026-10-26 单独验证） |

`noop` 不声明 `check`，`notebooklm` 的工具缺失导致来源全部 `SKIP`，二者均
计入 `skipped` 而不是 `failed`。本次运行中 `reddit` 搜索因本机浏览器未登录
返回 `NEED_LOGIN`（本地登录态问题，不是代码回归）；登录后该来源应恢复。
多数检查耗时 0.1–3s；雪球页面不触发 `load`，导航固定等待约 30s，因此
`xueqiu` 两项各约 30s。`wechat` 搜索走 Exa，约 0.8s。

### 4. 功能验收

- **平台可删除**：删除任一平台目录后 registry 仍加载，其余平台与
  `skill` / `check` 列表同步变化（测试覆盖）。
- **两级优先级与路由**：`--platform` > URL 域名 > intent > 平台 priority >
  id；域名路由到 `github`/`reddit`/`youtube` 等站点平台先于 `web`。
- **降级与终止码**：非终止错误继续尝试下一来源/平台；`RATE_LIMITED`、
  `PLATFORM_BLOCKED`、`NEED_LOGIN`、`NOT_FOUND`、`BAD_INPUT`、`BUSY` 停止。
- **冷却**：平台级 300s/900s（`Retry-After` 优先，上限 6h），来源级
  60/120/60s；命中时 attempt 为 `SKIP` 并带 `retry_after_seconds`。
  `doctor` 将未过期条目显示为 `cooling`，`cooldowns` 可列出或显式重置；
  `check` 对账本跳过的项报告 `cooling` 而不是失败。
- **插件**：声明式插件直接加载；带 Python hooks 的插件必须声明
  `capabilities` 并显式信任。
- **输出**：`schema_version: 1` envelope；`error.retry_after_seconds` 仅在
  已知时出现；退出码 0 / 1 / 2。

### 5. 已知限制

- facebook、instagram、boss 明确不在当前范围，未提供平台目录。
- `browse` 会在用户的真实浏览器里执行平台 manifest 提供的 JavaScript，
  因此只对 builtin 或显式信任的平台开放；第三方平台即使被加载也不能调用。
- 小红书的读取链接必须带搜索结果里的 `xsec_token`，token 会过期，所以
  `check` 只覆盖搜索；读取需要先用搜索拿到新链接。
- 雪球页面不触发浏览器 `load` 事件，每次 `navigate` 约等待 30s；仍在
  来源 60s 预算内，但 `check` 整体耗时会明显增加。
- `mcp` 与 `browser` 适配器已声明但未实现；manifest 引用会得到
  `NEED_SETUP`。浏览器能力当前由 `daemon` 的 `browse` 提供。
- 平台级冷却会暂停该平台的全部来源。若限流来自共享托管 API（如 Exa），
  daemon 兜底来源也会一并暂停，直到冷却到期。这是为遵守“不要切后端”
  的终止码语义。
- `check` 走正常 pipeline，因此会尊重冷却账本。调试“刚失败过的平台”时，
  可以等待 `retry_after_seconds`，或确认上游恢复后运行
  `cooldowns reset --platform <id>`（等价于删除
  `~/.omnihub/state/rate_limits.json` 中对应条目）。
- live 结果依赖 GitHub / Exa / Jina / SOV2EX / V2EX 的当前行为，上游变更
  需要更新对应平台的来源或解析器。
