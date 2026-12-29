# OmniHub：从 Agent Reach 到平台化访问层（实现文档）

- **状态**：M0–M5 已落地；384 项离线测试、24 项 live check 已声明（23 项通过、
  1 项因本机浏览器未登录失败）
- **日期**：2026-10-25
- **基线**：Agent-Reach v1.6.0（`reference/Agent-Reach`，只读参考）
- **建议落地仓库**：`services/omnihub/`（独立 git 仓库）
- **许可**：Agent-Reach 为 MIT；若复制其代码，需保留 LICENSE 与版权声明

---

## 1. 背景与目标

Agent-Reach 目前是“一个平台一个 Python 类”的硬编码模型：

- 平台注册在 `agent_reach/channels/__init__.py:24-39` 的静态列表，新增平台必须改代码。
- 动作的后端顺序写死在 `Action.backends`（`agent_reach/channels/base.py:30-49`），用户无法配置。
- `runtime/tools.py:52-68` 的工具表只负责“安装与路径解析”，不描述“怎么调用、怎么解析输出”。
- `runtime/public_web.py:56-64` 把公共网页兜底写死为 `search/jobs/read` 三种动作名。
- 配置只有扁平 key + 白名单（`runtime/manage.py:954`），无法覆盖平台顺序、工具顺序、超时。
- 没有目录扫描或 entry point 发现机制，第三方无法在不改核心的情况下加平台。

**目标**：

1. 平台是插件与删除边界，一个平台一个自包含目录。
2. 每个平台提供 `search`、`parse`、`read` 三项能力。
3. 平台之间、平台内部工具之间都由**配置优先级**决定顺序。
4. 搜索结果与正文读取分离：默认只返回链接与摘要，正文按需读取。
5. 加/删平台不改中心注册表，`omnihub platforms` 与生成的平台参考技能自动反映变化。
6. 保持现有 CLI 语法、JSON envelope、错误码兼容，支持渐进迁移。

**非目标（首版不做）**：

- 不把 YAML 做成图灵完备的脚本语言。
- 不在首版重写全部平台；按平台逐个迁移。
- 不引入新的写操作（发帖、评论、点赞、私信）。首版保持只读；后续的
  `chat` 对话平台是唯一例外，单独评估（见第 19 节）。
- 不改变“默认免 Key、只读、不替用户登录”的产品原则。

---

## 2. 定稿决策

| 决策 | 结论 | 理由 |
|---|---|---|
| 组织方式 | **按平台分** | 高内聚、可整块删除；工具是平台内部可替换的执行器 |
| 搜索模式 | 默认 `first_success`，`--mode aggregate` 可选 | 默认低延迟、结果可控；聚合按需开启 |
| 平台实现 | **配置与实现分离** | `platform.yaml` 只放配置；复杂平台的 Python/JavaScript 实现放在目录内 `scripts/`，由 YAML 显式引用；每个平台另有一份手写 `SKILL.md` |
| 优先级 | **平台级 + 平台内来源级** | 既能配“先问哪个平台”，也能配“平台内先走哪个工具” |
| 配置格式 | YAML（复用 `pyyaml`） | 现有依赖已有，可读性优于 JSON |
| 兼容策略 | 保持 CLI 语法、envelope、错误码；渐进迁移 | 现有使用方零感知 |
| 正文抓取 | 默认不自动抓；`--enrich N` 或 Agent 显式 `read` | 避免 N+1 请求与不必要的反爬风险 |
| 落地位置 | `services/omnihub/` | `reference/` 只读，不能就地修改 |

---

## 3. 架构总览

```
Agent
  │
  ▼
omnihub search / read / download / platforms / explain
  │
  ▼
Router（平台优先级 + intent 配置）
  ├── platforms/bing_cn/     search → parse → read
  ├── platforms/github/      search → parse → read
  ├── platforms/bilibili/    search → parse → read
  └── platforms/web/         兜底
         │
         ▼
   shared adapters: http | cli | opencli | daemon | mcp
   shared policy:   auth | rate-limit | timeout | URL 安全 | 错误分类
```

**分层原则**：

- **平台层**：拥有业务语义（这个站点怎么搜、字段怎么映射、正文怎么读）。
- **适配器层**：只负责“怎么调一个工具/接口”，不理解平台语义。
- **核心层**：路由、管道、策略、统一结果，不为任何平台写特例。
- **平台可以依赖适配器，适配器不能依赖平台。**

---

## 4. 核心契约

### 4.1 Item（统一结果）

沿用现有 `make_item`（`runtime/result.py:85-102`）：

```python
{
    "title": str | None,
    "url": str | None,
    "author": str | None,
    "published_at": str | None,   # ISO 8601
    "text": str | None,           # 摘要或正文
    "raw": Any,                   # 原始字段，便于追溯
}
```

搜索结果额外带：

```python
{
    "platform": str,      # 产出该条的平台 id
    "source": str,        # 平台内来源，如 bili-cli / opencli / http
    "priority": int,      # 命中的优先级
}
```

### 4.2 Envelope（统一响应）

沿用 `runtime/result.py:116-142`，`schema_version = 1`：

```json
{
  "schema_version": 1,
  "ok": true,
  "channel": "bilibili",
  "action": "search",
  "backend": "bili-cli",
  "items": [],
  "meta": {
    "elapsed_ms": 123,
    "attempts": [{"backend": "bili-cli", "result": "OK"}]
  },
  "error": null
}
```

多平台聚合时：

- `channel` 为 `"@aggregate"`（或保留第一个平台，另在 `meta.platforms` 列出）。
- 每条 item 必须带 `platform`。
- `meta.attempts` 记录每个平台/来源的结果。

### 4.3 错误码

沿用 `runtime/result.py:23-33`：

`BAD_INPUT | NEED_SETUP | NEED_LOGIN | NOT_FOUND | TIMEOUT | RATE_LIMITED | PLATFORM_BLOCKED | BUSY | UPSTREAM_BROKEN`

- 适配器负责把上游错误映射到这套码。
- `FINAL_CODES` 仍然终止 fallback：`NOT_FOUND / BAD_INPUT / PLATFORM_BLOCKED / RATE_LIMITED / NEED_LOGIN / BUSY`。

### 4.4 Platform Protocol

```python
class Platform(Protocol):
    manifest: PlatformManifest

    def search(self, query: str, *, limit: int, params: dict, ctx: Context) -> list[RawItem]:
        """调用一个或多个工具，返回原始结果。"""

    def parse(self, raw: RawResult, *, action: str, ctx: Context) -> list[Item]:
        """把原始结果映射为统一 Item；解析失败抛 OmniHubError。"""

    def read(self, target: str, *, params: dict, ctx: Context) -> Item:
        """读取一个 URL 的正文/详情。"""
```

- 声明式平台由核心根据 `platform.yaml` 自动生成这三个方法。
- 复杂平台在目录内提供同名 Python 模块，核心优先使用。
- `parse` 必须可独立测试（输入 fixture，输出 Item）。
- 需要落盘的动作（如 `download`）由平台脚本自己写文件，并把路径放进 item 的
  `raw.saved_files`；核心不管理文件系统，也不清理旧文件。二进制内容走
  `ctx.http_bytes`，避免响应被文本解码破坏。

### 4.5 Adapter Protocol

```python
class Adapter(Protocol):
    kind: str

    def probe(self) -> Health:
        """工具是否可用、版本、登录态。"""

    def invoke(self, call: ToolCall, ctx: Context) -> RawResult:
        """执行一次调用，返回原始输出或结构化错误。"""
```

`ToolCall`：

```python
@dataclass
class ToolCall:
    tool: str
    action: str
    args: dict
    argv: list[str] | None = None
    body: dict | None = None
    output: str = "json"          # json | yaml | text | markdown
```

`RawResult`：

```python
@dataclass
class RawResult:
    ok: bool
    data: Any
    text: str | None
    error: OmniHubError | None
    meta: dict                    # 耗时、字节数、命令、退出码
```

---

## 5. 平台包规范

### 5.1 目录结构

```
omnihub/platforms/<id>/
  platform.yaml        # 必需：身份、动作、来源、优先级、依赖、脚本路径
  SKILL.md             # 必需：手写的平台技能入口
  scripts/             # 可选：所有实现
    search.py          #   builtin 动作模块
    parse.py           #   平台专用解析器（parse_script）
    search.js          #   daemon browse 页面脚本
  references/          # 可选：长文档（如 xiaohongshu-cli.md）
  fixtures/            # 原始响应样本（解析测试用）
```

**目录即插件**：registry 扫描 `platforms/*/platform.yaml`，删除目录即下线。
`platform.yaml` 不内联实现；脚本必须是 `scripts/` 下的相对路径，加载期校验
存在性、后缀与目录逃逸。内置平台通过测试禁止 `code: |` 与 `args.code`。

### 5.2 `platform.yaml`

