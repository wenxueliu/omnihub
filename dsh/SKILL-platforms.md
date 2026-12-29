# OmniHub

Platform-centric internet access for agents. Every platform is a delete-able directory; the commands below are the whole interface.

## Commands

```bash
python -m omnihub.cli platforms --text
python -m omnihub.cli doctor --text
python -m omnihub.cli explain --platform web --action search
python -m omnihub.cli search "query" --limit 5
python -m omnihub.cli search "query" --enrich 2 --platform web
python -m omnihub.cli read https://example.com/page --text
```

JSON is the default output (unified envelope: `ok`, `channel`, `action`, `backend`, `items`, `meta`, `error`). Use `--text` for humans. `search --enrich N` reads the first N short results and reports failures in `meta.enrich_errors`.

## Chat

`chat` sends one prompt to a model's browser session and returns the answer. Every call starts a new conversation unless you continue the printed conversation URL or a named `--session`.

```bash
python -m omnihub.cli chat "prompt" --platform chatgpt --text
python -m omnihub.cli chat "follow-up" --platform chatgpt --conversation "https://chatgpt.com/c/..." --text
python -m omnihub.cli chat "prompt" --platform chatgpt --session design-review --text
python -m omnihub.cli chat "restart" --platform chatgpt --session design-review --new --text
python -m omnihub.cli chat --list
python -m omnihub.cli chat --forget design-review
```

The answer item's `url` is the conversation URL; `meta.chat.session_error` explains why a session was not saved.

## Platforms

Lower priority numbers are tried first; `--platform` narrows to one platform and URLs are routed by their declared domains.

| platform | priority | actions | domains | description |
|---|---|---|---|---|
| web | 10 | read, search | - | Public-web fallback — Exa, Bing and Google search, Jina Reader and Exa page fetch. |
| github | 100 | read, search | github.com, api.github.com, raw.githubusercontent.com | GitHub repository search and repository / issue / pull-request reads. |
| bilibili | 110 | read, search | bilibili.com, www.bilibili.com, m.bilibili.com, b23.tv | Bilibili video search through the public API and subtitle reads through the user's logged-in browser. |
| v2ex | 120 | read, search | v2ex.com, www.v2ex.com, sov2ex.com, www.sov2ex.com | V2EX topic search (SOV2EX) and topic reads with replies. |
| reddit | 130 | read, search | reddit.com, www.reddit.com, old.reddit.com, redd.it | Reddit post search and public thread reads through Exa and the browser. |
| youtube | 140 | read, search | youtube.com, www.youtube.com, m.youtube.com, youtu.be | YouTube video search and transcript-style page reads. |
| twitter | 150 | read, search | x.com, www.x.com, twitter.com, www.twitter.com, mobile.twitter.com | Twitter/X search, tweet threads, and the home For You feed through the user's logged-in browser. |
| xueqiu | 160 | read, search | xueqiu.com, www.xueqiu.com | Xueqiu stock discussion search and status reads through the logged-in browser. |
| xiaohongshu | 170 | read, search | xiaohongshu.com, www.xiaohongshu.com, xhslink.com, www.xhslink.com | Xiaohongshu note search and reads through the logged-in browser. |
| xiaoyuzhou | 180 | read, search, transcribe | xiaoyuzhoufm.com, www.xiaoyuzhoufm.com | Xiaoyuzhou podcast episode search, page reads, and Whisper transcription. |
| linkedin | 190 | read, search | linkedin.com, www.linkedin.com | LinkedIn job search and job posting reads through the public guest API in the browser. |
| deepwiki | 200 | read | deepwiki.com, www.deepwiki.com | DeepWiki repository documentation reads through the public MCP endpoint. |
| notebooklm | 210 | read, search | - | Google NotebookLM notebook discovery and summaries through the local notebooklm CLI. |
| wechat | 220 | read, search | mp.weixin.qq.com, weixin.sogou.com | WeChat Official Account article search through Exa and Sogou, and article reads through direct HTTP with the logged-in browser as fallback. |
| zhihu | 230 | read, search | zhihu.com, www.zhihu.com, zhuanlan.zhihu.com | Zhihu question/answer search and reads through the logged-in browser. |
| rss | 240 | read | - | RSS 2.0, Atom and RDF (RSS 1.0) feed reads, normalized to items. |
| arxiv | 250 | download, read, search | arxiv.org, www.arxiv.org, export.arxiv.org | arXiv paper search, metadata/abstract reads, and PDF or LaTeX source downloads. |
| hackernews | 260 | read, search | news.ycombinator.com, hn.algolia.com | Hacker News story search, front-page listing, and reads with linked article text and nested comments. |
| chatgpt | 300 | chat | chatgpt.com, chat.openai.com | ChatGPT chat through the user's logged-in browser (new or continued conversations). |
| deepseek | 310 | chat | chat.deepseek.com | DeepSeek chat through the user's logged-in browser (new or continued conversations). |
| gemini | 320 | chat | gemini.google.com | Google Gemini chat through the user's logged-in browser (new or continued conversations). |
| glm | 330 | chat | chatglm.cn, www.chatglm.cn | Zhipu GLM / ChatGLM chat through the user's logged-in browser (new or continued conversations). |
| noop | 999 | read, search | example.com | Minimal built-in platform used by M0 contract tests. |

