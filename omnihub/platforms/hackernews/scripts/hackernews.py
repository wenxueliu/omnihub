"""Hacker News story search and discussion reads through the public Algolia API.

Hacker News has no official content API besides Firebase, and Firebase needs one
request per story and one per comment. Algolia's public HN mirror returns a
story's whole nested comment tree in a single response, so it backs both
``search`` and ``read`` here. The linked article is fetched through Jina Reader
with a direct-HTTP fallback as a best-effort extra: comments and story text
never depend on that fetch.
"""

from __future__ import annotations

import html
import json
import re
from html.parser import HTMLParser
from typing import Any, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

from omnihub.core.policy import ensure_public_url
from omnihub.core.result import (
    BAD_INPUT,
    NEED_SETUP,
    NOT_FOUND,
    UPSTREAM_BROKEN,
    OmniHubError,
    make_item,
)

_API = "https://hn.algolia.com/api/v1"
_HN_NEWS = "https://news.ycombinator.com/news"
_ITEM_WEB = "https://news.ycombinator.com/item?id={id}"
_JINA = "https://r.jina.ai/"
_JSON_HEADERS = {"Accept": "application/json", "User-Agent": "omnihub/0.1"}
_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
_ARTICLE_HEADERS = {"Accept": "text/plain", "User-Agent": _BROWSER_UA}
_ARTICLE_HTML_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.8",
    "User-Agent": _BROWSER_UA,
}

_MAX_RESULTS = 50
_MAX_FRONT_PAGE = 200
_MAX_COMMENTS = 500
_MAX_DEPTH = 50
_MAX_ARTICLE_CHARS = 20000
_SNIPPET_CHARS = 500

_SORTS = {"relevance": "search", "date": "search_by_date"}
_STORY_TAGS = ("story", "ask_hn", "show_hn", "poll", "job")
_HIT_ATTRIBUTES = (
    "objectID,title,url,author,created_at,created_at_i,points,num_comments,story_text,_tags"
)

_HTTP_RE = re.compile(r"^https?://", re.IGNORECASE)
_ITEM_ID_RE = re.compile(r"^https?://hn\.algolia\.com/api/v1/items/(\d+)", re.IGNORECASE)
_FRONT_RE = re.compile(
    r"^https?://(?:www\.)?news\.ycombinator\.com/?(?:news|front)?/?(?:[?#].*)?$",
    re.IGNORECASE,
)


# -- small helpers -------------------------------------------------------


def _needs_context(ctx: Any, action: str) -> None:
    if ctx is None:
        raise OmniHubError(
            NEED_SETUP, f"hackernews {action} needs an HTTP context"
        )


def _int_param(
    values: dict[str, Any],
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    value = values.get(name)
    if value is None:
        value = default
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise OmniHubError(BAD_INPUT, f"{name} must be an integer") from None
    if number < minimum or number > maximum:
        raise OmniHubError(
            BAD_INPUT,
            f"{name} must be between {minimum} and {maximum}",
        )
    return number


def _bool_param(values: dict[str, Any], name: str, default: bool) -> bool:
    value = values.get(name, default)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"0", "false", "no", "off", ""}