```yaml
id: bilibili
description: B站视频
level: default                 # default | optional | experimental
priority: 20                   # 数字越小越优先
domains: [bilibili.com, b23.tv]

requires:
  tools: [bili-cli]            # 缺失时 add 会安装
  adapters: [cli, opencli, http]

auth:
  session: bili-cli
  login: ["bili", "login"]
  login_url: https://passport.bilibili.com/login

actions:
  search:
    params:
      query: {type: str, required: true}
      limit: {type: int, default: 5}
    sources:
      - adapter: cli
        tool: bili-cli
        call: search
        args: {query: "${query}", limit: "${limit}"}
        parse: json:bilibili.video
        priority: 10
      - adapter: opencli
        site: bilibili
        args: {query: "${query}", limit: "${limit}"}
        parse: opencli:generic
        priority: 20
      - adapter: http
        url: "https://api.bilibili.com/x/web-interface/search/type?search_type=video&keyword=${query}"
        parse: json:bilibili.api
        priority: 30
    public_web:
      scopes: [bilibili.com/video/]
      priority: 90

  read:
    params:
      target: {type: str, required: true}
    sources:
      - adapter: cli
        tool: bili-cli
        call: video
        args: {target: "${target}"}
        parse: json:bilibili.video
        priority: 10
      - adapter: http
        url: https://r.jina.ai/${target}
        parse: markdown
        priority: 90
    timeout: 30

  subtitle:
    params:
      target: {type: str, required: true}
    sources:
      - adapter: cli
        tool: bili-cli
        call: subtitle
        args: {target: "${target}"}
        parse: text
```

### 5.3 脚本扩展

只有声明不够时才使用。脚本放在 `scripts/`，并在 YAML 中显式引用；核心
不再靠动作名猜测（旧插件的根目录文件仍作为兼容回退）：

```yaml
parse_script: scripts/parse.py      # 平台级自定义解析器（仅 .py）

actions:
  search:
    sources:
      - adapter: builtin
        call: search
        script: scripts/search.py   # Python 模块，call 选函数
      - adapter: daemon
        call: browse
        script: scripts/search.js   # 文件内容作为页面 JS 执行
        args: {url: "${query-url}"}
```

```python
# omnihub/platforms/bilibili/scripts/parse.py
def parse(raw, *, action, ctx):
    ...
```

```python
# omnihub/platforms/bilibili/scripts/search.py
def search(query, *, limit, params, ctx):
    ...
```

```javascript
// omnihub/platforms/bilibili/scripts/read.js
(async () => {
  return JSON.stringify(await collectSubtitles());
})()
```

规则：

- `script` 只允许 `builtin`（`.py`）或 `daemon` + `call: browse`（`.js`）；
  `parse_script` 只允许 `.py`。
- 同一来源不能同时声明 `script` 与 `args.code`。
- 脚本路径必须是 `scripts/` 下的相对路径，禁止 `..`、绝对路径、反斜杠；
  解析后必须仍在平台目录内（含符号链接）。
- 适配器读取脚本文件内容；脚本本身**不做** `${...}` 模板替换。模板只作用于
  来源的 `args` / `url` / `headers` / `body` / `data`。
- 函数签名固定，返回统一 `Item`。
- 不允许直接读 `.env`；凭据通过 `ctx.secret(key)` 获取。
- 不允许绕过 `ctx.http` / `ctx.run_cmd`，否则会失去超时、大小上限、URL 安全与错误分类。
- 平台目录内可以放私有辅助模块，但不能 import 其他平台。

### 5.4 `SKILL.md`

每个平台目录必须有一份手写的 `SKILL.md`，作为该平台可独立使用的技能入口。
要求：

- frontmatter 的 `name` 等于平台 id；`description` 覆盖中英文触发词且不超过
  500 字符。
- 正文写清适用场景、命令、参数、多源协作方式、依赖、来源顺序、输出结构、
  错误码和随包文件。
- 参数、动作、来源顺序与脚本相对路径必须与 `platform.yaml` 保持一致；
  `tests/test_platform_skill.py` 会检查漂移。
- 不出现凭据值、`args`、`headers`、绝对路径或来源私有内容。

---

## 6. 工具与适配器规范

### 6.1 工具清单

```yaml
# omnihub/tools/opencli.yaml
id: opencli
kind: cli
install:
  manager: npm
  package: "@jackwener/opencli"
  singleton: true
  floor: "1.8.7"
  exclude: ["1.8.8"]
  tested: "1.8.7"
  needs: [node]
invoke:
  argv: ["opencli", "${site}", ...]
  output: json
  error_parser: yaml-envelope
limits:
  timeout: 30
  max_output_bytes: 8388608
capabilities: [search, read, browser]
```

### 6.2 适配器清单

| kind | 覆盖工具 | 关键实现点 |
|---|---|---|
| `http` | 直接 API、Jina、Exa、curl 场景 | 复用 `http_request`；代理、大小上限、SSRF、重定向复检 |
| `cli` | `gh`、`bili`、`yt-dlp`、curl 命令 | argv 数组、cwd=home、进程组超时、输出上限 |
| `opencli` | OpenCLI 站点工具 | `opencli <site> ... -f json`；错误实际是 YAML，需兼容 |
| `daemon` | kimi-webbridge | `POST 127.0.0.1:10086/command`，body `{action,args,session}`，返回 `{ok,data\|error}`；需 `/status` 健康检查、cursor 分页 |
| `mcp` | Exa hosted MCP | JSON-RPC，处理 SSE `data:` 行 |
| `browser` | Cloak/OpenCLI 登录态 | 只提供会话与 Cookie，不做平台语义 |

### 6.3 kimi-webbridge 的适配要点

- 它是**常驻 loopback daemon**，不是一次性 CLI：`/home/chengnanfeng/.kimi-webbridge/bin/kimi-webbridge start` 后，`POST http://127.0.0.1:10086/command`。
- 请求：`{"action": "navigate|snapshot|click|fill|evaluate|...", "args": {...}, "session": "<task>"}`。
- 响应：`{"ok": true, "data": ...}` 或 `{"ok": false, "error": {"code", "message"}}`。
- `extension_not_connected` 表示 daemon 在、浏览器扩展不在；映射为 `NEED_SETUP` 或 `NEED_LOGIN`，不要当成平台失败。
- `snapshot` 支持 `max_chars`、`truncated`、`next_cursor`，cursor 5 分钟过期；适配器需要分页循环。
- 地址可能变化：读 `~/.kimi-webbridge/config.json` 或 `/status`，不要硬编码端口。

### 6.4 输出解析链

统一按顺序尝试：

1. JSON（标准 envelope）
2. YAML（OpenCLI 错误块）
3. 纯文本 / Markdown
4. 平台专用 parser

解析器命名：

- `json:<name>`：JSON 字段映射
- `yaml-envelope`：识别 `ok: false`
- `html:<name>`：CSS/XPath
- `markdown`
- `text`

所有 parser 必须有 fixture 测试。

---

## 7. 管道语义

### 7.1 search

```
1. Router 解析平台顺序
2. 对每个平台：
   a. 按 sources[].priority 顺序尝试
   b. adapter.invoke()
   c. platform.parse()
   d. 空结果 / 可重试错误 → 下一个 source
   e. FINAL_CODES → 停止并返回错误
3. first_success：第一个有结果的平台直接返回
4. aggregate：前 K 个平台并发执行，合并、去重、排序
```

### 7.2 parse

- 每个 source 声明 `parse`。
- 平台可以覆盖通用 parser。
- 解析失败视为该 source 失败，继续 fallback。
- 解析结果必须经过 `normalize_item()`：URL 规范化、时间 ISO 化、字段裁剪。

### 7.3 read

```
1. 按域名匹配平台（can_handle）
2. 平台 read 的 sources 按 priority 尝试
3. 无平台匹配 → web 兜底
4. 内容可读性检查（登录墙/验证码/空壳）
```

### 7.4 按需抓正文

两种模式：

```bash
omnihub search "query"                 # 只返回链接 + 摘要
omnihub search "query" --enrich 3      # 自动读取前 3 条
omnihub read <url>                     # Agent 自己挑
```

`--enrich` 规则：

- 只处理 `text` 为空或过短的 item。
- 并发上限默认 3，单条超时独立。
- 单条失败不拖垮整体，失败信息进 `meta.enrich_errors`。
- 抓取前重新做 URL 安全校验。

---

## 8. 路由与优先级

### 8.1 两级优先级

1. **平台间**：先问哪个平台。
2. **平台内来源**：先走哪个工具。

### 8.2 解析顺序

```
--platform 显式指定
  > intent 配置
  > 平台 manifest 的 priority
  > 目录名兜底
```

### 8.3 `routing.yaml`

```yaml
version: 1
mode: first_success            # first_success | aggregate

intents:
  default: [bing_cn, baidu, duckduckgo, web]
  code:    [github, web]
  video:   [bilibili, youtube, web]
  social:  [xiaohongshu, weibo, zhihu, web]
  news:    [bing_cn, baidu, web]

platforms:
  github:      {enabled: true, priority: 5}
  bing_cn:     {enabled: true, priority: 10}
  bilibili:    {enabled: true, priority: 20}
  xiaohongshu: {enabled: false}

aggregate:
  top: 3
  per_platform_limit: 5
  dedupe: true
```

### 8.4 配置分层

```
内置 manifest 默认值
  └─ ~/.omnihub/config/*.yaml
       └─ ./.omnihub/config/*.yaml
            └─ 环境变量 / secrets
                 └─ CLI 参数
```

合并规则：

- 平台级：`enabled`、`priority`、`intents` 可覆盖。
- 来源级：按 `id` 覆盖或新增；`disabled: true` 可关闭单个来源。
- 不允许用户配置覆盖安全策略（URL 白名单、输出上限、超时下限）。

---

## 9. 目录结构

```
omnihub/
  core/
    registry.py            # 扫描/加载/校验平台与工具清单
    router.py              # 平台优先级、intent、first_success/aggregate
    pipeline.py            # search → parse → read、来源降级、attempts
    normalize.py           # Item 规范化、去重、排序
    policy.py              # 超时、输出上限、URL 安全、限流、错误分类
    result.py              # Item / envelope / error codes
    config.py              # 分层配置合并
    schema/
      platform.schema.json
      tool.schema.json
      routing.schema.json
  adapters/
    base.py                # Adapter Protocol / ToolCall / RawResult
    http.py  cli.py  opencli.py  daemon.py  mcp.py
  parse/
    generic.py             # JSON/YAML/HTML/regex 通用解析
  platforms/
    web/  github/  v2ex/  bilibili/  ...
  tools/
    *.yaml
  cli.py
```