## Platform details

### web

Public-web fallback — Exa, Bing and Google search, Jina Reader and Exa page fetch.

- priority: 10
- level: default
- origin: builtin
- capabilities: http, browser

**read**

Parameters:
    - `target`: str (required) — Public page URL.

Sources (tried in priority order):
    - `jina` (adapter `http`, parse `jina`), priority 10
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `daemon_page`), priority 20
    - `exa` (adapter `http`, parse `exa_read`), priority 30

**search**

Parameters:
    - `query`: str (required) — What to search for.
    - `limit`: int (default: `5`) — Maximum number of results.
    - `engine`: str (default: `auto`) — Search backend. `auto` tries Exa, then Bing, then Google (the browser-backed source) until one returns results.

Sources (tried in priority order):
    - `exa` (adapter `http`, when `param:engine=auto|exa`, parse `exa_search`), priority 10
    - `bing` (adapter `http`, when `param:engine=auto|bing`, parse `bing_search`), priority 20
    - `google` (adapter `daemon`, when `param:engine=auto|google,adapter:daemon`, parse `json_items`), priority 30

### github

GitHub repository search and repository / issue / pull-request reads.

- priority: 100
- level: default
- origin: builtin
- domains: github.com, api.github.com, raw.githubusercontent.com
- capabilities: http

**read**

Parameters:
    - `target`: str (required) — GitHub URL or owner/repo, optionally with /issues/<n> or /pull/<n>.

Sources (tried in priority order):
    - `github-api` (adapter `builtin`, parse `json_items`), priority 10

**search**

Parameters:
    - `query`: str (required) — Repository search query; GitHub qualifiers are allowed.
    - `limit`: int (default: `5`) — Maximum number of repositories.

Sources (tried in priority order):
    - `github-gh-token` (adapter `http`, when `secret:GH_TOKEN`, parse `github_repos`), priority 10
    - `github-token` (adapter `http`, when `secret:GITHUB_TOKEN`, parse `github_repos`), priority 11
    - `github-api` (adapter `http`, parse `github_repos`), priority 20

### bilibili

Bilibili video search through the public API and subtitle reads through the user's logged-in browser.

- priority: 110
- level: default
- origin: builtin
- domains: bilibili.com, www.bilibili.com, m.bilibili.com, b23.tv
- capabilities: http, browser

**read**

Parameters:
    - `target`: str (required) — Bilibili video URL (b23.tv short links are accepted).

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `subtitles`), priority 10

**search**

Parameters:
    - `query`: str (required) — Keywords to search Bilibili videos for.
    - `limit`: int (default: `5`) — Maximum number of results.

Sources (tried in priority order):
    - `bilibili-api` (adapter `builtin`), priority 5
    - `exa` (adapter `http`, parse `exa_search`), priority 10

