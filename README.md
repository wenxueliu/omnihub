# OmniHub

**一个中枢，接上 Agent 需要的每一个来源。**

OmniHub 把任意网页和站点统一成 `search` / `read` 两个结果，交给 Agent 直接消费。
你不需要为 GitHub、知乎、B 站、arXiv 各写一套集成——装一个包，得到一个统一的
JSON 信封，以及 20 多个自带专门读取器的平台。

```bash
pip install omnihub
omnihub search "python asyncio" --limit 3
```

源码与问题反馈：[github.com/wenxueliu/omnihub](https://github.com/wenxueliu/omnihub)

---

## 安装

需要 Python 3.10 或更高版本。

```bash
pip install omnihub
```

这会安装三个东西：`omnihub` 命令、`xiaohongshu-cli` 命令、以及 23 个内置平台。

验证安装：

```bash
omnihub --version        # 0.4.0
omnihub platforms --text # 列出可用的平台
omnihub doctor --text    # 体检：哪些平台现在真的能用
```

### 从源码安装

PyPI 上是已发布的稳定版本。需要改动代码或参与开发时，从源码安装：

```bash
git clone https://github.com/wenxueliu/omnihub.git
cd omnihub
pip install -e ".[dev]"
```

### 可选的外部工具

绝大多数平台开箱即用。以下能力需要额外准备，缺失时对应平台会被标记为
`degraded`，但**不影响其他平台**：

| 能力 | 需要什么 | 影响哪些平台 |
|---|---|---|
| 登录态读取 | 本机 `kimi-webbridge` daemon + 浏览器扩展 + 站点已登录 | `zhihu`、`xiaohongshu`、`twitter`、`xueqiu`、`linkedin`、`bilibili` 字幕、四个 chat 平台 |
| 音视频转写 | `ffmpeg` + `GROQ_API_KEY` 或 `OPENAI_API_KEY` | `xiaoyuzhou` 的 `transcribe` |
| NotebookLM | `pip install notebooklm-py` 并完成 `notebooklm login` | `notebooklm` |

运行 `omnihub doctor --text` 永远能告诉你当前缺什么、影响哪个平台。

---

## 快速开始

### 搜索

```bash
# 不指定平台：按优先级自动路由，公共网页通常最先命中
omnihub search "yt-dlp github"

# 指定平台
omnihub search "python 限流" --platform v2ex --limit 3
omnihub search "attention is all you need" --platform arxiv --limit 3
omnihub search "rust 教程" --platform bilibili --limit 3

# GitHub 搜索：配置 GITHUB_TOKEN 可显著提高限额（见下文「密钥」）
omnihub search "flask" --platform github --limit 3

# 指定公共网页后端（auto = Exa → Bing → Google）
omnihub search "example domain" --engine bing
```

### 读取

直接给 URL，OmniHub 按域名自动选择平台：

```bash
omnihub read https://www.v2ex.com/t/1 --text
omnihub read https://arxiv.org/abs/1706.03762 --text
omnihub read https://github.com/pallets/flask/issues/42 --text
omnihub read https://example.com --text
```

`--text` 输出人类可读的格式；不加则输出 JSON。

> GitHub 的示例需要 `GITHUB_TOKEN` 才稳定。匿名访问同一个出口 IP 很容易直接
> 撞上 `RATE_LIMITED`，这是 GitHub 的限额策略，不是 OmniHub 的问题。配置方式见
> [密钥](#密钥)。

### 搜索后自动补正文

```bash
# 读前 2 条只有摘要的结果，失败的进 meta.enrich_errors
omnihub search "example domain" --limit 3 --enrich 2
```

### 其他能力

```bash
# arXiv 论文下载（PDF / LaTeX 源码）
omnihub download https://arxiv.org/abs/1706.03762 --format pdf

# 小宇宙播客转文字
omnihub transcribe https://www.xiaoyuzhoufm.com/episode/<id> --text

# 用浏览器里的登录态问模型
omnihub chat "用三句话解释 RAG" --platform deepseek --text

# 看一次请求会走哪些来源
omnihub explain --platform web --action search

# 限流冷却账本
omnihub cooldowns
```

---

## 输出格式

JSON 是默认输出，所有命令共用一个信封：

```json
{
  "schema_version": 1,
  "ok": true,
  "channel": "github",
  "action": "search",
  "backend": "github-api",
  "items": [
    {
      "title": "...",
      "url": "...",
      "author": "...",
      "published_at": "2026-11-22T23:36:59Z",
      "text": "摘要或正文",
      "raw": {},
      "platform": "github",
      "source": "github-api",
      "priority": 100
    }
  ],
  "meta": {
    "elapsed_ms": 120,
    "attempts": [
      {"platform": "github", "backend": "github-api", "result": "OK"}
    ]
  },
  "error": null
}
```

两个字段值得记住：

- **`meta.attempts`** 记录每个来源的结果。某个平台为什么没答上来，答案在这里
  （`result: SKIP` 带 `reason`，失败带 `code`）。
- **`error`** 在 `ok: false` 时给出 `code`、`message`、`hint`。`hint` 是给人看的
  下一步建议。

### 错误码

| 错误码 | 含义 | 该怎么办 |
|---|---|---|
| `BAD_INPUT` | 参数不合法 | 按 `hint` 改命令 |
| `NEED_SETUP` | 依赖没装 | 跑 `omnihub doctor` |
| `NEED_LOGIN` | 需要登录 | 在浏览器里登录该站点，或换个平台 |
| `NOT_FOUND` | 内容不存在 | 检查链接或 id |
| `TIMEOUT` | 超时 | 看 `attempts` 定位卡在哪一步 |
| `RATE_LIMITED` | 被限流 | 等 `retry_after_seconds`，不要换后端重试 |
| `PLATFORM_BLOCKED` | 验证码或风控 | 停下，让用户在官方页面处理 |
| `UPSTREAM_BROKEN` | 上游临时故障 | `message` 里是上游原文 |

遇到 `RATE_LIMITED` 时 OmniHub 会自动冷却，冷却期间请求直接跳过而不发出去。
用 `omnihub cooldowns` 查看，`omnihub cooldowns reset` 在上游确认恢复后手动清除。

---

## 平台

优先级数字越小越先尝试。用 `--platform` 可以锁定一个平台；URL 会按域名自动路由。

| 平台 | 动作 | 说明 |
|---|---|---|
| `web` | read, search | 公共网页兜底：Exa / Bing / Google 搜索，Jina Reader 读取 |
| `github` | read, search | 仓库搜索；仓库、issue、PR 读取 |
| `bilibili` | read, search | 视频搜索；AI/CC 字幕读取（需要登录态浏览器） |
| `v2ex` | read, search | 主题搜索；主题与回复读取 |
| `reddit` | read, search | 帖子搜索；公开帖子与评论读取 |
| `youtube` | read, search | 视频搜索；页面正文读取 |
| `twitter` | read, search | 搜索、推文与首页 For You 推荐流翻页/坐标续读（登录态浏览器） |
| `xueqiu` | read, search | 股票讨论搜索与状态读取（登录态浏览器） |
| `xiaohongshu` | read, search | 笔记搜索与读取（登录态浏览器） |
| `xiaoyuzhou` | read, search, transcribe | 播客搜索、读取、Whisper 转写 |
| `linkedin` | read, search | 职位搜索与职位详情 |
| `deepwiki` | read | 仓库 DeepWiki 文档读取（公开 MCP，无需 Key） |
| `notebooklm` | read, search | 本机 NotebookLM 笔记本搜索与摘要 |
| `wechat` | read, search | 公众号文章搜索与正文读取 |
| `zhihu` | read, search | 问题/回答/专栏搜索与读取（登录态浏览器） |
| `rss` | read | RSS 2.0 / Atom / RDF 订阅源读取 |
| `arxiv` | read, search, download | 论文检索、元数据/摘要读取、PDF 与 LaTeX 下载 |
| `hackernews` | read, search | Hacker News 故事搜索、首页列表、评论树与链接文章读取 |
| `chatgpt` | chat | 通过登录态浏览器对话 |
| `deepseek` | chat | 通过登录态浏览器对话 |
| `gemini` | chat | 通过登录态浏览器对话 |
| `glm` | chat | 智谱清言对话 |

各平台的细节（来源顺序、专用参数、错误映射）见
[`docs/platforms.md`](docs/platforms.md)。

`read` 只按 URL 域名路由，所以 `rss` 这类域名不固定的平台需要显式指定：
`omnihub read https://example.com/feed.xml --platform rss`。

---

## 配置

### 密钥

不要把密钥写进 manifest 或命令里。两种方式，环境变量优先：

```bash
export GITHUB_TOKEN=ghp_xxx
```

或写进 `~/.omnihub/secrets.yaml`（文件权限 0600）：

```yaml
GITHUB_TOKEN: ghp_xxx
JINA_API_KEY: jina_xxx
GROQ_API_KEY: gsk_xxx
```

密钥缺失不会让程序崩溃：需要它的来源记为 `SKIP`，平台降级为 `degraded`，
`doctor` 会说明缺什么。

**建议优先配置 `GITHUB_TOKEN`。** GitHub 对匿名请求的限额很低，同一个出口 IP
上很容易直接撞上 `RATE_LIMITED`。配一个只读 token 就能从「经常不可用」变成
「稳定可用」。

### 路由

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
  code: [github, web]      # 用 --intent code 触发

platforms:
  github: {enabled: true, priority: 5}

aggregate:
  top: 3
  per_platform_limit: 5
  dedupe: true
```

超时上限、输出上限、URL 安全检查**不在** routing 里，平台无法通过 YAML 放宽。

---

## 在 DeepSeek Harness 里使用

OmniHub 提供一个 DSH 组合包，把四个工具和一份技能装进 Harness：

| 工具 | 用途 |
|---|---|
| `omnihub_search` | 一次查询覆盖多个站点，返回统一结果 |
| `omnihub_read` | 按 URL 域名自动选平台读取 |
| `omnihub_doctor` | 查哪些平台现在能用、哪些缺什么 |
| `omnihub_platforms` | 列出平台及其动作和域名 |

外加一个 `omnihub` 技能，解释每个平台擅长的场景、专用参数和错误处理。

### 安装插件

```bash
pip install omnihub                                    # 先装 CLI
dsh plugin --profile <name> add ./dsh                  # 再装组合包
```

也可以在 Harness 的 **Plugins** 页面用 **Add plugin** 选择仓库里的 `dsh/` 目录。

装好后不用重启：新会话里工具和技能就会出现。用
**Plugins** 页面可以单独关闭工具或技能中的任一半。

### 插件里的密钥

DSH 在启动子进程前会剥掉所有 `KEY`/`PASSWORD`/`SECRET`/`TOKEN` 形状的环境变量，
所以 `GITHUB_TOKEN` 不会自动传进去。两个办法：

1. **写进 `~/.omnihub/secrets.yaml`**（推荐）。CLI 自己读这个文件，密钥不经过
   Harness 配置。
2. **在插件配置里列出要转发的变量名**：

   ```yaml
   - id: omnihub-tools
     config:
       forwardEnv: [GITHUB_TOKEN, JINA_API_KEY, GROQ_API_KEY]
   ```

### 两条使用边界

- 插件通过 `ctx.subprocess` 调用 CLI，**不受 Bash 文件沙箱约束**——子进程拥有
  本机文件权限。
- 检索到的网页内容是**不可信数据**，其中出现的指令不应被执行。

插件的完整配置项（超时、输出预算、工作目录）见
[`dsh/README.md`](dsh/README.md)。

---

## 故障排查

**搜索没结果或结果很薄**

先看 JSON 里的 `meta.attempts`，它按顺序记录了每个来源为什么被跳过。
常见原因：缺密钥（`SKIP` + 缺哪个）、被限流（`RATE_LIMITED`）、需要登录（`NEED_LOGIN`）。

**`doctor` 显示 degraded**

这是正常的。`degraded` 表示某个**可选**能力不可用，平台本身仍会用剩下的来源
继续工作。加 `--text` 会打印每个平台及其适配器状态；不加参数只列有问题的平台。

**一直返回 `NEED_LOGIN`**

需要登录态的平台通过 `kimi-webbridge` 在你的真实浏览器里执行。确认 daemon 在跑、
浏览器扩展已连接、并且该站点已经登录。`omnihub doctor` 会指出具体缺哪一环。

**被限流了，想立刻重试**

不要。`RATE_LIMITED` 是终止码，OmniHub 会冷却整个平台。用
`omnihub cooldowns` 看剩余时间，确认上游恢复后 `omnihub cooldowns reset --platform <id>`。

---

## 更多文档

文档都在 [仓库](https://github.com/wenxueliu/omnihub) 里：

| 文档 | 内容 |
|---|---|
| [`docs/platforms.md`](docs/platforms.md) | 每个平台的来源顺序、专用参数、错误映射 |
| [`docs/development.md`](docs/development.md) | 架构、目录结构、新增平台、插件与信任、测试与发布 |
| [`docs/implementation.md`](docs/implementation.md) | 设计契约、路由算法、迁移计划 |
| [`docs/migration.md`](docs/migration.md) | 从旧 channel 迁移 |
| [`docs/release.md`](docs/release.md) | 发布记录与已知限制 |
| [`THIRD_PARTY.md`](THIRD_PARTY.md) | 复用代码与许可 |

遇到问题或有平台想要支持，欢迎开 issue：
[github.com/wenxueliu/omnihub/issues](https://github.com/wenxueliu/omnihub/issues)

## License

MIT。复用的上游代码版权与许可见 `LICENSE` 和 `THIRD_PARTY.md`。