用户侧：

```
~/.omnihub/
  config/
    routing.yaml
    platforms/<id>.yaml     # 覆盖内置平台
    tools/<id>.yaml
  plugins/<id>/             # 第三方平台包
  state.json
  sessions/
```

---

## 10. 插件发现、删除与依赖

### 10.1 发现顺序

1. 包内 `omnihub/platforms/*/platform.yaml`
2. 用户插件 `~/.omnihub/plugins/*/platform.yaml`
3. 可选：Python entry point `omnihub.plugins`

同名时用户目录覆盖内置，`extends: builtin:<id>` 表示增量覆盖。

### 10.2 删除

- 删除平台目录即下线；registry 只扫描存在的目录。
- 不维护中心 import 列表。
- `omnihub platforms` 与 `plugin list` 自动反映目录内容；各平台的 SKILL.md
  随平台目录一起删除。

### 10.3 依赖

```yaml
requires:
  tools: [bili-cli]
  adapters: [cli, http]
  platforms: [web]
```

- 加载时校验；缺失时 `doctor` 报具体缺什么。
- 删除被依赖的平台时，`doctor` 提示受影响平台，而不是运行时神秘失败。
- `web` 建议作为核心内置兜底，不允许插件删除。

---

## 11. 安全与策略

必须共享，不能在平台里各写一套：

- **命令执行**：argv 数组，禁止 `shell=True`；cwd 默认 home；超时后杀进程组。
- **URL**：所有请求走 `normalize_public_http_url`；重定向后复检；阻止私有 IP、userinfo、非 http(s)。发起请求前还会解析主机名，要求每个解析结果都是全局可路由地址，阻止 `localtest.me` 这类指向 loopback 的公网域名；解析失败按 `UPSTREAM_BROKEN` 处理。
- **输出上限**：HTTP 与子进程都有字节上限，超出部分截断并排空管道。
- **凭据**：`ctx.secret(key)`；日志与错误消息脱敏；不把 Cookie/Token 放进 `raw`。
- **限流**：平台级 cooldown（`RATE_LIMITED` / `PLATFORM_BLOCKED`）+ 来源级 pause（`TIMEOUT` / `UPSTREAM_BROKEN` / `NEED_SETUP`），状态跨进程持久化；来源可声明 `min_interval`，核心限制上限。
- **daemon**：只允许 loopback；校验地址来自本地配置文件；不对外暴露。
- **插件信任**：纯清单插件可直接加载；带 Python 代码的插件必须显式 `--trust-plugin <id>`（或 `OMNIHUB_TRUSTED_PLUGINS`），并声明所需能力（`http` / `exec` / `browser`）。

---

## 12. 兼容性

- 保留 `agent-reach <platform> <action>` 语法与 JSON envelope。
- 保留错误码与 `meta.attempts`。
- 旧 `Channel` 类通过 `LegacyChannelAdapter` 包装，行为不变。
- `channels/__init__.py` 的静态列表逐步清空，只留目录发现。
- 迁移期间两套实现可并存，按平台切换。
- `schema_version` 保持 1；新增字段只做向后兼容扩展。

---

## 12.5 代码复用清单

原则：**复用传输、解析、安全、错误分类这类横切能力；不复用静态平台表、
`if/elif` 分发、`sys.path` 引导和 import 时读 `.env`**。平台边界内保持
manifest + `scripts/` 下的少量实现，共享能力全部走 `core/*` / `adapters/*`。

### 已落地（M0）

| 目标 | 来源 | 处理 |
|---|---|---|
| `core/result.py` | `reference/Agent-Reach/agent_reach/runtime/result.py` | 原样复制后：补 `BUSY` 常量、Item 可选 `platform/source/priority`、`envelope(meta=...)` |
| `core/clock.py` | `reference/Agent-Reach/agent_reach/runtime/clock.py` | 原样复制 |
| `utils/url.py` | `reference/Agent-Reach/agent_reach/utils/url.py` | 原样复制；SSRF/私有地址/userinfo 校验 |
| `utils/text.py` | `reference/Agent-Reach/agent_reach/utils/text.py` | 原样复制；URL 凭据脱敏 |
| `utils/process.py` | `reference/Agent-Reach/agent_reach/utils/process.py` | 原样复制；子进程 UTF-8 |
| `core/registry.py` 数据模型 | `reference/union-search-skill/scripts/cli/registry.py`、`union_search/platform_metadata.py` | 借 `PlatformCapability` 的字段划分（kind/auth/requires_env），但改为扫描目录，不保留 53 项静态表 |
| `parse/generic.py` JSON salvage | `reference/union-search-skill/scripts/cli/adapters.py` | 重写为无副作用函数，增加 fenced/前后日志容错 |
| `parse/generic.py` item 归一 | `reference/union-search-skill/scripts/union_search/structured_results.py` | 保留字段映射思路，去掉 `lxml`，统一到 `make_item` |
| `core/router.py` 聚合语义 | `reference/union-search-skill/scripts/union_search/union_search.py` | 只借去重/并发/deadline 思路；`first_success` 与 intent 路由是新实现 |

### 已落地（M1）

| 目标 | 来源 | 处理 |
|---|---|---|
| `core/context.py` | Agent-Reach `runtime/run.py`；union-search `channels/ai_tools/adapter.py` | 有界子进程（进程组超时、输出上限、UTF-8）、HTTP 重定向逐跳复检、大小上限、`ctx.secret` |
| `adapters/cli.py` | 同上 | 只接受 argv 数组；`tool/call/args` 映射为 `--key value`；无 `shell=True` |
| `adapters/http.py` | Agent-Reach `runtime/run.py::http_request`、`channels/web.py::read` | manifest 声明 URL/method/headers/body；JSON body 编码；URL 安全校验 |
| `adapters/opencli.py` | Agent-Reach `backends/opencli.py` | `opencli <site> ... -f json`；保留 YAML `ok: false` 错误块映射 |
| `adapters/builtin.py` | 新实现 | 只加载 `origin == builtin` 的平台 Python；第三方插件暂不执行 |
| `core/pipeline.py` | 新实现 | source 降级、`FINAL_CODES` 立即停止、`meta.attempts`、first_success / aggregate |
| `core/normalize.py` | union-search `structured_results.py` 思路 | item 归一、URL 规范化、聚合去重 |
| `core/template.py` | 新实现 | `${param}` / `${secret:NAME}`；纯占位符保留原生类型 |
| `platforms/web` | Agent-Reach `channels/web.py`（Exa search、Jina/Exa read） | 拆成 manifest sources + `parse.py`；保留 antibot 检测与错误映射 |
| `platforms/noop` Python hooks | 新实现 | 离线端到端测试 |

### 已落地（M2）

| 目标 | 来源 | 处理 |
|---|---|---|
| `platforms/github` | Agent-Reach `channels/github.py` | REST 搜索与仓库/README/issue/PR 读取；去掉 `gh` 依赖，token 只经 `ctx.secret` |
| `platforms/v2ex` | Agent-Reach `channels/v2ex.py` | 保留 topic/replies API 与字段映射；新增 SOV2EX 搜索 |
| `platforms/bilibili` | Agent-Reach `channels/bilibili.py` | 搜索走 Exa；`read` 改为在登录态浏览器里解析 `cid` 与字幕签名地址，再由 `parse.py` 下载字幕 JSON |
| `core/doctor.py` | 新实现 | 工具、适配器、必需/可选凭据、builtin auth.status；不联网、不泄露值 |
| `core/pipeline.py` source `when` | 新实现 | `secret:NAME` / `tool:NAME`；不满足记为 `SKIP` |
| `core/template.py` 过滤器 | 新实现 | `urlencode` / `lower` / `upper` / `strip`；查询值安全入 URL |
| `omnihub/parse/web.py` | M1 时期的 `platforms/web/parse.py` | Exa/Jina 解析器改为共享命名解析器 |

### 已落地（M3）

| 目标 | 来源 | 处理 |
|---|---|---|
| `adapters/daemon.py` | `~/.claude/skills/kimi-webbridge/SKILL.md` 协议说明 | 按外部契约实现；不复用 `kimi_search.py`（那是 Moonshot 直连 API） |
| `core/context.py::loopback_http` | 新实现 | 与公开 `http` 分离的 loopback 专用入口；地址、路径、凭据、重定向全部收紧 |
| `core/enrich.py` | 新实现 | 并发上限、失败隔离、URL 复检；不改 envelope 顶层语义 |
| source `when: adapter:NAME` | 新实现 | 复用适配器 `probe()`；探针异常按 SKIP 处理 |

### M2 复用候选

| 目标 | 来源 | 必要改造 |
|---|---|---|
| `core/ratelimit.py` | union-search `channels/no_api/request_state.py` + Agent-Reach `runtime/state.py` | 只借语义（平台冷却 / 来源暂停 / pacing），改为 JSON 账本、路径注入、0600/0700 原子写、fail open；429/captcha 映射 `RATE_LIMITED` / `PLATFORM_BLOCKED` |
| no-API 平台族 | union-search `channels/no_api/**` | 每个平台一个目录 + fixtures；去掉 import 时 `.env` |
| URL→Markdown | union-search `url_to_markdown/engines/*` | 懒加载可选依赖；Defuddle/Node 失败时降级 Jina |
| HTML/regex 通用解析 | union-search 各平台解析器 | 优先放进平台 `parse.py`；通用链只保留无依赖的 regex |