def _iso(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text:
        return None
    # Algolia uses both ``...Z`` and ``....000Z`` for the same instant.
    return text[:-5] + "Z" if text.endswith(".000Z") else text


def _url(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    return text if _HTTP_RE.match(text) else None


def _url_key(value: Any, *, with_scheme: bool = True) -> str:
    """Compare article URLs without scheme/`www.`/trailing-slash noise."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return text.casefold()
    host = (parts.hostname or "").lower()
    if not host:
        return text.casefold()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/") or "/"
    return f"{parts.scheme.lower()}://{host}{path}" if with_scheme else f"{host}{path}"


def _hit_id(hit: dict[str, Any]) -> Optional[int]:
    try:
        return int(hit.get("objectID"))
    except (TypeError, ValueError):
        return None


def _stats(hit: dict[str, Any]) -> str:
    parts: list[str] = []
    if isinstance(hit.get("points"), int):
        parts.append(f"{hit['points']} points")
    if isinstance(hit.get("num_comments"), int):
        parts.append(f"{hit['num_comments']} comments")
    if hit.get("author"):
        parts.append(f"by {hit['author']}")
    created = _iso(hit.get("created_at"))
    if created:
        parts.append(created)
    return " · ".join(parts)


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


# -- HTML to text --------------------------------------------------------


class _TextExtractor(HTMLParser):
    """Turn HN's small HTML subset into readable Markdown-ish text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0
        self._pre = 0
        self._links: list[tuple[int, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        if tag in {"script", "style"}:
            self._skip += 1
            return
        if self._skip:
            return
        if tag in {"p", "div", "blockquote", "tr"}:
            self.parts.append("\n\n")
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "pre":
            self._pre += 1
            self.parts.append("\n\n```\n")
        elif tag == "code" and not self._pre:
            self.parts.append("`")
        elif tag == "a":
            href = ""
            for key, value in attrs:
                if key.lower() == "href" and value:
                    href = value.strip()
                    break
            self._links.append((len(self.parts), href))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style"}:
            if self._skip:
                self._skip -= 1
            return
        if self._skip:
            return
        if tag == "pre":
            if self._pre:
                self._pre -= 1
            self.parts.append("\n```\n")
        elif tag == "code" and not self._pre:
            self.parts.append("`")
        elif tag == "a" and self._links:
            index, href = self._links.pop()
            text = "".join(self.parts[index:])
            if href.startswith(("http://", "https://")) and href not in text:
                self.parts.append(f" ({href})")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self.parts.append(data)

    def text(self) -> str:
        raw = (
            "".join(self.parts)
            .replace("\r\n", "\n")
            .replace("\r", "\n")
            .replace("\xa0", " ")
        )
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.split("\n")]
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
        return text.strip()


def _html_to_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    if "<" not in text:
        text = html.unescape(text)
        return re.sub(r"\n{3,}", "\n\n", text).strip()
    parser = _TextExtractor()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        stripped = re.sub(r"<[^>]+>", " ", text)
        return re.sub(r"\s+", " ", html.unescape(stripped)).strip()
    return parser.text()


class _FrontPageParser(HTMLParser):
    """Parse news.ycombinator.com/news story rows.

    The Algolia ``front_page`` tag only holds the current first page (~30
    stories). Larger front-page requests page through the HTML listing
    (``?p=2``, ``?p=3``, ...); this parser extracts the same story fields
    from those rows.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, Any]] = []
        self._row: Optional[dict[str, Any]] = None
        self._titleline = False
        self._title_anchor = False
        self._title_href = ""
        self._title_parts: list[str] = []
        self._subtext = False
        self._score = False
        self._score_parts: list[str] = []
        self._age = False
        self._author = False
        self._author_parts: list[str] = []
        self._comment = False
        self._comment_parts: list[str] = []

    @staticmethod
    def _class_tokens(attrs: list[tuple[str, Optional[str]]]) -> set[str]:
        for key, value in attrs:
            if key.lower() == "class" and value:
                return set(value.split())
        return set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        if tag == "tr":
            classes = self._class_tokens(attrs)
            if "athing" in classes:
                story_id = dict(attrs).get("id") or ""
                if str(story_id).isdigit():
                    self._row = {
                        "id": int(story_id),
                        "title": None,
                        "article_url": None,
                        "points": None,
                        "author": None,
                        "published_at": None,
                        "num_comments": None,
                    }
                    self.rows.append(self._row)
            return
        if self._row is None:
            return
        if tag == "td" and "subtext" in self._class_tokens(attrs):
            self._subtext = True
        elif tag == "span":
            classes = self._class_tokens(attrs)
            if "titleline" in classes:
                self._titleline = True
            elif "score" in classes:
                self._score = True
                self._score_parts = []
            elif "age" in classes:
                self._age = True
                self._row["published_at"] = dict(attrs).get("title") or self._row["published_at"]
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            if self._titleline and self._row["title"] is None and not self._title_anchor:
                self._title_anchor = True
                self._title_href = href
                self._title_parts = []
            elif href.startswith("user?id=") and self._subtext:
                self._author = True
                self._author_parts = []
            elif href.startswith("item?id=") and self._subtext and not self._age:
                self._comment = True
                self._comment_parts = []

    def handle_data(self, data: str) -> None:
        if self._row is None:
            return
        if self._title_anchor:
            self._title_parts.append(data)
        elif self._score:
            self._score_parts.append(data)
        elif self._author:
            self._author_parts.append(data)
        elif self._comment:
            self._comment_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "td":
            self._subtext = False
            return
        if self._row is None:
            return
        if tag == "span":
            if self._titleline:
                self._titleline = False
            elif self._score:
                match = re.search(r"\d+", "".join(self._score_parts))
                self._row["points"] = int(match.group()) if match else None
                self._score = False
            elif self._age:
                self._age = False
        elif tag == "a":
            if self._title_anchor:
                self._row["title"] = "".join(self._title_parts).strip() or None
                if _HTTP_RE.match(self._title_href):
                    self._row["article_url"] = self._title_href
                self._title_anchor = False
            elif self._author:
                self._row["author"] = "".join(self._author_parts).strip() or None
                self._author = False
            elif self._comment:
                text = "".join(self._comment_parts).casefold()
                match = re.search(r"\d+", text)
                self._row["num_comments"] = int(match.group()) if match else (
                    0 if "discuss" in text else None
                )
                self._comment = False


def _parse_front_page_rows(html_text: str) -> list[dict[str, Any]]:
    parser = _FrontPageParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        return []
    return [row for row in parser.rows if row.get("title") and row.get("id")]


def _front_page_html_item(row: dict[str, Any]) -> dict:
    story_id = int(row["id"])
    hn_url = _ITEM_WEB.format(id=story_id)
    article_url = _url(row.get("article_url"))
    author = row.get("author")
    published = row.get("published_at")
    if published and not str(published).endswith(("Z", "+00:00")):
        published = f"{published}Z"
    lines: list[str] = []
    if article_url:
        lines.append(f"Article: {article_url}")
    stats: list[str] = []
    if row.get("points") is not None:
        stats.append(f"{row['points']} points")
    if row.get("num_comments") is not None:
        stats.append(f"{row['num_comments']} comments")
    if author:
        stats.append(f"by {author}")
    if published:
        stats.append(str(published))
    if stats:
        lines.append(" · ".join(stats))
    return make_item(
        title=row.get("title"),
        url=hn_url,
        author=author,
        published_at=published,
        text="\n\n".join(lines) or None,
        raw={
            "id": story_id,
            "hn_url": hn_url,
            "article_url": article_url,
            "points": row.get("points"),
            "num_comments": row.get("num_comments"),
            "list": "front_page",
            "source": "news_html",
        },
    )


def _front_page_html_page(ctx: Any, page: int) -> str:
    url = _HN_NEWS if page == 1 else f"{_HN_NEWS}?p={page}"
    raw = ctx.http(url, headers=_ARTICLE_HTML_HEADERS, timeout=20)
    return str(getattr(raw, "text", "") or "")


def _front_page_html(ctx: Any, limit: int) -> list[dict]:
    items: list[dict] = []
    seen: set[int] = set()
    page = 1
    while len(items) < limit and page <= 50:
        html_text = _front_page_html_page(ctx, page)
        rows = _parse_front_page_rows(html_text)
        if not rows:
            if page == 1:
                raise OmniHubError(
                    UPSTREAM_BROKEN, "Hacker News returned no front page stories"
                )
            break
        added = 0
        for row in rows:
            story_id = int(row["id"])
            if story_id in seen:
                continue
            seen.add(story_id)
            items.append(_front_page_html_item(row))
            added += 1
            if len(items) >= limit:
                break
        if added == 0:
            break
        page += 1
    return items[:limit]

# -- Algolia -------------------------------------------------------------


def _json(ctx: Any, path: str, params: dict[str, Any]) -> dict[str, Any]:
    url = f"{_API}/{path}"
    if params:
        url = f"{url}?{urlencode(params)}"
    raw = ctx.http(url, headers=_JSON_HEADERS)
    data = getattr(raw, "data", None)
    if isinstance(data, dict):
        return data
    text = str(getattr(raw, "text", "") or "")
    try:
        value = json.loads(text)
    except ValueError:
        raise OmniHubError(
            UPSTREAM_BROKEN, "Hacker News returned invalid JSON"
        ) from None
    if not isinstance(value, dict):
        raise OmniHubError(UPSTREAM_BROKEN, "Hacker News returned an unexpected payload")
    return value


def _search_payload(
    ctx: Any,
    query: str,
    *,
    sort: str,
    tags: str,
    limit: int,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "tags": tags,
        "hitsPerPage": limit,
        "attributesToRetrieve": _HIT_ATTRIBUTES,
    }
    if query:
        params["query"] = query
    return _json(ctx, _SORTS[sort], params)


def _hit_item(hit: dict[str, Any], *, stats: bool = False) -> dict:
    story_id = _hit_id(hit)
    article_url = _url(hit.get("url"))
    hn_url = _ITEM_WEB.format(id=story_id) if story_id is not None else None
    story_text = _html_to_text(hit.get("story_text"))
    if story_text:
        story_text = _truncate(story_text, _SNIPPET_CHARS)
    if article_url:
        # Keep the original link visible in `--text` output; the item's `url`
        # is the HN discussion so a follow-up read brings the comments.
        story_text = (
            f"Article: {article_url}\n\n{story_text}" if story_text else f"Article: {article_url}"
        )
    if stats:
        line = _stats(hit)
        if line:
            story_text = f"{story_text}\n\n{line}" if story_text else line
    return make_item(
        title=str(hit.get("title") or "").strip() or None,
        url=hn_url or article_url,
        author=hit.get("author") or None,
        published_at=_iso(hit.get("created_at")),
        text=story_text or None,
        raw={
            "id": story_id,
            "hn_url": hn_url,
            "article_url": article_url,
            "points": hit.get("points"),
            "num_comments": hit.get("num_comments"),
            "created_at_i": hit.get("created_at_i"),
            "tags": hit.get("_tags") or [],
        },
    )


def _item_payload(ctx: Any, story_id: int) -> dict[str, Any]:
    try:
        payload = _json(ctx, f"items/{story_id}", {})
    except OmniHubError as exc:
        if exc.code == NOT_FOUND:
            raise OmniHubError(
                NOT_FOUND, f"Hacker News item {story_id} does not exist"
            ) from None
        raise
    if not isinstance(payload, dict) or payload.get("id") is None:
        raise OmniHubError(UPSTREAM_BROKEN, "Hacker News returned an unexpected item payload")
    if payload.get("type") != "story":
        parent = payload.get("story_id") or payload.get("parent_id")
        try:
            parent_id = int(parent)
        except (TypeError, ValueError):
            parent_id = None
        if parent_id is not None and parent_id != int(payload.get("id")):
            return _item_payload(ctx, parent_id)
        raise OmniHubError(
            NOT_FOUND, f"Hacker News item {story_id} is not a story"
        )
    return payload


def _story_id(target: str) -> Optional[int]:
    if target.isdigit():
        return int(target)
    match = _ITEM_ID_RE.match(target)
    if match:
        return int(match.group(1))
    try:
        parts = urlsplit(target)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host in {"news.ycombinator.com", "www.news.ycombinator.com"}:
        if parts.path.rstrip("/") in {"", "/item"} and parts.query:
            ids = parse_qs(parts.query).get("id")
            if ids and ids[0].isdigit():
                return int(ids[0])
    return None


def _resolve_story(ctx: Any, target: str) -> int:
    """Resolve an article URL or a title to a story id."""
    is_url = bool(_HTTP_RE.match(target))
    payload = _search_payload(
        ctx, target, sort="relevance", tags="story", limit=5
    )
    hits = payload.get("hits")
    if not isinstance(hits, list):
        raise OmniHubError(UPSTREAM_BROKEN, "Hacker News returned no search hits")
    candidates = [hit for hit in hits if isinstance(hit, dict)]
    if not candidates:
        raise OmniHubError(NOT_FOUND, f"no Hacker News story found for {target!r}")
    if is_url:
        for key in (_url_key(target), _url_key(target, with_scheme=False)):
            for hit in candidates:
                if _url_key(hit.get("url")) == key:
                    story_id = _hit_id(hit)
                    if story_id is not None:
                        return story_id
        raise OmniHubError(NOT_FOUND, f"no Hacker News submission found for {target}")
    wanted = target.strip().casefold()
    for hit in candidates:
        if str(hit.get("title") or "").strip().casefold() == wanted:
            story_id = _hit_id(hit)
            if story_id is not None:
                return story_id
    story_id = _hit_id(candidates[0])
    if story_id is None:
        raise OmniHubError(NOT_FOUND, f"no Hacker News story found for {target!r}")
    return story_id


# -- comments ------------------------------------------------------------


def _count_comments(children: Any) -> int:
    total = 0
    if not isinstance(children, list):
        return total
    for node in children:
        if isinstance(node, dict):
            total += 1 + _count_comments(node.get("children"))
    return total


def _render_comments(
    children: Any, *, limit: int, max_depth: int
) -> tuple[list[str], int]:
    lines: list[str] = []
    shown = 0

    def walk(nodes: Any, depth: int) -> None:
        nonlocal shown
        if not isinstance(nodes, list):
            return
        for node in nodes:
            if shown >= limit:
                return
            if not isinstance(node, dict):
                continue
            text = _html_to_text(node.get("text"))
            author = str(node.get("author") or "").strip() or None
            kids = node.get("children")
            node_id = node.get("id")
            indent = "  " * depth
            if author or text:
                shown += 1
                head = f"**{author or '[deleted]'}**"
                created = _iso(node.get("created_at"))
                if created:
                    head += f" · {created}"
                if node_id is not None:
                    head += f" · [link]({_ITEM_WEB.format(id=node_id)})"
                body = text or "[deleted]"
                body = re.sub(r"\n{3,}", "\n\n", body.strip())
                body = body.replace("\n", "\n" + indent + "  ")
                lines.append(f"{indent}- {head}\n{indent}  {body}")
            elif kids:
                # Keep the tree readable when a removed comment still has
                # replies: show a placeholder instead of orphaning the branch.
                shown += 1
                lines.append(f"{indent}- [deleted]")
            if max_depth <= 0 or depth + 1 < max_depth:
                walk(kids, depth + 1)

    walk(children, 0)
    return lines, shown


# -- linked article ------------------------------------------------------


def _jina_body(text: str) -> str:
    body = str(text or "")
    if "Markdown Content:" in body:
        body = body.split("Markdown Content:", 1)[1]
    else:
        body = re.sub(
            r"^(?:Title|URL Source|Published Time|Markdown Content):.*\n?",
            "",
            body,
            flags=re.MULTILINE,
        )
    return body.strip()


def _article_from_jina(ctx: Any, url: str, limit: int) -> tuple[Optional[str], Optional[str]]:
    try:
        raw = ctx.http(_JINA + url, headers=_ARTICLE_HEADERS, timeout=30)
    except OmniHubError as exc:
        return None, f"{exc.code}: {exc.message}"
    body = _jina_body(str(getattr(raw, "text", "") or ""))
    sample = body[:4096].casefold()
    if not body:
        return None, "empty article text"
    if sample.startswith("warning:"):
        return None, body.splitlines()[0][:200]
    if "<html" in sample or "<!doctype html" in sample:
        return None, "article reader returned an HTML page"
    if "requiring captcha" in sample:
        return None, "article reader hit a captcha"
    return _truncate(body, limit), None


def _article_from_direct(ctx: Any, url: str, limit: int) -> tuple[Optional[str], Optional[str]]:
    """Fetch the page ourselves when Jina refuses it (often a 403)."""
    try:
        raw = ctx.http(url, headers=_ARTICLE_HTML_HEADERS, timeout=30)
    except OmniHubError as exc:
        return None, f"{exc.code}: {exc.message}"
    content_type = str(getattr(raw, "content_type", "") or "").lower()
    if content_type and not any(
        marker in content_type for marker in ("html", "text", "xml")
    ):
        return None, f"unsupported content type {content_type.split(';')[0]}"
    body = str(getattr(raw, "text", "") or "")
    if not body.strip():
        return None, "empty article text"
    sample = body[:4096].casefold()
    if any(
        marker in sample
        for marker in (
            "just a moment",
            "enable javascript and cookies",
            "cf-challenge",
            "attention required! | cloudflare",
        )
    ):
        return None, "article server returned a bot challenge"
    text = _html_to_text(body)
    if len(text) < 100:
        return None, "article text is too short"
    return _truncate(text, limit), None


def _fetch_article(
    ctx: Any, url: str, limit: int
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Read the linked page; failures are metadata, not action errors."""
    try:
        # Reject loopback/private targets before handing the URL to Jina too.
        safe_url = ensure_public_url(url)
    except OmniHubError as exc:
        return None, f"{exc.code}: {exc.message}", None
    text, jina_error = _article_from_jina(ctx, safe_url, limit)
    if text:
        return text, None, "jina"
    text, direct_error = _article_from_direct(ctx, safe_url, limit)
    if text:
        return text, None, "direct"
    return None, f"jina: {jina_error}; direct: {direct_error}", None


# -- actions -------------------------------------------------------------


def search(
    query: Any, limit: int = 10, params: Any = None, ctx: Any = None
) -> list[dict]:
    """Search stories through the Algolia mirror."""
    _needs_context(ctx, "search")
    values = dict(params or {})
    text = str(values.get("query") or query or "").strip()
    if not text:
        raise OmniHubError(BAD_INPUT, "hackernews search requires a non-empty query")
    limit_n = _int_param(values, "limit", limit, 1, _MAX_RESULTS)
    sort = str(values.get("sort") or "relevance").strip().lower()
    if sort not in _SORTS:
        raise OmniHubError(BAD_INPUT, "sort must be one of relevance, date")
    tags = str(values.get("tags") or "story").strip().lower()
    if tags not in _STORY_TAGS:
        raise OmniHubError(
            BAD_INPUT,
            "tags must be one of " + ", ".join(_STORY_TAGS),
        )
    payload = _search_payload(ctx, text, sort=sort, tags=tags, limit=limit_n)
    hits = payload.get("hits")
    if not isinstance(hits, list):
        raise OmniHubError(UPSTREAM_BROKEN, "Hacker News returned no search hits")
    items = [_hit_item(hit) for hit in hits if isinstance(hit, dict)]
    return items[:limit_n]


def _front_page(ctx: Any, values: dict[str, Any]) -> list[dict]:
    limit_n = _int_param(values, "limit", 30, 1, _MAX_FRONT_PAGE)
    if limit_n > 30:
        # Algolia's front_page tag only has the current first page (~30).
        return _front_page_html(ctx, limit_n)
    payload = _search_payload(
        ctx, "", sort="relevance", tags="front_page", limit=limit_n
    )
    hits = payload.get("hits")
    if not isinstance(hits, list):
        raise OmniHubError(UPSTREAM_BROKEN, "Hacker News returned no front page")
    items: list[dict] = []
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        item = _hit_item(hit, stats=True)
        item["raw"]["list"] = "front_page"
        items.append(item)
    return items[:limit_n]


def _story_item(ctx: Any, payload: dict[str, Any], values: dict[str, Any]) -> dict:
    story_id = int(payload.get("id"))
    comments_limit = _int_param(values, "comments", 50, 0, _MAX_COMMENTS)
    max_depth = _int_param(values, "max_depth", 0, 0, _MAX_DEPTH)
    include_article = _bool_param(values, "include_article", True)
    article_chars = _int_param(
        values, "article_chars", 6000, 500, _MAX_ARTICLE_CHARS
    )

    children = payload.get("children")
    total = _count_comments(children)
    comment_lines, shown = _render_comments(
        children, limit=comments_limit, max_depth=max_depth
    )

    article_url = _url(payload.get("url"))
    article: Optional[str] = None
    article_error: Optional[str] = None
    article_source: Optional[str] = None
    if include_article and article_url:
        article, article_error, article_source = _fetch_article(
            ctx, article_url, article_chars
        )

    hn_url = _ITEM_WEB.format(id=story_id)
    author = str(payload.get("author") or "").strip() or None
    published = _iso(payload.get("created_at"))
    story_text = _html_to_text(payload.get("text"))

    lines: list[str] = []
    header: list[str] = []
    if isinstance(payload.get("points"), int):
        header.append(f"{payload['points']} points")
    if total:
        header.append(f"{total} comments")
    if author:
        header.append(f"by {author}")
    if published:
        header.append(published)
    if header:
        lines.append(" · ".join(header))
    if article_url:
        lines.append(f"Article: {article_url}")

    if story_text:
        lines.extend(["", "## Story", "", story_text])

    if include_article and article_url:
        lines.extend(["", "## Article", ""])
        if article:
            lines.append(article)
        else:
            lines.append(f"(article text unavailable: {article_error})")

    if comments_limit:
        heading = f"## Comments ({shown}"
        if shown < total:
            heading += f" of {total}"
        lines.extend(["", heading + ")", ""])
        if comment_lines:
            lines.extend(comment_lines)
        elif total:
            lines.append("(comments not shown)")
        else:
            lines.append("(no comments)")
        if shown < total:
            lines.extend(
                [
                    "",
                    f"… {total - shown} more comment(s) not shown; "
                    "raise `comments` or `max_depth`.",
                ]
            )
    else:
        lines.extend(["", "## Comments", "", "(comments omitted; comments=0)"])

    return make_item(
        title=str(payload.get("title") or "").strip() or f"Hacker News item {story_id}",
        url=hn_url,
        author=author,
        published_at=published,
        text="\n".join(lines).strip(),
        raw={
            "id": story_id,
            "hn_url": hn_url,
            "article_url": article_url,
            "points": payload.get("points"),
            "num_comments": total,
            "comments_read": shown,
            "comments_limit": comments_limit,
            "max_depth": max_depth,
            "article_fetched": article is not None,
            "article_source": article_source,
            "article_error": article_error,
            "type": payload.get("type"),
            "created_at_i": payload.get("created_at_i"),
        },
    )


def read(target: Any, params: Any = None, ctx: Any = None) -> list[dict]:
    """Read a story with its article text and nested comments.

    ``target`` may be an HN item URL/id, the linked article URL, a title, or
    ``https://news.ycombinator.com/`` for the current front page.
    """
    _needs_context(ctx, "read")
    values = dict(params or {})
    text = str(values.get("target") or target or "").strip()
    if not text:
        raise OmniHubError(
            BAD_INPUT,
            "hackernews read needs an item URL/id, a title, an article URL, "
            "or https://news.ycombinator.com/ for the front page",
        )
    if _FRONT_RE.match(text):
        return _front_page(ctx, values)
    story_id = _story_id(text)
    if story_id is None:
        story_id = _resolve_story(ctx, text)
    payload = _item_payload(ctx, story_id)
    return [_story_item(ctx, payload, values)]