### v2ex

V2EX topic search (SOV2EX) and topic reads with replies.

- priority: 120
- level: default
- origin: builtin
- domains: v2ex.com, www.v2ex.com, sov2ex.com, www.sov2ex.com
- capabilities: http

**read**

Parameters:
    - `target`: str (required) — V2EX topic URL or numeric topic id.

Sources (tried in priority order):
    - `v2ex-api` (adapter `builtin`, parse `json_items`), priority 10

**search**

Parameters:
    - `query`: str (required) — Keywords to search V2EX topics for.
    - `limit`: int (default: `5`) — Maximum number of topics.

Sources (tried in priority order):
    - `sov2ex` (adapter `http`, parse `v2ex_search`), priority 10
    - `exa` (adapter `http`, parse `exa_search`), priority 20

### reddit

Reddit post search and public thread reads through Exa and the browser.

- priority: 130
- level: default
- origin: builtin
- domains: reddit.com, www.reddit.com, old.reddit.com, redd.it
- capabilities: http, browser

**read**

Parameters:
    - `target`: str (required) — Reddit post URL (redd.it short links are accepted).

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `daemon_page`), priority 10
    - `exa` (adapter `http`, parse `exa_read`), priority 20

**search**

Parameters:
    - `query`: str (required) — Keywords to search Reddit posts for.
    - `limit`: int (default: `5`) — Maximum number of results.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `json_items`), priority 10
    - `exa` (adapter `http`, parse `exa_search`), priority 20

### youtube

YouTube video search and transcript-style page reads.

- priority: 140
- level: default
- origin: builtin
- domains: youtube.com, www.youtube.com, m.youtube.com, youtu.be

**read**

Parameters:
    - `target`: str (required) — YouTube watch URL (youtu.be short links are accepted).

Sources (tried in priority order):
    - `exa` (adapter `http`, parse `exa_read`), priority 10
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `daemon_page`), priority 20

**search**

Parameters:
    - `query`: str (required) — Keywords to search YouTube videos for.
    - `limit`: int (default: `5`) — Maximum number of results.

Sources (tried in priority order):
    - `exa` (adapter `http`, parse `exa_search`), priority 10

### twitter

Twitter/X search, tweet threads, and the home For You feed through the user's logged-in browser.

- priority: 150
- level: optional
- origin: builtin
- domains: x.com, www.x.com, twitter.com, www.twitter.com, mobile.twitter.com
- capabilities: browser

**read**

Parameters:
    - `target`: str (required) — Tweet URL on x.com or twitter.com, or https://x.com/home for the For You feed.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `json_items:entries -> daemon_page`), priority 10

**search**

Parameters:
    - `query`: str (required) — Keywords to search X for.
    - `limit`: int (default: `5`) — Maximum number of tweets.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `json_items`), priority 10
    - `exa` (adapter `http`, parse `exa_search`), priority 20

### xueqiu

Xueqiu stock discussion search and status reads through the logged-in browser.

- priority: 160
- level: optional
- origin: builtin
- domains: xueqiu.com, www.xueqiu.com
- capabilities: browser

**read**

Parameters:
    - `target`: str (required) — Xueqiu status URL.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `daemon_page`), priority 10

**search**

Parameters:
    - `query`: str (required) — Keywords to search Xueqiu for.
    - `limit`: int (default: `5`) — Maximum number of timeline items.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `json_items`), priority 10

### xiaohongshu

Xiaohongshu note search and reads through the logged-in browser.

- priority: 170
- level: optional
- origin: builtin
- domains: xiaohongshu.com, www.xiaohongshu.com, xhslink.com, www.xhslink.com
- capabilities: browser

**read**

Parameters:
    - `target`: str (required) — Note URL, including the xsec_token query parameter.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `daemon_page`), priority 10

**search**

Parameters:
    - `query`: str (required) — Keywords to search Xiaohongshu notes for.
    - `limit`: int (default: `5`) — Maximum number of notes.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `json_items`), priority 10

### xiaoyuzhou