### 明确不复用

- `union_search.py` 的 `PLATFORM_MODULES` 静态表、`if/elif` 单平台分发、
  `sys.path.insert` 引导。
- 任何 `shell=True` 的调用（包括 `exa_mcp.py` 的 `mcporter` 包装）。
- `scripts/channels/ai_tools/native_search/`：上游 `THIRD_PARTY.md` 标注为
  无可验证公开仓库/许可证的迁移代码，未经 provenance review 不引入。
- `scripts/channels/kimi/kimi_search.py`：它是 Moonshot 直连 API，不是
  kimi-webbridge daemon；daemon 适配器按外部契约实现。
- 图片搜索、媒体下载、`pyimagedl` / `yt-dlp` 等不在当前范围。

### 复用时的硬约束

- 不引入 import 时副作用：`.env`、`logging.basicConfig`、全局 SQLite 状态、
  模块级 session、自动创建日志目录。
- 重依赖（`lxml`、`curl_cffi`、`firecrawl-py`、Node/Defuddle）必须懒加载，
  `core/*` 保持仅依赖 `pyyaml` + `jsonschema`。
- 复用文件保留上游版权；新增/修改记录在 `THIRD_PARTY.md`。

---

## 12.6 DeepSeek Harness 组合包

`dsh/` 把 OmniHub 接入 DeepSeek Harness。它不 import Python 代码，只 spawn
`omnihub` CLI 并解析已有的 envelope，因此 CLI 的 JSON 契约同时是三处共同的
契约：命令行、生成的平台参考（`dsh/SKILL-platforms.md`）、以及模型看到的工具结果。

### 包结构

| 文件 | 作用 |
|---|---|
| `package.json` | 声明 `dsh.bundle.patch`、`engines.dsh`、peer 依赖 |
| `cordis.patch.yml` | 两行 `insert`：`omnihub-tools` 与 `omnihub-skill`，可分别启用 |
| `src/run.js` | argv 组装、`ctx.subprocess` spawn、超时/取消、错误码映射 |
| `src/envelope.js` | 纯函数：envelope → 有界工具输出（丢弃 `raw`，截断 `text`） |
| `src/tools.js` | 四个 `defineTool` 定义与 `Config` |
| `src/skill.js` | 读两份静态文档并分别 `ctx.skills.register()`：内核 + 平台参考 |
| `SKILL.md` | 手写的运行内核：选调用、读结果、错误恢复策略；保持小 |
| `SKILL-platforms.md` | `omnihub skill` 的产物，提交入库，平台增删后重新生成 |
| `tests/envelope.test.js` | `node:test`，只测纯函数，不依赖 DSH |

### 为什么拆两行

工具行与技能行互不读对方的状态：关掉技能，工具照常；关掉工具，技能照常。
这与 `dsh-sop` 的 service / tools 分法一致，也让用户能按需缩小上下文成本。

### 工具契约

- **argv 数组**，不拼 shell 字符串，与第 11 节一致。
- **错误码透传**：`envelope.error.code` 原样带给模型；只有参数性质的 `BAD_INPUT`
  （`unknown platform`、`unknown parameter`、`unrecognized arguments`）映射为
  `ToolArgsError`，manifest 损坏等宿主侧问题仍按普通失败报告并保留 `hint`。
- **`ok:false` 不等于失败**：`doctor` 在存在 `error` 级平台时返回 `ok:false` 且
  `error:null`，报告本身就是结果。只有 `envelope.error` 非空才抛错。
- **退出码语义**沿用 `cli._exit_code`：0 成功 / 2 `BAD_INPUT` / 1 其余。
- **`--timeout` 只传给会触网的动作**。`platforms`、`doctor` 等本地命令会拒绝
  未知参数，因此 `run.js` 用白名单决定是否追加。
- **超时与取消分开归类**：工具自身的 deadline 归为 `TIMEOUT`，调用方取消
  透传框架的 abort reason；两者都不会被误报成"无法启动 omnihub"。
- **有界输出**：`raw` 丢弃；`search` 的 `text` 默认 1200 字符、`read` 默认
  12000 字符，截断处加显式标记并在 `note` 里说明，避免模型把"截断"误读成"页面很短"。
- **`cooldown` 与 `status` 正交**：冷却不改变 `status`，因此 `doctor` 投影在
  `status: ok` 但 `cooldowns` 非空时也会保留该平台，并带上 `code`、`scope` 与
  `retry_after_seconds`。
- **`enrich_errors` 单独投影**：`--enrich` 的失败写在 `meta.enrich_errors`，
  不在 `attempts` 里；两者混为一谈会让模型分不清"来源被跳过"与"正文读取失败"。
- **参数边界在插件侧校验**：`limit` 限 1–50、`enrich` 限 0–10，越界直接
  报参数错误，而不是把 `--limit -5` 传给上游换来一个 400。
- **cwd 固定为 `$HOME`**，避免 CLI 按当前仓库扫出意外的项目插件目录。

### 密钥策略

DSH 的 `ctx.subprocess` 在 spawn 前剥掉所有匹配 `KEY|PASSWORD|SECRET|TOKEN`
的环境变量（`SENSITIVE_ENV_PATTERN`）。因此 `GITHUB_TOKEN` / `EXA_API_KEY`
不会自动进入子进程，必须二选一：

1. 写入 `~/.omnihub/secrets.yaml`，由 CLI 自己读取（默认推荐，密钥不进 DSH 配置）。
2. 在该行的 `forwardEnv` 列出变量名，插件从 `process.env` 快照后通过 spawn spec
   的显式 `env` 传入——显式 env 在清洗**之后**合并，因此会保留。

### 权限边界

工具走 `dsh-subprocess-local`，与 `bash` 工具的 `dsh-bash-sandbox` 是两条路径：
子进程拥有本机文件全权，不受 workspace-write 约束。这一点写在 bundle 的详情文案里，
不让用户误以为它受沙箱限制。

### 验证状态

- 单元测试：`dsh/` 下 `npm test` → 36 项通过（纯函数，无外部依赖）。
- 端到端：在镜像 profile 解析顺序的临时根目录里跑真实 CLI，7/7 通过；
  `omnihub_platforms` 5.1 KB、`doctor` 2.4 KB、`search --limit 3` 4.6 KB、
  `read` 0.3 KB，坏平台名返回 `ToolArgsError`。
- 实机：工具与技能均已随 `install_bundle` 上线并热加载生效，`github` 路由
  （`read https://github.com/pallets/flask/issues/42` → backend `github-api`）、
  `hackernews` 路由、`doctor` 的降级原因（浏览器扩展未连接）、冷却平台保留
  （`status: ok` + `retry_after_seconds`）均正确。
- 失败路径实测：慢调用 406 ms 触发 `TIMEOUT`（预算 400 ms）；调用方取消透传
  `user cancelled the turn`；`limit: -5` 直接得到参数错误。
- UI/UX 评审已跑过一轮，修复了其中两个会导致功能失效的问题（`ok:false`
  报告被丢弃、超时被误报为启动失败）与一批可读性问题。
- **未验证**：需要登录态的浏览器平台（知乎、小红书、B 站字幕、各 chat 平台）
  在当前机器上因扩展未连接无法实测；`Plugin Manager` 里的渲染外观、图标与
  详情页未做浏览器核对（环境无浏览器控制），图标对比度与几何是离线计算的。

---

## 13. 迁移计划

### M0 — 契约层（无行为变化）

**状态：已完成（2026-10-25）**。`python -m pytest -q` 59 项通过；
`platforms` 与 `explain` 已可用。本文档 M0 交付物全部落地。

**交付物**

- `core/schema/platform.schema.json`、`tool.schema.json`、`routing.schema.json`
- `core/registry.py`：目录扫描、YAML 加载、Schema 校验、依赖检查
- `core/router.py`：优先级解析、`first_success` / `aggregate`
- `core/policy.py`：超时、输出上限、URL 安全、错误分类
- `adapters/base.py`：`Adapter` / `ToolCall` / `RawResult`
- `platforms/noop/`：最小示例平台
- 契约测试：schema、registry、router

**验收**

- `omnihub platforms` 能列出 `noop` 及其动作/优先级。
- 删除 `noop` 目录后命令仍正常，列表不再包含它。
- 现有 Agent-Reach 测试中与 dispatch/envelope 相关的契约全部通过。

**验收结果**

- `python -m omnihub.cli platforms` 输出 `noop`（search/read）。
- 删除目录的下线能力由 `tests/test_registry.py::test_deleting_directory_removes_platform`
  覆盖；manifest 错误、目录名不匹配、依赖缺失也会被隔离并报告。
- envelope 由 `tests/test_schema.py` 按 JSON Schema 校验。

### M1 — 适配器与管道

**状态：已完成（2026-10-25）**。`python -m pytest -q` 119 项通过；
`search` / `read` 已可用，并用真实 Exa/Jina 做了验收。

**交付物**

- `core/context.py`：有界子进程、HTTP、secret
- `adapters/http.py`、`cli.py`、`opencli.py`、`builtin.py`
- `core/pipeline.py`：search → parse → read、来源降级、attempts、聚合
- `core/normalize.py`、`core/template.py`
- `parse/generic.py`：JSON/YAML/OpenCLI/text + 平台自定义 `parse.py`
- `platforms/web/`：Exa search + Jina/Exa read
- `platforms/noop/`：离线 Python hooks，用于端到端测试

