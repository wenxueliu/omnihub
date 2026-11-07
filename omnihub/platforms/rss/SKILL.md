---
name: rss
description: Read RSS 2.0, Atom and RDF (RSS 1.0) feeds into normalized items (title, link, author, date, body). Use when the user shares a feed URL, asks what is new in a subscription, or wants the latest entries from a blog or news feed. 中文触发词：RSS、Atom、订阅源、feed、最新文章、抓取订阅。
---

# rss

Reads a feed URL and returns its entries as ordinary OmniHub items. The parser is standard library only; this platform ships no external tool and no secret. It does not fetch article pages — hand an entry's `url` to the `web` platform for full text.

## When to use

- The user shares a feed URL or says 「订阅源」「RSS 最新文章」「这个 feed 有什么新内容」.
- You need entry titles, links, authors and publish dates as structured items before deciding which articles to read.
- Not suitable for a single article page: use `omnihub read <article-url> --platform web`.

## Commands

| Goal | Command |
|---|---|
| Read a feed | `omnihub read <feed-url> --platform rss --text` |
| Read as JSON | `omnihub read <feed-url> --platform rss` |
| Health check | `omnihub doctor --text` |
| Live check | `omnihub check --platform rss --text` |
| Explain routing | `omnihub explain --platform rss --action read` |

Always pass `--platform rss`: feed URLs live on arbitrary domains, so the URL-domain router cannot recognize them on its own.

## Parameters

### `read`
- `target` — `str`, required, URL. An RSS 2.0, Atom or RDF (RSS 1.0) feed URL.

Every entry in the feed is returned in feed order; there is no `limit` parameter. Trim the list yourself when the user asks for fewer.

## Multi-source use

- Priority `240`, so automatic `read` routing tries `web` first for unknown URLs; an explicit `--platform rss` is the normal entry point.
- Feed URLs have no domain match, so `rss` never wins URL routing automatically.
- Typical chain: `read` the feed with `rss`, then `read` chosen entry URLs with `web`.

## Requirements

- Adapter: `builtin` only. The script fetches through the shared HTTP context.
- No secret, login, browser or external tool.

## Source order

1. `rss-feed` — `builtin`, priority `10`, call `read_feed`, script `scripts/read.py`. Parses RSS 2.0, Atom and RDF with `xml.etree`, normalizing `description` / `content:encoded` / Atom `content` to plain text.

## Output

One JSON envelope (`ok`, `channel`, `action`, `backend`, `items`, `meta`, `error`); `--text` for humans. Each item carries `title`, `url` (the entry link), `author`, `published_at` (ISO 8601 UTC when the feed date parses) and `text` (the entry body). `raw.feed` is the feed title and `raw.id` is the entry guid/id.

## Failure codes

| Code | Meaning / next step |
|---|---|
| `NEED_SETUP` | The builtin script is unavailable; reinstall the package. |
| `TIMEOUT` | The feed server did not answer in time; retry later. |
| `RATE_LIMITED` | The feed server is throttling; respect the retry hint. |
| `UPSTREAM_BROKEN` | The feed uses a DTD or the server returned an error; do not loop retries. |
| `BAD_INPUT` | `target` is missing or not a public HTTP(S) URL. |

A response that is not a feed produces no items rather than an error, so another platform can still read the URL.

## Bundled files

- `platform.yaml` — action, parameter, source and script.
- `scripts/read.py` — RSS/Atom/RDF parser built on `xml.etree`.
- `fixtures/` — recorded feeds used by the test suite.