Xiaoyuzhou podcast episode search, page reads, and Whisper transcription.

- priority: 180
- level: optional
- origin: builtin
- domains: xiaoyuzhoufm.com, www.xiaoyuzhoufm.com
- capabilities: http, exec

**read**

Parameters:
    - `target`: str (required) — Episode URL on xiaoyuzhoufm.com.

Sources (tried in priority order):
    - `jina` (adapter `http`, parse `jina`), priority 10
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `daemon_page`), priority 20
    - `exa` (adapter `http`, parse `exa_read`), priority 30

**search**

Parameters:
    - `query`: str (required) — Keywords to search Xiaoyuzhou episodes for.
    - `limit`: int (default: `5`) — Maximum number of episodes.

Sources (tried in priority order):
    - `exa` (adapter `http`, parse `exa_search`), priority 10

**transcribe**

Parameters:
    - `target`: str (required) — Episode URL on xiaoyuzhoufm.com, or a direct public audio URL.
    - `provider`: str (default: `auto`) — Whisper-compatible API; auto uses the first configured key.
    - `model`: str — Override the provider's default Whisper model.
    - `language`: str (default: `zh`) — Spoken language hint passed to Whisper.
    - `polish`: bool (default: `False`) — Ask Groq Llama to add Chinese punctuation and paragraphs.

Sources (tried in priority order):
    - `whisper` (adapter `builtin`), priority 10

### linkedin

LinkedIn job search and job posting reads through the public guest API in the browser.

- priority: 190
- level: optional
- origin: builtin
- domains: linkedin.com, www.linkedin.com
- capabilities: browser

**read**

Parameters:
    - `target`: str (required) — LinkedIn job posting URL containing the numeric job id.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `daemon_page`), priority 10

**search**

Parameters:
    - `query`: str (required) — Job keywords.
    - `location`: str (default: ``) — Optional job location filter.
    - `limit`: int (default: `10`) — Maximum number of jobs.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `json_items`), priority 10

### deepwiki

DeepWiki repository documentation reads through the public MCP endpoint.

- priority: 200
- level: optional
- origin: builtin
- domains: deepwiki.com, www.deepwiki.com
- capabilities: http

**read**

Parameters:
    - `target`: str (required) — owner/repo, a github.com repository URL, or a deepwiki.com URL.

Sources (tried in priority order):
    - `deepwiki-mcp` (adapter `builtin`, parse `json_items`), priority 10

### notebooklm

Google NotebookLM notebook discovery and summaries through the local notebooklm CLI.

- priority: 210
- level: optional
- origin: builtin
- capabilities: exec

**read**

Parameters:
    - `target`: str (required) — Notebook id (full or unique partial), or a notebooklm.google.com notebook URL.

Sources (tried in priority order):
    - `notebooklm-cli` (adapter `builtin`, when `tool:notebooklm`, parse `json_items`), priority 10

**search**

Parameters:
    - `query`: str (required) — Text to match against notebook titles; empty returns every notebook.
    - `limit`: int (default: `5`) — Maximum number of notebooks.

Sources (tried in priority order):
    - `notebooklm-cli` (adapter `builtin`, when `tool:notebooklm`, parse `json_items`), priority 10

### wechat

WeChat Official Account article search through Exa and Sogou, and article reads through direct HTTP with the logged-in browser as fallback.

- priority: 220
- level: optional
- origin: builtin
- domains: mp.weixin.qq.com, weixin.sogou.com
- capabilities: http, browser

**read**

Parameters:
    - `target`: str (required) — WeChat article URL (mp.weixin.qq.com, or a Sogou result redirect).

Sources (tried in priority order):
    - `direct-http` (adapter `http`, parse `wechat_article`), priority 5
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `json_items`), priority 10

**search**

Parameters:
    - `query`: str (required) — Keywords to search WeChat Official Account articles for.
    - `limit`: int (default: `5`) — Maximum number of articles.

Sources (tried in priority order):
    - `exa` (adapter `http`, parse `exa_search`), priority 5
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `json_items`), priority 20