HTML/regex 通用解析器暂缓：当前不引入 `lxml`/`bs4`，站点 HTML 交给平台
自己的 `parse.py`；通用链对这两个名字会给出明确错误。

**验收**

- `omnihub web search` 与 `read` 完全走 manifest。
- 错误码、超时、`meta.attempts` 与旧实现一致。
- OpenCLI 的 YAML 错误块能被正确识别并映射。

**验收结果**

- `python -m omnihub.cli search "yt-dlp github repository" --platform web --limit 2`
  返回 Exa 结果，`backend: exa`。
- `python -m omnihub.cli read https://example.com --platform web`
  返回 Jina 正文，`backend: jina`。
- `tests/test_web_platform.py` 覆盖 Exa SSE、Jina header、antibot、Jina→Exa
  回退；`tests/test_adapters.py` 覆盖 OpenCLI YAML 错误映射。
- `tests/test_pipeline.py` 覆盖 source/平台降级、终态错误、聚合去重、
  `per_platform_limit` 和每平台默认值。

### M2 — 平台批次一

**状态：已完成（2026-10-25）**。`python -m pytest -q` 161 项通过；
`github`、`v2ex`、`bilibili` 的 `search/read` 已用真实网络验收，`doctor`
可报告适配器、可选凭据与登录提示。

**交付物**

- `platforms/github/`、`v2ex/`、`bilibili/`
- 每个平台：`platform.yaml` + fixtures + 解析测试 + 契约测试
- 登录态/公共网页兜底验证
- `doctor` 支持 `auth.secret`（可选凭据）且不泄露值

| 平台 | search | read | 可选登录 |
|---|---|---|---|
| `github` (100) | `GET /search/repositories`（token / 匿名两个来源） | `scripts/read.py`：仓库 + README、issue/PR + 前 50 条评论 | `GITHUB_TOKEN` / `GH_TOKEN` |
| `v2ex` (120) | SOV2EX `/api/search`；失败回退 Exa `site:v2ex.com` | `scripts/read.py`：`topics/show.json` + `replies/show.json` | 无 |
| `bilibili` (110) | Exa `site:bilibili.com` | `daemon browse`（`scripts/read.js`）解析 `cid` + 字幕签名地址 → `scripts/parse.py` 下载字幕 JSON | 浏览器登录态（daemon） |

路由默认值调整为 `web: 10`、`github: 100`、`bilibili: 110`、`v2ex: 120`：
普通搜索走公共网页，站点平台通过 `--platform` 或用户配置的 intent 使用；
`read` 仍按 URL 域名优先选站点平台，并把 `web` 作为最后兜底。

**验收结果**

- `search flask --platform github --limit 2` 返回 `pallets/flask`、
  `miguelgrinberg/flasky`，`backend: github-api`；配置 token 后来源变为
  `github-token`，响应与 attempts 中不出现 token。
- `read https://github.com/pallets/flask` 返回仓库描述 + README；
  `read https://github.com/pallets/flask/issues/42` 返回 issue 与评论。
- `search "python 限流" --platform v2ex` 返回 SOV2EX 命中；
  `read https://www.v2ex.com/t/1` 返回主题正文与回复。
- `search "python 教程" --platform bilibili` 返回 Exa 站点结果；
  `read https://www.bilibili.com/video/BV1S1dPBYEG9` 通过 kimi-webbridge
  在已登录浏览器里解析 `cid` 与字幕签名地址并下载字幕 JSON；daemon 或
  登录态缺失时来源记为 `SKIP`。
- `tests/test_platform_contracts.py` 覆盖优先级、域名路由、可选来源
  跳过/启用、凭据不泄露、doctor 与删除平台目录的隔离性。
- `Bilibili` 匿名 API 仍受 412 风控；字幕读取依赖浏览器登录态（daemon），
  字幕 JSON 本身用 `Referer` 直接从 `aisubtitle.hdslb.com` 下载。
- `player/v2` 的应答来自缓存池，每次返回的轨道切片不同，还会混入其他视频的
  AI 轨道；浏览器侧并发采样 10 次并按 `id_str` 去重，`parse.py` 再按字幕覆盖
  时长（`to / duration`）筛出真正属于本视频的轨道，人工轨道优先于 AI 轨道。

### M3 — 有状态工具与按需抓取

**状态：已完成（2026-10-25）**。`python -m pytest -q` 182 项通过；
kimi-webbridge daemon 适配器、`--enrich N` 与 `web` 浏览器读取来源均已
用真实网络/真实 daemon 验收。

**交付物**

- `adapters/daemon.py`：kimi-webbridge（`/status` 健康检查、session、
  cursor 分页、错误码映射）
- `core/context.py::loopback_http`：唯一允许 loopback 的传输入口，只接受
  `127.0.0.1` / `::1` / `localhost`，无凭据、无重定向
- `core/enrich.py` + `search --enrich N`：并发读取、失败隔离、URL 复检
- `parse/daemon.py`：把浏览器读取结果转成统一 item
- `platforms/web` read 来源链改为 `jina → kimi-browser → exa`，kimi 用
  `when: adapter:daemon` 保护；缺失时记为 `SKIP`
- source `when` 新增 `adapter:NAME`（适配器健康探针通过才运行）
- `doctor` 区分必需/可选适配器；只在 `when` 后出现的适配器不会把平台标成
  error

**实现要点**

- 地址来自 `KIMI_WEBBRIDGE_ADDR`、`~/.kimi-webbridge/daemon.addr` 或
  `config.json`，默认 `127.0.0.1:10086`；非 loopback 地址被拒绝。
- `read` 组合动作：`navigate` 后按 `aria` 快照读取，跟随 `next_cursor`
  直到字符预算、页数上限或 cursor 过期；过期时返回
  `truncated_reason: cursor_expired`，不把整次读取判为失败。
- `extension_not_connected` → `NEED_SETUP`；`busy` → `BUSY`；
  `timeout` → `TIMEOUT`；未配置扩展时 `web` 继续回退 Exa。
- `--enrich` 只处理 `text` 为空或短于 200 字符的结果，默认并发 3；失败
  写入 `meta.enrich_errors`，搜索结果仍然返回。

**验收结果**

- `doctor --text` 报告 `web` 的 `daemon` 适配器为 ok（真实 daemon
  `v2.0.23`，扩展已连接），其余平台无 error/degraded。
- `DaemonAdapter` 真实读取 `https://example.com/`：标题 `Example Domain`，
  983 字符；`max_chars=300` 时按预算截断并标记 `max_chars`。
- `search "example domain" --enrich 1` 返回 2 条结果，其中 1 条被补正文，
  `meta.enriched = 1`、`meta.enrich_errors = []`。
- 单元测试覆盖：daemon 未启动、扩展未连接、非法/远程地址、cursor 过期、
  预算截断、URL 复检、单条 enrich 失败隔离。

### M4 — 全量迁移与插件

**状态：插件部分与平台批次二已完成（2026-10-25），`python -m pytest -q`
202 项通过**；登录类平台迁移在 M5 批次三完成（见下文）。

**已完成**

- 插件发现：`$OMNIHUB_PLUGIN_PATH`、`~/.omnihub/plugins/`、
  `./.omnihub/plugins/`，同名覆盖内置；删除目录即下线。
- `plugin validate [PATH...]` / `plugin list`：只校验不执行；检查 schema、
  目录名与 id、跨文件引用、Python hooks 与能力声明，输出 errors/warnings。
- 插件信任：纯清单插件直接加载；带代码的插件（`scripts/*.py`、`scripts/*.js`，
  以及遗留的根目录 `search.py` / `read.py` / `parse.py` / `transcribe.py`）
  必须声明 `capabilities`（`http` / `exec` / `browser`，纯计算写
  `[]`），并在 `--trust-plugin <id>` 或 `OMNIHUB_TRUSTED_PLUGINS` 后才执行。
  未信任时平台仍可被发现，运行时返回 `NEED_SETUP`。
- `explain` 增加 `platforms[]`：按计划顺序列出平台来源的 adapter、name、
  priority、`when`、`parse`、`disabled`；`--text` 同步展示。
- `skill [--output FILE]`：从 registry 生成 SKILL.md（命令、平台表、每个
  平台的参数与来源顺序），不包含凭据与来源 `args`。

**平台批次二（2026-10-25）**

- `platforms/reddit/`：Exa `site:reddit.com` 搜索，Exa fetch 读取帖子与
  高赞评论，daemon 可用时用真实浏览器兜底。实测 Reddit 匿名 JSON 与 Jina
  都返回 403，因此不引入这两个来源。
- `platforms/youtube/`：Exa `site:youtube.com` 搜索，Exa fetch 读取视频页
  正文/字幕文本（实测可拿到完整字幕），daemon 为兜底来源。
- 两个平台均为纯 manifest；共享 `exa_search` / `exa_read` 解析器。补充
  `exa_read` 对“`# 标题` + URL/Published/Author”页面头的解析（搜索结果的
  `Title:` 块格式保持不变）。

**待完成**

- facebook、instagram、boss 按当前范围明确不迁移（强风控或缺少可用来源）。
  其余登录态平台已在 M5 批次三完成。
- 删除静态 registry 与旧 channel 类（本仓库已无旧 channel 类，此条只对
  上游迁移过程有意义）。

**验收结果**

- 第三方声明式平台不改核心即可加入；带代码插件显式信任后端到端可运行。
- `platforms` / `skill` 的能力表随目录增删自动变化。
- 测试覆盖：hooks 缺能力声明被拒、环境变量/参数信任、未信任时拒绝执行、
  `plugin validate` 的 errors/warnings/缺失路径、explain 来源、skill 输出
  不含 secret。
