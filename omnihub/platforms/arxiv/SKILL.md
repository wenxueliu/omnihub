---
name: arxiv
description: Search arXiv papers, read a paper's metadata and abstract, and download its PDF or LaTeX source. Use when the user asks for papers, preprints, literature search, or wants the PDF of an arXiv paper. 中文触发词：arXiv、论文搜索、文献检索、预印本、下载论文、PDF 下载、LaTeX 源码。
---

# arxiv

Talks to the public arXiv export API (`export.arxiv.org/api/query`) for search and metadata, and to `arxiv.org/pdf` / `arxiv.org/e-print` for files. The platform is one Python hook (`scripts/arxiv.py`, standard library only) driven by `platform.yaml`; no API key, login or browser is needed.

## When to use

- Literature search: 「找几篇 RAG 的论文」「arXiv 上搜一下 diffusion model」.
- Paper details: the user shares an `arxiv.org/abs/...` link or an id like `1706.03762` and wants the abstract, authors, categories, or the PDF link.
- Files on disk: 「把这篇论文的 PDF 下载下来」「下载 LaTeX 源码」.
- Not suitable for full-text extraction from inside a PDF; `read` returns metadata plus the abstract, and `download` saves the file for the agent to process with its own tools.
- AI summaries and research-idea generation are not part of this platform: the calling agent receives abstracts and writes the summary itself.

## Commands

| Goal | Command |
|---|---|
| Search papers | `omnihub search "retrieval augmented generation" --platform arxiv --limit 5 --text` |
| Filter by category and date | `omnihub search "diffusion" --platform arxiv --param categories=cs.CV,cs.LG --param date_from=2026-01-01 --param sort=submitted --text` |
| Read a paper | `omnihub read https://arxiv.org/abs/1706.03762 --platform arxiv --text` |
| Read by id | `omnihub read 1706.03762 --platform arxiv --text` |
| Download the PDF | `omnihub download 1706.03762 --platform arxiv --text` |
| Download the source | `omnihub download 1706.03762 --platform arxiv --format src --text` |
| PDF and source | `omnihub download https://arxiv.org/abs/1706.03762 --platform arxiv --format both --text` |
| Choose a directory | `omnihub download 1706.03762 --platform arxiv --param output_dir=/tmp/papers --text` |
| Refresh an existing file | `omnihub download 1706.03762 --platform arxiv --param force=true --text` |

`--param NAME=VALUE` is repeatable and forwards platform-specific parameters; the authoritative list is in `platform.yaml` and in the JSON output of `omnihub explain --platform arxiv`.

## Parameters

### `search`
- `query` — `str`, required. Keywords, a quoted phrase, or arXiv query syntax. Plain words become `all:"term" AND ...`; a query that already uses field prefixes (`all:`, `ti:`, `au:`, `cat:`, `submittedDate:`) or `AND`/`OR`/`ANDNOT` is passed through unchanged.
- `limit` — `int`, default `10`, range `1–100`.
- `start` — `int`, default `0`. Offset for pagination.
- `categories` — `str`. Comma-separated arXiv categories such as `cs.AI,cs.LG` or `hep-th`; joined with `OR` and `AND`ed with the query.
- `sort` — `relevance` (default) | `submitted` | `updated`.
- `order` — `descending` (default) | `ascending`.
- `date_from` / `date_to` — `str`, `YYYY-MM-DD` or an ISO timestamp. Maps to `submittedDate:[...]`; a date-only `date_to` includes that whole day.

### `read`
- `target` — `str`, required. An id (`1706.03762`, `1706.03762v7`, `arXiv:1706.03762`, old-style `hep-th/9901001`) or an `arxiv.org` abs/pdf/html URL, with or without a version or query string.

### `download`
- `target` — `str`, required. Same forms as `read`.
- `format` — `pdf` (default) | `src` | `both`. `src` saves the LaTeX e-print (`.tar.gz` when gzipped, otherwise the single file).
- `force` — `bool`, default `false`. Without it an existing file is reused instead of re-downloaded.
- `output_dir` — `str`. Defaults to `$OMNIHUB_RAW_DIR/arxiv`, then `./_raw/arxiv`.

## Multi-source use

- Priority is `250`, so `arxiv.org` URLs route here automatically for `read`; `web` remains the last fallback if a non-paper `arxiv.org` page is requested.
- For `search`, pass `--platform arxiv`; without it the public `web` platform answers. Use `--mode aggregate` with an intent if the user wants arXiv plus other sources.
- `download` is only declared here; `web` cannot download files.

## Requirements

- Adapters: `builtin` (HTTP goes through the shared `ctx.http` / `ctx.http_bytes` policy).
- No credentials, no login, no browser.
- arXiv asks clients to pace requests; the sources declare `min_interval: 3`, and OmniHub's shared rate-limit ledger handles failures.

## Source order

1. `arxiv-api` — `builtin`, `scripts/arxiv.py`, priority `10`, `min_interval` `3` for `search`.
2. `arxiv-api` — `builtin`, `scripts/arxiv.py`, priority `10`, `min_interval` `3` for `read`.
3. `arxiv-api` — `builtin`, `scripts/arxiv.py`, priority `10`, `min_interval` `3` for `download`.

## Output

One JSON envelope per call (`ok`, `channel`, `action`, `backend`, `items`, `meta`, `error`). Paper items carry `title`, abstract in `text`, `author` (first 20 names, then `et al.`), `published_at`, and a `raw` object with `id`, `base_id`, `authors`, `categories`, `primary_category`, `updated`, `pdf_url`, `comment`, `journal_ref`, `doi` and `total_results`.

`read` formats those fields as readable text (authors, arXiv id, categories, dates, comment, journal reference, links, abstract). `download` writes `<id>.pdf`, `<id>-src.tar.gz` / `<id>-src.tex`, and an `<id>.json` metadata sidecar, then lists every path in `raw.saved_files`, `raw.files` and `raw.metadata_file`. Existing files are reused unless `force=true`.

## Failure codes

| Code | Meaning / next step |
|---|---|
| `BAD_INPUT` | Empty query, malformed category or date, `date_from` after `date_to`, unsupported `format`, or a target that is not an arXiv id/URL. |
| `NOT_FOUND` | The paper id does not exist (or the e-print is unavailable). |
| `UPSTREAM_BROKEN` | arXiv answered with invalid XML, an empty body, or HTML instead of a PDF. |
| `RATE_LIMITED` | arXiv returned 429/403 with a limit; respect `retry_after_seconds`. |
| `TIMEOUT` | The API or the file transfer exceeded its budget; retry later. |
| `NEED_SETUP` | The builtin hook is unavailable; reinstall the package. |

## Bundled files

- `platform.yaml` — actions, parameters, sources, check targets.
- `scripts/arxiv.py` — id parsing, query building, Atom parsing, metadata/abstract reads, PDF/source downloads.
- `fixtures/search.xml`, `fixtures/paper.xml` — real API responses used by the offline tests.