### zhihu

Zhihu question/answer search and reads through the logged-in browser.

- priority: 230
- level: optional
- origin: builtin
- domains: zhihu.com, www.zhihu.com, zhuanlan.zhihu.com
- capabilities: browser

**read**

Parameters:
    - `target`: str (required) — Zhihu question, answer, or zhuanlan article URL.

Sources (tried in priority order):
    - `jina` (adapter `http`, when `secret:JINA_API_KEY`, parse `jina`), priority 5
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `daemon_page`), priority 10

**search**

Parameters:
    - `query`: str (required) — Keywords to search Zhihu for.
    - `limit`: int (default: `5`) — Maximum number of results.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `json_items`), priority 10

### rss

RSS 2.0, Atom and RDF (RSS 1.0) feed reads, normalized to items.

- priority: 240
- level: default
- origin: builtin
- capabilities: http

**read**

Parameters:
    - `target`: str (required) — RSS, Atom or RDF feed URL.

Sources (tried in priority order):
    - `rss-feed` (adapter `builtin`, parse `json`), priority 10

### arxiv

arXiv paper search, metadata/abstract reads, and PDF or LaTeX source downloads.

- priority: 250
- level: default
- origin: builtin
- domains: arxiv.org, www.arxiv.org, export.arxiv.org
- capabilities: http

**download**

Parameters:
    - `target`: str (required) — arXiv id or arxiv.org URL of the paper to download.
    - `format`: str (default: `pdf`) — Download the PDF, the LaTeX source, or both.
    - `force`: bool (default: `False`) — Re-download even when the file already exists in the output directory.
    - `output_dir`: str — Directory for the files (defaults to $OMNIHUB_RAW_DIR/arxiv or ./_raw/arxiv).

Sources (tried in priority order):
    - `arxiv-api` (adapter `builtin`), priority 10

**read**

Parameters:
    - `target`: str (required) — arXiv id (1706.03762, arXiv:1706.03762v7) or an arxiv.org abs/pdf/html URL.

Sources (tried in priority order):
    - `arxiv-api` (adapter `builtin`), priority 10

**search**

Parameters:
    - `query`: str (required) — Keywords, a quoted phrase, or arXiv query syntax (all:/ti:/au:/cat: with AND, OR, ANDNOT).
    - `limit`: int (default: `10`) — Maximum number of papers (the API caps one call at 100).
    - `start`: int (default: `0`) — Result offset for pagination.
    - `categories`: str — Comma-separated arXiv categories such as cs.AI,cs.LG or hep-th.
    - `sort`: str (default: `relevance`) — Sort by relevance, submission date, or last update.
    - `order`: str (default: `descending`) — Sort direction.
    - `date_from`: str — Earliest submission date (YYYY-MM-DD or an ISO timestamp).
    - `date_to`: str — Latest submission date (YYYY-MM-DD or an ISO timestamp).

Sources (tried in priority order):
    - `arxiv-api` (adapter `builtin`), priority 10

### hackernews

Hacker News story search, front-page listing, and reads with linked article text and nested comments.

- priority: 260
- level: default
- origin: builtin
- domains: news.ycombinator.com, hn.algolia.com
- capabilities: http

**read**

Parameters:
    - `target`: str (required) — HN item URL/id, the linked article URL, a story title, or https://news.ycombinator.com/ for the current front page.
    - `comments`: int (default: `50`) — Maximum number of comments to render (0 disables comments).
    - `max_depth`: int (default: `0`) — Maximum reply depth (0 means the whole tree).
    - `include_article`: bool (default: `True`) — Fetch the linked article text through Jina Reader (best effort).
    - `article_chars`: int (default: `6000`) — Maximum characters of linked article text.
    - `limit`: int (default: `30`) — Number of stories when target is the Hacker News front page.

Sources (tried in priority order):
    - `hn-algolia` (adapter `builtin`), priority 10

**search**

