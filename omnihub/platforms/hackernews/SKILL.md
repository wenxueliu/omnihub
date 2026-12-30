---
name: hackernews
description: Search Hacker News stories and read a story with its linked article text and nested comments. Use when the user asks what Hacker News thinks about a topic, wants the front page, shares an HN item link, or asks to read an article together with its HN discussion. 中文触发词：Hacker News、HN、黑客新闻、看看 HN 怎么说、HN 评论、首页热帖。
---

# hackernews

Searches Hacker News through the public Algolia mirror and reads a story with
its linked article text and nested comment tree. It needs no key, login, or
browser; only `scripts/hackernews.py` ships here.

## When to use

- The user wants the HN take on a topic: 「HN 上大家怎么看 xxx」「搜一下 Hacker News」.
- The user wants today's front page stories and links: 「看一下 HN 首页」「今天的热帖」.
- The user shares `news.ycombinator.com/item?id=<id>` and wants the discussion.
- The user shares an article URL or a title and wants the HN comments about it.
- Not suitable for voting, submitting, or reading a user's private profile.

## Commands

| Goal | Command |
|---|---|
| Search stories | `omnihub search "python asyncio" --platform hackernews --limit 5 --text` |
| Newest first | `omnihub search "rust" --platform hackernews --param sort=date --text` |
| Show HN only | `omnihub search "sqlite" --platform hackernews --param tags=show_hn --text` |
| Read by HN link | `omnihub read https://news.ycombinator.com/item?id=1 --platform hackernews --text` |
| Read by id | `omnihub read 1 --platform hackernews --text` |
| Read by article URL | `omnihub read https://example.com/post --platform hackernews --text` |
| Read by title | `omnihub read "Attention Is All You Need" --platform hackernews --text` |
| Front page | `omnihub read https://news.ycombinator.com/ --platform hackernews --text` |
| Fewer comments | `omnihub read 1 --platform hackernews --param comments=20 --param max_depth=3 --text` |
| Skip article fetch | `omnihub read 1 --platform hackernews --param include_article=false --text` |
| Health check | `omnihub doctor --text` |

## Parameters

### `search`
- `query` — `str`, required. Keywords.
- `limit` — `int`, default `10`, range `1–50`.
- `sort` — `relevance` (default) or `date`.
- `tags` — one of `story`, `ask_hn`, `show_hn`, `poll`, `job`.

### `read`
- `target` — `str`, required. HN item URL/id, an article URL, a story title,
  or `https://news.ycombinator.com/` for the front page.
- `comments` — `int`, default `50`, range `0–500`; `0` omits the comment tree.
- `max_depth` — `int`, default `0` (whole tree), range `0–50`.
- `include_article` — `bool`, default `true`; fetches the linked page through
  Jina Reader, then a direct HTTP fetch if Jina is blocked. Success is best
  effort and never blocks the comments.
- `article_chars` — `int`, default `6000`, range `500–20000`.
- `limit` — `int`, default `30`, range `1–200`; only for the front-page list.
  Values above 30 page through `news.ycombinator.com/news?p=2,3,...` using
  the HTML listing (Algolia's `front_page` tag only contains the first page).

## Multi-source use

- Hacker News is priority `260`; explicit `news.ycombinator.com` URLs route here
  before the public-web fallback.
- `--mode aggregate` combines it with Reddit / web results for
  「多个社区怎么看」 questions.
- Omit `--platform` for automatic routing; pass it when the user names HN.
  Article URLs usually route to `web`, so pass `--platform hackernews` when the
  HN discussion is what matters.

## Requirements

- Adapters: `http` and `builtin`.
- No secret, login, or browser. The linked article fetch tries the public
  `r.jina.ai` reader and then the page directly; if both fail the comments
  still return and the reason is kept in `raw.article_error`.

## Source order

1. `hn-algolia` — `builtin` source, call `search` or `read`, script
   `scripts/hackernews.py`, priority `10`, `min_interval: 1`.
2. `scripts/hackernews.py` also resolves article URLs and exact titles to a
   story, renders the nested comments, and fetches the linked article
   (Jina Reader, then direct HTTP).

## Output

One JSON envelope (`ok`, `channel`, `action`, `backend`, `items`, `meta`,
`error`); `--text` for humans. Search items carry the HN discussion in `url`,
the original article in `raw.article_url`, plus `points` / `num_comments`.
Read items put story metadata, the linked article text, and the comment tree in
`text`; `raw.comments_read` records how many comments were rendered.

## Failure codes

| Code | Meaning / next step |
|---|---|
| `NEED_SETUP` | The builtin adapter or its HTTP context is unavailable. |
| `NOT_FOUND` | The item id does not exist, or no HN submission matches that URL/title. |
| `UPSTREAM_BROKEN` | Algolia changed shape or returned invalid JSON. |
| `RATE_LIMITED` | Algolia or the article reader is throttling; retry later. |
| `BAD_INPUT` | The target is empty or a parameter is out of range. |

## Bundled files

- `platform.yaml` — actions, parameters, domains, sources.
- `scripts/hackernews.py` — Algolia search/read, comment rendering, article fetch.
- `fixtures/search.json`, `fixtures/item.json`, `fixtures/front_page.json` — offline tests.