- 真实网络：Reddit 搜索/读取、YouTube 搜索/读取均返回 `ok:true`；
  `doctor --text` 中 reddit/youtube 为 `ok`，daemon 为可选适配器。

**M5 平台 live 回归（2026-10-25）**

- manifest 新增顶层 `check.search` / `check.read`：值就是该 action 的参数
  对象（如 `{query, limit}`、`{target}`），由 schema 校验。检查随平台目录
  增删自动出现或消失，核心不需要维护平台清单。
- `check [--platform ID]... [--action search|read] [--routing FILE]
  [--timeout S] [--dry-run] [--text]`：按平台优先级遍历，经正常 pipeline
  以显式平台路由执行，输出每项 `status` / `backend` / `items` /
  `elapsed_ms` / `error`，`meta` 含 `count` / `failed` / `skipped` /
  `dry_run`。失败时 `ok:false`、错误码 `UPSTREAM_BROKEN`、退出 1；未知
  平台 `BAD_INPUT`、退出 2。
- `--dry-run` 只列计划，不创建 `Context`、不联网。未声明 `check` 的平台
  （如离线示例 `noop`）计入 `meta.skipped`。
- `web`、`github`、`v2ex`、`bilibili`、`reddit`、`youtube` 均声明了
  `search` 与 `read` 检查；`check` 的参数名会与 action 声明的参数做一致性
  测试。
- **验收结果**：`python -m pytest -q` 211 项通过（离线）；真实网络
  `check` 的 12 项全部 `ok`——github `github-api`，web `exa`/`jina`，
  v2ex `sov2ex`/`v2ex-api`，bilibili `exa`/`kimi-browser`，reddit 与
  youtube 均为 `exa`。

**M5 统一限流与冷却（2026-10-25）**

- `core/ratelimit.py`：跨进程账本 `~/.omnihub/state/rate_limits.json`
  （`OMNIHUB_STATE_DIR` 可改路径；目录 0700、文件 0600，原子替换，POSIX 下
  `flock` 串行化读改写）。只记录平台/来源名、错误码与时间戳，不记录输入、
  URL 或凭据；损坏或不可写时 fail open。
- 两级暂停：`RATE_LIMITED` / `PLATFORM_BLOCKED` 冷却整个平台（默认 300s /
  900s，优先采用 `Retry-After`，上限 6h）；`TIMEOUT` / `UPSTREAM_BROKEN` /
  `NEED_SETUP` 只暂停单个来源（60 / 120 / 60s）。来源暂停不阻止平台回退，
  平台冷却与终止码一致。
- pipeline 在调用适配器前检查暂停：命中时写 `result: SKIP` 的 attempt，
  带 `reason` 与 `retry_after_seconds`，不发起网络/进程调用；成功调用清除
  该来源暂停。最终错误的 `error.retry_after_seconds` 暴露剩余秒数
  （`OmniHubError` 新增可选字段，`envelope` 仅在存在时输出，schema_version
  仍为 1）。
- `Context` 的 HTTP 429/403 解析 `Retry-After`（秒数或 HTTP 日期）。
- source 可声明 `min_interval`（秒），核心 `clamp_min_interval` 限制在 10s
  以内；重复调用同一来源时只等待剩余间隔。
- **验收结果**：`python -m pytest -q` 235 项通过；覆盖默认/自定义冷却、
  短冷却不缩短旧冷却、来源暂停隔离、平台回退、pacing、损坏文件、0600/0700
  权限与 symlink 拒写。

**M5 适配器边界测试（2026-10-25）**

- fake binary：在临时目录写可执行脚本，经 CLI 适配器验证 stdout JSON 解析、
  返回码记录与登录墙错误映射。
- 本地 fake HTTP server：`ThreadingHTTPServer` 随机端口，验证
  `loopback_http` 的真实 socket 路径、JSON 解析与 content type。
- `Context` 的 429/403 覆盖 `Retry-After` 秒数与 HTTP 日期两种形式，
  并验证缺失时 `retry_after_seconds` 为 `None`。
- fixture 覆盖：`github`、`v2ex`、`bilibili`、`reddit`、`youtube` 均有
  `search` / `read` 真实响应样本与契约用例（补齐 bilibili / youtube 的
  Exa 搜索样本）。
- **验收结果**：`python -m pytest -q` 243 项通过。

**M5 冷却可见性与重置（2026-10-25）**

- `RateLimits.active()` 列出未过期的平台冷却与来源暂停（scope、platform、
  source、code、剩余秒数），按剩余时间倒序；`RateLimits.clear(platform)`
  删除匹配条目，可只清一个平台，返回清除数量；pacing 时间戳不受影响。
- `doctor` 接受可选 `rate_limits`：每个平台行新增 `cooldowns`，`meta` 新增
  `cooling_count`，`--text` 输出 `cooling <scope>`；冷却属于临时状态，不改变
  平台 `status` 或 `ok`。
- 新命令 `cooldowns [list|reset] [--platform ID]...`：默认列出账本；`reset`
  清除全部或指定平台，输出 `meta.cleared` 与清除后仍生效的条目；未知平台
  以 `BAD_INPUT` 退出 2。重置是显式操作，不会自动绕过限流。
- `check` 区分“未运行”和“失败”：所有 attempt 都是账本 `SKIP` 且错误带
  `retry_after_seconds` 时，检查记为 `status: cooling`、`ok: null`、附
  `retry_after_seconds`，不计入 `failed`，`meta.cooling` 单独统计；来自网络
  的真实 429 仍有 `RUN` attempt，保持 `failed`。
- **验收结果**：`python -m pytest -q` 256 项通过；覆盖 active 排序与过期
  过滤、按平台/全部清除、pacing 保留、空账本不落盘、CLI list/reset 与未知
  平台、doctor 冷却展示、check 的 cooling/failed 区分。

**M5 DNS 解析加固（2026-10-25）**

- `policy.ensure_public_resolution(url)` 在发起 HTTP 前解析主机名，要求全部
  结果为 `ipaddress.is_global`；`Context.http` 对初始 URL 与每次重定向都复检。
  阻止公网域名指向 loopback/私网（如 `localtest.me`）的 SSRF；字面 IP 不再
  解析，DNS 失败映射 `UPSTREAM_BROKEN`，非公网答案映射 `BAD_INPUT`。
- 残余风险：requests 连接时会再次解析，DNS rebinding 仍有窄窗口；当前方案
  覆盖常见场景，不做连接级 IP pinning。
- **验收结果**：`python -m pytest -q` 262 项通过；新增 loopback/混合答案/
  DNS 失败/重定向/字面 IP 用例；真实 `check --platform web` 仍为 ok。

**M5 登录态平台批次三（2026-10-25）**

- `daemon` 适配器新增 `browse` 复合动作：`navigate` → 读取真实
  `location.href`/`document.title` → 登录 URL 标记检查 → 轮询 `wait_for`
  选择器（上限 `wait_ms`，最大 30s）→ 在同一页面执行站点 JavaScript →
  `JSON.stringify` 结果解码 → 按 `limit` 截断。
- 站点 JavaScript 只存在于平台目录的 manifest 中，核心适配器不知道任何
  站点选择器。搜索词通过 `location` / `URLSearchParams` 从已加载页面读取，
  manifest 不做字符串插值，避免把用户输入拼进 JS 源码。
- 结构化标记：`{login:true}` → `NEED_LOGIN`，`{blocked:true}` →
  `PLATFORM_BLOCKED`，`{not_found:true}` → `NOT_FOUND`；其余站点错误继续
  回退到下一来源。
- 安全：`browse` 会在用户已登录的真实浏览器里执行任意 JS，因此只允许
  builtin 或显式信任的平台调用；未信任平台返回 `NEED_SETUP`。
- SPA 的 `load` 事件经常不触发。`navigate` 超时后不再直接失败：先用
  `list_tabs` 复用当前 session 标签，否则从 `list_browser_tabs` 里按
  `group_title`、目标 URL、同 host 且属于 `omnihub:` 分组的顺序恢复并
  `attach_tab`；恢复失败才返回原始超时。
- 新平台（均为 `level: optional`，`capabilities: [browser]`；daemon 来源
  用 `when: adapter:daemon` 保护，daemon 缺失时平台在 `doctor` 中为
  `degraded` 而不是 `error`）：
  - `twitter` (150)：X 搜索页 `f=live`，提取 `article`、
    `[data-testid="tweetText"]`、`User-Name`、`time[datetime]`；推文详情读
    第一条 `article`。Exa `site:x.com` 作为搜索兜底。
  - `xueqiu` (160)：`/k?q=` 搜索页提取 `.timeline__item`、标题/正文/作者/
    时间；状态页读取 `h1` 与 `.article__bd__detail` / `.status-content`。
    雪球页面不触发 load，单次导航固定约 30s，仍在 60s 来源预算内。
  - `xiaohongshu` (170)：`search_result` 页提取 `section.note-item`、
    `data-note-id`、`a.title`、`a.author`；详情读 `#detail-title`、
    `#detail-desc` / `.note-content`。读链接必须带搜索结果的 `xsec_token`，
    因此该平台只声明 `check.search`。
  - `xiaoyuzhou` (180)：站点没有可用的内容搜索路由，搜索走 Exa
    `site:xiaoyuzhoufm.com`；读取为 Jina → daemon → Exa。`transcribe` 从单集
    页面的 `__NEXT_DATA__` 提取公开音频地址，拒绝付费/私密单集，经 ffmpeg
    压缩为 16kHz 单声道并按 10 分钟切片后调用 Groq 或 OpenAI 的 Whisper
    兼容接口；上传前检查 25MB/切片数/总字节上限，密钥只从 `ctx.secret`
    读取。`--polish` 使用 Groq Llama 补中文标点，失败时回退原始转写。
  - `linkedin` (190)：在已登录页面内调用 public guest API
    `/jobs-guest/jobs/api/seeMoreJobPostings/search` 与
    `/jobs-guest/jobs/api/jobPosting/<id>`，用正则解析 HTML（LinkedIn 的
    Trusted Types 阻止 `DOMParser`/`innerHTML`）。HTTP 非 2xx →
    `{blocked:true}`，404 → `{not_found:true}`。
