# 开发指南

面向维护者与插件作者。用户安装与使用见 [README](../README.md)。

## 从源码运行

需要 Python 3.10 或更高版本。

```bash
git clone https://github.com/wenxueliu/omnihub.git
cd omnihub
pip install -e ".[dev]"        # 可编辑安装 + pytest
python -m pytest -q            # 跑测试
```

源码安装与 PyPI 安装的差别：

| | PyPI `pip install omnihub` | 源码 `pip install -e .` |
|---|---|---|
| 版本 | 已发布 tag（当前 0.4.0） | 当前工作区 |
| 平台数 | 23 | 23 |
| 命令 | `omnihub`、`xiaohongshu-cli` | 同上 |
| 适用 | 日常使用 | 改动代码、开发新平台 |

两种方式都支持 `python -m omnihub.cli ...`，在没装 console script 时可用。

## 目录结构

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
    result.py            # Item / envelope / error codes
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
  platforms/<id>/        # 每个平台一个目录，见下
  utils/                 # URL、文本脱敏、子进程环境
dsh/                     # DeepSeek Harness 组合包（见下）
tests/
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

## 第三方插件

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

## 限流与冷却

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
账本跳过（没有真正发起调用）的项标为 `cooling`，不计入失败；网络返回的 429
仍记为失败。

平台可在来源上声明 `min_interval`（秒），用于连续调用同一来源时的最小
间隔；核心把它限制在 10s 以内，超出的部分只会等待，不会报错：

```yaml
sources:
  - adapter: http
    name: exa
    min_interval: 1.5
```

## 小红书 CLI

除平台化的 `search` / `read` 外，还有一个可独立使用的命令行工具。它在
用户已登录的真实浏览器里执行搜索、捕获笔记的 `xsec_token`、再读取正文，
并提供作者主页兜底与 token 缓存：

```bash
# PyPI 安装后直接可用；未装 console script 时用 python -m
xiaohongshu-cli login-status
xiaohongshu-cli search "西安 红叶" --limit 5
xiaohongshu-cli read 6addcd87000000002c00cb5a
xiaohongshu-cli read <note-id> --author-url "<作者主页 URL>"
```

输出统一为 `{"ok": true, "data": ...}`，错误时为
`{"ok": false, "error": {"code", "message"}}` 并以非零码退出。token 缓存在
`$XDG_CACHE_HOME/xiaohongshu-cli/notes.json`（0600，不保存查询词）。完整参数与
错误码见 [`references/xiaohongshu-cli.md`](../omnihub/platforms/xiaohongshu/references/xiaohongshu-cli.md)。

## DeepSeek Harness 组合包（`dsh/`）

`dsh/` 是一个 DSH 组合包，两行可分别启用：

| 行 | 内容 |
|---|---|
| `omnihub-tools` | `omnihub_search`、`omnihub_read`、`omnihub_doctor`、`omnihub_platforms` |
| `omnihub-skill` | 注册两个运行时技能：手写的 `SKILL.md`（选调用、读结果、错误恢复的决策规则）与生成的 `SKILL-platforms.md`（平台全表） |

### 与 CLI 的契约

工具只依赖 CLI 已经保证的东西，不 import Python 代码：

- **argv 而不是 shell**：子进程按数组传参，用户文本永远不进引号层。
- **envelope 原样读**：`ok:false` 时把 `error.code` 透传给模型；只有参数性质的
  `BAD_INPUT` 转成参数错误，manifest 损坏等宿主侧问题仍按普通失败报告。
- **`ok:false` 不等于失败**：`doctor` 在存在 `error` 级平台时返回 `ok:false`
  且 `error:null`，报告本身就是结果。
- **有界输出**：`raw` 一律丢弃，`text` 按预算截断并显式标注。实测
  `search --limit 5` 的原始 JSON 约 16 KB，工具结果约 4.6 KB。
- **超时与取消分开归类**：工具自身的 deadline 归为 `TIMEOUT`，调用方取消
  透传框架的 abort reason。

工具清单、参数边界与全部配置项见 [`dsh/README.md`](../dsh/README.md)。

### 两份技能文档

`dsh/SKILL.md` 是**手写**的运行内核：选哪个调用、怎么读 `channel` / `attempts`
/ `note` / `enrich_errors`、每个错误码怎么恢复。刻意保持小，模型一旦用
OmniHub 就会加载它。

`dsh/SKILL-platforms.md` 是 `omnihub skill` 从 registry 生成的平台全表（参数、
来源顺序、adapter、登录要求），注册为单独的技能 `omnihub-platforms`，只在
需要非默认参数或比较来源时才加载。平台增删后重跑：

```bash
cd dsh && npm run skill      # 等价于 omnihub skill --output SKILL-platforms.md
```

CI 里可用 `npm run skill && git diff --exit-code -- SKILL-platforms.md` 检查
生成物是否与 registry 漂移。

### 测试

```bash
cd dsh && npm test           # node:test，纯函数，不依赖 DSH，不联网
```

## 测试与发布

```bash
python -m pytest -q                     # 全量测试
python -m omnihub.cli check --dry-run   # 列出平台自声明的 live 回归计划
python -m omnihub.cli check             # 真正联网跑一遍（慢）
```

发布前请确认：

- `pyproject.toml` 与 `omnihub/__init__.py` 的版本号一致
- `docs/release.md` 补上本次变更
- `omnihub skill --output dsh/SKILL-platforms.md` 重新生成并提交

发布记录与已知限制见 [`release.md`](release.md)。

## 扩展阅读

| 文档 | 内容 |
|---|---|
| [`platforms.md`](platforms.md) | 每个平台的来源顺序、专用参数、错误映射 |
| [`implementation.md`](implementation.md) | 设计契约、路由算法、迁移计划 |
| [`migration.md`](migration.md) | 从旧 channel 迁移 |
| [`release.md`](release.md) | 发布记录与已知限制 |