Parameters:
    - `query`: str (required) — Keywords to search Hacker News stories for.
    - `limit`: int (default: `10`) — Maximum number of stories.
    - `sort`: str (default: `relevance`) — Sort by Algolia relevance or newest first.
    - `tags`: str (default: `story`) — Restrict results to one Hacker News story type.

Sources (tried in priority order):
    - `hn-algolia` (adapter `builtin`), priority 10

### chatgpt

ChatGPT chat through the user's logged-in browser (new or continued conversations).

- priority: 300
- level: optional
- origin: builtin
- domains: chatgpt.com, chat.openai.com
- capabilities: browser

**chat**

Parameters:
    - `prompt`: str (required) — Message to send to ChatGPT.
    - `url`: str (default: `https://chatgpt.com/`) — New-chat URL by default; pass a conversation URL to continue it.
    - `stable_seconds`: float (default: `8`) — Consider the answer finished after this long without new text.
    - `max_wait_seconds`: float (default: `180`) — How long to wait for an answer before timing out.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `daemon_chat`), priority 10

### deepseek

DeepSeek chat through the user's logged-in browser (new or continued conversations).

- priority: 310
- level: optional
- origin: builtin
- domains: chat.deepseek.com
- capabilities: browser

**chat**

Parameters:
    - `prompt`: str (required) — Message to send to DeepSeek.
    - `url`: str (default: `https://chat.deepseek.com/`) — New-chat URL by default; pass a conversation URL to continue it.
    - `stable_seconds`: float (default: `8`) — Consider the answer finished after this long without new text.
    - `max_wait_seconds`: float (default: `180`) — How long to wait for an answer before timing out.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `daemon_chat`), priority 10

### gemini

Google Gemini chat through the user's logged-in browser (new or continued conversations).

- priority: 320
- level: optional
- origin: builtin
- domains: gemini.google.com
- capabilities: browser

**chat**

Parameters:
    - `prompt`: str (required) — Message to send to Gemini.
    - `url`: str (default: `https://gemini.google.com/app`) — New-chat URL by default; pass a conversation URL to continue it.
    - `stable_seconds`: float (default: `8`) — Consider the answer finished after this long without new text.
    - `max_wait_seconds`: float (default: `180`) — How long to wait for an answer before timing out.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `daemon_chat`), priority 10

### glm

Zhipu GLM / ChatGLM chat through the user's logged-in browser (new or continued conversations).

- priority: 330
- level: optional
- origin: builtin
- domains: chatglm.cn, www.chatglm.cn
- capabilities: browser

**chat**

Parameters:
    - `prompt`: str (required) — Message to send to GLM / ChatGLM.
    - `url`: str (default: `https://chatglm.cn/miniapp/home?lang=zh`) — New-chat URL by default; pass a conversation URL to continue it.
    - `stable_seconds`: float (default: `8`) — Consider the answer finished after this long without new text.
    - `max_wait_seconds`: float (default: `180`) — How long to wait for an answer before timing out.

Sources (tried in priority order):
    - `kimi-browser` (adapter `daemon`, when `adapter:daemon`, parse `daemon_chat`), priority 10

### noop

Minimal built-in platform used by M0 contract tests.

- priority: 999
- level: experimental
- origin: builtin
- domains: example.com

**read**

Parameters:
    - `target`: str (required) — URL or id to read.

Sources (tried in priority order):
    - `noop` (adapter `builtin`, parse `json`), priority 10

**search**

Parameters:
    - `query`: str (required) — Text to search for.
    - `limit`: int (default: `3`) — Maximum number of items.

Sources (tried in priority order):
    - `noop` (adapter `builtin`, parse `json_items`), priority 10

## Plugins

Extra platforms live in `$OMNIHUB_PLUGIN_PATH`, `~/.omnihub/plugins/<id>/` or `./.omnihub/plugins/<id>/`. Validate one with `omnihub plugin validate <dir>`.
Declarative plugins load directly. A plugin that ships `search.py`, `read.py`, `parse.py` or `transcribe.py` must declare `capabilities` and is only executed after `--trust-plugin <id>` or `OMNIHUB_TRUSTED_PLUGINS=<id>`.