- facebook、instagram、boss 不在此批次（按当前范围明确不迁移）。
- **验收结果**：`python -m pytest` 278 项通过；新增 18 项 daemon/browse
  单测与 8 项平台契约测试；真实 `check` 21 项全部 `ok`（twitter / xueqiu /
  xiaohongshu / linkedin 为 `kimi-browser`，xiaoyuzhou 为 `exa` / `jina`），
  耗时约 2 分钟，其中雪球两次导航各约 30s。

**M5 浏览器标签页清理（2026-10-25）**

- `read` / `browse` 每次调用生成独立 session（`omnihub-<platform>-<随机后缀>`），
  `finally` 中调用 `close_session`，成功、业务错误、超时都会关闭本次查询的
  全部标签页。独立 session 让并发的 `search --enrich` 读取不会互相关闭对方
  的标签。
- 清理是 best effort：`close_session` 失败被吞掉，不能覆盖动作本身的错误。
  清理使用独立的 5s 超时，不复用动作可能很长的超时。
- 超时恢复只接管 `omnihub:` 分组内的标签（`tagged` / `same_page_owned` /
  `same_host_owned`）。此前 `same_page` 可能匹配 URL 相同的用户标签；自动
  关闭后这会误关用户页面，因此收紧为仅限自己的分组。
- **验收结果**：`python -m pytest` 333 项通过；真实 `check --platform
  linkedin --action search` 后 `list_browser_tabs` 中 `omnihub:` 标签为 0。

**M5 工具型平台补充（2026-10-25）**

- `deepwiki` (200)：builtin hook 直接 POST 公开 MCP 端点
  `https://mcp.deepwiki.com/mcp`，调用 `read_wiki_contents`，兼容 JSON 与
  SSE（`data:` 行）响应。目标归一支持 `owner/repo`、`github.com` 仓库 URL
  与 `deepwiki.com` URL；未索引仓库映射 `NOT_FOUND` 并提示先索引。MCP 没有
  搜索工具，因此只声明 `read`，也不需要 Node 或凭据。
- `notebooklm` (210)：builtin hook 调用本机 `notebooklm` CLI。
  `search` 用 `notebooklm list --json` 拉全量后按标题/id 本地过滤（CLI 没有
  服务端过滤）；`read` 用 `notebooklm summary --json --topics`，先把
  notebook URL 归一为 id，返回摘要与建议问题。
- `notebooklm` 是可选工具：来源带 `when: tool:notebooklm`，缺失时平台在
  `doctor` 中为 `degraded`。`check` 对“所有来源均 SKIP”的检查记录为
  `skipped`（`ok: null`）而不是 `failed`，避免可选工具缺失被当成上游回归。
- **验收结果**：`python -m pytest` 325 项通过；`doctor` 14 个平台、0 error、
  1 degraded（缺 notebooklm CLI）；真实 `check` 23 项、0 failed、2 skipped
  （noop 无 check；notebooklm 跳过），其中 `deepwiki` 经 `deepwiki-mcp`
  返回 ok，耗时约 1.9s。

**M5 微信公众号（2026-10-25）**

- `wechat` (220)：搜索优先 Exa `site:mp.weixin.qq.com`，直接返回文章原文
  链接；Exa 不可用时回退到 Sogou 微信搜索页（`ul.news-list li` → `h3 a`、
  `.s-p a`、`.txt-info`、`.s2`），结果是 Sogou 跳转链接，只在执行搜索的
  浏览器 session 内可解析。
- `read` 只走 daemon `browse`：等待 `#js_content`，提取标题、公众号名、
  作者、发布时间、正文与 `data-src` 图片 URL（选择器与回退对齐
  `wechat-article-fetcher` 参考实现）。验证页（URL 含
  `wappoc_appmsgcaptcha` / `secitptpage` 或存在 `#js_verify`）→
  `PLATFORM_BLOCKED`；无正文且含“请在微信客户端打开”/“环境异常”→
  `PLATFORM_BLOCKED`；文章被删除、违规、迁移或停止访问 → `NOT_FOUND`。
  文章 URL 可能随时失效，因此 `check` 只声明 `search`。
- 微信对桌面/自动化 UA 返回“环境异常”。`browse` 新增可选 `user_agent`
  （对象，透传给 CDP `Emulation.setUserAgentOverride`）：先在一个固定
  轻量页 `https://example.com/` 上创建/复用标签并应用 UA，再以
  `newTab: false` 加载目标，避免桌面 UA 首跳超时。CDP 不可用时保留普通
  导航路径，并在 `meta.ua_override_failed` 标记。
- 导航超时恢复增加“导航前标签 ID 快照”：daemon 不返回 `groupTitle` 时，
  只接管导航后新出现且 URL/host 匹配的标签，仍不会碰用户原有标签。
- **验收结果**：`python -m pytest` 384 项通过；`doctor` 15 个平台、0 error、
  1 degraded；真实 `check` 24 项、1 failed（本机 Reddit 浏览器未登录，
  `NEED_LOGIN`，环境问题）、2 skipped，`wechat search` 经 Exa 约 0.8s。
  真实文章读取（移动 UA）返回标题、公众号名、发布时间和约 8100 字正文，
  端到端约 2.3s（此前桌面 UA 首跳要约 32s）。

**M5 知乎平台（2026-10-26）**

- `zhihu` (230, optional, browser)：搜索与读取都只走 daemon `browse`，没有
  HTTP 兜底；daemon 不可用时平台为 `degraded`，不影响 `doctor` 整体结果。
- 搜索：`/search?type=content&q=` 等待 `.SearchResult-Card`，从
  `.ContentItem-title a` 提取问题/回答链接，也接受
  `zhuanlan.zhihu.com/p/<id>` 专栏链接；正文取 `.RichText`，时间取
  `.SearchItem-time`，作者从摘要前缀 `作者：` 提取。查询词只从页面 URL
  读取，脚本不做字符串插值。
- 读取：`zhuanlan.zhihu.com/p/<id>` 读 `.Post-Title` + `.Post-RichText`；
  问题页读 `.QuestionHeader-title` 和前三个 `.AnswerItem`；回答页按 URL 中的
  answer id 匹配 `.AnswerItem[name=<id>]`，只返回指定回答。正文上限 60000
  字符，超出时标记 `truncated: true` / `truncated_reason: max_chars`。
- 读取来源顺序：配置 `JINA_API_KEY` 时优先 `http` Jina Reader（priority 5，
  `https://r.jina.ai/<target>`，`Authorization: Bearer ${secret:JINA_API_KEY}`）；
  未配置时该来源 SKIP，直接走 daemon `browse`（priority 10）。Jina 返回空正文
  或反爬页时按 `UPSTREAM_BROKEN` 回退浏览器。
- 登录/风控标记：`/signin` 或 `.SignFlowModal` → `NEED_LOGIN`；验证码/风控
  文案 → `PLATFORM_BLOCKED`；无正文 → `NOT_FOUND`。
- **验收结果**：`python -m pytest` 451 项通过；`doctor` 16 个平台、0 error、
  1 degraded（notebooklm）；真实 `check --platform zhihu` 2 项全部 `ok`
  （search 约 4.3s、read 约 5.8s）；真实读取问题页返回前三个回答、指定回答
  页只返回目标回答、专栏文章返回完整正文。本机未配置 `JINA_API_KEY`，因此
  Jina 优先路径由单测覆盖（来源门控、URL 与 `Authorization` 头、失败回退）。

**M5 Hacker News 平台（2026-12-04）**

- `hackernews` (260, `capabilities: [http]`)：Hacker News 官方只有 Firebase
  API，评论需要逐条请求；公开的 Algolia HN 镜像一次请求即可返回整棵嵌套
  评论树，因此 `search` 与 `read` 都走它（`https://hn.algolia.com/api/v1`），
  不需要 Key、登录或浏览器。
- `search`：`/search` 或 `/search_by_date`，`attributesToRetrieve` 只取标题、
  链接、作者、时间、points、评论数和正文，避免 Algolia 把每条故事的
  `children` 全量返回。`sort=relevance|date`，`tags` 限定
  `story` / `ask_hn` / `show_hn` / `poll` / `job`。item 的 `url` 是 HN 讨论
  链接（便于下一次 `read` 直接拿到评论），原文链接放在 `raw.article_url`。
- `read`：接受 HN item URL/id、原文 URL、故事标题，或
  `https://news.ycombinator.com/`（返回首页列表）。URL/标题先经 Algolia
  搜索解析成 story id（URL 按去掉 scheme/`www.`/尾斜杠后的 host+path 匹配）；
  `/items/<id>` 返回整棵树后，脚本把 HN 的 HTML 子集（`<p>`、`<a>`、
  `<pre><code>`、实体）转成文本，按 `comments`（默认 50，0 关闭）与
  `max_depth`（0 为整棵树）渲染缩进评论；被删除但仍有回复的节点保留
  `[deleted]` 占位。
