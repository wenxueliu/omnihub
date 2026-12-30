from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from omnihub.adapters.base import RawResult
from omnihub.adapters.builtin import BuiltinAdapter
from omnihub.core.config import DEFAULT_ROUTING
from omnihub.core.pipeline import run_action
from omnihub.core.registry import discover
from omnihub.core.result import (
    BAD_INPUT,
    NOT_FOUND,
    UPSTREAM_BROKEN,
    OmniHubError,
)
from omnihub.core.router import build_plan

PLATFORMS = Path(__file__).resolve().parents[1] / "omnihub" / "platforms"


def _load():
    path = PLATFORMS / "hackernews" / "scripts" / "hackernews.py"
    spec = importlib.util.spec_from_file_location("test_hackernews", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fixture(name: str):
    return json.loads(
        (PLATFORMS / "hackernews" / "fixtures" / name).read_text(encoding="utf-8")
    )


class HttpStub:
    """Offline ctx with needle-matched routes and a call log."""

    def __init__(self, routes):
        self.routes = list(routes)
        self.calls: list[tuple[str, dict]] = []

    def http(self, url, *, headers=None, **kwargs):
        self.calls.append((url, dict(headers or {})))
        for needle, result in self.routes:
            if needle in url:
                if isinstance(result, BaseException):
                    raise result
                if callable(result):
                    return result(url)
                return result
        raise OmniHubError(NOT_FOUND, f"unexpected URL: {url}")

    def urls(self) -> list[str]:
        return [url for url, _ in self.calls]


class ActionCtx(HttpStub):
    def secret(self, name):
        return None


def _json_route(needle: str, payload):
    return (needle, RawResult(data=payload))


def _article_route(text: str):
    return ("r.jina.ai", RawResult(text=text))


# -- search --------------------------------------------------------------


def test_search_maps_hits_to_hn_links_and_article_urls():
    hn = _load()
    ctx = HttpStub([_json_route("/search?", _fixture("search.json"))])

    items = hn.search("python", params={"limit": 1}, ctx=ctx)

    assert len(items) == 1
    item = items[0]
    assert item["title"].startswith("Uv is the best thing")
    assert item["url"] == "https://news.ycombinator.com/item?id=45751400"
    assert item["author"] == "todsacerdoti"
    assert item["published_at"] == "2025-10-29T18:57:29Z"
    assert item["raw"]["article_url"] == "https://emily.space/posts/251023-uv"
    assert item["raw"]["points"] == 2214
    assert item["raw"]["num_comments"] == 1324
    assert item["raw"]["id"] == 45751400
    assert item["text"] == "Article: https://emily.space/posts/251023-uv"

    query = parse_qs(urlparse(ctx.urls()[0]).query)
    assert urlparse(ctx.urls()[0]).path == "/api/v1/search"
    assert query["query"] == ["python"]
    assert query["tags"] == ["story"]
    assert query["hitsPerPage"] == ["1"]
    assert "objectID" in query["attributesToRetrieve"][0]


def test_search_uses_the_date_endpoint_and_story_tag():
    hn = _load()
    ctx = HttpStub([_json_route("/search_by_date?", _fixture("search.json"))])

    hn.search(
        "rust",
        params={"limit": 2, "sort": "date", "tags": "show_hn"},
        ctx=ctx,
    )

    url = ctx.urls()[0]
    assert "/api/v1/search_by_date" in url
    query = parse_qs(urlparse(url).query)
    assert query["tags"] == ["show_hn"]
    assert query["hitsPerPage"] == ["2"]


def test_search_renders_ask_hn_story_text():
    hn = _load()
    ctx = HttpStub([_json_route("/search?", _fixture("search.json"))])

    items = hn.search("ask", params={"limit": 2}, ctx=ctx)

    assert len(items) == 2
    ask = items[1]
    assert ask["title"] == "Ask HN: What are you working on?"
    assert ask["url"] == "https://news.ycombinator.com/item?id=20915746"
    assert ask["raw"]["article_url"] is None
    assert ask["text"] == "Tell us what you are building.\n\nAnything goes."


def test_search_rejects_bad_queries_and_parameters():
    hn = _load()
    ctx = HttpStub([_json_route("/search?", _fixture("search.json"))])

    with pytest.raises(OmniHubError) as info:
        hn.search("  ", ctx=ctx)
    assert info.value.code == BAD_INPUT

    with pytest.raises(OmniHubError) as info:
        hn.search("python", params={"sort": "hot"}, ctx=ctx)
    assert info.value.code == BAD_INPUT

    with pytest.raises(OmniHubError) as info:
        hn.search("python", params={"tags": "comment"}, ctx=ctx)
    assert info.value.code == BAD_INPUT

    with pytest.raises(OmniHubError) as info:
        hn.search("python", params={"limit": 0}, ctx=ctx)
    assert info.value.code == BAD_INPUT

    assert ctx.calls == []


def test_search_reports_a_broken_payload():
    hn = _load()
    ctx = HttpStub([("/search?", RawResult(text="<html>not json</html>"))])
    with pytest.raises(OmniHubError) as info:
        hn.search("python", ctx=ctx)
    assert info.value.code == UPSTREAM_BROKEN


# -- read ----------------------------------------------------------------


def test_read_renders_story_article_and_nested_comments():
    hn = _load()
    ctx = HttpStub(
        [
            _json_route("/items/1", _fixture("item.json")),
            _article_route("Title: Example\n\nMarkdown Content:\nHello article body.\n"),
        ]
    )

    items = hn.read("https://news.ycombinator.com/item?id=1", ctx=ctx)

    assert len(items) == 1
    item = items[0]
    assert item["title"] == "Y Combinator"
    assert item["url"] == "https://news.ycombinator.com/item?id=1"
    assert item["author"] == "pg"
    assert item["published_at"] == "2006-10-09T18:21:51Z"
    assert item["raw"]["num_comments"] == 5
    assert item["raw"]["comments_read"] == 5
    assert item["raw"]["article_fetched"] is True
    assert item["raw"]["article_source"] == "jina"
    assert item["raw"]["article_url"] == "http://ycombinator.com"

    text = item["text"]
    assert text.startswith("57 points · 5 comments · by pg")
    assert "Article: http://ycombinator.com" in text
    assert "## Article" in text
    assert "Hello article body." in text
    assert "## Comments (5)" in text
    assert "**sama**" in text
    assert "the rising star of venture capital" in text
    assert "**pg**" in text
    assert "[deleted]" in text
    assert "**dmon**" in text
    assert "**quote**" in text
    assert "See the docs (https://example.com/doc)." in text
    assert "print(1)" in text
    assert "https://r.jina.ai/http://ycombinator.com" in ctx.urls()


def test_read_accepts_numeric_ids_and_algolia_item_urls():
    hn = _load()
    for target in ("1", "https://hn.algolia.com/api/v1/items/1"):
        ctx = HttpStub(
            [
                _json_route("/items/1", _fixture("item.json")),
                _article_route("Markdown Content:\nbody"),
            ]
        )
        items = hn.read(target, params={"include_article": False}, ctx=ctx)
        assert items[0]["title"] == "Y Combinator"
        assert ctx.urls() == ["https://hn.algolia.com/api/v1/items/1"]


def test_read_honors_comment_limit_and_depth():
    hn = _load()
    ctx = HttpStub([_json_route("/items/1", _fixture("item.json"))])

    items = hn.read("1", params={"comments": 2, "max_depth": 1}, ctx=ctx)

    text = items[0]["text"]
    assert items[0]["raw"]["comments_read"] == 2
    assert "**sama**" in text
    assert "[deleted]" in text
    assert "**dmon**" not in text
    assert "**quote**" not in text
    assert "3 more comment(s) not shown" in text


def test_read_can_omit_comments_entirely():
    hn = _load()
    ctx = HttpStub([_json_route("/items/1", _fixture("item.json"))])

    items = hn.read("1", params={"comments": 0}, ctx=ctx)

    assert items[0]["raw"]["comments_read"] == 0
    assert "(comments omitted; comments=0)" in items[0]["text"]
    assert "**sama**" not in items[0]["text"]


def test_read_skips_the_article_fetch_when_disabled():
    hn = _load()
    ctx = HttpStub([_json_route("/items/1", _fixture("item.json"))])

    items = hn.read("1", params={"include_article": False}, ctx=ctx)

    assert items[0]["raw"]["article_fetched"] is False
    assert "## Article" not in items[0]["text"]
    assert all("r.jina.ai" not in url for url in ctx.urls())


def test_read_keeps_comments_when_the_article_reader_fails():
    hn = _load()
    ctx = HttpStub(
        [
            _json_route("/items/1", _fixture("item.json")),
            ("r.jina.ai", OmniHubError(UPSTREAM_BROKEN, "reader is down")),
        ]
    )

    items = hn.read("1", ctx=ctx)

    item = items[0]
    assert item["raw"]["article_fetched"] is False
    assert "reader is down" in item["raw"]["article_error"]
    assert "article text unavailable" in item["text"]
    assert "**sama**" in item["text"]


def test_read_refuses_to_fetch_a_private_article_url():
    hn = _load()
    payload = dict(_fixture("item.json"))
    payload["url"] = "http://127.0.0.1/secret"
    ctx = HttpStub([_json_route("/items/1", payload)])

    items = hn.read("1", ctx=ctx)

    assert items[0]["raw"]["article_fetched"] is False
    assert "BAD_INPUT" in items[0]["raw"]["article_error"]
    assert all("r.jina.ai" not in url for url in ctx.urls())
    assert ctx.urls() == ["https://hn.algolia.com/api/v1/items/1"]


def test_read_falls_back_to_direct_http_for_the_article():
    hn = _load()
    ctx = HttpStub(
        [
            _json_route("/items/1", _fixture("item.json")),
            ("r.jina.ai", OmniHubError(UPSTREAM_BROKEN, "HTTP 403")),
            (
                "http://ycombinator.com",
                RawResult(
                    text="<html><body><article><p>Direct article body.</p>"
                    "<p>" + "More text. " * 20 + "</p></article></body></html>",
                    content_type="text/html; charset=utf-8",
                ),
            ),
        ]
    )

    items = hn.read("1", ctx=ctx)

    item = items[0]
    assert item["raw"]["article_fetched"] is True
    assert item["raw"]["article_source"] == "direct"
    assert "Direct article body." in item["text"]
    assert "**sama**" in item["text"]


def test_read_detects_a_jina_warning_page():
    hn = _load()
    ctx = HttpStub(
        [
            _json_route("/items/1", _fixture("item.json")),
            _article_route("Warning: Target URL returned error 403: Forbidden"),
        ]
    )

    items = hn.read("1", ctx=ctx)

    assert "403" in items[0]["raw"]["article_error"]
    assert "**sama**" in items[0]["text"]


def test_read_omits_the_article_section_for_a_text_post():
    hn = _load()
    payload = dict(_fixture("item.json"))
    payload.update({"url": None, "text": "Ask HN: what should I build?", "title": "Ask HN"})
    ctx = HttpStub([_json_route("/items/1", payload)])

    items = hn.read("1", ctx=ctx)

    assert "## Story" in items[0]["text"]
    assert "Ask HN: what should I build?" in items[0]["text"]
    assert "## Article" not in items[0]["text"]
    assert all("r.jina.ai" not in url for url in ctx.urls())


def test_read_finds_a_story_by_article_url():
    hn = _load()
    ctx = HttpStub(
        [
            _json_route("/search?", _fixture("search.json")),
            _json_route("/items/45751400", _fixture("item.json")),
            _article_route("Markdown Content:\narticle"),
        ]
    )

    items = hn.read(
        "https://emily.space/posts/251023-uv",
        params={"include_article": False},
        ctx=ctx,
    )

    assert items[0]["title"] == "Y Combinator"
    query = parse_qs(urlparse(ctx.urls()[0]).query)
    assert query["query"] == ["https://emily.space/posts/251023-uv"]


def test_read_finds_a_story_by_exact_title():
    hn = _load()
    ctx = HttpStub(
        [
            _json_route("/search?", _fixture("search.json")),
            _json_route("/items/20915746", _fixture("item.json")),
            _article_route("Markdown Content:\narticle"),
        ]
    )

    items = hn.read(
        "Ask HN: What are you working on?",
        params={"include_article": False},
        ctx=ctx,
    )

    assert items[0]["title"] == "Y Combinator"
    assert "/items/20915746" in ctx.urls()[1]


def test_read_reports_no_submission_for_an_unknown_article_url():
    hn = _load()
    ctx = HttpStub([_json_route("/search?", _fixture("search.json"))])

    with pytest.raises(OmniHubError) as info:
        hn.read("https://unknown.example/article", ctx=ctx)

    assert info.value.code == NOT_FOUND
    assert "no Hacker News submission" in info.value.message
    assert all("/items/" not in url for url in ctx.urls())


def test_read_maps_a_missing_item_to_not_found():
    hn = _load()

    def missing(url):
        raise OmniHubError(NOT_FOUND, "HTTP 404: not found")

    ctx = HttpStub([("/items/999", missing)])

    with pytest.raises(OmniHubError) as info:
        hn.read("999", ctx=ctx)

    assert info.value.code == NOT_FOUND
    assert "999" in info.value.message


def test_read_rejects_an_empty_target():
    hn = _load()
    with pytest.raises(OmniHubError) as info:
        hn.read("", ctx=HttpStub([]))
    assert info.value.code == BAD_INPUT


# -- front page ----------------------------------------------------------


def test_read_lists_the_front_page_with_links_and_stats():
    hn = _load()
    ctx = HttpStub([_json_route("/search?", _fixture("front_page.json"))])

    items = hn.read("https://news.ycombinator.com/", params={"limit": 2}, ctx=ctx)

    assert len(items) == 2
    first = items[0]
    assert first["title"] == "Prelude 9B open European model"
    assert first["url"] == "https://news.ycombinator.com/item?id=50749376"
    assert first["raw"]["article_url"] == "https://example.com/prelude"
    assert first["raw"]["list"] == "front_page"
    assert "Article: https://example.com/prelude" in first["text"]
    assert "507 points" in first["text"]
    assert "182 comments" in first["text"]

    query = parse_qs(urlparse(ctx.urls()[0]).query)
    assert query["tags"] == ["front_page"]


def test_front_page_limit_is_applied():
    hn = _load()
    ctx = HttpStub([_json_route("/search?", _fixture("front_page.json"))])
    items = hn.read("https://news.ycombinator.com/news", params={"limit": 1}, ctx=ctx)
    assert len(items) == 1


def _news_row(story_id: int, *, points: int = 1, comments: int = 1) -> str:
    return (
        f"<tr class='athing submission' id='{story_id}'>"
        "<td class='title'><span class='titleline'>"
        f"<a href='https://example.com/{story_id}'>Story {story_id}</a>"
        "</span></td></tr>"
        "<tr><td colspan='2'></td><td class='subtext'>"
        f"<span class='score' id='score_{story_id}'>{points} points</span> by "
        f"<a href='user?id=user{story_id}'>user{story_id}</a> "
        f"<span class='age' title='2026-12-29T20:01:30'>"
        f"<a href='item?id={story_id}'>1 hour ago</a></span> | "
        f"<a href='item?id={story_id}'>{comments} comments</a>"
        "</td></tr>"
    )


def test_front_page_over_30_pages_through_news_html():
    hn = _load()
    page1 = "".join(_news_row(i) for i in range(1, 21))
    page2 = "".join(_news_row(i) for i in range(21, 41))
    ctx = HttpStub([
        ("news.ycombinator.com/news?p=2", RawResult(text=page2)),
        ("news.ycombinator.com/news", RawResult(text=page1)),
    ])

    items = hn.read(
        "https://news.ycombinator.com/news", params={"limit": 31}, ctx=ctx
    )

    assert len(items) == 31
    first = items[0]
    assert first["title"] == "Story 1"
    assert first["url"] == "https://news.ycombinator.com/item?id=1"
    assert first["raw"]["article_url"] == "https://example.com/1"
    assert first["raw"]["list"] == "front_page"
    assert first["raw"]["source"] == "news_html"
    assert first["raw"]["points"] == 1
    assert first["raw"]["num_comments"] == 1
    assert first["published_at"] == "2026-12-29T20:01:30Z"
    assert items[-1]["title"] == "Story 31"
    assert [url for url, _ in ctx.calls] == [
        "https://news.ycombinator.com/news",
        "https://news.ycombinator.com/news?p=2",
    ]


# -- HTML ----------------------------------------------------------------


def test_html_to_text_handles_entities_links_and_code():
    hn = _load()
    text = hn._html_to_text(
        "&gt; quote<p>See <a href=\"https:&#x2F;&#x2F;example.com&#x2F;doc\">the docs</a>."
        "</p><pre><code>print(1)\n</code></pre><script>bad()</script>"
    )

    assert text.startswith("> quote")
    assert "See the docs (https://example.com/doc)." in text
    assert "print(1)" in text
    assert "bad()" not in text


# -- manifest wiring -----------------------------------------------------


def test_manifest_is_discovered_and_routes_hn_urls():
    registry = discover(plugin_dirs=[], include_builtin=True)
    assert registry.errors == []
    platform = registry.platforms["hackernews"]
    assert platform.priority == 260
    assert platform.supports("search")
    assert platform.supports("read")
    assert platform.domains

    plan = build_plan(
        registry,
        DEFAULT_ROUTING,
        action="read",
        url="https://news.ycombinator.com/item?id=1",
    )
    assert plan.platform_ids[0] == "hackernews"
    assert plan.platform_ids[-1] == "web"


def test_run_action_search_through_the_builtin_adapter():
    registry = discover(plugin_dirs=[], include_builtin=True)
    ctx = ActionCtx([_json_route("/search?", _fixture("search.json"))])

    result = run_action(
        registry,
        DEFAULT_ROUTING,
        action="search",
        params={"query": "python", "limit": 1},
        ctx=ctx,
        platform="hackernews",
        adapters={"builtin": BuiltinAdapter()},
    )

    assert result["ok"] is True
    assert result["channel"] == "hackernews"
    assert result["backend"] == "hn-algolia"
    assert result["items"][0]["platform"] == "hackernews"
    assert result["items"][0]["source"] == "hn-algolia"


def test_run_action_read_through_the_builtin_adapter():
    registry = discover(plugin_dirs=[], include_builtin=True)
    ctx = ActionCtx([_json_route("/items/1", _fixture("item.json"))])

    result = run_action(
        registry,
        DEFAULT_ROUTING,
        action="read",
        params={
            "target": "https://news.ycombinator.com/item?id=1",
            "include_article": False,
            "comments": 3,
        },
        ctx=ctx,
        platform="hackernews",
        adapters={"builtin": BuiltinAdapter()},
    )

    assert result["ok"] is True
    assert result["channel"] == "hackernews"
    assert result["items"][0]["platform"] == "hackernews"
    assert result["items"][0]["raw"]["comments_read"] == 3