- 链接文章正文为 best effort：先用 `https://r.jina.ai/<article>`，Jina 被
  403/风控拦截时回退到直连 HTTP + HTML 转文本，并截断到 `article_chars`；
  `raw.article_source` 记录 `jina` / `direct`，两者都失败只写入
  `raw.article_error`，评论与故事正文仍正常返回。`include_article=false`
  可完全跳过这次额外请求，`check` 即使用该参数。
- `read` 的 `target` 不做 `format: url` 校验，因为标题不是 URL；原文 URL 通常
  会先被 URL 路由分给 `web`，需要 HN 讨论时显式 `--platform hackernews`。
- **验收结果**：新增 `tests/test_hackernews_platform.py` 26 项离线用例（搜索
  映射、排序/标签、Ask HN 正文、评论层级/上限/删除占位、HTML 转换、Jina
  正文与直连回退/失败降级、原文 URL/标题解析、首页列表、manifest 与 builtin
  适配器接线）；真实读取 HN 首页与故事（含 1227 条评论的线程只渲染前 N 条、
  正文经直连回退成功）；全量 `python -m pytest` 561 passed / 2 failed，两个失败仍是未跟踪的
  `omnihub/platforms/weread/`（没有 `platform.yaml`）导致的既有全目录断言，
  与 0.3.0 记录一致。

### M5 — 加固与发布

**交付物**

- 每个平台的 fixture 解析测试
- 适配器单测（本地 fake binary / fake HTTP server）
- `omnihub check` live 回归
- 文档、迁移指南、发布验收

**验收**

- 无网络环境下测试全绿。
- live check 覆盖 `search/read` 主路径。
- 回归对比旧版：结果字段、错误码、退出码一致。

---

## 14. 测试策略

| 层级 | 内容 |
|---|---|
| Schema | 每个 `platform.yaml` / `tool.yaml` / `routing.yaml` 通过 JSON Schema |
| 平台契约 | 目录存在、三项能力可解析、actions/params 合法、依赖可满足 |
| 解析器 | fixture 输入 → 期望 Item；每个来源至少一个样本 |
| 适配器 | fake 命令 / 本地 HTTP server；超时、非零退出、超大输出、YAML 错误 |
| 浏览器复合动作 | fake daemon：选择器轮询、JSON 解码、登录/风控/未找到标记、导航超时后的标签恢复、未信任平台拒绝 |
| 路由 | 显式平台、intent、优先级、禁用平台、聚合去重 |
| 限流 | 注入时钟/路径；冷却合并、来源隔离、平台回退、pacing、active/clear、损坏文件与权限 |
| 删除 | 删除平台目录后 registry 仍可加载 |
| live | 显式开启；`omnihub check --platform <id>`（`--dry-run` 离线列出计划） |

测试隔离沿用现有做法：临时 HOME、禁用真实网络与 OpenCLI 调用。

---

## 15. 风险与缓解

| 风险 | 缓解 |
|---|---|
| YAML 过度抽象，复杂平台写不出来 | 声明式优先 + 平台目录内 Python 扩展 |
| 解析器随站点改版失效 | fixture 测试 + live check + 失败降级 |
| 各平台重复实现工具调用 | 共享 adapters；平台只声明 `adapter/tool/args` |
| 有状态工具（kimi/opencli）与一次性模型不匹配 | `daemon` 适配器支持 session/cursor；核心管道保持无状态 |
| 子进程输出无上限 | 给 `run_cmd` 增加 `max_output_bytes` |
| 插件执行任意代码 | 纯清单默认安全；代码插件显式 `--trust-plugin` + 能力声明 |
| 聚合模式放大限流/反爬 | 默认 `first_success`；聚合限制 top K 与并发 |
| 迁移期间两套模型并存 | `LegacyChannelAdapter` + 平台级开关，逐个切换 |

---

## 16. 待确认事项

1. 落地仓库最终名称：`services/omnihub/` 还是其他。
2. 是否直接复制 Agent-Reach 代码作为起点（保留 MIT 声明），还是 clean-room 只借鉴架构。
3. 第三方插件是否允许发布为 pip 包（entry points），首版是否只支持本地目录。
4. 平台包是否需要独立版本号（`platform.yaml: version`）。
5. `web` 是否作为不可删除的核心兜底。

---

## 17. 当前代码映射（迁移参考）

| 现有位置 | 迁移后 |
|---|---|
| `channels/<platform>.py` | `platforms/<id>/platform.yaml` + 可选 py |
| `channels/base.py:30-49` `Action.backends` | `platform.yaml` 的 `sources[].priority` |
| `channels/__init__.py:24-39` 静态列表 | `core/registry.py` 目录扫描 |
| `runtime/dispatch.py:200` `run_action` | `core/pipeline.py` + `core/router.py` |
| `runtime/tools.py:52-68` `TOOLS` | `omnihub/tools/*.yaml` + `adapters/*` |
| `runtime/manage.py:954` `CONFIG_KEYS` | `core/config.py` 分层配置 |
| `runtime/public_web.py:56-64` | `platforms/web/` 的公共来源 + 平台 `public_web.scopes` |
| `backends/opencli.py:59` | `adapters/opencli.py` |
| `channels/_opencli_site.py:11` | 平台 manifest 的 `adapter: opencli` 声明 |
| `runtime/run.py:30` `run_cmd` | `adapters/cli.py` + `policy.py` 输出上限 |
| `runtime/run.py:111` `http_request` | `adapters/http.py` |
| `runtime/result.py:85,116` | `core/result.py`（原样保留） |
| `config.py:155` 扁平配置 | `core/config.py` 分层配置 |
| `~/.claude/skills/kimi-webbridge/SKILL.md` | `adapters/daemon.py` |

---

## 18. 下一步

M0–M4 已全部落地；M5 的 `check` live 回归、统一限流/冷却、冷却可见性与
重置、适配器边界测试、迁移指南与发布验收也已完成。剩余：

- 登录/浏览器依赖平台中的 twitter、xueqiu、xiaohongshu、xiaoyuzhou、
  linkedin、zhihu 已通过 daemon `browse` 迁移（批次三/补充），wechat 的文章
  读取也走同一路径（搜索优先 Exa）；facebook、instagram、boss 明确不迁移。
  来源确认结论保留在 `docs/migration.md` 第 5 节。
- 已声明但未实现的 `mcp` / `browser` 适配器。当前浏览器能力由 `daemon`
  的 `browse` 复合动作提供，不需要单独的 `browser` 适配器。

---

## 19. 对话平台扩展（`chatgpt` / `deepseek` / `gemini` / `glm`）

在只读平台之外，新增四个**对话平台**，每个模型一个独立目录。DOM 注入/
提取策略参考本机 `multi-agent-consultation` skill 的经验（ProseMirror paste、
React textarea native setter、rich-textarea 双轨），但不复用它的 debate
编排、预算、working set 或状态机：OmniHub 只提供“发一条、取一条”的平台能力。

```
platforms/chatgpt/platform.yaml
platforms/deepseek/platform.yaml
platforms/gemini/platform.yaml
platforms/glm/platform.yaml
```

它们只声明 `chat` 动作，不参与 `search` / `read` 的默认路由。设计约束：

| 约束 | 实现 |
|---|---|
| 平台即删除边界 | 选择器、默认新对话 URL、会话 URL 正则、诊断文本全部在各自的 `platform.yaml` |
| 不含多模型编排 | 每次调用只发一条 prompt、取一条回答；对比/debate 由 Agent 或上层决定 |
| 新建与复用 | 默认用平台的新对话 URL；复用传 `--conversation URL` 或用 `--session NAME` 保存的 URL |
| 状态最小化 | `~/.omnihub/state/chat_sessions.json`（0600、原子写、跨进程锁）只存平台 id、会话 URL/id、轮次、时间戳 |
| 不替用户登录 | 登录墙映射为 `NEED_LOGIN`；不做凭据输入 |
| 写操作可审计 | 只有显式 `chat` 命令会发送消息；`search` / `read` 不会触发 |
| 浏览器复用 | 复用 daemon 的 `navigate` / `evaluate` / `close_session`，仍走 loopback 与可信平台检查 |
| 流式完成判定 | 轮询最后一条 assistant 消息，文本稳定 `stable_seconds` 后结束；可选 busy 选择器（停止生成按钮） |
| 部分结果 | 超时但已出现文本时返回 `truncated: true`，而不是丢弃可用回答 |

GLM 的当前页面是智谱 AgentMore 构建：默认入口
`https://chatglm.cn/miniapp/home?lang=zh` 会客户端跳到 `https://chatglm.cn/?lang=zh`，
编辑器为 `.chat-textarea textarea`，发送按钮为 `button.send-button`，生成中
标记为 `button.send-button--stop`，回答取 `[data-message-role="assistant"]
.markdown-body`，会话路由为 `/chat/general/<chat_id>` 或
`/chat/<claw_id>/<chat_id>`。

`daemon` 适配器新增 `chat` 复合动作（`adapters/daemon.py`）：导航 → 等待编辑器
→ 记录回答基线 → 注入（ProseMirror paste / 原生 textarea setter /
rich-textarea 双轨）→ 提交（发送按钮或 Enter）→ 轮询 → 捕获会话 URL。
与 `browse` 一样，它只对内置或显式信任的平台执行，并在结束时关闭本次标签页。

解析层新增 `daemon_chat`，把回答映射为统一 item：`url` 是会话地址，
`text` 是最新回答，`raw` 保留 `conversation_id` / `stable` / `truncated` 等
流式元数据。CLI 新增 `chat` 命令与 `--session` / `--new` / `--conversation` /
`--prompt-file` / `--list` / `--forget`；`--text` 打印完整回答。
